'use strict';
const assert = require('assert');
const puppeteer = require('/srv/trinity-pdf/node_modules/puppeteer-core');
(async () => {
 const browser = await puppeteer.launch({executablePath:'/usr/bin/chromium',headless:true,args:['--no-sandbox','--disable-dev-shm-usage']});
 try {
  const page = await browser.newPage(); const errors = []; const apiCalls = []; let setupMode = true; let designAuthenticated = false;
  page.on('pageerror', error => errors.push(String(error)));
  await page.setRequestInterception(true);
  const conversation = {id:'a'.repeat(32),title:'Étude de design',messages:[
   {role:'user',text:'Propose une direction pour cet objet'},
   {role:'assistant',provider:'openrouter',text:'# Direction artistique\n\nUne identité **sobre et précise**\n\n- Noir profond\n- Accent orange\n\n| Élément | Proposition | Intention |\n| --- | --- | --- |\n| Matière | Métal brossé | Une finition durable |\n| Lumière | Douce et latérale | Souligner les volumes |\n\n<img src=x onerror=alert(1)> reste du texte'}]};
  page.on('request', request => {
   const url = new URL(request.url());
   if (!url.pathname.startsWith('/api/')) return request.continue();
   apiCalls.push({path:url.pathname,method:request.method()});
   let result;
   if (url.pathname === '/api/status') result = {authenticated:designAuthenticated,enabled:true,openai_enabled:false,free_chat_enabled:true,reason:'Crédit offert à vérifier — chat gratuit disponible, images en attente',budget:{limit_usd:0,remaining_usd:0,reserved_usd:0},models:{}};
   else if (url.pathname === '/api/conversations') result = [{id:conversation.id,title:conversation.title}];
   else if (url.pathname === '/api/conversations/'+conversation.id) result = conversation;
   else if (url.pathname === '/api/auth/session') result = {authenticated:false};
   else if (url.pathname === '/api/auth/login' && request.method() === 'POST') result = {challenge_token:'browser-fixture-only',setup_required:setupMode,delivery:'email',masked_email:'t***@example.invalid'};
   else if (url.pathname === '/api/auth/verify' && request.method() === 'POST') {
    const body = JSON.parse(request.postData()); assert.equal(body.code,'123456');
    if (setupMode) assert.equal(body.new_password,'Fixture-password-only-123');
    result = {ok:true};
   }
   else return request.respond({status:403,contentType:'application/json',body:JSON.stringify({error:'Test navigateur : action réelle interdite'})});
   return request.respond({status:200,contentType:'application/json',body:JSON.stringify(result)});
  });
  await page.setViewport({width:1440,height:1000,deviceScaleFactor:1});
  await page.goto('https://design.oscrown.fr/',{waitUntil:'networkidle0'});
  await page.waitForSelector('#credentials-panel:not([hidden])');
  assert.equal(page.url(),'https://accounts.oscrown.fr/?app=design');
  assert.equal(await page.$eval('.brand img',element=>element.getAttribute('src')),'/logo-white.svg');
  assert.equal(await page.$eval('link[rel=icon]',element=>element.getAttribute('href')),'/favicon.svg');
  assert.equal(await page.$('#login-view'),null);
  const hero = await page.$eval('.login-hero',element=>({width:element.getBoundingClientRect().width,height:element.getBoundingClientRect().height,mask:getComputedStyle(element).maskImage}));
  assert(hero.width > 0 && hero.height > 0); assert(hero.mask.includes('login-hero.png'));
  await page.screenshot({path:'/out/design-redirect-accounts-desktop.png',fullPage:true});
  await page.setViewport({width:390,height:844,deviceScaleFactor:1});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await page.screenshot({path:'/out/design-redirect-accounts-mobile.png',fullPage:true});
  console.log('Unauthenticated Design redirects to Accounts with MINI',hero);
  designAuthenticated = true;
  await page.setViewport({width:1440,height:1000,deviceScaleFactor:1});
  await page.goto('https://design.oscrown.fr/',{waitUntil:'networkidle0'});
  await page.waitForSelector('#workspace:not([hidden])'); await page.waitForSelector('#conversations button'); await page.click('#conversations button');
  await page.waitForSelector('.message-text table');
  const desktop = await page.evaluate(() => ({overflow:document.documentElement.scrollWidth>innerWidth,main:getComputedStyle(document.querySelector('.main')).backgroundColor,sidebar:getComputedStyle(document.querySelector('.sidebar')).backgroundColor,brand:document.querySelector('.brand').textContent,budget:document.querySelector('#budget-value').textContent,imageDisabled:document.querySelector('#mode option[value=image]').disabled,injected:!!document.querySelector('.message-text img'),favicon:document.querySelector('link[rel=icon]')?.getAttribute('href')}));
  assert.equal(desktop.main,'rgb(255, 255, 255)'); assert.equal(desktop.sidebar,'rgb(19, 19, 19)'); assert.equal(desktop.brand,'OSC | DESIGN'); assert.equal(desktop.budget,'À vérifier'); assert.equal(desktop.favicon,'/favicon.svg'); assert(desktop.imageDisabled); assert(!desktop.overflow); assert(!desktop.injected);
  await page.screenshot({path:'/out/desktop.png',fullPage:true}); console.log('desktop',desktop);
  await page.setViewport({width:390,height:844,deviceScaleFactor:1});
  const mobile = await page.evaluate(() => ({overflow:document.documentElement.scrollWidth>innerWidth,sendVisible:!!document.querySelector('#send').getBoundingClientRect().width,tableScroll:document.querySelector('.message-table-wrap').scrollWidth>document.querySelector('.message-table-wrap').clientWidth}));
  assert(!mobile.overflow); assert(mobile.sendVisible); assert(mobile.tableScroll);
  await page.screenshot({path:'/out/mobile.png',fullPage:true}); console.log('mobile',mobile);
  await page.click('#menu-toggle'); await page.screenshot({path:'/out/mobile-menu.png',fullPage:true});
  assert.equal(await page.$eval('#sidebar',element=>getComputedStyle(element).backgroundColor),'rgb(19, 19, 19)');
  await page.setViewport({width:1440,height:1000,deviceScaleFactor:1});
  await page.goto('https://accounts.oscrown.fr/?app=design',{waitUntil:'networkidle0'});
  await page.waitForSelector('#credentials-panel:not([hidden])'); await page.screenshot({path:'/out/login-desktop.png',fullPage:true});
  await page.setViewport({width:390,height:844,deviceScaleFactor:1}); await page.screenshot({path:'/out/login-mobile.png',fullPage:true});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  for (const firstAccess of [true,false]) {
   setupMode = firstAccess;
   await page.goto('https://accounts.oscrown.fr/?app=design',{waitUntil:'networkidle0'});
   await page.waitForSelector('#credentials-panel:not([hidden])');
   await page.type('#email','test@example.invalid'); await page.type('#password','fixture-not-a-real-password');
   await page.$eval('#credentials-form',form=>form.requestSubmit());
   await page.waitForSelector('#verification-panel:not([hidden])');
   assert.equal(await page.$eval('#setup-fields',element=>!element.hidden),firstAccess);
   assert((await page.$eval('#verification-intro',element=>element.textContent)).includes('t***@example.invalid'));
   assert.equal(await page.$('#qr-code'),null); assert.equal(await page.$('#recovery-panel'),null);
   if (firstAccess) {await page.type('#new-password','Fixture-password-only-123'); await page.type('#confirm-password','Fixture-password-only-123');}
   await page.type('#verification-code','123456');
   await page.screenshot({path:firstAccess ? '/out/login-email-setup.png' : '/out/login-email-code.png',fullPage:true});
   await Promise.all([page.waitForNavigation({waitUntil:'networkidle0'}),page.$eval('#verification-form',form=>form.requestSubmit())]);
   assert.equal(page.url(),'https://design.oscrown.fr/');
  }
  assert.equal(apiCalls.filter(call=>call.method === 'POST').length,4);
  assert.deepEqual(errors,[]); console.log('PASS: mocked API only; fictitious credentials; intercepted POSTs only; no real mail or provider calls',apiCalls);
 } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
