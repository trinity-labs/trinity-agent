'use strict';
const $ = id => document.getElementById(id);
const state = {status: null, conversation: null, reference: null, busy: false, timer: null, folders: [], items: []};
async function api(path, body) {
  const options = {credentials: 'same-origin', headers: {'Accept': 'application/json'}};
  if (body !== undefined) {options.method = 'POST'; options.headers['Content-Type'] = 'application/json'; options.headers['X-Requested-With'] = 'OSC-Design'; options.body = JSON.stringify(body);}
  const response = await fetch(path, options);
  let result; try { result = await response.json(); } catch {throw new Error('Réponse du serveur illisible. Consultez la conversation avant de renvoyer votre demande.');}
  if (!response.ok) {if (response.status === 401) showLogin(); throw new Error(result.error || 'La demande n’a pas abouti');}
  return result;
}
function showLogin() {$('workspace').hidden = true; $('boot-status').hidden = false; $('boot-status').textContent = 'Redirection vers votre compte OSC…'; location.replace('https://accounts.oscrown.fr/?app=design');}
function setMenu(open) {$('workspace').classList.toggle('menu-open', open); $('menu-toggle').setAttribute('aria-expanded', String(open));}
function imageAllowed() {return !!(state.status && (state.status.openai_enabled ?? state.status.enabled) && Number(state.status.budget?.remaining_usd) >= 2);}
function controls() {
  const enabled = !!state.status?.enabled;
  const image = $('mode').value === 'image';
  $('send').disabled = state.busy || !enabled || (image && !imageAllowed());
  $('send').firstChild.textContent = image ? 'Créer ' : 'Envoyer ';
  for (const id of ['folder', 'complexity', 'new-folder', 'mode', 'size', 'quality', 'upload', 'prompt', 'new-chat', 'remove-reference', 'logout']) $(id).disabled = state.busy;
  $('mode').querySelector('[value="image"]').disabled = !imageAllowed();
  for (const element of document.querySelectorAll('.image-option')) element.hidden = !image;
  for (const element of document.querySelectorAll('[data-retouch]')) element.disabled = state.busy;
  $('conversations').querySelectorAll('button').forEach(button => {button.disabled = state.busy;});
}
async function refreshStatus() {
  state.status = await api('/api/status');
  $('boot-status').hidden = true;
  if (!state.status.authenticated) {showLogin(); return false;}
  $('workspace').hidden = false;
  const snapshot = state.status.credit_snapshot;
  const balance = snapshot?.remaining_usd;
  const available = typeof balance === 'number' && Number.isFinite(balance);
  $('budget-value').textContent = available ? balance.toLocaleString('fr-FR', {style: 'currency', currency: 'USD'}) : '—';
  const detail = available ? `Solde relevé sur votre capture le ${new Date(snapshot.verified_at).toLocaleDateString('fr-FR')} · Expire le ${new Date(snapshot.expires_on + 'T12:00:00Z').toLocaleDateString('fr-FR')} · Non synchronisé en temps réel` : 'Solde OpenAI indisponible';
  $('budget-value').title = detail;
  $('budget-value').setAttribute('aria-label', $('budget-value').textContent + ' · ' + detail);
  if (!imageAllowed()) $('mode').value = 'chat';
  controls(); return true;
}
async function organize(body) {
  try {await api('/api/folders', body); await history();}
  catch (error) {$('chat-error').textContent = error.message;}
}
const folderIcon = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M3 7V5a2 2 0 0 1 2-2h5l3 3h6a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/></svg>';
async function history() {
  const [result, folders] = await Promise.all([api('/api/conversations'), api('/api/folders')]);
  const items = Array.isArray(result) ? result : result.conversations || [];
  state.items = items; state.folders = folders;
  const selected = $('folder').value;
  const expanded = new Set([...$('conversations').querySelectorAll('details[open]')].map(e => e.dataset.folder));
  $('folder').replaceChildren(new Option('Sans dossier', ''));
  for (const folder of folders) $('folder').add(new Option(folder.name, folder.id));
  $('folder').value = folders.some(f => f.id === selected) ? selected : '';
  $('conversations').replaceChildren();
  function addConversation(parent, item) {
    const button = document.createElement('button'); button.className = 'conversation';
    button.textContent = item.title || 'Nouvelle création';
    button.setAttribute('aria-current', String(item.id === state.conversation));
    button.addEventListener('click', () => openConversation(item.id)); parent.append(button);
  }
  for (const folder of folders) {
    const group = document.createElement('details'); group.className = 'folder-group'; group.dataset.folder = folder.id;
    const members = items.filter(item => item.folder_id === folder.id);
    group.open = expanded.has(folder.id) || selected === folder.id || members.some(item => item.id === state.conversation);
    const summary = document.createElement('summary'); summary.innerHTML = folderIcon;
    const name = document.createElement('span'); name.textContent = folder.name;
    const count = document.createElement('small'); count.textContent = String(members.length); summary.append(name, count); group.append(summary);
    const actions = document.createElement('div'); actions.className = 'folder-actions';
    for (const [label, action] of [['Nouvelle création', 'new'], ['Renommer', 'rename'], ['Supprimer', 'delete']]) {
      const button = document.createElement('button'); button.type = 'button'; button.textContent = label;
      button.addEventListener('click', () => {
        if (state.busy) return;
        if (action === 'new') {$('new-chat').click(); $('folder').value = folder.id; return;}
        if (action === 'rename') {const name = window.prompt('Nom du dossier', folder.name); if (name?.trim()) organize({action, folder_id: folder.id, name});}
        if (action === 'delete' && window.confirm('Supprimer ce dossier ? Ses conversations seront conservées dans « Sans dossier ».')) organize({action, folder_id: folder.id});
      }); actions.append(button);
    }
    group.append(actions); members.forEach(item => addConversation(group, item)); $('conversations').append(group);
  }
  const unfiled = items.filter(item => !item.folder_id || !folders.some(f => f.id === item.folder_id));
  if (unfiled.length) {const title = document.createElement('p'); title.className = 'section-label'; title.textContent = 'SANS DOSSIER'; $('conversations').append(title); unfiled.forEach(item => addConversation($('conversations'), item));}
  if (!items.length && !folders.length) {const hint = document.createElement('p'); hint.className = 'empty-history'; hint.textContent = 'Vos créations apparaîtront ici'; $('conversations').append(hint);}
  controls();
}
$('new-folder').addEventListener('click', async () => {
  if (state.busy) return;
  const name = window.prompt('Nom du nouveau dossier'); if (!name?.trim()) return;
  try {const result = await api('/api/folders', {action: 'create', name}); await history(); $('new-chat').click(); $('folder').value = result.folder.id;}
  catch (error) {$('chat-error').textContent = error.message;}
});
$('folder').addEventListener('change', async () => {
  if (state.busy || !state.conversation) return;
  const old = state.items.find(item => item.id === state.conversation)?.folder_id || '';
  try {await api('/api/folders', {action: 'move', conversation_id: state.conversation, folder_id: $('folder').value || null}); await history();}
  catch (error) {$('folder').value = old; $('chat-error').textContent = error.message;}
});
function imageURL(image) {const url = new URL(image.url || `/api/images/${encodeURIComponent(image.id)}`, location.origin); if (url.origin !== location.origin || !url.pathname.startsWith('/api/images/')) throw new Error('Adresse d’image refusée'); return url.href;}
function useReference(image) {state.reference = image.id; $('reference-image').src = imageURL(image); $('reference').hidden = false; if (imageAllowed()) $('mode').value = 'image'; controls(); $('prompt').focus();}
function removeReference() {state.reference = null; $('reference').hidden = true; $('reference-image').removeAttribute('src'); $('upload').value = '';}
// Model output is always inserted as text nodes; no HTML or active links are interpreted.
function inlineText(parent, text) {
  const parts = text.split(/(\*\*[^*\n]+\*\*)/g);
  for (const part of parts) {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      const strong = document.createElement('strong'); strong.textContent = part.slice(2, -2); parent.append(strong);
    } else parent.append(document.createTextNode(part));
  }
}
function renderMessageText(parent, text) {
  const lines = String(text).replace(/\r\n?/g, '\n').split('\n');
  const cells = line => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim());
  const divider = line => line.includes('|') && cells(line).every(cell => /^:?-{3,}:?$/.test(cell));
  const isList = line => /^\s*(?:[-*+] |\d+[.)] )/.test(line);
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {i++; continue;}
    if (/^\s*```/.test(line)) {
      const pre = document.createElement('pre'); const code = document.createElement('code'); const block = []; i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) block.push(lines[i++]);
      if (i < lines.length) i++;
      code.textContent = block.join('\n'); pre.append(code); parent.append(pre); continue;
    }
    if (line.includes('|') && i + 1 < lines.length && divider(lines[i + 1])) {
      const wrap = document.createElement('div'); wrap.className = 'message-table-wrap'; wrap.tabIndex = 0; wrap.setAttribute('role', 'region'); wrap.setAttribute('aria-label', 'Tableau de la réponse, défilement horizontal disponible');
      const table = document.createElement('table'); const head = document.createElement('thead'); const heading = document.createElement('tr'); const columns = cells(line);
      for (const cell of columns) {const th = document.createElement('th'); th.scope = 'col'; inlineText(th, cell); heading.append(th);}
      head.append(heading); table.append(head); const body = document.createElement('tbody'); i += 2;
      while (i < lines.length && lines[i].trim() && lines[i].includes('|')) {
        const row = document.createElement('tr'); const values = cells(lines[i++]);
        for (let column = 0; column < columns.length; column++) {const td = document.createElement('td'); inlineText(td, values[column] || ''); row.append(td);}
        body.append(row);
      }
      table.append(body); wrap.append(table); parent.append(wrap); continue;
    }
    const title = line.match(/^\s{0,3}#{1,6}\s+(.+)$/);
    if (title) {const heading = document.createElement('h3'); inlineText(heading, title[1]); parent.append(heading); i++; continue;}
    if (isList(line)) {
      const ordered = /^\s*\d+[.)] /.test(line); const list = document.createElement(ordered ? 'ol' : 'ul');
      while (i < lines.length && isList(lines[i]) && /^\s*\d+[.)] /.test(lines[i]) === ordered) {
        const item = document.createElement('li'); inlineText(item, lines[i++].replace(/^\s*(?:[-*+] |\d+[.)] )/, '')); list.append(item);
      }
      parent.append(list); continue;
    }
    const paragraph = document.createElement('p'); inlineText(paragraph, line); i++;
    while (i < lines.length && lines[i].trim() && !isList(lines[i]) && !/^\s{0,3}#|^\s*```/.test(lines[i]) && !(lines[i].includes('|') && i + 1 < lines.length && divider(lines[i + 1]))) {
      paragraph.append(document.createElement('br')); inlineText(paragraph, lines[i++]);
    }
    parent.append(paragraph);
  }
}
function appendMessage(message) {
  $('welcome').hidden = true;
  const article = document.createElement('article'); article.className = `message ${message.role === 'user' ? 'user' : 'assistant'}`;
  const role = document.createElement('div'); role.className = 'message-role'; role.textContent = message.role === 'user' ? 'VOUS' : 'TRINITY · DESIGN';
  const content = document.createElement('div'); content.className = 'message-text'; renderMessageText(content, message.text || '');
  article.append(role, content);
  for (const image of message.images || []) {
    const figure = document.createElement('figure'); figure.className = 'image-result';
    const img = document.createElement('img'); img.src = imageURL(image); img.alt = 'Image de la conversation'; img.loading = 'lazy';
    const actions = document.createElement('div'); actions.className = 'image-actions';
    const edit = document.createElement('button'); edit.type = 'button'; edit.dataset.retouch = ''; edit.textContent = 'Retoucher'; edit.addEventListener('click', () => useReference(image));
    const download = document.createElement('a'); download.href = imageURL(image); download.download = `osc-design-${image.id}`; download.textContent = 'Télécharger ↓';
    actions.append(edit, download); figure.append(img, actions); article.append(figure);
  }
  $('messages').append(article); controls(); return article;
}
function scrollBottom() {$('chat-scroll').scrollTop = $('chat-scroll').scrollHeight;}
async function openConversation(id) {
  if (state.busy) return;
  try {const conversation = await api(`/api/conversations/${encodeURIComponent(id)}`); state.conversation = conversation.id; $('folder').value = state.items.find(item => item.id === conversation.id)?.folder_id || ''; $('complexity').value = [...(conversation.messages || [])].reverse().find(item => item.complexity)?.complexity || 'standard'; $('messages').replaceChildren(); $('welcome').hidden = !!conversation.messages?.length; $('conversation-title').textContent = conversation.title || 'Création'; for (const message of conversation.messages || []) appendMessage(message); removeReference(); $('chat-error').textContent = ''; setMenu(false); await history(); scrollBottom();}
  catch (error) {$('chat-error').textContent = error.message;}
}
$('logout').addEventListener('click', async () => {try {await api('/api/logout', {}); state.conversation = null; state.status = null; $('messages').replaceChildren(); $('conversations').replaceChildren(); $('prompt').value = ''; removeReference(); showLogin();} catch (error) {$('chat-error').textContent = error.message;}});
$('new-chat').addEventListener('click', () => {state.conversation = null; $('complexity').value = 'standard'; $('messages').replaceChildren(); $('welcome').hidden = false; $('conversation-title').textContent = 'Nouvelle création'; $('chat-error').textContent = ''; $('prompt').value = ''; removeReference(); setMenu(false); $('conversations').querySelectorAll('button').forEach(button => button.setAttribute('aria-current', 'false')); $('prompt').focus();});
$('menu-toggle').addEventListener('click', () => setMenu(!$('workspace').classList.contains('menu-open')));
$('remove-reference').addEventListener('click', removeReference);
$('mode').addEventListener('change', controls);
for (const button of document.querySelectorAll('[data-prompt]')) button.addEventListener('click', () => {if (state.busy) return; $('prompt').value = button.dataset.prompt; $('mode').value = imageAllowed() ? button.dataset.mode || 'image' : 'chat'; controls(); $('prompt').focus();});
$('upload').addEventListener('change', async () => {
  const file = $('upload').files[0]; if (!file) return;
  if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type) || file.size > 8 * 1024 * 1024) {$('chat-error').textContent = 'Choisissez une image PNG, JPEG ou WebP de 8 Mo maximum'; $('upload').value = ''; return;}
  state.busy = true; controls(); $('chat-error').textContent = ''; $('progress').hidden = false; $('progress').textContent = 'Ajout de l’image de référence…';
  try {const data = await new Promise((resolve, reject) => {const reader = new FileReader(); reader.onload = () => resolve(String(reader.result).split(',')[1]); reader.onerror = () => reject(new Error('Lecture de l’image impossible')); reader.readAsDataURL(file);}); const image = await api('/api/upload', {data, mime: file.type}); useReference(image);} catch (error) {$('chat-error').textContent = error.message;} finally {state.busy = false; $('progress').hidden = true; controls();}
});
$('composer').addEventListener('submit', async event => {
  event.preventDefault(); const message = $('prompt').value.trim(); if (!message || state.busy || $('send').disabled) return;
  state.busy = true; controls(); $('chat-error').textContent = ''; $('progress').hidden = false;
  const started = Date.now(); const imageMode = $('mode').value === 'image';
  const updateProgress = () => {$('progress').textContent = `${imageMode ? 'Création de votre image' : 'TRINITY prépare sa réponse'}… ${Math.floor((Date.now() - started) / 1000)} s · Vous pouvez patienter ici`;}; updateProgress(); state.timer = setInterval(updateProgress, 1000);
  const pending = appendMessage({role: 'user', text: message}); scrollBottom();
  let completed = false;
  try {const result = await api('/api/chat', {conversation_id: state.conversation, message, mode: $('mode').value, reference_id: state.reference, size: $('size').value, quality: $('quality').value, complexity: $('complexity').value}); const created = !state.conversation; state.conversation = result.conversation_id; appendMessage(result.message); completed = true; $('prompt').value = ''; removeReference(); scrollBottom(); if (created && $('folder').value) {try {await api('/api/folders', {action: 'move', conversation_id: state.conversation, folder_id: $('folder').value});} catch (error) {$('chat-error').textContent = 'Création enregistrée sans classement : ' + error.message;}}}
  catch (error) {pending.remove(); $('chat-error').textContent = `${error.message} Aucune nouvelle demande n’a été envoyée automatiquement. Consultez l’historique avant de réessayer.`; $('welcome').hidden = !!$('messages').children.length;}
  finally {clearInterval(state.timer); state.busy = false; $('progress').hidden = true; controls();}
  try {await refreshStatus(); await history(); if (completed) await openConversation(state.conversation);} catch (error) {$('chat-error').textContent = `L’actualisation de l’atelier a échoué : ${error.message}`;}
});
$('prompt').addEventListener('keydown', event => {if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {event.preventDefault(); $('composer').requestSubmit();}});
window.addEventListener('beforeunload', event => {if (state.busy) {event.preventDefault(); event.returnValue = '';}});
(async () => {try {if (await refreshStatus()) await history();} catch (error) {$('boot-status').textContent = `Atelier indisponible : ${error.message}`;}})();
