'use strict';
(() => {
  history.scrollRestoration = 'manual';
  const resetScroll = () => window.scrollTo({top: 0, left: 0, behavior: 'instant'});
  window.addEventListener('pageshow', resetScroll);
  resetScroll();
  const $ = id => document.getElementById(id);
  const shell = document.querySelector('.account-shell');
  const codeFields = [...document.querySelectorAll('.otp-digit')];
  const clearCode = () => codeFields.forEach(input => {input.value = '';});
  function fillCode(index, value) {
    const digits = value.replace(/\D/g, '').slice(0, 6);
    if (!digits) {codeFields[index].value = ''; return;}
    const start = digits.length === 6 ? 0 : index;
    for (let offset = 0; offset < digits.length && start + offset < 6; offset++) {
      codeFields[start + offset].value = digits[offset];
    }
    codeFields[Math.min(start + digits.length, 5)].focus({preventScroll: true});
  }
  codeFields.forEach((input, index) => {
    input.addEventListener('focus', () => input.select());
    input.addEventListener('input', () => fillCode(index, input.value));
    input.addEventListener('paste', event => {
      event.preventDefault(); fillCode(index, event.clipboardData.getData('text'));
    });
    input.addEventListener('keydown', event => {
      if (event.key === 'Backspace' && !input.value && index > 0) {
        event.preventDefault(); codeFields[index - 1].value = '';
        codeFields[index - 1].focus({preventScroll: true});
      } else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        event.preventDefault();
        codeFields[Math.max(0, Math.min(5, index + (event.key === 'ArrowLeft' ? -1 : 1)))].focus({preventScroll: true});
      }
    });
  });

  document.querySelectorAll('input[type="password"]').forEach(input => {
    const toggle = document.createElement('button');
    toggle.type = 'button'; toggle.className = 'password-toggle';
    toggle.setAttribute('aria-label', 'Afficher le mot de passe');
    toggle.setAttribute('aria-pressed', 'false');
    toggle.setAttribute('aria-controls', input.id);
    toggle.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg>';
    toggle.addEventListener('click', () => {
      const visible = input.type === 'password';
      input.type = visible ? 'text' : 'password';
      toggle.setAttribute('aria-pressed', String(visible));
      toggle.setAttribute('aria-label', visible ? 'Masquer le mot de passe' : 'Afficher le mot de passe');
    });
    input.parentElement.classList.add('password-field');
    input.after(toggle);
  });

  function fitViewport() {
    if (window.matchMedia('(max-width: 520px)').matches) {
      shell.style.removeProperty('--account-scale');
      return;
    }
    const available = window.visualViewport?.height || window.innerHeight;
    const scale = Math.min(1, available / Math.max(shell.offsetHeight, shell.scrollHeight, 1));
    shell.style.setProperty('--account-scale', String(scale));
  }
  new ResizeObserver(fitViewport).observe(shell);
  window.addEventListener('resize', fitViewport);
  window.visualViewport?.addEventListener('resize', fitViewport);
  fitViewport();

  const destination = 'https://design.oscrown.fr/';
  const panels = ['loading', 'credentials-panel', 'password-panel', 'verification-panel', 'connected-panel'];
  let challenge = null;
  let setup = false;
  let busy = false;
  function show(id) {
    for (const panel of panels) $(panel).hidden = panel !== id;
    $('account-error').textContent = '';
    $('account-status').textContent = '';
  }
  function working(active) {
    busy = active;
    document.querySelectorAll('button').forEach(button => {button.disabled = active;});
    $('account-status').textContent = active ? 'Vérification en cours…' : '';
  }
  async function api(path, body) {
    const options = {credentials: 'same-origin', headers: {Accept: 'application/json'}};
    if (body !== undefined) {
      options.method = 'POST'; options.headers['Content-Type'] = 'application/json';
      options.headers['X-Requested-With'] = 'OSC-Design'; options.body = JSON.stringify(body);
    }
    let response;
    try {response = await fetch(path, options);} catch {throw new Error('Connexion au serveur impossible. Vérifiez votre connexion avant de réessayer.');}
    let result;
    try {result = await response.json();} catch {throw new Error('Réponse du serveur illisible. Rechargez la page pour vérifier votre connexion.');}
    if (!response.ok) throw new Error(typeof result.error === 'string' ? result.error : 'La connexion n’a pas abouti');
    return result;
  }
  function clearChallenge() {
    challenge = null; setup = false;
    $('password').value = ''; $('new-password').value = ''; $('confirm-password').value = '';
    clearCode();
  }
  async function session() {
    const current = await api('/api/auth/session');
    if (!current.authenticated) {show('credentials-panel'); return;}
    show('connected-panel');
    $('connected-email').textContent = current.user?.email || 'Votre compte OSC est connecté';
    $('open-design').hidden = !current.design_allowed;
    $('access-status').textContent = current.design_allowed ? 'Votre compte peut accéder à l’atelier Design' : 'Votre compte est connecté mais l’accès à l’atelier Design n’est pas encore autorisé. Contactez l’administrateur OSC';
  }
  $('credentials-form').addEventListener('submit', async event => {
    event.preventDefault(); if (busy) return;
    working(true); $('account-error').textContent = '';
    try {
      const result = await api('/api/auth/login', {email: $('email').value.trim(), password: $('password').value});
      if (result.ok === true) {location.assign(destination); return;}
      if (typeof result.challenge_token !== 'string' || !result.challenge_token) throw new Error('La vérification de connexion est indisponible');
      challenge = result.challenge_token; setup = result.setup_required === true; $('password').value = '';
      if (setup) {
        $('password-username').value = $('email').value.trim();
        show('password-panel');
        $('new-password').required = true; $('confirm-password').required = true;
      } else {showCode(result);}

    } catch (error) {$('account-error').textContent = error.message;}
    finally {working(false);}
  });
  function showCode(result) {
    if (result.delivery !== 'email') throw new Error('L’envoi du code par e-mail n’a pas été confirmé');
    challenge = result.challenge_token; setup = false;
    $('new-password').value = ''; $('confirm-password').value = '';
    clearCode(); $('remember-browser').checked = false;
    $('verification-intro').textContent = 'Saisissez le code à six chiffres envoyé à ' + result.masked_email;
    show('verification-panel');
    resetScroll();
  }
  $('password-form').addEventListener('submit', async event => {
    event.preventDefault(); if (busy || !challenge) return;
    if ($('new-password').value.length < 14 || $('new-password').value !== $('confirm-password').value) {
      $('account-error').textContent = 'Choisissez au moins 14 caractères et saisissez le même mot de passe dans les deux champs'; return;
    }
    working(true);
    try {
      showCode(await api('/api/auth/password', {challenge_token: challenge, new_password: $('new-password').value}));
    } catch (error) {
      if (error.message.includes('Envoi du code')) {
        clearChallenge(); show('credentials-panel');
        $('account-error').textContent = 'Mot de passe enregistré mais envoi du code indisponible Reconnectez-vous avec votre nouveau mot de passe';
      } else {$('account-error').textContent = error.message;}
    } finally {working(false);}
  });
  $('verification-form').addEventListener('submit', async event => {
    event.preventDefault(); if (busy || !challenge) return;
    $('account-error').textContent = '';
    const code = codeFields.map(input => input.value).join('');
    if (!/^\d{6}$/.test(code)) {$('account-error').textContent = 'Saisissez les six chiffres reçus par e-mail'; return;}
    const body = {challenge_token: challenge, code, remember: $('remember-browser').checked};
    working(true);
    try {
      const result = await api('/api/auth/verify', body);
      if (result.ok !== true) throw new Error('La connexion n’a pas été confirmée');
      clearChallenge();
      location.assign(destination);
    } catch (error) {$('account-error').textContent = error.message + ' Vérifiez le dernier code reçu par e-mail';}
    finally {working(false);}
  });
  $('back').addEventListener('click', () => {if (busy) return; clearChallenge(); show('credentials-panel'); $('password').focus();});
  $('account-logout').addEventListener('click', async () => {
    if (busy) return; working(true);
    try {await api('/api/auth/logout', {}); clearChallenge(); show('credentials-panel');}
    catch (error) {$('account-error').textContent = error.message;} finally {working(false);}
  });
  session().catch(error => {show('credentials-panel'); $('account-error').textContent = error.message;});
})();
