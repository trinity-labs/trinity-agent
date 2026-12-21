'use strict';

if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js').catch(() => console.warn('Installation hors connexion indisponible'));
}

const $ = id => document.getElementById(id);
const state = {status: null, conversation: null, reference: null, busy: false, timer: null, items: [], folders: []};
const installButton = $('install-native');
const installHelp = $('install-help');
const standalone = matchMedia('(display-mode: standalone)');
let installEvent = null;
let installed = standalone.matches || navigator.standalone === true;

function finishInstallOffer() {
  installEvent = null;
  installButton.hidden = true;
  installHelp.hidden = true;
}
const android = /Android/i.test(navigator.userAgent);
let automaticOfferUsed = false;
installButton.hidden = installed || !android;
window.addEventListener('beforeinstallprompt', event => {
  // Keep Chrome's automatic installation promotion enabled.
  if (installed || standalone.matches) return;
  installEvent = event;
  installButton.hidden = false;
  installHelp.hidden = true;
  event.userChoice.then(() => {
    if (installEvent === event) {
      automaticOfferUsed = true;
      finishInstallOffer();
    }
  });
});
async function requestInstallation() {
  const prompt = installEvent;
  automaticOfferUsed = true;
  finishInstallOffer();
  try {
    await prompt.prompt();
  } catch {
    if (!installed) installButton.hidden = false;
  }
}
window.addEventListener('click', event => {
  if (!android || automaticOfferUsed || !installEvent || installed || standalone.matches ||
      !event.isTrusted || $('workspace').hidden || installButton.contains(event.target)) return;
  requestInstallation();
}, {capture:true});
installButton.addEventListener('click', () => {
  if (installEvent) requestInstallation();
  else installHelp.hidden = !installHelp.hidden;
});
window.addEventListener('appinstalled', () => {
  installed = true;
  finishInstallOffer();
});

