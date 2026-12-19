"""Private creative interface for TRINITY Agent. No shell, filesystem or admin tools.

Only the isolated design volume is writable. OpenAI is closed unless an operator
has verified a current free grant; the browser can never enable or fund it.
"""
import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .providers import PROVIDERS

TEXT_MODEL = 'gpt-4.1-mini'
IMAGE_MODEL = 'gpt-image-2.5-flare-2026-09-08'
FREE_MODEL = 'openrouter/free'
SYSTEM = ('Tu es TRINITY Agent dans l’atelier privé Oxford Stolen Crown. '
          'Accompagne la création de dessins, illustrations, identité et design en français. '
          'Propose des briefs concrets et explique simplement les choix. '
          'Tu ne disposes ni de commandes système ni d’outils administratifs. '
          'Ne prétends jamais avoir généré une image quand tu fournis seulement du texte. '
          'Distingue concept artistique et plan technique validé.')
COMPLEXITY = {
    'simple': 'Privilégie une proposition simple, essentielle et concise, avec peu de détails.',
    'standard': 'Développe une proposition équilibrée avec les détails utiles et des choix expliqués.',
    'complex': 'Approfondis la proposition : contraintes, alternatives, composition et détails précis sans inventer de validation technique.',
}
ID = re.compile(r'^[a-f0-9]{32}$')
MAX_BODY = 12 * 1024 * 1024


