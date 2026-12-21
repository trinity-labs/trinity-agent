"""Private OSC identity store. HTTP cookies and CSRF are enforced by its caller."""
from contextlib import contextmanager
import hashlib
import hmac
import json
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from html import escape
from urllib.parse import urlsplit
import os
import re
from pathlib import Path
import secrets
import sqlite3
import threading
import time

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError

_ARGON_LOCK = threading.Lock()
_PH = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=1, type=Type.ID)
_DUMMY = None


class IdentityError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _password_hash(password):
    with _ARGON_LOCK:
        return _PH.hash(password)


def _password_ok(encoded, password):
    with _ARGON_LOCK:
        try:
            return _PH.verify(encoded, password)
        except (VerificationError, ValueError):
            return False




MAIL_TEMPLATES = {
    'code': ('Votre code de connexion OSCrown', 'Votre code de connexion', 'Saisissez ce code pour accéder à votre compte OSCrown'),
    'welcome': ('Bienvenue chez OSCrown', 'Bienvenue chez OSCrown', 'Votre compte OSCrown a été créé. Vous pouvez accéder à votre espace personnel avec les accès qui vous ont été communiqués.'),
    'verify_email': ('Confirmez votre adresse e-mail OSCrown', 'Confirmez votre adresse e-mail', 'Confirmez cette adresse pour terminer la vérification de votre compte OSCrown.'),
    'new_login': ('Nouvelle connexion à votre compte OSCrown', 'Nouvelle connexion', 'Une connexion à votre compte OSCrown vient d’être validée. Si vous en êtes à l’origine, aucune action n’est nécessaire.'),
    'reset_password': ('Réinitialisez votre mot de passe OSCrown', 'Réinitialisez votre mot de passe', 'Une demande de réinitialisation a été reçue pour votre compte OSCrown. Utilisez le lien sécurisé ci-dessous pour choisir un nouveau mot de passe.'),
    'password_changed': ('Votre mot de passe OSCrown a été modifié', 'Mot de passe modifié', 'Le mot de passe de votre compte OSCrown vient d’être modifié. Si vous en êtes à l’origine, aucune action n’est nécessaire.'),
}


def render_osc_email(kind, *, code=None, action_url=None):
    """Shared HTML and plain-text presentation; does not create tokens or send mail."""
    subject, title, intro = MAIL_TEMPLATES[kind]
    account = 'https://accounts.oscrown.fr/'
    action = account
    if kind in ('verify_email', 'reset_password'):
        parsed = urlsplit(action_url or '')
        if parsed.scheme != 'https' or parsed.netloc != 'accounts.oscrown.fr' or parsed.username or parsed.password or any(ord(c) < 32 for c in action_url):
            raise ValueError('A trusted OSCrown account action URL is required')
        action = action_url
    body = f'<h1 style="margin:0 0 16px;font-size:24px;line-height:1.3;color:#232323">{escape(title)}</h1><p style="margin:0 0 24px;font-size:15px;line-height:1.6;color:#666">{escape(intro)}</p>'
    text = 'OXFORD STOLEN CROWN | Votre compte OSCrown\n\n' + title + '\n\n' + intro
    if kind == 'code':
        if not isinstance(code, str) or not re.fullmatch(r'[0-9]{6}', code):
            raise ValueError('Invalid verification code')
        body += f'<div style="padding:20px 8px;text-align:center;background:#f5f4f2;border:1px solid #dededb;border-radius:4px"><strong style="display:block;font-size:40px;font-weight:800;line-height:1.3;letter-spacing:4px;white-space:nowrap;user-select:all">{code}</strong></div>'
        note = 'Valable pendant 5 minutes · Utilisable une seule fois. Ne partagez jamais ce code. Si vous n’avez pas demandé cette connexion, ignorez cet e-mail.'
        text += '\n\n' + code
    else:
        labels = {'verify_email': 'Confirmer mon adresse', 'reset_password': 'Choisir un nouveau mot de passe'}
        label = labels.get(kind, 'Accéder à mon compte')
        body += f'<p style="margin:24px 0"><a href="{escape(action, quote=True)}" style="display:inline-block;padding:14px 22px;background:#ff7800;color:#131313;text-decoration:none;font-size:15px;font-weight:bold;border-radius:4px">{label}</a></p>'
        text += '\n\n' + label + ' : ' + action
        if kind in ('verify_email', 'reset_password'):
            note = 'Si vous n’avez pas fait cette demande, ignorez cet e-mail. Ne partagez pas ce lien.'
        elif kind in ('new_login', 'password_changed'):
            note = 'Si vous ne reconnaissez pas cette activité, contactez l’administration OSCrown depuis votre canal habituel.'
        else:
            note = 'Ne communiquez jamais votre mot de passe ni vos codes de connexion.'
    body += f'<p style="margin:20px 0 0;font-size:13px;line-height:1.6;color:#777">{escape(note)}</p>'
    text += '\n\n' + note + '\n\nVotre compte : ' + account + '\nConditions générales d’utilisation : https://oscrown.fr/cgu/\nConditions générales de vente : https://oscrown.fr/cgv/'
    html = f'''<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{escape(subject)}</title></head>
<body style="margin:0;padding:0;background-color:#f3f2ef;font-family:Arial,Helvetica,sans-serif;color:#232323">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f3f2ef"><tr><td align="center" style="padding:24px 12px">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:560px;background-color:#ffffff">
<tr><td style="padding:28px 24px;background-color:#131313;border-bottom:4px solid #ff7800">
<img src="cid:osc-white-logo" alt="OSCrown" width="64" height="64" style="display:block;width:64px;height:64px;border:0">
<div style="margin-top:8px;font-size:12px;letter-spacing:2px;color:#a4a4a4">OXFORD STOLEN CROWN</div>
</td></tr>
<tr><td style="padding:32px 24px">
{body}</td></tr>
<tr><td style="padding:24px;background-color:#131313;color:#a4a4a4;font-size:11px;line-height:1.8">
<a href="https://accounts.oscrown.fr/" style="color:#ff7800;text-decoration:none;font-size:13px">Votre compte OSCrown</a>
<p style="margin:12px 0 0">OXFORD STOLEN CROWN</p>
<a href="https://oscrown.fr/cgu/" style="color:#a4a4a4;text-decoration:underline;opacity:0.33">Conditions générales d’utilisation</a><br>
<a href="https://oscrown.fr/cgv/" style="color:#a4a4a4;text-decoration:underline;opacity:0.33">Conditions générales de vente</a>
</td></tr></table>
</td></tr></table></body></html>'''
    return subject, text, html