function selectConversation(id) {
  state.conversation = id;
  $('conversation-actions').hidden = !id;
  try {
    if (id) sessionStorage.setItem('osc-active-conversation', id);
    else sessionStorage.removeItem('osc-active-conversation');
  } catch {} // Le chat reste utilisable si le stockage du navigateur est bloqué.
}
async function restoreConversation() {
  let id;
  try {id = sessionStorage.getItem('osc-active-conversation');} catch {return;}
  if (!id) return;
  if (state.items.some(item => item.id === id)) await openConversation(id);
  else selectConversation(null);
}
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
function controls() {
  $('conversation-actions').querySelectorAll('button').forEach(button=>button.disabled=state.busy||organizing);
  $('send').disabled = state.busy || !state.status?.enabled;
  $('send').firstChild.textContent = 'Envoyer ';
  for (const id of ['complexity', 'upload', 'prompt', 'new-chat', 'remove-reference', 'logout']) $(id).disabled = state.busy;
  document.querySelectorAll('[data-retouch], #new-folder, #conversations button, #conversations select, #conversations input').forEach(button => {button.disabled = state.busy || organizing;});
}
async function refreshStatus() {
  state.status = await api('/api/status');
  $('boot-status').hidden = true;
  if (!state.status.authenticated) {showLogin(); return false;}
  $('workspace').hidden = false;
  controls(); return true;
}
const folderIcon = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M3 7V5a2 2 0 0 1 2-2h5l3 3h6a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/></svg>';
let organizing = false;
async function organize(body) {
  if (state.busy || organizing) return;
  organizing = true; controls();
  try {await api('/api/folders', body); await history();}
  catch (error) {$('chat-error').textContent = error.message;}
  finally {organizing = false; controls();}
}
async function history() {
  const [result, folders] = await Promise.all([api('/api/conversations'), api('/api/folders')]);
  state.items = Array.isArray(result) ? result : result.conversations || [];
  state.folders = folders;
  renderHistory();
}
async function editLastMessage(item) {
  if(state.busy||organizing)return;
  try {
    const conversation=await api('/api/conversations/'+encodeURIComponent(item.id));
    const messages=conversation.messages||[];const original=messages.at(-2);
    const age=Date.now()-Date.parse(original?.created_at);
    if(original?.role!=='user'||messages.at(-1)?.role!=='assistant'||!Number.isFinite(age)||age<0||age>=86400000)throw new Error('Le dernier message est modifiable pendant 24 heures après son envoi');
    const dialog=document.createElement('dialog');dialog.className='conversation-dialog';
    const title=document.createElement('h2');title.textContent='Modifier le dernier message';
    const label=document.createElement('label');label.textContent='Votre message';
    const input=document.createElement('textarea');input.value=original.text;input.rows=7;label.append(input);
    const info=document.createElement('p');info.textContent='La nouvelle réponse remplacera la précédente uniquement si elle aboutit';
    const error=document.createElement('p');error.className='error';error.setAttribute('role','alert');
    const actions=document.createElement('div');actions.className='dialog-actions';
    const cancel=document.createElement('button');cancel.type='button';cancel.textContent='Annuler';cancel.onclick=()=>dialog.close();
    const save=document.createElement('button');save.type='button';save.textContent='Enregistrer et régénérer';
    let pending=false;
    save.onclick=async()=>{
      if(pending||state.busy||!input.value.trim())return;
      pending=true;state.busy=true;controls();[input,save,cancel].forEach(e=>e.disabled=true);error.textContent='';save.textContent='TRINITY prépare la réponse…';
      let completed=false;
      try{await api('/api/chat',{conversation_id:item.id,message:input.value.trim(),mode:'auto',complexity:messages.at(-1).complexity||'simple',reference_id:original.images?.[0]?.id||null,quality:'low',edit_created_at:original.created_at,edit_revision:conversation.updated_at});completed=true;}
      catch(e){error.textContent=e.message;}
      finally{pending=false;state.busy=false;controls();[input,save,cancel].forEach(e=>e.disabled=false);save.textContent='Enregistrer et régénérer';}
      if(completed){dialog.close();await openConversation(item.id);}
    };
    dialog.addEventListener('cancel',e=>{if(pending)e.preventDefault();});dialog.addEventListener('close',()=>dialog.remove());
    actions.append(cancel,save);dialog.append(title,label,info,error,actions);document.body.append(dialog);dialog.showModal();input.focus();
  }catch(e){$('chat-error').textContent=e.message;}
}
function shareConversation(item) {
  const dialog=document.createElement('dialog');dialog.className='conversation-dialog';
  const title=document.createElement('h2');title.textContent='Partager la conversation';
  const notice=document.createElement('p');notice.textContent='Toute personne ayant le lien pourra lire et copier les messages et images actuellement présents. La première image sera visible dans les aperçus des messageries. Les futurs messages et anciennes versions sont exclus. Expiration après 30 jours. Un nouveau lien remplace le précédent. La révocation ne supprime pas les copies déjà faites.';
  const link=document.createElement('input');link.type='text';link.readOnly=true;link.className='share-link';link.hidden=true;link.setAttribute('aria-label','Lien public');link.addEventListener('click',()=>link.select());
  const status=document.createElement('p');status.setAttribute('role','status');
  const actions=document.createElement('div');actions.className='dialog-actions';
  const close=document.createElement('button');close.type='button';close.textContent='Fermer';close.onclick=()=>dialog.close();
  const publish=document.createElement('button');publish.type='button';publish.textContent='Créer le lien public';
  const revoke=document.createElement('button');revoke.type='button';revoke.textContent='Révoquer le lien';revoke.className='danger';
  const linkRow=document.createElement('div');linkRow.className='share-link-row';linkRow.hidden=true;
  const copy=document.createElement('button');copy.type='button';copy.className='share-copy';copy.setAttribute('aria-label','Copier le lien');copy.title='Copier le lien';copy.hidden=true;
  const icon=document.createElementNS('http://www.w3.org/2000/svg','svg');icon.setAttribute('viewBox','0 0 24 24');icon.setAttribute('aria-hidden','true');
  for(const d of ['M9 9h11v12H9z','M5 15H3V3h12v2']){const path=document.createElementNS('http://www.w3.org/2000/svg','path');path.setAttribute('d',d);icon.append(path);}
  copy.append(icon);linkRow.append(link,copy);
  copy.onclick=async()=>{try{await navigator.clipboard.writeText(link.value);status.textContent='Lien copié';}catch{link.select();status.textContent='Sélectionnez le lien pour le copier';}};
  let pending=false;
  async function submit(action){
    if(pending||state.busy)return;pending=true;[publish,revoke,close,copy].forEach(e=>e.disabled=true);status.textContent='';
    try{const result=await api('/api/conversations/share',{conversation_id:item.id,action});link.value=result.url||'';linkRow.hidden=link.hidden=copy.hidden=!result.url;status.textContent=result.url?'Lien créé — valable 30 jours':'Partage révoqué';}
    catch(e){status.textContent=e.message;}
    finally{pending=false;[publish,revoke,close,copy].forEach(e=>e.disabled=false);}
  }
  publish.onclick=()=>submit('create');revoke.onclick=()=>submit('revoke');
  dialog.addEventListener('cancel',e=>{if(pending)e.preventDefault();});dialog.addEventListener('close',()=>dialog.remove());
  actions.append(close,revoke,publish);dialog.append(title,notice,linkRow,status,actions);document.body.append(dialog);dialog.showModal();
}
function conversationOptions(item, renameOnly=false) {
  if(state.busy||organizing)return;
  const dialog=document.createElement('dialog');dialog.className='conversation-dialog';dialog.setAttribute('aria-labelledby','conversation-dialog-title');
  const title=document.createElement('h2');title.id='conversation-dialog-title';title.textContent='Options de la conversation';
  const name=document.createElement('label');name.textContent='Titre de la conversation';
  const titleInput=document.createElement('input');titleInput.type='text';titleInput.maxLength=80;titleInput.value=item.title||'Nouvelle conversation';name.append(titleInput);
  const label=document.createElement('label');label.textContent='Déplacer vers';
  const select=document.createElement('select');select.add(new Option('Sans dossier',''));for(const folder of state.folders)select.add(new Option(folder.name,folder.id));select.value=item.folder_id||'';label.append(select);
  const error=document.createElement('p');error.className='error';error.setAttribute('role','alert');
  const actions=document.createElement('div');actions.className='dialog-actions';
  const save=document.createElement('button');save.type='button';save.textContent='Enregistrer';
  const close=document.createElement('button');close.type='button';close.textContent='Annuler';close.addEventListener('click',()=>dialog.close());
  const remove=document.createElement('button');remove.type='button';remove.className='danger conversation-trash';remove.title='Supprimer la conversation';remove.setAttribute('aria-label','Supprimer la conversation');
  const trash=document.createElementNS('http://www.w3.org/2000/svg','svg');trash.setAttribute('viewBox','0 0 24 24');trash.setAttribute('aria-hidden','true');
  const path=document.createElementNS('http://www.w3.org/2000/svg','path');path.setAttribute('d','M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7');trash.append(path);remove.append(trash);
  remove.onclick=()=>execute(true);
  let pending=false, savedTitle=titleInput.value, savedFolder=select.value;
  async function execute(deleting=false){
    if(pending||state.busy||organizing)return;
    const nextTitle=titleInput.value.trim();
    if(!deleting&&!nextTitle){error.textContent='Indique un titre';titleInput.focus();return;}
    if(deleting&&!confirm('Supprimer définitivement « '+savedTitle+' » et ses messages ?'))return;
    pending=true;organizing=true;controls();[select,close,save,titleInput,remove].forEach(e=>e.disabled=true);error.textContent='';
    try{
      if(deleting){
        await api('/api/conversations/delete',{conversation_id:item.id});
        if(state.conversation===item.id)$('new-chat').click();
      }else{
      if(nextTitle!==savedTitle){
        const result=await api('/api/conversations/rename',{conversation_id:item.id,title:nextTitle});
        savedTitle=result.title;titleInput.value=savedTitle;
        if(state.conversation===item.id)$('conversation-title').textContent=savedTitle;
      }
      if(!renameOnly&&select.value!==savedFolder){
        await api('/api/folders',{action:'move',conversation_id:item.id,folder_id:select.value||null});
        savedFolder=select.value;
      }
      }
      await history();dialog.close();
    }catch(e){error.textContent=e.message;}
    finally{pending=false;organizing=false;controls();[select,close,save,titleInput,remove].forEach(e=>e.disabled=false);}
  }
  save.addEventListener('click',()=>execute());titleInput.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();execute();}});
  dialog.addEventListener('cancel',e=>{if(pending)e.preventDefault();});
  dialog.addEventListener('close',()=>{dialog.remove();$('new-chat').focus();});
  actions.append(remove,close,save);
  if(renameOnly){title.textContent='Modifier le titre';dialog.append(title,name,error,actions);}
  else{dialog.append(title,name,label,error,actions);}
  document.body.append(dialog);dialog.showModal();titleInput.focus();
}

