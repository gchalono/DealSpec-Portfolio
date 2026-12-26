const {chromium}=require('playwright');const fs=require('fs');const S='/tmp/claude-0/s/607167090772/';
(async()=>{const b=await chromium.launch();const p=await (await b.newContext({viewport:{width:1280,height:850},deviceScaleFactor:2})).newPage();
const errs=[];p.on('pageerror',e=>errs.push(e.message));
await p.goto('http://127.0.0.1:8804/');await p.waitForFunction(()=>typeof report!=='undefined'&&report);
const docs={'spa--series-a':{role:'spa',format:'html',content:fs.readFileSync(S+'multi_spa.html','utf8')},'spa--seed':{role:'spa',format:'html',content:fs.readFileSync(S+'seed_spa.html','utf8')}};
const st=await p.evaluate(async d=>{const r=await fetch('/api/ingest',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode:'real',snapshot_id:report.snapshot_id,documents:d})});return r.status+' '+(await r.text()).slice(0,200)},docs);
console.log('ingest',st);await p.reload();await p.waitForFunction(()=>typeof report!=='undefined'&&report);
console.log('cands',await p.evaluate(()=>report.review_only_candidates.map(c=>[c.key,c.value,c.identity.holder||'',c.identity.security_class,c.identity.financing_round||''].join('|'))));
console.log('rounds',await p.evaluate(()=>JSON.stringify(DealSpecShell.rounds())));
await p.click('#nav [data-page="rounds"]');await p.waitForSelector('.shell-rounds');
await p.screenshot({path:S+'shots/v3/rounds-page.png',fullPage:true});
await p.click('#nav [data-page="packet-analysis"]');await p.waitForSelector('#shell-round-select');
const opts=await p.$$eval('#shell-round-select option',o=>o.map(x=>x.value+'='+x.textContent));console.log('round options',opts);
const show=async tag=>{console.log(tag,'buyers',await p.$$eval('.pr-buyer h3',x=>x.map(h=>h.textContent)));console.log(tag,'issues',await p.$$eval('#pr-overview .pr-issues li',x=>x.map(l=>l.textContent)));console.log(tag,'facts',await p.$$eval('#pr-overview .pr-facts > div',x=>x.map(l=>l.textContent.slice(0,90))));console.log(tag,'decisions',await p.locator('.schedule-decision').count());};
await show('A');
const other=opts.find(o=>/A-2/.test(o)).split('=')[0];
await p.selectOption('#shell-round-select',other);await p.waitForFunction(()=>document.querySelector('#pr-overview')?.textContent.includes('A-2'));
await show('A2');await p.screenshot({path:S+'shots/v3/round-switch-a2.png',fullPage:true});
const seed=opts.find(o=>/Seed/.test(o)).split('=')[0];
console.log('workspace detail',await p.textContent('#workspace-detail'),'| nav round',await p.textContent('.shell-nav-round'));

// investor switching
const sw=await p.locator('.pr-switch-btn').count();console.log('switch buttons',sw);
if(sw){await p.locator('.pr-switch-btn').nth(1).click();console.log('visible buyers after switch',await p.$$eval('.pr-buyer',x=>x.filter(e=>e.offsetParent!==null).map(e=>e.querySelector('h3').textContent)));}
await p.selectOption('#shell-round-select',seed);await p.waitForFunction(()=>document.querySelector('#pr-overview')?.textContent.includes('Seed'));await show('SEED');await p.screenshot({path:S+'shots/v3/round-switch-seed.png',fullPage:true});
// goto source from discrepancy
const g=p.locator('#pr-overview [data-pr-goto-source]').first();if(await g.count()){await g.click();await p.waitForTimeout(300);console.log('inspector',(await p.textContent('#original-source-evidence')).slice(0,160));}
// overview & review with seed selected
await p.click('#nav [data-page="review"]');await p.waitForSelector('.shell-review, .pr-help');console.log('review items',await p.$$eval('.shell-review li',x=>x.map(l=>l.textContent.slice(0,100))));
await p.screenshot({path:S+'shots/v3/review-seed.png',fullPage:true});
await p.click('#nav [data-page="rounds"]');await p.locator('button[data-round]').filter({hasText:'Select'}).first().click();
console.log('after select round',await p.textContent('.shell-nav-round'));
console.log('errors',errs);await b.close()})().catch(e=>{console.error(e);process.exit(1)});
