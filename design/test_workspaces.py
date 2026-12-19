"""Per-user Cloud storage and shared budget; no network or production data."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from trinity_agent import design_server as ds


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / 'config'; self.config.mkdir()
        self.cloud = self.root / 'cloud'; self.cloud.mkdir()
        self.marker = self.cloud / '.osc-design-storage'
        self.marker.write_text('OSC-DESIGN-CLOUD-V1')
        self.app = ds.Studio(self.root / 'local', self.config, self.root / 'public')
        self.workspaces = ds.Workspaces(self.app, self.cloud)
        for name in ('openrouter', 'openai'):
            (self.config / ds.PROVIDERS[name].api_key_env).write_text('FAKE-KEY')
        self.alice = self.workspaces.for_user('a' * 32)
        self.bob = self.workspaces.for_user('b' * 32)

    def test_folders_are_private_and_deletion_keeps_conversations(self):
        cid = 'c' * 32
        self.alice.save_exchange(cid, 'creation', {'text': 'question'}, {'text': 'answer'})
        folder = self.alice.organize({'action': 'create', 'name': 'Croquis'})['folder']
        self.assertEqual(self.bob.folders(), [])
        with self.assertRaises(ds.Failure):
            self.bob.organize({'action': 'rename', 'folder_id': folder['id'], 'name': 'vol'})
        with self.assertRaises(ds.Failure):
            self.bob.organize({'action': 'move', 'conversation_id': cid, 'folder_id': None})
        self.alice.organize({'action': 'move', 'conversation_id': cid, 'folder_id': folder['id']})
        self.assertEqual(self.alice.conversations()[0]['folder_id'], folder['id'])
        fresh = ds.CloudStudio(self.app, self.workspaces, 'a' * 32)
        self.assertEqual(fresh.folders()[0]['name'], 'Croquis')
        self.alice.organize({'action': 'rename', 'folder_id': folder['id'], 'name': 'Dessins'})
        self.alice.organize({'action': 'delete', 'folder_id': folder['id']})
        self.assertIsNone(self.alice.conversations()[0]['folder_id'])
        self.assertEqual(len(self.alice.conversation(cid)['messages']), 2)

    def test_complexity_guides_provider_and_is_saved_without_changing_free_cap(self):
        with patch.object(ds, 'api_request', return_value={'choices': [{'message': {'content': 'answer'}}]}) as request:
            result = self.alice.chat({'message': 'Design', 'complexity': 'complex'})
            payload = request.call_args.args[2]
            self.assertIn(ds.COMPLEXITY['complex'], payload['messages'][0]['content'])
            self.assertEqual(payload['provider']['max_price'], {'prompt': 0, 'completion': 0})
            self.assertEqual(payload['max_tokens'], 1500)
        self.assertEqual(self.alice.conversation(result['conversation_id'])['messages'][-1]['complexity'], 'complex')
        with patch.object(ds, 'api_request') as request:
            with self.assertRaises(ds.Failure):
                self.alice.chat({'message': 'Design', 'complexity': 'unlimited'})
            request.assert_not_called()

    def test_histories_images_and_reference_ids_are_private(self):
        from PIL import Image
        out = io.BytesIO(); Image.new('RGB', (3, 3)).save(out, format='PNG')
        asset = self.alice.store_image(out.getvalue(), 'image/png')
        with patch.object(ds, 'api_request', return_value={'choices': [{'message': {'content': 'private answer'}}]}):
            answer = self.alice.chat({'message': 'private prompt', 'mode': 'chat'})
        cid = answer['conversation_id']
        self.assertEqual(len(self.alice.conversation(cid)['messages']), 2)
        self.assertEqual(self.bob.conversations(), [])
        for method, argument in ((self.bob.conversation, cid), (self.bob.image, asset['id'])):
            with self.assertRaises(ds.Failure) as error: method(argument)
            self.assertEqual(error.exception.status, 404)
        with patch.object(ds, 'api_request') as request:
            for body in ({'message': 'steal', 'conversation_id': cid}, {'message': 'steal', 'reference_id': asset['id']}):
                with self.assertRaises(ds.Failure): self.bob.chat(body)
            request.assert_not_called()
        self.assertTrue((self.cloud / ('a' * 32) / 'osc-design/conversations' / (cid + '.json')).is_file())
        self.assertFalse(list(self.cloud.rglob('*.sqlite3')))
        self.assertFalse(list((self.root / 'local/images').iterdir()))
        with self.app.db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 0)

    def test_shared_budget_is_not_multiplied_by_accounts(self):
        now = datetime.now(timezone.utc)
        policy = dict(enabled=True, free_only_confirmed=True, auto_recharge_disabled=True,
            purchased_balance_zero=True, grant_id='shared', organization_id='org-test', remaining_usd=1,
            verified_at=(now-timedelta(seconds=1)).isoformat(), expires_at=(now+timedelta(days=1)).isoformat())
        (self.config / 'credit-policy.json').write_text(json.dumps(policy))
        self.alice.reserve(60)
        with self.assertRaises(ds.Failure) as error: self.bob.reserve(60)
        self.assertEqual(error.exception.status, 402)
        self.assertEqual(self.bob.status()['budget']['reserved_usd'], .6)
        self.assertIs(self.alice.job_lock, self.bob.job_lock)

    def test_missing_cloud_never_calls_provider_or_creates_fallback(self):
        self.marker.unlink()
        with patch.object(ds, 'api_request') as request:
            for call in (lambda: self.workspaces.for_user('c'*32), self.alice.conversations,
                         lambda: self.alice.chat({'message':'hello'}), lambda: self.alice.image('a'*32)):
                with self.assertRaises(ds.Failure) as error: call()
                self.assertEqual(error.exception.status, 503)
            request.assert_not_called()
        self.assertFalse((self.cloud / ('c'*32)).exists())
        self.assertFalse((self.root/'local/users').exists())

    def test_invalid_user_and_paths_rejected(self):
        for uid in ('../escape', '', 'user@example.org', 'a'*31):
            with self.assertRaises(ds.Failure): self.workspaces.for_user(uid)
        for value in ('../escape', 'a'*31, '/etc/passwd'):
            with self.assertRaises(ds.Failure): self.alice.conversation(value)
            with self.assertRaises(ds.Failure): self.alice.image(value)

    def test_http_uses_session_owner_and_ignores_requested_user_id(self):
        import http.client
        import threading
        from types import SimpleNamespace
        server = ds.Server(('127.0.0.1', 0), ds.Handler)
        server.app, server.workspaces = self.app, self.workspaces
        server.identity = SimpleNamespace(session=lambda token, **kw: {'id': token * 32, 'email': token+'@example.org', 'design_allowed': True} if token in ('a', 'b') else None)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        cid = 'c'*32
        self.alice.save_exchange(cid, 'alice private', {'text':'secret'}, {'text':'answer'})
        def request(path, user, body=None):
            c = http.client.HTTPConnection('127.0.0.1', server.server_port)
            headers = {'Host':'design.oscrown.fr', 'Cookie':'__Secure-osc_session='+user,
                       'Origin':'https://design.oscrown.fr', 'Content-Type':'application/json', 'X-Requested-With':'OSC-Design'}
            c.request('GET' if body is None else 'POST', path, json.dumps(body) if body else None, headers)
            r=c.getresponse(); result=(r.status,json.loads(r.read())); c.close(); return result
        code, result = request('/api/folders', 'a', {'action': 'create', 'name': 'Alice'})
        self.assertEqual(code, 200)
        folder_id = result['folder']['id']
        self.assertEqual(request('/api/folders', 'b')[1], [])
        self.assertEqual(request('/api/folders', 'b', {'action': 'delete', 'folder_id': folder_id})[0], 404)
        self.assertEqual(request('/api/folders', 'a', {'action': 'move', 'conversation_id': cid, 'folder_id': folder_id})[0], 200)
        self.assertEqual(request('/api/conversations/'+cid,'b')[0],404)
        self.assertEqual(request('/api/conversations?user_id='+'a'*32,'b')[1],[])
        with patch.object(ds, 'api_request', return_value={'choices':[{'message':{'content':'bob answer'}}]}):
            code, result = request('/api/chat', 'b', {'message':'bob prompt','user_id':'a'*32})
        self.assertEqual(code,200)
        self.assertEqual(len(self.alice.conversations()),1)
        self.assertEqual(len(self.bob.conversations()),1)
        self.assertEqual(request('/api/conversations/'+result['conversation_id'],'a')[0],404)

    def test_atomic_save_failure_preserves_previous_conversation(self):
        cid = 'c'*32
        self.alice.save_exchange(cid, 'title', {'text':'first'}, {'text':'answer'})
        with patch.object(ds.os, 'replace', side_effect=OSError('simulated outage')):
            with self.assertRaises(OSError):
                self.alice.save_exchange(cid, 'title', {'text':'second'}, {'text':'answer'})
        self.assertEqual(len(self.alice.conversation(cid)['messages']), 2)
        self.assertEqual(len(list((self.alice.root / 'conversations').iterdir())), 1)


if __name__ == '__main__': unittest.main()