class Failure(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def utc():
    return datetime.now(timezone.utc).isoformat()


def timestamp(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()


def read_secret(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ''


def api_request(url, key, payload=None, content_type='application/json', organization=None):
    headers = {'Authorization': 'Bearer ' + key, 'Accept': 'application/json'}
    if organization:
        headers['OpenAI-Organization'] = organization
    if payload is not None:
        headers['Content-Type'] = content_type
    data = json.dumps(payload).encode() if isinstance(payload, dict) else payload
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            raw = response.read(32 * 1024 * 1024 + 1)
            if len(raw) > 32 * 1024 * 1024:
                raise Failure('Réponse trop volumineuse — aucune nouvelle tentative automatique', 502)
            return json.loads(raw)
    except urllib.error.HTTPError as error:
        try:
            body = json.loads(error.read(4096)).get('error', {})
            code = body.get('code', '') if isinstance(body, dict) else ''
        except (ValueError, AttributeError):
            code = ''
        if code in ('credit_balance_exhausted', 'insufficient_quota', 'billing_hard_limit_reached'):
            raise Failure('Crédit OpenAI épuisé — images suspendues', 402) from None
        raise Failure('Le fournisseur a refusé la demande (HTTP %s) — aucune relance automatique' % error.code, 502) from None
    except (OSError, ValueError):
        raise Failure('Réponse fournisseur incertaine — réservation conservée et aucune relance automatique', 502) from None


class Studio:
    def __init__(self, root, config, public):
        self.root, self.config, self.public = Path(root), Path(config), Path(public)
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / 'images').mkdir(exist_ok=True)
        self.db_path = self.root / 'studio.sqlite3'
        self.job_lock = threading.Lock()
        self.image_lock = threading.Lock()
        with self.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY,title TEXT,updated_at TEXT);
            CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,conversation_id TEXT,payload TEXT);
            CREATE TABLE IF NOT EXISTS images(id TEXT PRIMARY KEY,mime TEXT,created_at TEXT);
            CREATE TABLE IF NOT EXISTS reservations(id TEXT PRIMARY KEY,grant_id TEXT,cents INTEGER,created_at TEXT,status TEXT);
            CREATE TABLE IF NOT EXISTS blocked_grants(grant_id TEXT PRIMARY KEY);
            ''')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.db_path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def policy(self):
        try:
            value = json.loads((self.config / 'credit-policy.json').read_text())
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def key(self, provider):
        name = PROVIDERS[provider].api_key_env
        return read_secret(self.config / name)

    def credit_snapshot(self):
        # Display-only evidence: never authorizes or budgets an API request.
        try:
            value = json.loads((self.root / 'credit-snapshot.json').read_text())
            cents = value['remaining_cents']
            if type(cents) is not int or not 0 <= cents <= 10000:
                return None
            if value.get('source') != 'user_screenshot' or timestamp(value['verified_at']) > time.time():
                return None
            # The dashboard gives a date without a time: stop showing the
            # snapshot at the start of that date rather than inventing a time.
            if time.time() >= timestamp(value['expires_on'] + 'T00:00:00Z'):
                return None
            return {'remaining_usd': cents / 100, 'verified_at': value['verified_at'],
                    'expires_on': value['expires_on'], 'source': 'user_screenshot'}
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            return None

    def status(self):
        p = self.policy()
        reason = 'Crédit offert à vérifier — chat gratuit disponible, images en attente'
        enabled, cents, expiry = False, 0, p.get('expires_at')
        try:
            amount = p.get('remaining_usd')
            if not isinstance(amount, (int, float)) or isinstance(amount, bool):
                raise ValueError()
            cents = int(amount * 100)
            valid = (p.get('enabled') is True and p.get('free_only_confirmed') is True
                     and p.get('auto_recharge_disabled') is True and p.get('purchased_balance_zero') is True
                     and isinstance(p.get('grant_id'), str) and 0 < len(p['grant_id']) < 200
                     and isinstance(p.get('organization_id'), str) and bool(re.fullmatch(r'(?:org-|user-)[A-Za-z0-9_-]+', p['organization_id']))
                     and 0 < cents <= 10000 and timestamp(p['verified_at']) <= time.time()
                     and time.time() < timestamp(expiry)
                     and timestamp(expiry) - timestamp(p['verified_at']) <= 32 * 86400)
            with self.db() as db:
                blocked = db.execute('SELECT 1 FROM blocked_grants WHERE grant_id=?', (p.get('grant_id'),)).fetchone()
            enabled = bool(valid and not blocked and self.key('openai'))
            if enabled:
                reason = 'Crédit offert vérifié pour ce cycle — plafond local conservateur'
            elif blocked:
                reason = 'Crédit OpenAI épuisé — chat gratuit actif, images suspendues'
        except (KeyError, ValueError, TypeError, OverflowError):
            cents = 0
        with self.db() as db:
            spent = db.execute('SELECT COALESCE(SUM(cents),0) FROM reservations WHERE grant_id=?',
                               (p.get('grant_id', ''),)).fetchone()[0]
        if enabled and cents - spent < 5:
            enabled, reason = False, 'Plafond local atteint — chat gratuit actif, images suspendues'
        free = bool(self.key('openrouter'))
        return {'authenticated': True, 'enabled': enabled or free, 'openai_enabled': enabled,
                'free_chat_enabled': free, 'reason': reason, 'credit_snapshot': self.credit_snapshot(),
                'budget': {'limit_usd': cents / 100, 'reserved_usd': spent / 100,
                           'remaining_usd': max(0, cents - spent) / 100, 'expires_at': expiry},
                'models': {'text': TEXT_MODEL, 'image': IMAGE_MODEL, 'free': FREE_MODEL}}

    def reserve(self, cents):
        status = self.status()
        if not status['openai_enabled']:
            raise Failure(status['reason'], 402)
        p = self.policy()
        rid = secrets.token_hex(16)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            spent = db.execute('SELECT COALESCE(SUM(cents),0) FROM reservations WHERE grant_id=?',
                               (p['grant_id'],)).fetchone()[0]
            if spent + cents > int(p['remaining_usd'] * 100):
                raise Failure('Plafond local atteint pour cette création — chat gratuit disponible', 402)
            db.execute('INSERT INTO reservations VALUES(?,?,?,?,?)', (rid, p['grant_id'], cents, utc(), 'reserved'))
        return rid, p

    def conversations(self):
        with self.db() as db:
            return [dict(x) for x in db.execute('SELECT * FROM conversations ORDER BY updated_at DESC LIMIT 200')]

    def conversation(self, cid):
        if not isinstance(cid, str) or not ID.fullmatch(cid):
            raise Failure('Conversation inconnue', 404)
        with self.db() as db:
            row = db.execute('SELECT * FROM conversations WHERE id=?', (cid,)).fetchone()
            if row is None:
                raise Failure('Conversation inconnue', 404)
            return {**dict(row), 'messages': [json.loads(x[0]) for x in db.execute(
                'SELECT payload FROM messages WHERE conversation_id=? ORDER BY id', (cid,))]}

    def image(self, iid):
        if not isinstance(iid, str) or not ID.fullmatch(iid):
            raise Failure('Image inconnue', 404)
        with self.db() as db:
            row = db.execute('SELECT mime FROM images WHERE id=?', (iid,)).fetchone()
        if row is None:
            raise Failure('Image inconnue', 404)
        return (self.root / 'images' / iid).read_bytes(), row[0]

    def store_image(self, raw, mime):
        if not self.image_lock.acquire(blocking=False):
            raise Failure('Une image est en cours de traitement — attends sa fin', 409)
        try:
            return self._store_image(raw, mime)
        finally:
            self.image_lock.release()

    def _store_image(self, raw, mime):
        from PIL import Image, UnidentifiedImageError
        import io
        if len(raw) > 8 * 1024 * 1024 or mime not in ('image/png', 'image/jpeg', 'image/webp'):
            raise Failure('Image PNG JPEG ou WebP de 8 Mo maximum attendue')
        try:
            im = Image.open(io.BytesIO(raw))
            if im.format not in ('PNG', 'JPEG', 'WEBP') or im.width * im.height > 16_777_216 or getattr(im, 'n_frames', 1) != 1:
                raise ValueError()
            # Decode then re-encode: remove metadata and reject malformed images.
            im.load()
            im.thumbnail((2048, 2048))
            out = io.BytesIO()
            im.convert('RGBA').save(out, format='PNG')
            raw, mime = out.getvalue(), 'image/png'
        except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
            raise Failure('Image invalide ou trop grande — maximum 16 mégapixels') from None
        if sum(p.stat().st_size for p in (self.root / 'images').iterdir()) + len(raw) > 2 * 1024 ** 3:
            raise Failure('Stockage de l’atelier plein — exporte tes créations avant de poursuivre', 507)
        iid = secrets.token_hex(16)
        self.save_image(iid, raw, mime)
        return {'id': iid, 'url': '/api/images/' + iid}

    def save_image(self, iid, raw, mime):
        target = self.root / 'images' / iid
        target.write_bytes(raw)
        target.chmod(0o600)
        with self.db() as db:
            db.execute('INSERT INTO images VALUES(?,?,?)', (iid, mime, utc()))

    def free_chat(self, messages):
        key = self.key('openrouter')
        if not key:
            raise Failure('Relais gratuit indisponible — aucun fournisseur payant de secours', 503)
        # Never use auto or a paid fallback. Provider cap is explicitly zero.
        result = api_request('https://openrouter.ai/api/v1/chat/completions', key,
                             {'model': FREE_MODEL, 'messages': messages, 'max_tokens': 1500,
                              'provider': {'max_price': {'prompt': 0, 'completion': 0}}})
        try:
            return result['choices'][0]['message']['content'], 'openrouter', result.get('model', FREE_MODEL)
        except (KeyError, IndexError, TypeError):
            raise Failure('Le relais gratuit n’a pas renvoyé de texte', 502) from None

    def openai(self, mode, payload, reference=None):
        rid, policy = self.reserve(200 if mode == 'image' else 5)
        base = PROVIDERS['openai'].default_base_url
        try:
            if mode == 'image' and reference:
                raw, mime = self.image(reference)
                boundary = 'osc' + secrets.token_hex(16)
                parts = []
                for name, value in payload.items():
                    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="reference.png"\r\nContent-Type: {mime}\r\n\r\n'.encode() + raw + b'\r\n')
                parts.append(f'--{boundary}--\r\n'.encode())
                result = api_request(base + '/images/edits', self.key('openai'), b''.join(parts),
                                     'multipart/form-data; boundary=' + boundary, policy['organization_id'])
            else:
                endpoint = '/images/generations' if mode == 'image' else '/chat/completions'
                result = api_request(base + endpoint, self.key('openai'), payload, organization=policy['organization_id'])
            with self.db() as db:
                db.execute('UPDATE reservations SET status=? WHERE id=?', ('completed', rid))
            return result
        except Failure as error:
            with self.db() as db:
                db.execute('UPDATE reservations SET status=? WHERE id=?', ('uncertain', rid))
                if error.status == 402:
                    db.execute('INSERT OR IGNORE INTO blocked_grants VALUES(?)', (policy['grant_id'],))
            raise

    def chat(self, body):
        text, mode = body.get('message'), body.get('mode', 'chat')
        if not isinstance(text, str) or not text.strip() or len(text.encode()) > 8000 or mode not in ('chat', 'image'):
            raise Failure('Écris une demande de moins de 8 000 octets')
        complexity = body.get('complexity', 'standard')
        if not isinstance(complexity, str) or complexity not in COMPLEXITY:
            raise Failure('Complexité non autorisée')
        reference = body.get('reference_id')
        if reference:
            self.image(reference)
        if not self.job_lock.acquire(blocking=False):
            raise Failure('Une création est déjà en cours — attends sa fin', 409)
        try:
            cid = body.get('conversation_id')
            history = self.conversation(cid)['messages'] if cid else []
            if not cid:
                if len(self.conversations()) >= 200:
                    raise Failure('Limite de 200 conversations atteinte — export nécessaire', 507)
            if len(history) >= 200:
                raise Failure('Cette conversation est pleine — ouvre une nouvelle conversation')
            messages = [{'role': 'system', 'content': SYSTEM + '\n' + COMPLEXITY[complexity]}]
            # Bound all context, including input images, independently from browser values.
            remaining = 12000
            recent = []
            for message in reversed(history[-10:]):
                content = message['text'][:remaining]
                recent.insert(0, {'role': message['role'], 'content': content})
                remaining -= len(content)
                if remaining <= 0:
                    break
            messages.extend(recent)
            content = text
            if reference and mode == 'chat':
                raw, mime = self.image(reference)
                content = [{'type': 'text', 'text': text}, {'type': 'image_url', 'image_url': {
                    'url': 'data:' + mime + ';base64,' + base64.b64encode(raw).decode(), 'detail': 'low'}}]
            messages.append({'role': 'user', 'content': content})
            images = []
            if mode == 'image':
                size, quality = body.get('size', '1024x1024'), body.get('quality', 'medium')
                if size not in ('1024x1024', '1536x1024', '1024x1536') or quality not in ('low', 'medium', 'high'):
                    raise Failure('Format ou qualité non autorisé')
                brief = '\n'.join(x['content'] for x in recent[-4:])[-8000:]
                result = self.openai('image', {'model': IMAGE_MODEL, 'prompt': COMPLEXITY[complexity] + '\n' + brief + '\nDemande actuelle : ' + text,
                    'size': size, 'quality': quality, 'n': 1, 'output_format': 'png'}, reference)
                try:
                    raw = base64.b64decode(result['data'][0]['b64_json'], validate=True)
                    images = [self.store_image(raw, 'image/png')]
                except (KeyError, IndexError, ValueError):
                    raise Failure('Image fournisseur absente — réservation conservée', 502) from None
                answer, provider, model = 'Voici ta création. Tu peux la télécharger ou la reprendre comme référence pour une retouche.', 'openai', IMAGE_MODEL
            elif self.status()['openai_enabled']:
                try:
                    result = self.openai('chat', {'model': TEXT_MODEL, 'messages': messages, 'max_tokens': 1500})
                    try:
                        answer, provider, model = result['choices'][0]['message']['content'], 'openai', TEXT_MODEL
                    except (KeyError, IndexError, TypeError):
                        raise Failure('Réponse OpenAI incomplète — réservation conservée', 502) from None
                except Failure as error:
                    if error.status != 402:
                        raise
                    answer, provider, model = self.free_chat(messages)
            else:
                answer, provider, model = self.free_chat(messages)
            if not isinstance(answer, str) or not answer.strip():
                raise Failure('Aucune réponse exploitable', 502)
            if not cid:
                cid = secrets.token_hex(16)
            user = {'role': 'user', 'text': text, 'images': [{'id': reference, 'url': '/api/images/' + reference}] if reference else [], 'created_at': utc()}
            assistant = {'role': 'assistant', 'text': answer[:24000], 'images': images, 'provider': provider, 'model': model, 'complexity': complexity, 'created_at': utc()}
            self.save_exchange(cid, text[:80], user, assistant)
            return {'conversation_id': cid, 'message': assistant}
        finally:
            self.job_lock.release()


    def save_exchange(self, cid, title, user, assistant):
        with self.db() as db:
            db.execute('INSERT OR IGNORE INTO conversations VALUES(?,?,?)', (cid, title, utc()))
            for message in (user, assistant):
                db.execute('INSERT INTO messages(conversation_id,payload) VALUES(?,?)', (cid, json.dumps(message)))
            db.execute('UPDATE conversations SET updated_at=? WHERE id=?', (utc(), cid))


class Workspaces:
    """Cloud files are mandatory; budget and identity databases stay local."""
    def __init__(self, app, root):
        self.app, self.root = app, Path(root)
        self.lock = threading.Lock()
        self.instances = {}

    def check(self):
        try:
            if (self.root / '.osc-design-storage').read_text().strip() != 'OSC-DESIGN-CLOUD-V1':
                raise OSError()
        except OSError:
            raise Failure('Stockage TRINITY-CLOUD indisponible — aucune écriture locale de secours', 503) from None

    def for_user(self, uid):
        if not isinstance(uid, str) or not ID.fullmatch(uid):
            raise Failure('Compte non autorisé', 403)
        self.check()
        with self.lock:
            if uid not in self.instances:
                self.instances[uid] = CloudStudio(self.app, self, uid)
            return self.instances[uid]


class CloudStudio(Studio):
    def __init__(self, app, workspaces, uid):
        self.workspaces = workspaces
        self.root = workspaces.root / uid / 'osc-design'
        self.config, self.public, self.db_path = app.config, app.public, app.db_path
        # All users share the same spending ledger and bounded resource locks.
        self.job_lock, self.image_lock = app.job_lock, app.image_lock
        workspaces.check()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        for name in ('conversations', 'images'):
            (self.root / name).mkdir(exist_ok=True, mode=0o700)

    def atomic_write(self, target, raw):
        self.workspaces.check()
        temporary = target.with_name('.' + target.name + '-' + secrets.token_hex(8))
        try:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            self.workspaces.check()
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                temporary.unlink()

    def organization(self):
        self.workspaces.check()
        try:
            return json.loads((self.root / 'folders.json').read_text())
        except FileNotFoundError:
            return {'folders': [], 'memberships': {}}

    def folders(self):
        with self.workspaces.lock:
            return self.organization()['folders']

    def organize(self, body):
        with self.workspaces.lock:
            data = self.organization()
            action, fid = body.get('action'), body.get('folder_id')
            if action == 'create':
                fid = None
            folder = next((f for f in data['folders'] if f['id'] == fid), None)
            if action in ('create', 'rename'):
                name = body.get('name')
                if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
                    raise Failure('Nom de dossier attendu — 80 caractères maximum')
                name = name.strip()
                if any(f['name'].casefold() == name.casefold() and f['id'] != fid for f in data['folders']):
                    raise Failure('Un dossier porte déjà ce nom', 409)
                if action == 'create':
                    if len(data['folders']) >= 100:
                        raise Failure('Limite de 100 dossiers atteinte')
                    folder = {'id': secrets.token_hex(16), 'name': name}
                    data['folders'].append(folder)
                elif folder:
                    folder['name'] = name
                else:
                    raise Failure('Dossier inconnu', 404)
            elif action == 'delete':
                if not folder:
                    raise Failure('Dossier inconnu', 404)
                data['folders'].remove(folder)
                data['memberships'] = {cid: value for cid, value in data['memberships'].items() if value != fid}
            elif action == 'move':
                cid = body.get('conversation_id')
                self.conversation(cid)
                if fid is not None and not folder:
                    raise Failure('Dossier inconnu', 404)
                if folder:
                    data['memberships'][cid] = fid
                else:
                    data['memberships'].pop(cid, None)
            else:
                raise Failure('Action de dossier inconnue')
            self.atomic_write(self.root / 'folders.json', json.dumps(data, ensure_ascii=False).encode())
            return {'ok': True, 'folder': folder}

    def conversations(self):
        self.workspaces.check()
        with self.workspaces.lock:
            memberships = self.organization()['memberships']
        entries = []
        for path in (self.root / 'conversations').glob('*.json'):
            item = json.loads(path.read_text())
            entries.append({**{key: item[key] for key in ('id', 'title', 'updated_at')}, 'folder_id': memberships.get(item['id'])})
        return sorted(entries, key=lambda x: x['updated_at'], reverse=True)[:200]

    def conversation(self, cid):
        self.workspaces.check()
        if not isinstance(cid, str) or not ID.fullmatch(cid):
            raise Failure('Conversation inconnue', 404)
        try:
            return json.loads((self.root / 'conversations' / (cid + '.json')).read_text())
        except FileNotFoundError:
            raise Failure('Conversation inconnue', 404) from None

    def image(self, iid):
        self.workspaces.check()
        if not isinstance(iid, str) or not ID.fullmatch(iid):
            raise Failure('Image inconnue', 404)
        try:
            return (self.root / 'images' / iid).read_bytes(), 'image/png'
        except FileNotFoundError:
            raise Failure('Image inconnue', 404) from None

    def _store_image(self, raw, mime):
        self.workspaces.check()
        return super()._store_image(raw, mime)

    def save_image(self, iid, raw, mime):
        self.atomic_write(self.root / 'images' / iid, raw)

    def save_exchange(self, cid, title, user, assistant):
        self.workspaces.check()
        path = self.root / 'conversations' / (cid + '.json')
        item = self.conversation(cid) if path.exists() else {'id': cid, 'title': title, 'messages': []}
        item['updated_at'] = utc()
        item['messages'].extend((user, assistant))
        self.atomic_write(path, json.dumps(item, ensure_ascii=False).encode())


class Handler(BaseHTTPRequestHandler):
    server_version = 'OSC-Design'

    def setup(self):
        super().setup()
        self.connection.settimeout(330)

    def log_message(self, fmt, *args):
        # Never log query strings, cookies, passwords or prompts.
        print(json.dumps({'at': utc(), 'method': self.command, 'status': str(args[1]) if len(args) > 1 else ''}), flush=True)

    def send(self, code, payload, mime='application/json', cookie=None):
        raw = json.dumps(payload, ensure_ascii=False).encode() if mime == 'application/json' else payload
        self.send_response(code)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; object-src 'none'")
        if cookie:
            
            for item in (cookie if isinstance(cookie, list) else [cookie]):
                self.send_header('Set-Cookie', item)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def dispatch(self, post):
        from .osc_identity import IdentityError
        try:
            app, identity = self.server.app, self.server.identity
            path = urlsplit(self.path).path
            host = self.headers.get('Host', '').split(':')[0].lower()
            if not post and path == '/healthz':
                return self.send(200, {'ok': True})
            if host not in ('design.oscrown.fr', 'accounts.oscrown.fr'):
                raise Failure('Hôte non autorisé', 421)
            account_host = host == 'accounts.oscrown.fr'
            ip = self.headers.get('X-Real-IP', self.client_address[0])[:64]
            ua = self.headers.get('User-Agent', '')[:512]
            try:
                token = SimpleCookie(self.headers.get('Cookie', ''))['__Secure-osc_session'].value
            except Exception:
                token = ''
            user = identity.session(token, ip=ip, ua=ua) if token else None
            allowed = bool(user and user.get('design_allowed'))
            if not post:
                static = {'/favicon.svg': ('favicon.svg', 'image/svg+xml'), '/favicon.ico': ('favicon.svg', 'image/svg+xml'), '/login-hero.png': ('login-hero.png', 'image/png')}
                if account_host:
                    static.update({'/': ('login.html', 'text/html; charset=utf-8'),
                                   '/logo-white.svg': ('logo-white.svg', 'image/svg+xml'),
                                   '/login.css': ('login.css', 'text/css; charset=utf-8'),
                                   '/login.js': ('login.js', 'text/javascript; charset=utf-8')})
                else:
                    static.update({'/': ('index.html', 'text/html; charset=utf-8'),
                                   '/style.css': ('style.css', 'text/css; charset=utf-8'),
                                   '/app.js': ('app.js', 'text/javascript; charset=utf-8')})
                if path in static:
                    file, mime = static[path]
                    return self.send(200, (app.public / file).read_bytes(), mime)
                if path == '/api/auth/session':
                    return self.send(200, {'authenticated': bool(user), 'user': {'email': user['email']} if user else None,
                                           'design_allowed': allowed})
                if account_host:
                    raise Failure('Page inconnue', 404)
                if allowed and path.startswith('/api/'):
                    app = self.server.workspaces.for_user(user['id'])
                if path == '/api/status':
                    if allowed:
                        return self.send(200, app.status())
                    return self.send(200, {'authenticated': bool(user), 'enabled': False, 'openai_enabled': False,
                                           'free_chat_enabled': False,
                                           'reason': 'Ce compte OSC n’a pas accès à cet atelier' if user else ''})
                if not allowed:
                    raise Failure('Connexion OSC autorisée requise', 401 if not user else 403)
                if path == '/api/folders':
                    return self.send(200, app.folders())
                if path == '/api/conversations':
                    return self.send(200, app.conversations())
                if path.startswith('/api/conversations/'):
                    return self.send(200, app.conversation(path.rsplit('/', 1)[1]))
                if path.startswith('/api/images/'):
                    raw, mime = app.image(path.rsplit('/', 1)[1])
                    return self.send(200, raw, mime)
            else:
                if self.headers.get('Origin') != 'https://' + host or self.headers.get('X-Requested-With') != 'OSC-Design':
                    raise Failure('Origine de la demande refusée', 403)
                if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                    raise Failure('JSON requis', 415)
                try:
                    size = int(self.headers.get('Content-Length', '-1'))
                except ValueError:
                    size = -1
                if size < 0 or size > (MAX_BODY if path == '/api/upload' and not account_host else 32768):
                    raise Failure('Demande trop volumineuse', 413)
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise Failure('Objet JSON requis')
                cookie_options = '; Domain=oscrown.fr; Path=/; HttpOnly; Secure; SameSite=Strict'
                if account_host and path == '/api/auth/password':
                    return self.send(200, identity.change_password(body.get('challenge_token', ''), body.get('new_password'), ip=ip, ua=ua))
                if account_host and path == '/api/auth/login':
                    try:
                        browser_token = SimpleCookie(self.headers.get('Cookie', ''))['__Host-osc_browser'].value
                    except Exception:
                        browser_token = ''
                    result = identity.login(body.get('email', ''), body.get('password', ''), ip=ip, ua=ua, browser_token=browser_token)
                    if 'token' in result:
                        return self.send(200, {'ok': True}, cookie='__Secure-osc_session=' + result['token'] + cookie_options + '; Max-Age=43200')
                    return self.send(200, result)
                if account_host and path == '/api/auth/verify':
                    result = identity.verify(body.get('challenge_token', ''), body.get('code', ''),
                                             ip=ip, ua=ua, remember=body.get('remember') is True)
                    session_token = result.pop('token')
                    cookies = ['__Secure-osc_session=' + session_token + cookie_options + '; Max-Age=43200']
                    browser_token = result.pop('browser_token', None)
                    if browser_token:
                        cookies.append('__Host-osc_browser=' + browser_token + '; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=86400')
                    return self.send(200, {'ok': True, **result}, cookie=cookies)
                if path == '/api/auth/logout' or (not account_host and path == '/api/logout'):
                    if token:
                        identity.logout(token)
                    return self.send(200, {'ok': True}, cookie='__Secure-osc_session=' + cookie_options + '; Max-Age=0')
                if account_host:
                    raise Failure('Page inconnue', 404)
                if not allowed:
                    raise Failure('Connexion OSC autorisée requise', 401 if not user else 403)
                app = self.server.workspaces.for_user(user['id'])
                if path == '/api/folders':
                    return self.send(200, app.organize(body))
                if path == '/api/chat':
                    return self.send(200, app.chat(body))
                if path == '/api/upload':
                    raw = base64.b64decode(body.get('data', ''), validate=True)
                    return self.send(200, app.store_image(raw, body.get('mime')))
            raise Failure('Page inconnue', 404)
        except (Failure, IdentityError) as error:
            self.send(error.status, {'error': str(error)})
        except (ValueError, TypeError):
            self.send(400, {'error': 'Demande invalide'})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except OSError:
            self.send(503, {'error': 'Stockage indisponible — aucune écriture locale de secours'})
        except Exception as error:
            print('internal_error:' + type(error).__name__, flush=True)
            self.send(500, {'error': 'Erreur interne — aucune relance automatique'})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        self.slots.acquire()
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def main():
    os.umask(0o077)
    app = Studio(os.environ.get('DESIGN_DATA', '/data'), os.environ.get('DESIGN_CONFIG', '/run/design'),
                 os.environ.get('DESIGN_PUBLIC', '/app/design/public'))
    server = Server(('0.0.0.0', int(os.environ.get('PORT', '8080'))), Handler)
    from .osc_identity import Identity
    server.app = app
    server.identity = Identity(app.root, app.config)
    server.workspaces = Workspaces(app, os.environ.get('DESIGN_USERS', '/users'))
    server.serve_forever()


if __name__ == '__main__':
    main()
