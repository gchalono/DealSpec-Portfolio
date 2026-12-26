const {chromium}=require('playwright');
(async()=>{const b=await chromium.launch();const p=await (await b.newContext({viewport:{width:1280,height:850},deviceScaleFactor:2})).newPage();const errs=[];p.on('pageerror',e=>errs.push(e.message));
await p.goto('http://127.0.0.1:8802/');await p.waitForSelector('.shell-company');
console.log('nav:',await p.$$eval('#nav .nav-label,#nav .nav-item',x=>x.map(e=>e.textContent.trim())));
console.log('h1:',await p.textContent('h1'));
await p.screenshot({path:'/tmp/claude-0/s/607167090772/shots/after-20-company-overview.png',fullPage:true});
for(const id of ['rounds','economics','review','rights']){await p.click(`#nav [data-page="${id}"]`);await p.waitForTimeout(200);console.log(id,'crumb=',await p.textContent('#crumb'),'h1=',await p.textContent('h1'));await p.screenshot({path:`/tmp/claude-0/s/607167090772/shots/after-2${['rounds','economics','review','rights'].indexOf(id)+1}-${id}.png`,fullPage:true});}
console.log('errors',errs);await b.close()})().catch(e=>{console.error(e);process.exit(1)});
