"""Isolated budget and HTTP checks. No external API or real credentials."""
import base64
import importlib.util
import http.client
import io
import urllib.error
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from unittest.mock import patch
from trinity_agent import design_server as ds
from trinity_agent.osc_identity import Identity


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.config = root / 'config'
        self.config.mkdir()
        self.app = ds.Studio(root / 'data', self.config, root / 'public')
        self.policy = dict(enabled=True, grant_id='test-grant', remaining_usd=1,
            expires_at=self.iso(time.time()+86400), verified_at=self.iso(time.time()-60),
            organization_id='org-test', free_only_confirmed=True,
            auto_recharge_disabled=True, purchased_balance_zero=True)
        self.write_policy()
        for provider in ('openai', 'openrouter'):
            (self.config / ds.PROVIDERS[provider].api_key_env).write_text('FAKE-SECRET-'+provider)

    def iso(self, t):
        return datetime.fromtimestamp(t, timezone.utc).isoformat()

    def write_policy(self):
        (self.config/'credit-policy.json').write_text(json.dumps(self.policy))

    def failure(self, status, func, *args):
        with self.assertRaises(ds.Failure) as raised:
            func(*args)
        self.assertEqual(raised.exception.status, status)

    def test_policy_requires_every_confirmation(self):
        self.assertTrue(self.app.status()['openai_enabled'])
        for field in ('enabled','free_only_confirmed','auto_recharge_disabled','purchased_balance_zero'):
            with self.subTest(field=field):
                self.policy[field] = False; self.write_policy()
                self.assertFalse(self.app.status()['openai_enabled'])
                self.failure(402,self.app.reserve,5)
                self.policy[field] = True
        self.policy['expires_at'] = self.iso(time.time()-1); self.write_policy()
        self.assertFalse(self.app.status()['openai_enabled'])

    def test_missing_and_malformed_policy_fail_closed(self):
        for raw in ('{}','broken','[]','null'):
            (self.config/'credit-policy.json').write_text(raw)
            self.assertFalse(self.app.status()['openai_enabled'])
            self.failure(402,self.app.reserve,5)

    def test_atomic_reservations_cannot_overspend(self):
        def attempt(_):
            try: self.app.reserve(30); return True
            except ds.Failure: return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(attempt,range(20)))
        self.assertEqual(sum(results),3)
        self.assertAlmostEqual(self.app.status()['budget']['reserved_usd'],.9)

    def test_uncertain_provider_preserves_reservation_without_retry(self):
        with patch.object(ds,'api_request',side_effect=ds.Failure('uncertain',502)) as request:
            self.failure(502,self.app.openai,'chat',{})
        self.assertEqual(request.call_count,1)
        self.assertEqual(self.app.status()['budget']['reserved_usd'],.05)
        with self.app.db() as db:
            self.assertEqual(db.execute('SELECT status FROM reservations').fetchone()[0],'uncertain')

    def test_quota_error_blocks_grant_and_uses_only_free_text(self):
        with patch.object(ds,'api_request',side_effect=[ds.Failure('quota',402), {'choices':[{'message':{'content':'concept'}}]}]) as request:
            answer=self.app.chat({'message':'un concept','mode':'chat'})
        self.assertEqual(answer['message']['provider'],'openrouter')
        self.assertFalse(self.app.status()['openai_enabled'])
        self.assertEqual(request.call_count,2)
        payload=request.call_args.args[2]
        self.assertEqual(payload['model'],'openrouter/free')
        self.assertEqual(payload['provider']['max_price'],{'prompt':0,'completion':0})

    def test_routing_is_independent_of_force(self):
        reply = {'choices': [{'message': {'content': 'Bonjour'}}]}
        with patch.object(ds, 'api_request', return_value=reply) as request:
            for force in ds.COMPLEXITY:
                result = self.app.chat({'message': 'Peux-tu traduire bonjour en anglais ?', 'complexity': force})
                self.assertEqual(result['message']['provider'], 'openrouter')
                self.assertIn(ds.COMPLEXITY[force], request.call_args.args[2]['messages'][0]['content'])
            self.assertEqual(self.app.status()['budget']['reserved_usd'], 0)
            first = self.app.chat({'message': 'Écris un script Python de migration', 'complexity': 'simple'})
            self.assertEqual(first['message']['provider'], 'openai')
            follow = self.app.chat({'message': 'Continue', 'conversation_id': first['conversation_id']})
            self.assertEqual(follow['message']['provider'], 'openai')

    def test_simple_requests_and_research(self):
        for text in ['Bonjour', '2+3', 'Reformule cette phrase', 'Rédige un petit mail']:
            self.assertTrue(ds.routine_text(text, []), text)
        for text in ['Prix actuel de la MINI ?', 'Vérifie tes sources', 'Corrige ce code', 'Traduis ' + 'x'*701]:
            self.assertFalse(ds.routine_text(text, []), text)

    def test_free_limits_switch_once_to_budgeted_openai(self):
        (self.config.parent / 'groq').mkdir()
        (self.config.parent / 'groq' / 'GROQ_API_KEY').write_text('fake')
        limits = [ds.Failure('limit', 429)] * len(ds.GROQ_MODELS)
        with patch.object(ds, 'api_request', side_effect=limits + [ds.Failure('quota', 402),
                {'choices': [{'message': {'content': 'Bonjour'}}]}]) as request:
            answer = self.app.chat({'message': 'Bonjour'})
        self.assertEqual(answer['message']['provider'], 'openai')
        self.assertEqual(request.call_count, len(limits) + 2)
        self.assertEqual(self.app.status()['budget']['reserved_usd'], .05)

    def test_no_loop_or_overspend_after_free_limit(self):
        with patch.object(ds, 'api_request', side_effect=ds.Failure('limit', 429)) as request:
            self.failure(429, self.app.chat, {'message': 'Bonjour'})
            self.assertEqual(request.call_count, 2)
            self.assertEqual(self.app.status()['budget']['reserved_usd'], 0)
            self.app.reserve(100)
            request.reset_mock()
            self.failure(429, self.app.chat, {'message': 'Bonjour'})
            self.assertEqual(request.call_count, 1)

    def test_uncertain_free_reply_never_spends_credit(self):
        with patch.object(ds, 'api_request', side_effect=ds.Failure('uncertain', 502)) as request:
            self.failure(502, self.app.chat, {'message': 'Bonjour'})
            request.assert_called_once()
            self.assertEqual(self.app.status()['budget']['reserved_usd'], 0)

    def test_temporary_limit_uses_groq_without_blocking_credit(self):
        (self.config.parent / 'groq').mkdir()
        (self.config.parent / 'groq' / 'GROQ_API_KEY').write_text('fake')
        limit = urllib.error.HTTPError('https://api.example.invalid', 429, 'limit', {}, io.BytesIO(b'{}'))
        response = io.BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')
        with patch.object(ds.urllib.request, 'urlopen', side_effect=[limit, response]) as request:
            answer = self.app.chat({'message': 'un concept', 'mode': 'chat'})
        self.assertEqual(answer['message']['provider'], 'groq')
        self.assertEqual(request.call_args.args[0].host, 'api.groq.com')
        self.assertEqual(request.call_args.args[0].get_header('User-agent'), 'TRINITY')
        self.assertTrue(self.app.status()['openai_enabled'])
        self.assertEqual(self.app.status()['budget']['reserved_usd'], 0)

    def test_local_cap_rotates_groq_then_openrouter(self):
        (self.config.parent / 'groq').mkdir()
        (self.config.parent / 'groq' / 'GROQ_API_KEY').write_text('fake')
        with patch.object(self.app, 'status', return_value={'openai_enabled': False}), patch.object(
                ds, 'api_request', side_effect=[ds.Failure('limit', 429)] * len(ds.GROQ_MODELS)
                + [{'choices': [{'message': {'content': 'ok'}}]}]) as request:
            answer = self.app.chat({'message': 'un concept', 'mode': 'chat'})
        self.assertEqual(answer['message']['provider'], 'openrouter')
        self.assertEqual([c.args[2]['model'] for c in request.call_args_list], [*ds.GROQ_MODELS, ds.FREE_MODEL])
        self.assertEqual(request.call_args.args[2]['provider']['max_price'], {'prompt': 0, 'completion': 0})

    def test_image_never_falls_back_to_paid_or_free_provider(self):
        self.policy['remaining_usd']=10; self.write_policy()
        with patch.object(ds,'api_request',side_effect=ds.Failure('quota',402)) as request:
            self.failure(402,self.app.chat,{'message':'image','mode':'image'})
        self.assertEqual(request.call_count,1)
        self.assertFalse(self.app.status()['openai_enabled'])

    def test_one_generation_at_a_time(self):
        self.app.job_lock.acquire()
        try:
            with patch.object(ds,'api_request') as request:
                self.failure(409,self.app.chat,{'message':'concept'})
                request.assert_not_called()
        finally: self.app.job_lock.release()

    def test_image_and_conversation_path_traversal(self):
        for path in ('../config/access.json','%2e%2e','a'*31,'/'+'a'*32,'a'*32):
            self.failure(404,self.app.image,path)
            self.failure(404,self.app.conversation,path)

    def test_provider_error_is_redacted_and_not_retried(self):
        upstream = urllib.error.HTTPError('https://api.example.invalid', 400, 'bad', {},
            io.BytesIO(b'{"error":{"message":"FAKE-SECRET-provider"}}'))
        with patch.object(ds.urllib.request, 'urlopen', side_effect=upstream) as request:
            with self.assertRaises(ds.Failure) as raised:
                ds.api_request('https://api.example.invalid', 'FAKE-SECRET-key', {})
        self.assertEqual(request.call_count, 1)
        self.assertEqual(raised.exception.status, 502)
        self.assertNotIn('FAKE-SECRET', str(raised.exception))

    @unittest.skipUnless(importlib.util.find_spec('PIL'), 'Pillow available in production image')
    def test_image_roundtrip_and_reject_svg(self):
        from PIL import Image
        out = io.BytesIO()
        Image.new('RGB', (12, 8), (255, 0, 0)).save(out, format='PNG')
        image = self.app.store_image(out.getvalue(), 'image/png')
        raw, mime = self.app.image(image['id'])
        self.assertEqual(mime, 'image/png')
        self.assertEqual(Image.open(io.BytesIO(raw)).size, (12, 8))
        self.assertEqual((self.app.root / 'images' / image['id']).stat().st_mode & 0o777, 0o600)
        self.failure(400, self.app.store_image, b'<svg onload="alert(1)"></svg>', 'image/svg+xml')
        self.failure(400, self.app.store_image, b'<svg></svg>', 'image/png')
        self.failure(400, self.app.store_image, b'x' * (8 * 1024 * 1024 + 1), 'image/png')

    @unittest.skipUnless(importlib.util.find_spec('PIL'), 'Pillow available in production image')
    def test_generate_and_edit_store_real_images_with_fixed_models(self):
        from PIL import Image
        out = io.BytesIO()
        Image.new('RGB', (12, 8), (255, 0, 0)).save(out, format='PNG')
        response = {'data': [{'b64_json': base64.b64encode(out.getvalue()).decode()}]}
        self.policy['remaining_usd'] = 10; self.write_policy()
        with patch.object(ds, 'api_request', return_value=response) as request:
            first = self.app.chat({'message': 'Dessine un carré', 'mode': 'image'})
            self.assertTrue(request.call_args.args[0].endswith('/images/generations'))
            self.assertEqual(request.call_args.args[2]['model'], ds.IMAGE_MODEL)
            self.assertEqual(request.call_args.args[2]['n'], 1)
            image = first['message']['images'][0]
            second = self.app.chat({'conversation_id': first['conversation_id'], 'message': 'Rends-le orange',
                                    'mode': 'image', 'reference_id': image['id']})
            self.assertTrue(request.call_args.args[0].endswith('/images/edits'))
            self.assertIn(b'name="image"; filename="reference.png"', request.call_args.args[2])
            self.assertEqual(request.call_count, 2)
        self.assertEqual(len(self.app.conversation(first['conversation_id'])['messages']), 4)
        self.assertEqual(len(second['message']['images']), 1)
        self.assertEqual(self.app.status()['budget']['reserved_usd'], 4)

    def test_credit_amount_invalid_and_insufficient_are_closed(self):
        for amount in (True, -1, 0, 100.01, float('inf'), float('nan'), '100'):
            with self.subTest(amount=amount):
                self.policy['remaining_usd'] = amount; self.write_policy()
                self.assertFalse(self.app.status()['openai_enabled'])
                self.failure(402, self.app.reserve, 5)
        self.policy['remaining_usd'] = 1; self.write_policy()
        with patch.object(ds, 'api_request') as request:
            self.failure(402, self.app.chat, {'message': 'image', 'mode': 'image'})
            request.assert_not_called()

    def test_status_never_contains_keys(self):
        self.assertNotIn('FAKE-SECRET',json.dumps(self.app.status()))

    def test_http_auth_csrf_logout_and_secret_paths(self):
        deliveries = []
        identity = Identity(self.app.root, self.config, mailer=lambda email, code: deliveries.append((email, code)))
        identity.seed_owner('owner@example.org', 'temporary-password-123')
        server = ds.Server(('127.0.0.1', 0), ds.Handler)
        server.app = self.app
        cloud = Path(self.tmp.name) / 'cloud-users'
        cloud.mkdir()
        (cloud / '.osc-design-storage').write_text('OSC-DESIGN-CLOUD-V1')
        server.workspaces = ds.Workspaces(self.app, cloud)
        server.identity = identity
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def request(path, body=None, headers=None, host='family.oscrown.fr'):
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
            try:
                request_headers = {'Host': host, 'User-Agent': 'isolated-test', **(headers or {})}
                connection.request('GET' if body is None else 'POST', path,
                                   None if body is None else json.dumps(body), request_headers)
                result = connection.getresponse()
                return result.status, dict(result.getheaders()), result.read()
            finally:
                connection.close()

        account_host = 'accounts.oscrown.fr'
        account_headers = {'Origin': 'https://' + account_host,
                           'Content-Type': 'application/json', 'X-Requested-With': 'OSC-Design'}
        design_headers = {**account_headers, 'Origin': 'https://family.oscrown.fr'}
        credentials = {'email': 'owner@example.org', 'password': 'temporary-password-123'}
        self.assertEqual(request('/api/auth/session', host='evil.invalid')[0], 421)
        for path in ('/api/conversations', '/api/images/' + 'a' * 32, '/../config/identity.key'):
            self.assertEqual(request(path)[0], 401)
        self.assertFalse(json.loads(request('/api/status')[2])['authenticated'])
        self.assertEqual(request('/api/conversations', host=account_host)[0], 404)
        for bad in ({}, {**account_headers, 'Origin': 'https://evil.invalid'},
                    {**account_headers, 'Origin': 'https://family.oscrown.fr'},
                    {**account_headers, 'X-Requested-With': 'wrong'}):
            self.assertEqual(request('/api/auth/login', credentials, bad, account_host)[0], 403)
        self.assertEqual(request('/api/auth/login', credentials,
                                 {**account_headers, 'Content-Type': 'text/plain'}, account_host)[0], 415)
        status, returned, data = request('/api/auth/login', credentials, account_headers, account_host)
        self.assertEqual(status, 200)
        self.assertNotIn('Set-Cookie', returned)
        challenge = json.loads(data)
        self.assertTrue(challenge['setup_required'])
        self.assertIsNone(challenge['delivery'])
        self.assertEqual(deliveries, [])
        status, returned, data = request('/api/auth/password', {'challenge_token': challenge['challenge_token'], 'new_password': 'replacement-password-123'}, account_headers, account_host)
        self.assertEqual(status, 200, data)
        challenge = json.loads(data)
        self.assertEqual(challenge['delivery'], 'email')
        self.assertEqual(deliveries[-1][0], 'owner@example.org')
        self.assertNotIn(deliveries[-1][1], data.decode())
        self.assertFalse(json.loads(request('/api/auth/session', host=account_host)[2])['authenticated'])
        verification = {'challenge_token': challenge['challenge_token'],
                        'code': deliveries[-1][1],
                        'new_password': 'replacement-password-123'}
        status, returned, data = request('/api/auth/verify', verification, account_headers, account_host)
        self.assertEqual(status, 200, data)
        self.assertEqual(json.loads(data), {'ok': True})
        self.assertNotIn('token', json.loads(data))
        cookie = returned['Set-Cookie']
        for attr in ('__Secure-osc_session=', 'HttpOnly', 'Secure', 'SameSite=Strict',
                     'Domain=oscrown.fr', 'Path=/', 'Max-Age=43200'):
            self.assertIn(attr, cookie)
        self.assertEqual(request('/api/auth/verify', verification, account_headers, account_host)[0], 401)
        self.assertEqual(request('/api/upload', {'data': 'AAAA', 'mime': 'image/png'}, design_headers)[0], 401)
        design_headers['Cookie'] = cookie.split(';')[0]
        account_headers['Cookie'] = cookie.split(';')[0]
        session = json.loads(request('/api/auth/session', headers=account_headers, host=account_host)[2])
        self.assertTrue(session['authenticated'])
        self.assertTrue(session['design_allowed'])
        (self.app.public).mkdir(exist_ok=True)
        (self.app.public / 'login.html').write_text('Login')
        for path in ('/', '/?app=design', '/?next=https://example.org/'):
            status, headers, _ = request(path, headers=account_headers, host=account_host)
            self.assertEqual(status, 302)
            self.assertEqual(headers['Location'], 'https://family.oscrown.fr/')
            self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(request('/', host=account_host)[2], b'Login')
        self.assertEqual(session['user'], {'email': 'owner@example.org'})
        self.assertEqual(request('/api/chat', {}, {**design_headers, 'Origin': 'https://' + account_host})[0], 403)
        if importlib.util.find_spec('PIL'):
            from PIL import Image
            out = io.BytesIO()
            Image.new('RGB', (3, 3)).save(out, format='PNG')
            code, _, data = request('/api/upload', {'data': base64.b64encode(out.getvalue()).decode(),
                                                  'mime': 'image/png'}, design_headers)
            self.assertEqual(code, 200)
            image = json.loads(data)
            self.assertEqual(request(image['url'], headers=design_headers)[0], 200)
            self.assertEqual(request(image['url'])[0], 401)
            self.assertEqual(request('/api/upload', {'data': 'PHN2Zz48L3N2Zz4=',
                                                     'mime': 'image/svg+xml'}, design_headers)[0], 400)
        self.assertEqual(request('/api/conversations', headers=design_headers)[0], 200)
        self.assertEqual(request('/config/identity.key', headers=design_headers)[0], 404)
        self.assertEqual(request('/api/chat', {}, account_headers, account_host)[0], 404)
        with identity._db() as db:
            db.execute('UPDATE users SET design_allowed=0')
        self.assertEqual(request('/?app=design', headers=account_headers, host=account_host)[2], b'Login')
        self.assertEqual(request('/api/conversations', headers=design_headers)[0], 403)
        self.assertEqual(request('/api/chat', {}, design_headers)[0], 403)
        self.assertFalse(json.loads(request('/api/status', headers=design_headers)[2])['openai_enabled'])
        self.assertTrue(json.loads(request('/api/auth/session', headers=account_headers,
                                          host=account_host)[2])['authenticated'])
        status, returned, _ = request('/api/auth/logout', {}, account_headers, account_host)
        self.assertEqual(status, 200)
        self.assertIn('Max-Age=0', returned['Set-Cookie'])
        self.assertEqual(request('/api/conversations', headers=design_headers)[0], 401)


if __name__ == '__main__':
    unittest.main()
