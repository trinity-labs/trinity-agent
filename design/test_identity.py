import tempfile
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from trinity_agent.osc_identity import Identity, IdentityError, _password_ok


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.deliveries = []
        self.mailer = lambda email, code: self.deliveries.append((email, code))
        self.identity = Identity(root / 'data', root / 'config', self.mailer)
        self.uid = self.identity.seed_owner('owner@example.org', 'bootstrap-password-123')
        self.clock = patch('trinity_agent.osc_identity.time.time', return_value=1800000000)
        self.time = self.clock.start()
        self.addCleanup(self.clock.stop)

    def setup_owner(self):
        challenge = self.identity.login('owner@example.org', 'bootstrap-password-123', '1', 'browser')
        self.assertTrue(challenge['setup_required'])
        self.assertIsNone(challenge['delivery'])
        self.assertEqual(self.deliveries, [])
        challenge = self.identity.change_password(challenge['challenge_token'], 'my-distinct-password-123', '1', 'browser')
        self.assertEqual(challenge['delivery'], 'email')
        self.assertEqual(challenge['masked_email'], 'o***@example.org')
        self.assertNotIn('secret', challenge)
        self.assertNotIn('code', challenge)
        code = self.deliveries[-1][1]
        self.assertEqual(len(code), 6)
        with self.identity._db() as db:
            self.assertNotEqual(db.execute('SELECT secret FROM challenges').fetchone()[0], code)
        return self.identity.verify(challenge['challenge_token'], code, ip='1', ua='browser')

    def challenge(self):
        return self.identity.login('owner@example.org', 'my-distinct-password-123', '1', 'browser')['challenge_token']

    def test_setup_session_revoke_and_hashes(self):
        result = self.setup_owner()
        self.assertEqual(self.identity.session(result['token'], ua='browser')['id'], self.uid)
        self.assertEqual(set(result), {'token'})
        with self.identity._db() as db:
            row = db.execute('SELECT * FROM users').fetchone()
            self.assertTrue(row['password'].startswith('$argon2id$v=19$m=65536,t=3,p=1$'))
            self.assertNotEqual(db.execute('SELECT digest FROM sessions').fetchone()[0], result['token'])
        self.identity.logout(result['token'])
        self.assertIsNone(self.identity.session(result['token'], ua='browser'))

    def test_password_alone_does_not_create_session(self):
        result = self.identity.login('owner@example.org', 'bootstrap-password-123')
        self.assertIsNone(self.identity.session(result['challenge_token']))
        with self.identity._db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM sessions').fetchone()[0], 0)
        before = len(self.deliveries)
        with self.assertRaises(IdentityError):
            self.identity.login('nobody@example.org', 'wrong')
        self.assertEqual(len(self.deliveries), before)

    def test_code_singleuse_and_persistence(self):
        self.setup_owner()
        challenge = self.challenge()
        code = self.deliveries[-1][1]
        token = self.identity.verify(challenge, code, ip='1', ua='browser')['token']
        identity = Identity(self.identity.data_root, self.identity.config_root, self.mailer)
        self.assertIsNotNone(identity.session(token, ua='browser'))
        with self.assertRaises(IdentityError):
            identity.verify(challenge, code, ip='1', ua='browser')

    def test_challenge_binding_expiry_and_attempts(self):
        self.setup_owner()
        challenge = self.challenge()
        code = self.deliveries[-1][1]
        with self.assertRaises(IdentityError):
            self.identity.verify(challenge, code, ip='2', ua='browser')
        for _ in range(5):
            with self.assertRaises(IdentityError):
                self.identity.verify(challenge, 'invalid', ip='1', ua='browser')
        with self.assertRaises(IdentityError):
            self.identity.verify(challenge, code, ip='1', ua='browser')
        challenge = self.challenge()
        self.time.return_value += 301
        with self.assertRaises(IdentityError):
            self.identity.verify(challenge, self.deliveries[-1][1], ip='1', ua='browser')

    def test_session_idle_disabled_and_seed_no_overwrite(self):
        result = self.setup_owner()
        self.assertEqual(self.identity.seed_owner('different@example.org', 'different-password-123'), self.uid)
        self.time.return_value += 1800
        self.assertIsNone(self.identity.session(result['token'], ua='browser'))
        challenge = self.challenge()
        result = self.identity.verify(challenge, self.deliveries[-1][1], ip='1', ua='browser')
        with self.identity._db() as db:
            db.execute('UPDATE users SET enabled=0')
        self.assertIsNone(self.identity.session(result['token'], ua='browser'))
        with self.assertRaises(IdentityError):
            self.identity.login('owner@example.org', 'my-distinct-password-123')

    def test_mail_failure_invalidates_challenge(self):
        self.setup_owner()
        with self.identity._db() as db:
            db.execute('DELETE FROM sessions')
        with patch.object(self.identity, 'mailer', side_effect=RuntimeError('sensitive smtp detail')):
            with self.assertRaises(IdentityError) as error:
                self.identity.login('owner@example.org', 'my-distinct-password-123')
        self.assertEqual(error.exception.status, 503)
        self.assertNotIn('sensitive', str(error.exception))
        with self.identity._db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM challenges').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM sessions').fetchone()[0], 0)

    def test_osc_email_has_html_banner_footer_and_copyable_code(self):
        from email import policy
        from email.parser import BytesParser
        (self.identity.config_root / 'smtp.json').write_text(json.dumps({
            'host': 'mail.example.invalid', 'username': 'test', 'password': 'fake',
            'from_address': 'noreply@example.org'}))
        with patch('trinity_agent.osc_identity.smtplib.SMTP') as transport:
            smtp = transport.return_value.__enter__.return_value
            smtp.send_message.return_value = {}
            self.identity._send_email('recipient@example.org', '012345')
            smtp.starttls.assert_called_once()
            sent = smtp.send_message.call_args.args[0]
        message = BytesParser(policy=policy.default).parsebytes(sent.as_bytes())
        self.assertEqual(message.get_content_type(), 'multipart/alternative')
        plain = message.get_body(preferencelist=('plain',)).get_content()
        html = message.get_body(preferencelist=('html',)).get_content()
        self.assertIn('\n\n012345\n\n', plain)
        self.assertIn('>012345</strong>', html)
        self.assertIn('font-size:40px', html)
        self.assertIn('OXFORD STOLEN CROWN', html)
        self.assertIn('https://oscrown.fr/cgu/', html)
        self.assertIn('https://oscrown.fr/cgv/', html)
        self.assertNotIn('<script', html)
        self.assertIn('src="cid:osc-white-logo"', html)
        images = [part for part in message.walk() if part.get_content_type() == 'image/png']
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0]['Content-ID'], '<osc-white-logo>')
        self.assertTrue(images[0].get_payload(decode=True).startswith(b'\x89PNG'))
        self.assertIn('5 minutes', html)

    def test_smtp_requires_tls_and_redacts_failure(self):
        self.setup_owner()
        (self.identity.config_root / 'smtp.json').write_text(json.dumps({
            'host': 'mail.example.invalid', 'port': 587, 'username': 'test',
            'password': 'fake-sensitive-password', 'from_address': 'support@example.org'}))
        self.identity.mailer = self.identity._send_email
        with patch('trinity_agent.osc_identity.smtplib.SMTP') as transport:
            smtp = transport.return_value.__enter__.return_value
            smtp.starttls.side_effect = RuntimeError('fake-sensitive-password')
            with self.assertRaises(IdentityError) as error:
                self.identity.login('owner@example.org', 'my-distinct-password-123')
            smtp.login.assert_not_called()
            smtp.send_message.assert_not_called()
        self.assertEqual(error.exception.status, 503)
        self.assertNotIn('fake-sensitive-password', str(error.exception))

    def test_absolute_session_expiration_and_ua_change(self):
        result = self.setup_owner()
        for i in range(1, 25):
            self.time.return_value = 1800000000 + i * 1700
            self.assertIsNotNone(self.identity.session(result['token'], ua='browser'))
        self.time.return_value = 1800000000 + 43200
        self.assertIsNone(self.identity.session(result['token'], ua='browser'))
        challenge = self.challenge()
        result = self.identity.verify(challenge, self.deliveries[-1][1], ip='1', ua='browser')
        token = result['token']
        self.assertEqual(self.identity.session(token, ua='other browser')['id'], self.uid)
        self.assertIsNone(self.identity.session('', ua='other browser'))
        self.assertIsNone(self.identity.session('invalid', ua='browser'))
        restarted = Identity(self.identity.data_root, self.identity.config_root, self.mailer)
        self.assertEqual(restarted.session(token, ua='browser')['id'], self.uid)
        restarted.logout(token)
        self.assertIsNone(restarted.session(token, ua='other browser'))

    def test_provision_accounts_rename_revocation_and_idempotence(self):
        previous = self.setup_owner()
        stale_challenge = self.challenge()
        stale_code = self.deliveries[-1][1]
        emails = ['new-owner@example.org', 'second@example.org', 'third@example.org']
        mapping = self.identity.provision_accounts(emails, 'owner@example.org', emails[0], 'Temporary-123')
        self.assertEqual(mapping[emails[0]], self.uid)
        self.assertEqual(len(set(mapping.values())), 3)
        self.assertIsNone(self.identity.session(previous['token'], ua='browser'))
        with self.assertRaises(IdentityError):
            self.identity.verify(stale_challenge, stale_code, ip='1', ua='browser')
        with self.assertRaises(IdentityError):
            self.identity.login('owner@example.org', 'Temporary-123')
        changed_session = None
        for index, email in enumerate(emails):
            challenge = self.identity.login(email, 'Temporary-123', str(index), 'browser')
            self.assertTrue(challenge['setup_required'])
            for password in (None, 'Temporary-123', 'too-short'):
                with self.assertRaises(IdentityError):
                    self.identity.change_password(challenge['challenge_token'], password, str(index), 'browser')
            challenge = self.identity.change_password(challenge['challenge_token'], 'permanent-password-' + str(index), str(index), 'browser')
            self.assertEqual(self.deliveries[-1][0], email)
            result = self.identity.verify(challenge['challenge_token'], self.deliveries[-1][1], ip=str(index), ua='browser')
            user = self.identity.session(result['token'], ua='browser')
            self.assertEqual(user['email'], email)
            self.assertEqual(user['id'], mapping[email])
            if index == 0:
                changed_session = result['token']
        identity = Identity(self.identity.data_root, self.identity.config_root, self.mailer)
        repeated = identity.provision_accounts(emails, 'owner@example.org', emails[0], 'Temporary-123')
        self.assertEqual(repeated, mapping)
        self.assertIsNotNone(identity.session(changed_session, ua='browser'))
        self.assertFalse(identity.login(emails[0], 'permanent-password-0')['setup_required'])
        with self.assertRaises(IdentityError):
            identity.login(emails[0], 'Temporary-123')

    def test_provision_during_login_rejects_stale_password(self):
        def change_during_verification(encoded, password):
            valid = _password_ok(encoded, password)
            self.identity.provision_accounts(['new-owner@example.org'], 'owner@example.org',
                                              'new-owner@example.org', 'Temporary-123')
            return valid
        with patch('trinity_agent.osc_identity._password_ok', side_effect=change_during_verification):
            with self.assertRaises(IdentityError):
                self.identity.login('owner@example.org', 'bootstrap-password-123')
        self.assertEqual(self.deliveries, [])
        with self.identity._db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM challenges').fetchone()[0], 0)

    def test_provision_collision_is_atomic(self):
        with self.identity._db() as db:
            password = db.execute('SELECT password FROM users WHERE id=?', (self.uid,)).fetchone()[0]
            db.execute('INSERT INTO users(id,email,password) VALUES(?,?,?)',
                       ('other-id', 'occupied@example.org', password))
        with self.assertRaises(IdentityError) as error:
            self.identity.provision_accounts(['occupied@example.org', 'new@example.org'],
                                              'owner@example.org', 'occupied@example.org', 'Temporary-123')
        self.assertEqual(error.exception.status, 409)
        with self.identity._db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM users').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT email FROM users WHERE id=?', (self.uid,)).fetchone()[0],
                             'owner@example.org')
            self.assertEqual(db.execute('SELECT count(*) FROM provisioning').fetchone()[0], 0)
        self.assertTrue(self.identity.login('owner@example.org', 'bootstrap-password-123')['setup_required'])

    def test_remembered_session_survives_idle_but_expires_at_24h(self):
        self.setup_owner()
        challenge = self.challenge()
        result = self.identity.verify(challenge, self.deliveries[-1][1], ip='1', ua='browser', remember=True)
        self.assertEqual(result['session_max_age'], 86400)
        self.time.return_value += 7200
        self.assertIsNotNone(self.identity.session(result['token'], ua='browser'))
        again = self.identity.login('owner@example.org', 'my-distinct-password-123', '2', 'browser', result['browser_token'])
        self.assertEqual(again['session_max_age'], 79200)
        self.identity.logout(result['token'])
        self.assertIsNone(self.identity.session(result['token'], ua='browser'))
        self.time.return_value += 79199
        self.assertIsNotNone(self.identity.session(again['token'], ua='browser'))
        self.time.return_value += 1
        self.assertIsNone(self.identity.session(again['token'], ua='browser'))

    def test_browser_opt_in_expiry_binding_and_password_required(self):
        self.setup_owner()
        challenge = self.challenge()
        result = self.identity.verify(challenge, self.deliveries[-1][1], ip='1', ua='browser', remember=True)
        browser = result['browser_token']
        deliveries = len(self.deliveries)
        with self.assertRaises(IdentityError):
            self.identity.login('owner@example.org', 'wrong', '1', 'browser', browser)
        self.assertIn('token', self.identity.login('owner@example.org', 'my-distinct-password-123', '2', 'browser', browser))
        self.assertEqual(len(self.deliveries), deliveries)
        self.assertIn('challenge_token', self.identity.login('owner@example.org', 'my-distinct-password-123', '2', 'other', browser))
        self.time.return_value += 86400
        self.assertIn('challenge_token', self.identity.login('owner@example.org', 'my-distinct-password-123', '2', 'browser', browser))

    def test_setup_token_cannot_verify_and_password_precedes_mail(self):
        challenge = self.identity.login('owner@example.org', 'bootstrap-password-123', '1', 'browser')
        self.assertEqual(self.deliveries, [])
        with self.assertRaises(IdentityError):
            self.identity.verify(challenge['challenge_token'], '000000', ip='1', ua='browser')
        with patch.object(self.identity, 'mailer', side_effect=RuntimeError('offline')):
            with self.assertRaises(IdentityError):
                self.identity.change_password(challenge['challenge_token'], 'my-distinct-password-123', '1', 'browser')
        with self.assertRaises(IdentityError):
            self.identity.login('owner@example.org', 'bootstrap-password-123')
        self.assertEqual(self.identity.login('owner@example.org', 'my-distinct-password-123')['delivery'], 'email')

    def test_http_separate_steps_and_secure_browser_cookie(self):
        import http.client
        import threading
        from trinity_agent import design_server as ds
        server = ds.Server(('127.0.0.1', 0), ds.Handler)
        server.app = None; server.identity = self.identity
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        def request(path, body, cookie=''):
            c = http.client.HTTPConnection('127.0.0.1', server.server_port)
            c.request('POST', path, json.dumps(body), {'Host':'accounts.oscrown.fr', 'Origin':'https://accounts.oscrown.fr', 'Content-Type':'application/json', 'X-Requested-With':'OSC-Design', 'User-Agent':'browser', 'Cookie':cookie})
            r = c.getresponse(); result = (r.status, json.loads(r.read()), r.getheaders()); c.close(); return result
        status, result, headers = request('/api/auth/login', {'email':'owner@example.org','password':'bootstrap-password-123'})
        self.assertEqual(status, 200); self.assertEqual(self.deliveries, [])
        status, result, headers = request('/api/auth/password', {'challenge_token':result['challenge_token'],'new_password':'my-distinct-password-123'})
        self.assertEqual(status, 200); self.assertEqual(len(self.deliveries), 1)
        status, result, headers = request('/api/auth/verify', {'challenge_token':result['challenge_token'],'code':self.deliveries[-1][1],'remember':True})
        self.assertEqual(status, 200); self.assertNotIn('browser_token', result)
        cookies = [v for k,v in headers if k.lower()=='set-cookie']
        self.assertEqual(len(cookies), 2)
        browser = next(v for v in cookies if v.startswith('__Host-osc_browser='))
        for attribute in ('HttpOnly', 'Secure', 'SameSite=Strict', 'Max-Age=86400', 'Path=/'):
            self.assertIn(attribute, browser)
        self.assertNotIn('Domain=', browser)
        status, result, headers = request('/api/auth/login', {'email':'owner@example.org','password':'my-distinct-password-123'}, browser.split(';')[0])
        self.assertEqual(status, 200); self.assertTrue(result['ok']); self.assertEqual(len(self.deliveries), 1)

    def test_persistent_rate_limit(self):
        for _ in range(10):
            with self.assertRaises(IdentityError):
                self.identity.login('missing@example.org', 'invalid', '1')
        identity = Identity(self.identity.data_root, self.identity.config_root, self.mailer)
        with self.assertRaises(IdentityError) as error:
            identity.login('missing@example.org', 'invalid', '2')
        self.assertEqual(error.exception.status, 429)


if __name__ == '__main__':
    unittest.main()
