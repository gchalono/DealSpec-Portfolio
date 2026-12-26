const {chromium}=require('playwright');const S='/tmp/claude-0/s/607167090772/';
(async()=>{const b=await chromium.launch();const p=await (await b.newContext({viewport:{width:1280,height:850}})).newPage();
const errs=[];p.on('pageerror',e=>errs.push(e.message));const bad=[];p.on('response',r=>{if(r.status()>=400)bad.push(r.status()+' '+r.url())});
await p.goto('http://127.0.0.1:8810/');await p.waitForFunction(()=>typeof report!=='undefined'&&report);
console.log('nav',await p.$$eval('#nav .nav-item, #nav .nav-label',x=>x.map(e=>e.textContent.trim()).join(' | ')));
console.log('rights module',await p.evaluate(()=>JSON.stringify(window.DealSpecRights?.PAGES)));
for(const id of await p.$$eval('#nav .nav-item',x=>x.map(e=>e.dataset.page))){await p.click(`#nav [data-page="${id}"]`);await p.waitForTimeout(400);console.log(id,'| crumb',await p.textContent('#crumb'),'| h1',(await p.textContent('#content h1').catch(()=>'-'))?.trim().slice(0,60));}
await p.click('#nav [data-page="rights"]');await p.waitForTimeout(800);await p.screenshot({path:S+'shots/v3/integ-rights.png',fullPage:true});
console.log('errors',errs,'bad',bad);await b.close()})().catch(e=>{console.error(e);process.exit(1)});