function folderOptions(folder) {
  if(state.busy||organizing)return;
  const dialog=document.createElement('dialog');dialog.className='conversation-dialog';dialog.setAttribute('aria-labelledby','folder-dialog-title');
  const title=document.createElement('h2');title.id='folder-dialog-title';title.textContent='Options du dossier';
  const nameLabel=document.createElement('label');nameLabel.textContent='Nom du dossier';const name=document.createElement('input');name.type='text';name.value=folder.name;name.maxLength=80;name.required=true;nameLabel.append(name);
  const colorLabel=document.createElement('label');colorLabel.textContent='Couleur de l’icône';const color=document.createElement('input');color.type='color';color.value=/^#[0-9a-f]{6}$/i.test(folder.color||'')?folder.color:'#ff7800';colorLabel.append(color);
  dialog.classList.add('folder-dialog');const previewColor=()=>dialog.style.setProperty('--folder-color',color.value);color.addEventListener('input',previewColor);previewColor();
  const positionLabel=document.createElement('label');positionLabel.textContent='Position du dossier';const position=document.createElement('select');state.folders.forEach((f,i)=>position.add(new Option(String(i+1),String(i))));position.value=String(state.folders.findIndex(f=>f.id===folder.id));positionLabel.append(position);
  const error=document.createElement('p');error.className='error';error.setAttribute('role','alert');
  const actions=document.createElement('div');actions.className='dialog-actions';
  const close=document.createElement('button');close.type='button';close.textContent='Annuler';close.addEventListener('click',()=>dialog.close());
  const remove=document.createElement('button');remove.type='button';remove.className='danger';remove.textContent='Supprimer';
  const save=document.createElement('button');save.type='button';save.textContent='Enregistrer';let pending=false;
  async function execute(deleting){
    if(pending||state.busy||organizing)return;
    if(deleting&&!confirm('Supprimer le dossier « '+folder.name+' » ? Ses conversations seront conservées dans « Sans dossier ».'))return;
    if(!deleting&&!name.value.trim()){error.textContent='Indique un nom de dossier';name.focus();return;}
    pending=true;organizing=true;controls();[name,color,position,save,remove,close].forEach(e=>e.disabled=true);error.textContent='';
    try{await api('/api/folders',deleting?{action:'delete',folder_id:folder.id}:{action:'update',folder_id:folder.id,name:name.value.trim(),color:color.value,position:Number(position.value)});await history();dialog.close();}
    catch(e){error.textContent=e.message;}
    finally{pending=false;organizing=false;controls();[name,color,position,save,remove,close].forEach(e=>e.disabled=false);}
  }
  save.addEventListener('click',()=>execute(false));remove.addEventListener('click',()=>execute(true));name.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();execute(false);}});
  dialog.addEventListener('cancel',e=>{if(pending)e.preventDefault();});dialog.addEventListener('close',()=>{dialog.remove();$('new-folder').focus();});actions.append(close,remove,save);dialog.append(title,nameLabel,colorLabel,positionLabel,error,actions);document.body.append(dialog);dialog.showModal();name.focus();
}

