'use strict';
const $ = id => document.getElementById(id);
let token='', state=null, epoch=0;
const names={equity_financing:'Equity financing',carrying_value:'Accounting impairment',asset_upfront:'Upfront asset consideration',asset_contingent:'Contingent asset consideration',license_termination:'License termination',not_established:'Not established',not_retrieved:'Not retrieved',additional_evidence_required:'Additional evidence required',source_clause_candidate_review_only:'Source clause candidate — review only',historical_existence:'Historical existence',investor_possession:'Investor possession',current_eligibility:'Current eligibility',trigger_satisfaction:'Trigger satisfaction',procedural_compliance:'Procedural compliance',legal_enforceability:'Legal enforceability'};
const label=k=>names[k]||String(k).replaceAll('_',' ');
function el(tag,value){const t=document.createElement(tag);if(value!==undefined)t.textContent=String(value);return t}
function put(parent,tag,value){const t=el(tag,value);parent.append(t);return t}
function pairs(parent,items){const dl=put(parent,'dl');for(const [key,value] of items){put(dl,'dt',key);put(dl,'dd',value===null||value===undefined?'Not established':typeof value==='object'?JSON.stringify(value):value)}}
function list(parent,items){const ul=put(parent,'ul');for(const item of items)put(ul,'li',item)}
function refs(parent,ids){if(!ids.length){put(parent,'p','No mapped evidence — not established');return}
 const p=put(parent,'p');for(const id of ids){const b=put(p,'button','Evidence '+id);b.className='evidence-link';b.addEventListener('click',()=>showEvidence(id))}}
