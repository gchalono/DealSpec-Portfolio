const {chromium}=require('playwright');
const OUT=process.env.OUT, BASE=process.env.BASE, MODE=process.env.MODE||'after';
const assert=(c,m)=>{if(!c)throw new Error('ASSERT: '+m)};
async function selectCandidate(page,row,key,value){
  const sel=`.schedule-term[data-row="${row}"][data-key="${key}"]`;
  const opts=await page.$$eval(sel+' option',os=>os.map(o=>[o.value,o.textContent]));
  const n=value.replace(/[,$]/g,'');const m=opts.find(([v,t])=>v&&t.replace(/[,$]/g,'').includes(n));
  assert(m,'no option '+key+' '+value+' '+JSON.stringify(opts));await page.selectOption(sel,m[0]);
}
async function scope(page,row,key,value){
  await page.fill(`.schedule-scope-value[data-row="${row}"][data-key="${key}"]`,value);
  await page.click(`button[data-scope-search="${row}|${key}"]`);
  await page.locator(`.schedule-scope-matches[data-row="${row}"][data-key="${key}"]`).filter({hasText:'Found'}).waitFor({timeout:5000});
  const ref=page.locator(`.schedule-scope-ref[data-row="${row}"][data-key="${key}"]`);
  const n=await ref.locator('option').count();assert(n>1,'no refs');await ref.selectOption({index:n-1});
  await page.fill(`.schedule-scope-rationale[data-row="${row}"][data-key="${key}"]`,'Fictional demo: selected the exact mapped source occurrence.');
}
(async()=>{
  const browser=await chromium.launch();
  const ctx=await browser.newContext({viewport:{width:1280,height:850},deviceScaleFactor:2});
  const page=await ctx.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));const bad=[];page.on('response',r=>{if(r.status()>=400)bad.push(r.status()+' '+r.request().method()+' '+r.url())});
  await page.goto(BASE+'/');await page.locator('#mode-label').filter({hasText:'Fictional source'}).waitFor();
  await page.click('#nav [data-page="packet-analysis"]');
  await page.locator('.schedule-decision').first().waitFor();
  assert(await page.locator('.schedule-decision').count()===5,'5 decisions');
  await page.screenshot({path:OUT+'/'+MODE+'-01-review-page-full.png',fullPage:true});
  if(MODE==='before'){await browser.close();console.log('before done');return}
  // Static assertions
  const h1=await page.textContent('h1');assert(h1.includes('Review Purchase Terms'),'h1 '+h1);
  for(const h of ['Transaction Overview','Buyer Purchase Details','Review & Corrections','Purchase Summary'])assert(await page.locator('h2',{hasText:h}).count()===1,'h2 '+h);
  const ths=await page.$$eval('.pr-review-table thead th',x=>x.map(t=>[t.textContent,getComputedStyle(t).fontWeight,getComputedStyle(t).textTransform]));
  console.log('review headings',JSON.stringify(ths));
  assert(ths.map(t=>t[0]).join('|')==='Term|Value|Source|Your Review','headings');assert(ths.every(t=>t[1]==='700'),'bold');
  const vals=await page.$$eval('.pr-review-table .pr-value',x=>x.map(v=>[v.textContent,getComputedStyle(v).fontFamily,getComputedStyle(v).fontWeight]));
  console.log('values',JSON.stringify(vals));
  assert(vals.map(v=>v[0]).join('|')==='$2.01 per share|10 shares|$20.00|5 shares|$10.00','value formats');
  assert(vals.every(v=>v[1].includes('Times New Roman')&&v[2]==='400'),'serif regular');
  const terms=await page.$$eval('.pr-review-table .pr-term',x=>x.map(t=>t.textContent));assert(terms.join('|')==='Price|Shares|Cash|Shares|Cash','terms '+terms);
  const opts=await page.$eval('.schedule-decision',s=>[...s.options].map(o=>o.value+'='+o.textContent));console.log('decision options',opts);
  assert(opts.join('|')==='=Select a decision|accepted=Approve|rejected=Reject|needs_more_information=Needs More Information','decision options');
  const text=await page.locator('#content').innerText();
  for(const bad of ['CONCLUSION','Conclusion','Scope hints','Decision required','REVIEW DECISION','candidate','Candidate','spa--demo','scope binding'])assert(!text.includes(bad),'visible engineering text: '+bad);
  assert(!/[0-9a-f]{64}/.test(text),'visible hash/id');
  assert(await page.locator('.schedule-correction-value').first().isHidden(),'correction hidden');
  assert(await page.locator('.schedule-assumptions').first().isVisible(),'assumptions visible');
  const buyer=await page.locator('.pr-buyer').innerText();console.log('buyer card:',buyer.replace(/\n/g,' | '));
  await page.locator('#pr-overview').screenshot({path:OUT+'/after-02-transaction-overview.png'});
  await page.locator('#pr-buyers').screenshot({path:OUT+'/after-03-buyer-purchase-details.png'});
  // Decision + inspector
  const first=page.locator('.schedule-decision').first();await first.selectOption('accepted');
  await page.locator('#original-source-evidence').filter({hasText:'Original source evidence'}).waitFor();
  assert(await page.getAttribute('#original-source-evidence','data-candidate-id')===await first.getAttribute('data-id'),'inspector follows');
  await page.locator('.schedule-decision').nth(2).selectOption('needs_more_information');
  await page.locator('.schedule-decision').nth(3).selectOption('rejected');
  console.log('progress:',await page.textContent('#pr-progress'));
  await page.locator('#pr-review').screenshot({path:OUT+'/after-04-review-and-corrections.png'});
  // Correction toggle reveals fields
  await page.click('label[for="pr-initial-cash-correct"]');
  assert(await page.locator('.schedule-correction-value[data-row="initial"][data-key="cash"]').isVisible(),'correction visible after toggle');
  await page.locator('#pr-closing-initial .pr-terms').screenshot({path:OUT+'/after-05-correction-revealed.png'});
  await page.click('label[for="pr-initial-cash-correct"]');
  // Empty run message
  await page.click('#run-provisional-schedule');
  const st1=await page.textContent('#provisional-schedule-status');console.log('empty run:',st1);assert(st1.includes('Calculation not saved')&&st1.includes('Select a Price value'),'empty msg');
  // NMI blocks calculation
  for(const [row,shares,cash] of [['initial','10','20'],['milestone','5','10']]){
    if(row==='milestone')await page.locator('.schedule-map details').nth(1).locator('summary').click();
    await selectCandidate(page,row,'price','2.01');await selectCandidate(page,row,'shares',shares);await selectCandidate(page,row,'cash',cash);
    for(const [k,v] of [['issuer','Example Co'],['investor','Demo Buyer, Inc.'],['security_class','Series A-2 Preferred Stock'],['financing_round','Series A-2'],['closing_tranche',row==='initial'?'Initial Closing':'Milestone Closing']])await scope(page,row,k,v);
    await page.fill(`.schedule-assumptions[data-key="${row}"]`,'Fictional scheduled arithmetic only; no completed transaction inferred.');
  }
  await page.locator('.schedule-decision').nth(1).selectOption('accepted');
  await page.click('#run-provisional-schedule');
  const st2=await page.textContent('#provisional-schedule-status');console.log('blocked run:',st2);assert(st2.includes('Needs More Information'),'nmi blocks');
  // Server-side refusal too (bypassing the UI check)
  const server=await page.evaluate(async()=>{const ids=[...document.querySelectorAll('.schedule-decision')].map(s=>s.dataset.id);const d={};ids.forEach(i=>d[i]='accepted');d[ids[2]]='needs_more_information';
    const r=await fetch('/api/provisional-schedule-analysis',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({snapshot_id:report.snapshot_id,candidate_decisions:d,rows:[{terms:{price:ids[0],shares:ids[1],cash:ids[2]},scope:{},assumptions:['x']}]})});return [r.status,await r.text()]});
  console.log('server direct NMI:',server);assert(server[0]>=400,'server refuses');
  for(const s of await page.locator('.schedule-decision').all())await s.selectOption('accepted');
  await page.locator('.schedule-decision').nth(4).selectOption('accepted');
  const resp=page.waitForResponse(r=>r.url().endsWith('/api/provisional-schedule-analysis')&&r.request().method()==='POST');
  await page.click('#run-provisional-schedule');const r=await resp;assert(r.ok(),await r.text());
  await page.locator('#provisional-schedule-result').filter({hasText:'not verified'}).waitFor();
  const res=await page.textContent('#provisional-schedule-result');console.log('result:',res.replace(/\s+/g,' ').slice(0,600));
  for(const t of ['10 shares × $2.01 per share','= $20.10','$20.00','+$0.10','5 shares × $2.01 per share','= $10.05','+$0.05','current provisional result'])assert(res.includes(t),'result has '+t);
  // decisions preserved after save
  assert(await page.locator('.schedule-decision').first().inputValue()==='accepted','decisions preserved');
  await page.locator('#pr-summary').screenshot({path:OUT+'/after-06-purchase-summary.png'});
  await page.screenshot({path:OUT+'/after-07-review-page-complete-full.png',fullPage:true});
  // report
  const [popup]=await Promise.all([page.waitForEvent('popup'),page.click('#provisional-schedule-report')]);
  await popup.waitForLoadState();assert((await popup.textContent('body')).includes('CURRENT PROVISIONAL RESULT'),'report');await popup.close();
  // session isolation
  const other=await (await browser.newContext({viewport:{width:390,height:844},deviceScaleFactor:3,isMobile:true,hasTouch:true})).newPage();
  await other.goto(BASE+'/');await other.locator('#mode-label').filter({hasText:'Fictional source'}).waitFor({state:'attached'});
  assert(await other.evaluate("fetch('/api/provisional-schedule-analysis').then(r=>r.status)")===404,'isolation');
  await other.click('#menu');await other.click('#nav [data-page="packet-analysis"]');await other.locator('h2',{hasText:'Transaction Overview'}).waitFor();
  const w=await other.evaluate('document.documentElement.scrollWidth');console.log('mobile scrollWidth',w);assert(w<=390,'mobile overflow '+w);
  await other.screenshot({path:OUT+'/after-08-mobile-review.png',fullPage:true});
  // historical after revision
  await page.click('#nav [data-page="overview"]');await page.click('#revise-demo-source');await page.click('#nav [data-page="packet-analysis"]');
  await page.locator('#provisional-schedule-result').filter({hasText:'Historical after source revision'}).waitFor({timeout:5000});
  assert((await page.locator('.schedule-decision').first().inputValue())==='','revised candidates not pre-approved');
  await page.locator('#pr-summary').screenshot({path:OUT+'/after-09-historical-after-revision.png'});
  console.log('HTTP >=400 responses:',bad);console.log('JS exceptions:',errors);assert(!errors.length,'no js errors');
  await browser.close();console.log('ALL CHECKS PASSED');
})().catch(e=>{console.error(e);process.exit(1)});