class Identity:
    def __init__(self, data_root, config_root, mailer=None):
        global _DUMMY
        self.data_root, self.config_root = Path(data_root), Path(config_root)
        for path in (self.data_root, self.config_root):
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.data_root / 'identity.sqlite3'
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        os.chmod(self.path, 0o600)
        key_path = self.config_root / 'identity.key'
        if not key_path.exists():
            try:
                fd = os.open(key_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(secrets.token_bytes(32))
        key = key_path.read_bytes()
        if len(key) != 32:
            raise RuntimeError('Invalid identity key')
        self.key = key
        self.mailer = mailer if mailer is not None else self._send_email
        with self._db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS users (
              id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password TEXT NOT NULL,
              bootstrap INTEGER NOT NULL DEFAULT 1,
              enabled INTEGER NOT NULL DEFAULT 1, design_allowed INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS challenges (
              digest TEXT PRIMARY KEY, user_id TEXT NOT NULL, expires REAL NOT NULL,
              binding TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, secret BLOB);
            CREATE TABLE IF NOT EXISTS sessions (
              digest TEXT PRIMARY KEY, user_id TEXT NOT NULL, created REAL NOT NULL,
              seen REAL NOT NULL, binding TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS browsers (
              digest TEXT PRIMARY KEY, user_id TEXT NOT NULL, expires REAL NOT NULL,
              binding TEXT NOT NULL, password TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS provisioning (
              digest TEXT PRIMARY KEY, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS limits (
              bucket TEXT PRIMARY KEY, started REAL NOT NULL, count INTEGER NOT NULL);
            ''')
            if 'remember_until' not in {row[1] for row in db.execute('PRAGMA table_info(sessions)')}:
                db.execute('ALTER TABLE sessions ADD COLUMN remember_until REAL NOT NULL DEFAULT 0')
        os.chmod(self.path, 0o600)
        if _DUMMY is None:
            _DUMMY = _password_hash(secrets.token_urlsafe(32))

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def _send_email(self, email, code):
        return self.send_account_email(email, 'code', code=code)

    def send_account_email(self, email, kind, **values):
        subject, text, html = render_osc_email(kind, **values)
        config = json.loads((self.config_root / 'smtp.json').read_text())
        message = EmailMessage()
        sender = config.get('from_name')
        if not sender or sender == 'OSC':
            sender = 'OSCrown'
        message['From'] = formataddr((sender, config['from_address']))
        message['To'] = email
        message['Subject'] = subject
        if config.get('reply_to'):
            message['Reply-To'] = config['reply_to']
        message.set_content(text)
        message.add_alternative(html, subtype='html')
        logo = Path(__file__).resolve().parent.parent / 'design/public/logo-white-email.png'
        message.get_payload()[-1].add_related(logo.read_bytes(), maintype='image', subtype='png',
                                            cid='<osc-white-logo>', disposition='inline')
        with smtplib.SMTP(config['host'], int(config.get('port', 587)), timeout=15) as smtp:
            smtp.ehlo()
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
            smtp.login(config['username'], config['password'])
            refused = smtp.send_message(message)
            if refused:
                raise RuntimeError('Email delivery refused')

    def _code_hash(self, challenge_digest, code):
        return hmac.new(self.key, (challenge_digest + ':' + code).encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def _binding(ip, ua):
        return _hash(ip + '\0' + ua)

    def seed_owner(self, email, password):
        email = email.strip().lower()
        if '@' not in email or len(email) > 254 or not isinstance(password, str) or not 14 <= len(password) <= 1024:
            raise IdentityError('Adresse e-mail ou mot de passe invalide')
        encoded = _password_hash(password)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT id FROM users LIMIT 1').fetchone()
            if row:
                return row['id']
            uid = secrets.token_hex(16)
            db.execute('INSERT INTO users(id,email,password) VALUES(?,?,?)', (uid, email, encoded))
            return uid

    def provision_accounts(self, entries, old_owner_email, new_owner_email, temporary_password):
        """Explicit local administration only; identical operations are recorded once.

        Preserve the owner's ID and reset only listed accounts. Never called by
        startup or HTTP handlers. A repeated identical operation does not reset
        passwords users have already changed.
        """
        def normalize(value):
            if not isinstance(value, str):
                raise IdentityError('Adresse e-mail invalide')
            value = value.strip().lower()
            if len(value) > 254 or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', value):
                raise IdentityError('Adresse e-mail invalide')
            return value

        if not isinstance(entries, (list, tuple)) or not entries or len(entries) > 100:
            raise IdentityError('Liste de comptes invalide')
        emails = sorted(set(normalize(value) for value in entries))
        old_email, new_email = normalize(old_owner_email), normalize(new_owner_email)
        if new_email not in emails or (old_email != new_email and old_email in emails):
            raise IdentityError('Liste incompatible avec le changement du propriétaire')
        if not isinstance(temporary_password, str) or not 12 <= len(temporary_password) <= 1024:
            raise IdentityError('Mot de passe temporaire invalide')
        operation = json.dumps([emails, old_email, new_email, temporary_password], separators=(',', ':'))
        receipt = hmac.new(self.key, operation.encode(), hashlib.sha256).hexdigest()
        encoded = {email: _password_hash(temporary_password) for email in emails}
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM provisioning WHERE digest=?', (receipt,)).fetchone():
                result = {}
                for email in emails:
                    row = db.execute('SELECT id FROM users WHERE email=?', (email,)).fetchone()
                    if not row:
                        raise IdentityError('Un compte provisionné a été modifié; intervention nécessaire', 409)
                    result[email] = row['id']
                return result
            old = db.execute('SELECT id FROM users WHERE email=?', (old_email,)).fetchone()
            new = db.execute('SELECT id FROM users WHERE email=?', (new_email,)).fetchone()
            if old and new and old['id'] != new['id']:
                raise IdentityError('La nouvelle adresse appartient déjà à un autre compte', 409)
            if not old and not new:
                raise IdentityError('Compte propriétaire introuvable', 409)
            owner_id = old['id'] if old else new['id']
            db.execute('UPDATE users SET email=? WHERE id=?', (new_email, owner_id))
            result = {}
            for email in emails:
                row = db.execute('SELECT id FROM users WHERE email=?', (email,)).fetchone()
                uid = row['id'] if row else secrets.token_hex(16)
                if row:
                    db.execute('UPDATE users SET password=?,bootstrap=1,enabled=1,design_allowed=1 WHERE id=?',
                               (encoded[email], uid))
                else:
                    db.execute('INSERT INTO users(id,email,password) VALUES(?,?,?)', (uid, email, encoded[email]))
                db.execute('DELETE FROM browsers WHERE user_id=?', (uid,))
                db.execute('DELETE FROM sessions WHERE user_id=?', (uid,))
                db.execute('DELETE FROM challenges WHERE user_id=?', (uid,))
                result[email] = uid
            db.execute('INSERT INTO provisioning VALUES(?,?)', (receipt, time.time()))
            return result

    def _rate_limit(self, email, ip):
        now = time.time()
        denied = False
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM limits WHERE started < ?', (now - 900,))
            for bucket, maximum in [('ip:' + _hash(ip), 30), ('account:' + _hash(email), 10)]:
                row = db.execute('SELECT count FROM limits WHERE bucket=?', (bucket,)).fetchone()
                if row and row['count'] >= maximum:
                    denied = True
                db.execute('INSERT INTO limits VALUES(?,?,1) ON CONFLICT(bucket) DO UPDATE SET count=count+1', (bucket, now))
        if denied:
            raise IdentityError('Trop de tentatives, réessayez plus tard', 429)

    def login(self, email, password, ip='', ua='', browser_token=''):
        if not isinstance(email, str) or not isinstance(password, str):
            raise IdentityError('Identifiants invalides', 401)
        email = email.strip().lower()[:255]
        self._rate_limit(email, ip)
        if len(password) > 1024:
            raise IdentityError('Identifiants invalides', 401)
        with self._db() as db:
            row = db.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone()
        valid = _password_ok(row['password'] if row else _DUMMY, password)
        if not valid or not row or not row['enabled']:
            raise IdentityError('Identifiants invalides', 401)
        token, now = secrets.token_urlsafe(32), time.time()
        setup = bool(row['bootstrap'])
        code = str(secrets.randbelow(1000000)).zfill(6)
        digest = _hash(token)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT password,email,enabled FROM users WHERE id=?', (row['id'],)).fetchone()
            if not current or not current['enabled'] or current['email'] != row['email'] or current['password'] != row['password']:
                raise IdentityError('Identifiants invalides', 401)
            db.execute('DELETE FROM browsers WHERE expires<=?', (now,))
            browser = db.execute('SELECT * FROM browsers WHERE digest=?', (_hash(browser_token),)).fetchone() if isinstance(browser_token, str) and len(browser_token) <= 256 else None
            if not setup and browser and browser['user_id'] == row['id'] and browser['password'] == row['password'] and hmac.compare_digest(browser['binding'], self._binding('', ua)):
                return {'token': self._new_session(db, row['id'], ua, now, browser['expires']),
                        'session_max_age': max(1, int(browser['expires'] - now))}
            db.execute('DELETE FROM challenges WHERE expires < ?', (now,))
            db.execute('DELETE FROM challenges WHERE user_id=?', (row['id'],))
            db.execute('INSERT INTO challenges(digest,user_id,expires,binding,secret) VALUES(?,?,?,?,?)',
                       (digest, row['id'], now + 300, self._binding(ip, ua), '' if setup else self._code_hash(digest, code)))
        if setup:
            return {'challenge_token': token, 'setup_required': True, 'delivery': None}
        try:
            if self.mailer is None:
                raise RuntimeError('Email delivery is not configured')
            self.mailer(row['email'], code)
        except Exception:
            with self._db() as db:
                db.execute('DELETE FROM challenges WHERE digest=?', (digest,))
            raise IdentityError('Envoi du code indisponible, réessayez plus tard', 503) from None
        local, domain = row['email'].rsplit('@', 1)
        return {'challenge_token': token, 'setup_required': setup, 'delivery': 'email',
                'masked_email': local[:1] + '***@' + domain}

    def _new_session(self, db, uid, ua, now, remember_until=0):
        db.execute('DELETE FROM sessions WHERE (remember_until>0 AND remember_until<=?) OR (remember_until=0 AND (created<=? OR seen<=?))', (now, now - 43200, now - 1800))
        db.execute('DELETE FROM sessions WHERE user_id=? AND digest NOT IN (SELECT digest FROM sessions WHERE user_id=? ORDER BY created DESC LIMIT 9)', (uid, uid))
        token = secrets.token_urlsafe(32)
        db.execute('INSERT INTO sessions(digest,user_id,created,seen,binding,remember_until) VALUES(?,?,?,?,?,?)', (_hash(token), uid, now, now, self._binding('', ua), remember_until))
        return token

    def change_password(self, challenge_token, new_password, ip='', ua=''):
        if not isinstance(challenge_token, str) or len(challenge_token) > 256:
            raise IdentityError('Vérification invalide', 401)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            challenge = db.execute('SELECT * FROM challenges WHERE digest=?', (_hash(challenge_token),)).fetchone()
            user = db.execute('SELECT * FROM users WHERE id=?', (challenge['user_id'],)).fetchone() if challenge else None
            if not challenge or not user or not user['enabled'] or not user['bootstrap'] or challenge['secret'] != '' or challenge['expires'] <= time.time() or not hmac.compare_digest(challenge['binding'], self._binding(ip, ua)):
                raise IdentityError('Vérification invalide ou expirée', 401)
            if not isinstance(new_password, str) or not 14 <= len(new_password) <= 1024 or _password_ok(user['password'], new_password):
                raise IdentityError('Choisissez un nouveau mot de passe distinct d’au moins 14 caractères')
            db.execute('UPDATE users SET password=?,bootstrap=0 WHERE id=?', (_password_hash(new_password), user['id']))
            db.execute('DELETE FROM sessions WHERE user_id=?', (user['id'],))
            db.execute('DELETE FROM browsers WHERE user_id=?', (user['id'],))
            db.execute('DELETE FROM challenges WHERE user_id=?', (user['id'],))
        # The password is persisted before mail delivery; a delivery failure can
        # be retried by logging in with the new password, never the temporary one.
        return self.login(user['email'], new_password, ip, ua)

    def verify(self, challenge_token, code, new_password=None, ip='', ua='', remember=False):
        if not isinstance(challenge_token, str) or not isinstance(code, str) or len(challenge_token) > 256 or len(code) > 128:
            raise IdentityError('Vérification invalide', 401)
        now = time.time()
        error = None
        result = None
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            challenge = db.execute('SELECT * FROM challenges WHERE digest=?', (_hash(challenge_token),)).fetchone()
            user = db.execute('SELECT * FROM users WHERE id=?', (challenge['user_id'],)).fetchone() if challenge else None
            if not challenge or not user or not user['enabled'] or challenge['expires'] <= now or challenge['attempts'] >= 5 or not hmac.compare_digest(challenge['binding'], self._binding(ip, ua)):
                error = IdentityError('Vérification invalide ou expirée', 401)
            else:
                db.execute('UPDATE challenges SET attempts=attempts+1 WHERE digest=?', (challenge['digest'],))
                setup = bool(user['bootstrap'])
                valid_code = (len(code) == 6 and code.isascii() and code.isdigit()
                              and hmac.compare_digest(challenge['secret'], self._code_hash(challenge['digest'], code)))
                if setup or not valid_code:
                    error = IdentityError('Vérification invalide ou expirée', 401)
                else:
                    db.execute('DELETE FROM challenges WHERE user_id=?', (user['id'],))
                    result = {'token': self._new_session(db, user['id'], ua, now, now + 86400 if remember is True else 0)}
                    if remember is True:
                        result['session_max_age'] = 86400
                        browser_token = secrets.token_urlsafe(32)
                        db.execute('DELETE FROM browsers WHERE expires<=?', (now,))
                        db.execute('DELETE FROM browsers WHERE user_id=? AND digest NOT IN (SELECT digest FROM browsers WHERE user_id=? ORDER BY expires DESC LIMIT 9)', (user['id'], user['id']))
                        db.execute('INSERT INTO browsers VALUES(?,?,?,?,?)', (_hash(browser_token), user['id'], now + 86400, self._binding('', ua), user['password']))
                        result['browser_token'] = browser_token

        if error:
            raise error
        return result

    def session(self, token, ip='', ua=''):
        if not isinstance(token, str) or not token or len(token) > 256:
            return None
        now = time.time()
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT s.*,u.email,u.enabled,u.bootstrap,u.design_allowed FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.digest=?', (_hash(token),)).fetchone()
            if not row:
                return None
            expired = row['remember_until'] <= now if row['remember_until'] else (row['created'] + 43200 <= now or row['seen'] + 1800 <= now)
            # Device emulation changes the User-Agent without changing the session cookie.
            if not row['enabled'] or row['bootstrap'] or expired:
                db.execute('DELETE FROM sessions WHERE digest=?', (_hash(token),))
                return None
            db.execute('UPDATE sessions SET seen=? WHERE digest=?', (now, _hash(token)))
            return {'id': row['user_id'], 'email': row['email'], 'design_allowed': bool(row['design_allowed'])}

    def logout(self, token):
        if isinstance(token, str):
            with self._db() as db:
                db.execute('DELETE FROM sessions WHERE digest=?', (_hash(token),))