function showEvidence(id){
 const data=state?.evidence[id];if(!data)return;
 const panel=$('evidence-detail');panel.replaceChildren();
 put(panel,'h3','Reference '+id+' · '+label(data.lane));
 put(panel,'p',data.review_status);
 pairs(panel,[['Document identity',data.document_id??data.source],['Evidence annotation ID',data.evidence_id],['Accession',data.accession],['Exhibit',data.exhibit],['Packet SHA-256',data.packet_sha256],['Corpus commit',data.corpus_commit],['Source SHA-256',data.source_sha256??data.reading_aid_sha256],['Original SHA-256 (manifest only)',data.original_sha256_manifest],['Coordinate system',data.coordinate_kind],['Start (inclusive)',data.start],['End (exclusive)',data.end],['Span SHA-256',data.span_sha256],['Execution date (source metadata)',data.execution_date],['Filing date',data.filing_date]]);
 if(data.regions)put(panel,'pre',JSON.stringify(data.regions,null,2));
 if(data.quote!==undefined){put(panel,'h4','Authorized normalized reading-aid excerpt (not original rendering)');put(panel,'pre',data.quote)}
 else put(panel,'p','Source text not exposed by this report.');
 panel.focus();panel.scrollIntoView({block:'nearest'});
}
function showEvent(parent,e,eventId){
 const block=put(parent,'article');block.className='diligence-item';if(eventId)block.id=eventId;
 put(block,'h4',e.scope);pairs(block,[['Event category',label(e.kind)],['Period or event start',e.period_start],['Period or event end',e.period_end],['Recorded / filing date',e.recorded_date],['Reported USD',e.amount_usd],['Reported shares',e.shares]]);
 put(block,'p',e.qualification);refs(block,e.references);
 if(e.reconciliation){const c=e.reconciliation;put(block,'h4','Scheduled vs reported — numeric comparison only');
 pairs(block,[['Investor',c.investor],['Security class',c.security_class],['Scheduled shares',c.scheduled_shares],['Reported shares',c.reported_shares],['Share difference',c.share_delta],['Scheduled consideration (USD)',c.scheduled_consideration],['Reported consideration (USD)',c.reported_consideration],['Reported minus scheduled (USD)',c.reported_minus_scheduled],['Price assumption (USD)',c.price_assumption],['Price basis',c.price_basis],['Exact calculation',c.scheduled_shares+' × '+c.price_assumption+' = '+c.shares_times_price],['Calculated minus scheduled (USD)',c.calculated_minus_scheduled],['Contractual rounding',c.contractual_rounding],['Settlement',c.settlement]]);
 put(block,'p','Historical contract coordinates — quarantined annotations');refs(block,c.contract_references);put(block,'p','Disclosure references — byte checked');refs(block,c.disclosure_references)}
}
function render(s){
 if(s.assurance_eligible!==false||s.status!=='review_only')throw Error('Unexpected report status');
 state=s;$('transaction').textContent=s.title;$('identity').textContent=s.identity.actor+' · '+s.identity.role+' · Review only';
 $('summary').textContent=s.financial.timeline.length+' reported events · '+s.financial.groups.length+' distinct obligation groups · '+s.rights.rights.length+' historical rights questions · '+Object.keys(s.evidence).length+' unique references';
 const links=new Map();
 for(const [i,g] of s.financial.groups.entries()){
  const block=put($('groups'),'article');block.className='diligence-item';
  put(block,'h3',label(g.kind));pairs(block,[['Agreement (annotated)',g.agreement],['Provision (annotated)',g.provision],['Obligor',g.obligor],['Beneficiary',g.beneficiary],['Instrument',g.instrument],['Conditions',g.conditions],['Settlement',g.settlement],['Operative status',label(g.operative_status)]]);
  for(const [j,e] of g.events.entries()){const id='event-'+i+'-'+j;links.set(e.id,id);showEvent(block,e,id)}
  if(g.conditional_arithmetic){const a=g.conditional_arithmetic;put(block,'h4','Conditional cap arithmetic');pairs(block,[['Reported cap (USD)',a.reported_cap_usd],['Reported accrual (USD)',a.reported_accrual_usd],['Exact difference (USD)',a.reported_cap_usd+' − '+a.reported_accrual_usd+' = '+a.cap_minus_one_reported_accrual_usd],['Expiration annotation',a.expiration_annotation],['Actual remaining liability',label(a.remaining_actual_liability)]]);
   put(block,'p',a.qualification);put(block,'p',a.basis);refs(block,[a.cap_reference,...a.accrual_references])}
  const gaps=put(block,'ul');for(const q of g.missing_evidence)put(gaps,'li',label(q.state)+': '+q.question+' — '+q.required_evidence);
  put($('questions'),'h3',label(g.kind));list($('questions'),g.missing_evidence.map(q=>label(q.state)+': '+q.question+' — '+q.required_evidence));
 }
 const chronology=s.financial.timeline.map(e=>({date:e.period_end,event:e}));
 const rightsSources=new Map();
 for(const [i,r] of s.rights.rights.entries())for(const id of r.references){
  const e=s.evidence[id],key=JSON.stringify([e.source,e.reading_aid_sha256,e.execution_date,e.filing_date,e.packet_sha256]);
  if(!rightsSources.has(key))rightsSources.set(key,{date:e.execution_date,source:e,rights:new Map()});
  rightsSources.get(key).rights.set(i,r.kind);
 }
 chronology.push(...rightsSources.values());
 chronology.sort((a,b)=>a.date.localeCompare(b.date));
 for(const entry of chronology){
  if(entry.event){const e=entry.event;showEvent($('events'),e);const link=put($('events'),'a','Inspect related obligation');link.href='#'+links.get(e.id)}
  else{const block=put($('events'),'article');block.className='diligence-item';put(block,'h4','Historical clause source · '+entry.source.exhibit);pairs(block,[['Execution date (source metadata)',entry.date],['Filing date',entry.source.filing_date],['Accession',entry.source.accession]]);
   for(const [i,kind] of entry.rights){const link=put(put(block,'p'),'a','Inspect '+label(kind)+' candidate');link.href='#right-'+i}}
 }
 for(const [i,r] of s.rights.rights.entries()){const block=put($('right-rows'),'article');block.id='right-'+i;block.className='diligence-item';put(block,'h3',label(r.kind));put(block,'p',r.description);put(block,'p',r.investor);pairs(block,Object.entries(r.dimensions).map(([k,v])=>[label(k),label(v)]));put(block,'h4','Conditions / exceptions (annotated)');list(block,r.conditions);put(block,'h4','Missing evidence');list(block,r.missing_evidence);refs(block,r.references)}
 put($('coverage'),'p',s.coverage.assessment+'. '+s.coverage.limitation);list($('coverage'),s.coverage.permitted_negative_states.map(label));
 pairs($('versions'),[['Dossier configuration SHA-256',s.config_sha256],...Object.entries(s.packet_sha256).map(([k,v])=>[label(k)+' packet SHA-256',v]),['Rights corpus commit',s.rights.corpus_commit]]);
 list($('versions'),[...s.limitations,...s.financial.limitations,...s.rights.limitations]);
 $('workspace').hidden=false;
}
function clear(){state=null;$('workspace').hidden=true;for(const id of ['transaction','identity','summary','groups','events','right-rows','evidence-detail','questions','coverage','versions'])$(id).replaceChildren()}
function wipe(){epoch++;token='';$('credential').value='';clear()}
async function fetchReport(){const current=epoch;const response=await fetch('/api/state',{headers:{Authorization:'Bearer '+token},cache:'no-store'});if(current!==epoch)throw Error('Session changed');if(response.status===403){wipe();$('status').textContent='Access denied';throw Error('Access denied')}
 const report=await response.json();if(current!==epoch)throw Error('Session changed');if(!response.ok)throw Error(report.error||'Report unavailable');return report}
async function refresh(){const own=++epoch;clear();try{const report=await fetchReport();if(own!==epoch)return null;render(report);$('status').textContent='Inputs revalidated — review only';return report}catch(e){if(own===epoch){clear();$('status').textContent=e.message}return null}}
$('login').addEventListener('click',()=>{const v=$('credential').value;wipe();token=v;refresh()});
$('logout').addEventListener('click',()=>{wipe();$('status').textContent='Session cleared'});
$('refresh').addEventListener('click',refresh);
$('export').addEventListener('click',async()=>{const report=await refresh();if(!report||state!==report)return;const blob=new Blob([JSON.stringify(report,null,2)],{type:'application/json'});const url=URL.createObjectURL(blob);const a=el('a');a.href=url;a.download='dealspec-private-review-only.json';a.click();URL.revokeObjectURL(url)});
window.addEventListener('pagehide',wipe);