function renderHistory() {
  const expanded = new Set([...$('conversations').querySelectorAll('details[open]')].map(e => e.dataset.folder));
  const query = $('history-search').value.trim().toLocaleLowerCase('fr');
  let items = state.items.filter(item => (item.title || '').toLocaleLowerCase('fr').includes(query));
  if ($('history-sort').value === 'title') items = [...items].sort((a,b) => (a.title || '').localeCompare(b.title || '', 'fr'));
  const fragment = document.createDocumentFragment();
  function dropZone(element, fid) {
    element.addEventListener('dragover', event => {if (!state.busy && !organizing) {event.preventDefault();event.dataTransfer.dropEffect='move';element.classList.add('drop-target');}});
    element.addEventListener('dragleave', () => element.classList.remove('drop-target'));
    element.addEventListener('drop', event => {
      event.preventDefault();event.stopPropagation();element.classList.remove('drop-target');
      const source=event.dataTransfer.getData('application/x-osc-folder');
      if(source){
        const from=state.folders.findIndex(f=>f.id===source);let target=state.folders.findIndex(f=>f.id===fid);
        if(from<0||source===fid)return;
        if(target<0)target=state.folders.length-1;
        else {if(event.clientY>element.getBoundingClientRect().top+element.getBoundingClientRect().height/2)target++;if(from<target)target--;}
        if(from!==target)organize({action:'reorder',folder_id:source,position:target});return;
      }
      const cid=event.dataTransfer.getData('text/plain');
      if (state.items.some(item=>item.id===cid)) organize({action:'move',conversation_id:cid,folder_id:fid});
    });
  }
  function addItem(parent,item) {
    const row=document.createElement('div');row.className='conversation-row';row.draggable=!state.busy&&!organizing;
    row.addEventListener('dragstart',event=>{if(state.busy||organizing){event.preventDefault();return;}event.dataTransfer.setData('text/plain',item.id);event.dataTransfer.effectAllowed='move';});
    const button=document.createElement('button');button.className='conversation';button.textContent=item.title||'Nouvelle conversation';button.title=button.textContent;
    button.insertAdjacentHTML('afterbegin','<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M3 21V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H7Z M7 8h10 M7 12h6"/></svg>');
    button.setAttribute('aria-current',String(item.id===state.conversation));button.addEventListener('click',()=>openConversation(item.id));row.append(button);
    const menu=document.createElement('button');menu.type='button';menu.className='conversation-options';menu.textContent='⋯';menu.setAttribute('aria-label','Options de '+button.textContent);menu.setAttribute('aria-haspopup','dialog');menu.addEventListener('click',()=>conversationOptions(item));row.append(menu);parent.append(row);
  }
  function group(folder) {
    const fid=folder?.id||'', members=items.filter(item=>(item.folder_id||'')===fid || (!folder&&!state.folders.some(f=>f.id===item.folder_id)));
    if(query&&!members.length)return;
    const details=document.createElement('details');details.className='folder-group';details.dataset.folder=fid;
    details.open=!!query||expanded.has(fid)||!fid||members.some(item=>item.id===state.conversation);
    const summary=document.createElement('summary');summary.innerHTML=folderIcon;
    const folderColor=folder ? (/^#[0-9a-f]{6}$/i.test(folder.color||'')?folder.color:'#ff7800') : '#a4a4a4';
    details.style.setProperty('--folder-color',folderColor);summary.querySelector('svg').style.color=folderColor;
    const name=document.createElement('span');name.textContent=folder?.name||'Sans dossier';const count=document.createElement('small');count.textContent=String(members.length);summary.append(name,count);details.append(summary);dropZone(summary,folder?.id||null);
    if(folder){
      summary.draggable=true;summary.title='Faire glisser pour réorganiser';
      summary.addEventListener('dragstart',event=>{if(state.busy||organizing||event.target.closest('button')){event.preventDefault();return;}event.stopPropagation();event.dataTransfer.setData('application/x-osc-folder',fid);event.dataTransfer.effectAllowed='move';});
      const menu=document.createElement('button');menu.type='button';menu.className='conversation-options';menu.textContent='⋯';menu.setAttribute('aria-label','Options du dossier '+folder.name);menu.setAttribute('aria-haspopup','dialog');menu.addEventListener('click',event=>{event.preventDefault();event.stopPropagation();folderOptions(folder);});summary.insertBefore(menu,count);
    }
    members.forEach(item=>addItem(details,item));fragment.append(details);
  }
  state.folders.forEach(group);group(null);
  $('conversations').replaceChildren(fragment);controls();
}
$('new-folder').addEventListener('click',()=>{const name=prompt('Nom du nouveau dossier');if(name?.trim())organize({action:'create',name});});
$('history-search').addEventListener('input',renderHistory);
$('history-sort').addEventListener('change',renderHistory);
$('fold-all').addEventListener('click',()=>{const groups=[...$('conversations').querySelectorAll('.folder-group')];const open=!groups.some(e=>e.open);groups.forEach(e=>e.open=open);$('fold-all').textContent=open?'Tout replier':'Tout déplier';});

function imageURL(image) {const url = new URL(image.url || `/api/images/${encodeURIComponent(image.id)}`, location.origin); if (url.origin !== location.origin || !url.pathname.startsWith('/api/images/')) throw new Error('Adresse d’image refusée'); return url.href;}
function useReference(image) {state.document=''; $('reference-image').hidden=false; $('reference').querySelector('span').textContent='Image à retoucher';state.reference = image.id; $('reference-image').src = imageURL(image); $('reference').hidden = false; controls(); $('prompt').focus();}
function removeReference() {state.document="";state.reference = null; $('reference').hidden = true; $('reference-image').removeAttribute('src'); $('upload').value = '';}
// Model output is always inserted as text nodes; no HTML or active links are interpreted.
async function shareImage(image, cid, button) {
  button.disabled=true;
  try {
    await api('/api/images/share',{image_id:image.id,conversation_id:cid});
    const url=imageURL(image);
    try {
      await navigator.clipboard.writeText(url);
      button.textContent='Lien copié';
      setTimeout(()=>{button.textContent='Partager';},2500);
    } catch {window.prompt('Lien réservé aux membres de Design',url);}
  } catch(e){$('chat-error').textContent=e.message;}
  finally {button.disabled=false;}
}

function appendMessage(message) {
  document.querySelectorAll('.message-tools').forEach(element=>element.remove());
  $('welcome').hidden = true;
  const article = document.createElement('article'); article.className = `message ${message.role === 'user' ? 'user' : 'assistant'}`;
  const role = document.createElement('div'); role.className = 'message-role'; role.textContent = message.role === 'user' ? 'VOUS' : 'TRINITY · DESIGN';
  const content = document.createElement('div'); content.className = 'message-text'; renderMessageText(content, message.text || '');
  article.append(role, content);
  for (const image of message.images || []) {
    const figure = document.createElement('figure'); figure.className = 'image-result';
    const img = document.createElement('img'); img.src = imageURL(image); img.alt = image.title || 'Image de la conversation'; img.loading = 'lazy';
    const actions = document.createElement('div'); actions.className = 'image-actions';
    const edit = document.createElement('button'); edit.type = 'button'; edit.dataset.retouch = ''; edit.textContent = 'Retoucher'; edit.addEventListener('click', () => useReference(image));
    const download = document.createElement('a'); download.href = imageURL(image); download.download = `osc-design-${image.id}`; download.textContent = 'Télécharger';
    const share=document.createElement('button');
    share.type='button';
    share.textContent='Partager';
    const cid=state.conversation;
    share.title='Copier le lien réservé aux membres de Design';
    share.onclick=()=>shareImage(image,cid,share);
    actions.append(edit, download, share); figure.append(img);
    if (image.source) {
      const source = new URL(image.source);
      if (['https://commons.wikimedia.org/wiki/File:', 'https://www.flickr.com/photos/', 'https://images.nasa.gov/details/'].some(prefix => source.href.startsWith(prefix))) {
        const caption = document.createElement('figcaption'); caption.className = 'image-credit';
        const link = document.createElement('a'); link.href = source.href; link.target = '_blank'; link.rel = 'noopener noreferrer'; link.textContent = image.title || 'Voir la source';
        caption.append(link, document.createElement('br'), document.createTextNode(image.credit || ''));
        figure.append(caption);
      }
    }
    figure.append(actions); article.append(figure);
  }
  $('messages').append(article); controls(); return article;
}
function messageActions(conversation) {
  document.querySelectorAll('.message-tools').forEach(element=>element.remove());
  const last=[...$('messages').querySelectorAll('.message.user')].at(-1);if(!last)return;
  const toolbar=document.createElement('div');toolbar.className='message-tools';toolbar.setAttribute('aria-label','Actions de la conversation');
  function button(label,paths,action){
    const control=document.createElement('button');control.type='button';control.title=label;control.setAttribute('aria-label',label);
    const icon=document.createElementNS('http://www.w3.org/2000/svg','svg');icon.setAttribute('viewBox','0 0 24 24');icon.setAttribute('aria-hidden','true');
    for(const d of paths){const path=document.createElementNS('http://www.w3.org/2000/svg','path');path.setAttribute('d',d);icon.append(path);}
    control.append(icon);control.onclick=action;toolbar.append(control);return control;
  }
  const copy=button('Copier la conversation',['M9 9h11v12H9z','M5 15H3V3h12v2'],async()=>{
    try{
      const transcript=(conversation.messages||[]).map(message=>{
        const images=(message.images||[]).map(image=>image.source||new URL(imageURL(image),location.origin).href);
        return (message.role==='user'?'Vous':'TRINITY')+'\n'+(message.text||'')+(images.length?'\n'+images.join('\n'):'');
      }).join('\n\n');
      await navigator.clipboard.writeText((conversation.title||'Conversation')+'\n\n'+transcript);
      status.textContent='Conversation copiée';
    }catch{status.textContent='Copie impossible dans ce navigateur';}
  });
  const original=conversation.messages?.at(-2);const age=Date.now()-Date.parse(original?.created_at);
  if(original?.role==='user'&&conversation.messages.at(-1)?.role==='assistant'&&Number.isFinite(age)&&age>=0&&age<86400000){
    button('Modifier le dernier message',['M4 20l4-1L20 7l-4-4L4 15z','M13 6l4 4'],()=>{if(!state.busy)editLastMessage(conversation);});
  }
  const status=document.createElement('span');status.setAttribute('role','status');toolbar.append(status);last.after(toolbar);
}
function scrollBottom() {$('chat-scroll').scrollTop = $('chat-scroll').scrollHeight;}
async function openConversation(id) {
  if (state.busy) return;
  try {const conversation = await api(`/api/conversations/${encodeURIComponent(id)}`); selectConversation(conversation.id); $('complexity').value = [...(conversation.messages || [])].reverse().find(item => item.complexity)?.complexity || 'simple'; $('messages').replaceChildren(); $('welcome').hidden = !!conversation.messages?.length; const firstPrompt = conversation.messages?.find(message => message.role === 'user')?.text || ''; const title = conversation.title || 'Création'; const displayTitle = title.length === 80 && firstPrompt.length > 80 && firstPrompt.startsWith(title) ? firstPrompt : title; $('conversation-title').textContent = displayTitle; $('conversation-title').title = displayTitle; for (const message of conversation.messages || []) appendMessage(message); messageActions(conversation); removeReference(); $('chat-error').textContent = ''; setMenu(false); await history(); scrollBottom();}
  catch (error) {$('chat-error').textContent = error.message;}
}
function activeConversationItem() {
  return state.items.find(item=>item.id===state.conversation)||{id:state.conversation,title:$('conversation-title').textContent};
}
$('share-conversation').addEventListener('click',()=>{if(state.conversation&&!state.busy&&!organizing)shareConversation(activeConversationItem());});
$('rename-conversation').addEventListener('click',()=>{if(state.conversation&&!state.busy&&!organizing)conversationOptions(activeConversationItem(),true);});
$('delete-conversation').addEventListener('click',async()=>{
  if(!state.conversation||state.busy||organizing)return;
  const item=activeConversationItem();
  if(!confirm('Supprimer définitivement « '+item.title+' » et ses messages ?'))return;
  organizing=true;controls();
  try{await api('/api/conversations/delete',{conversation_id:item.id});if(state.conversation===item.id)$('new-chat').click();await history();}
  catch(error){$('chat-error').textContent=error.message;}
  finally{organizing=false;controls();}
});
$('logout').addEventListener('click', async () => {try {await api('/api/logout', {}); selectConversation(null); state.status = null; $('messages').replaceChildren(); $('conversations').replaceChildren(); $('prompt').value = ''; removeReference(); showLogin();} catch (error) {$('chat-error').textContent = error.message;}});
$('new-chat').addEventListener('click', () => {selectConversation(null); $('complexity').value = 'simple'; $('messages').replaceChildren(); $('welcome').hidden = false; $('conversation-title').textContent = 'Nouvelle conversation'; $('chat-error').textContent = ''; $('prompt').value = ''; removeReference(); setMenu(false); $('conversations').querySelectorAll('button').forEach(button => button.setAttribute('aria-current', 'false')); $('prompt').focus();});
document.querySelector('.brand').addEventListener('click', event => {
  if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  try {sessionStorage.removeItem('osc-active-conversation');} catch {}
});
$('menu-toggle').addEventListener('click', () => setMenu(!$('workspace').classList.contains('menu-open')));
$('remove-reference').addEventListener('click', removeReference);
const miniVariations = {};
function miniPrompt(kind) {
  const key = 'mini-variation-' + kind;
  let previous = miniVariations[kind];
  if (!previous) {
    try { previous = JSON.parse(sessionStorage.getItem(key)); } catch {}
    if (!Array.isArray(previous)) previous = [];
  }
  function pick(options, excluded) {
    const choices = options.filter(item => item !== excluded);
    return choices[Math.floor(Math.random() * choices.length)];
  }
  const model = pick(['Cooper R50', 'Cooper S R53', 'Clubman R55', 'Cooper S R56', 'Cabrio R57', 'Coupé R58', 'Roadster R59', 'Cooper F56'], previous[0]);
  const view = pick(['de profil', 'de trois quarts avant', 'de trois quarts arrière', 'de face en contre-plongée', 'en légère plongée latérale'], previous[1]);
  const car = 'une MINI ' + model + ' vue ' + view;
  const scene = pick(['sur un col alpin au lever du jour', 'dans une rue de Londres après la pluie', 'sur une corniche méditerranéenne à midi', 'dans un garage vintage éclairé par une verrière', 'à Tokyo sous les néons', 'sur une route forestière en automne', 'sur une piste enneigée au crépuscule'], previous[2]);
  const finish = pick(['vert anglais et jantes bronze', 'rouge vif et jantes blanches', 'bleu nuit et jantes argentées', 'ivoire et jantes anthracite', 'orange métallisé et jantes noires', 'gris perle et jantes cuivre'], previous[3]);
  const technique = pick(['au graphite sur papier ivoire', 'au feutre sur papier blanc', 'à l’encre et à l’aquarelle', 'à la craie blanche sur papier noir', 'au stylo bleu sur papier quadrillé'], previous[4]);
  miniVariations[kind] = [model, view, scene, finish, technique];
  try { sessionStorage.setItem(key, JSON.stringify(miniVariations[kind])); } catch {}
  if (kind === 'sketch') return 'Crée un croquis ' + technique + ' montrant ' + car + ', avec des annotations de proportions.';
  if (kind === 'custom') {
    const style = pick(['rallye historique', 'grand tourisme', 'sport mécanique', 'élégance britannique', 'street art']);
    return 'Crée une image réaliste d’' + car + ' personnalisée dans un style ' + style + ', carrosserie ' + finish + '. Accorde les bandes décoratives et les finitions à ce thème.';
  }
  return 'Crée une photographie réaliste d’' + car + ' ' + scene + ', carrosserie ' + finish + '.';
}

for (const button of document.querySelectorAll('[data-mini]')) button.addEventListener('click', () => {
  if (state.busy) return;
  $('prompt').value = miniPrompt(button.dataset.mini);
  controls();
  $('prompt').focus();
});
$('upload').addEventListener('change', async () => {
  const file = $('upload').files[0]; if (!file) return;
  const isImage=['image/png','image/jpeg','image/webp'].includes(file.type);
  if(file.size>33554432){$('chat-error').textContent='32 Mo maximum';return;}
  removeReference();
  state.busy = true; controls(); $('chat-error').textContent = ''; $('progress').hidden = false; $('progress').textContent = 'Lecture du fichier…';
  try {
    const ext=file.name.split('.').pop().toLowerCase();
    const kind=isImage?file.type:(/^[a-z0-9]{1,16}$/.test(ext)?ext:'txt');
    if(kind==='pdf') $('progress').textContent='Lecture du PDF et reconnaissance du texte des pages scannées…';
    const response=await fetch('/api/upload',{method:'POST',body:file,headers:{
      'Content-Type':'application/octet-stream','X-Requested-With':'OSC-Design','X-File-Type':kind
    }});
    const result=await response.json();
    if(!response.ok)throw Error(result.error||'Import impossible');
    if(isImage) useReference(result);
    else {
      state.document=result.text;
      $('reference-image').hidden=true;
      $('reference').querySelector('span').textContent=file.name+(new Blob([result.text]).size>96000?' · Analyse par extraits':'')+' · Texte transmis à l’IA à l’envoi';
      $('reference').hidden=false;
    }} catch (error) {$('chat-error').textContent = error.message;} finally {state.busy = false; $('progress').hidden = true; controls();}
});
$('composer').addEventListener('submit', async event => {
  event.preventDefault(); const message = $('prompt').value.trim(); if (!message || state.busy || $('send').disabled) return;
  state.busy = true; controls(); $('chat-error').textContent = ''; $('progress').hidden = false;
  const started = Date.now();
  const updateProgress = () => {$('progress').textContent = `TRINITY prépare votre réponse… ${Math.floor((Date.now() - started) / 1000)} s · Vous pouvez patienter ici`;}; updateProgress(); state.timer = setInterval(updateProgress, 1000);
  const pending = appendMessage({role: 'user', text: message}); scrollBottom();
  let completed = false;
  try {const result = await api('/api/chat', {conversation_id: state.conversation, message, mode: 'auto', reference_id: state.reference, document: state.document || "", quality: 'low', complexity: $('complexity').value}); selectConversation(result.conversation_id); appendMessage(result.message); completed = true; $('prompt').value = ''; removeReference(); scrollBottom();}

  catch (error) {pending.remove(); $('chat-error').textContent = `${error.message} Aucune nouvelle demande n’a été envoyée automatiquement. Consultez l’historique avant de réessayer.`; $('welcome').hidden = !!$('messages').children.length;}
  finally {clearInterval(state.timer); state.busy = false; $('progress').hidden = true; controls();}
  try {await refreshStatus(); await history(); if (completed) await openConversation(state.conversation);} catch (error) {$('chat-error').textContent = `L’actualisation de l’atelier a échoué : ${error.message}`;}
});
$('prompt').addEventListener('keydown', event => {if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {event.preventDefault(); $('composer').requestSubmit();}});
window.addEventListener('beforeunload', event => {if (state.busy) {event.preventDefault(); event.returnValue = '';}});
(async () => {try {if (await refreshStatus()) {await history(); await restoreConversation();}} catch (error) {$('boot-status').textContent = `Atelier indisponible : ${error.message}`;}})();
