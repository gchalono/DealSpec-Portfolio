'use strict';
const $=id=>document.getElementById(id);
let token='',state=null,epoch=0;
const text=(id,value)=>$(id).textContent=value;
function clearWorkspace(){state=null;$('workspace').hidden=true;
 for(const id of ['original','anchor','history','result','resultstatus','identity','eligibility','agreement'])text(id,'');
 for(const id of ['projection','mapping','reason','reviewids','withdrawid','withdrawreason'])$(id).value='';
 for(const id of ['confirm','withdrawconfirm'])$(id).checked=false;
 for(const id of ['document','section','results'])$(id).replaceChildren();
 for(const id of ['reference','approve','unresolved','calculate','withdraw','read'])$(id).disabled=true;}
function wipe(){epoch++;token='';$('credential').value='';clearWorkspace();}
async function api(path,body){
 const myEpoch=epoch;
 const response=await fetch(path,{method:body===undefined?'GET':'POST',headers:{Authorization:'Bearer '+token,...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)}),cache:'no-store'});
 if(myEpoch!==epoch)throw Error('Session changed');
 if(response.status===403){wipe();throw Error('Access denied or source locked');}
 const result=await response.json();
 if(myEpoch!==epoch)throw Error('Session changed');
 if(!response.ok)throw Error(result.error||'Request failed');
 return result;
}
function options(id,values){const prev=$(id).value;$(id).replaceChildren(...values.map(v=>{const x=document.createElement('option');x.value=v;x.textContent=v;return x}));if(values.includes(prev))$(id).value=prev;}
function section(){let d=state?.documents.find(x=>x.id===$('document').value);return d?.sections.find(x=>x.id===$('section').value);}
function showSection(){$('projection').value=section()?.text||'';text('anchor','')}
function showDoc(){const d=state?.documents.find(x=>x.id===$('document').value);text('original',d?d.raw_sha256+'\n'+d.original:'');options('section',d?d.sections.map(s=>s.id):[]);showSection()}
async function refresh(){
 epoch++;clearWorkspace();
 state=await api('/api/state');$('workspace').hidden=false;
 text('identity',state.identity.actor+' · '+state.identity.role+' · Packet '+state.packet_id+' · '+state.fingerprint);
 text('eligibility',state.source_view_eligible?'Synthetic source view eligible':'Source withdrawn or unavailable — historical records only');
 options('document',state.documents.map(d=>d.id));showDoc();options('results',state.result_ids.map(String));
 text('history',JSON.stringify({reviews:state.reviews,withdrawals:state.withdrawals},null,2));
 text('agreement',({source_unavailable:'Source unavailable; current assurance withdrawn.',two_reviews_required:'Two independent approvals required.',unresolved_or_inactive:'Unresolved or inactive approval.',distinct_reviewers_required:'Two distinct reviewers required.',mapping_disagreement:'Reviewers disagree on the contractual mapping.',matching_recorded_approvals_pending_replay:'Matching recorded approvals; exact replay remains required.'})[state.review_status]||'Review state unresolved.');
 const role=state.identity.role;
 for(const id of ['reference','approve','unresolved'])$(id).disabled=role!=='operative_reviewer'||!state.source_view_eligible;
 $('calculate').disabled=role!=='analyst'||!state.source_view_eligible;$('withdraw').disabled=role!=='admin';$('read').disabled=state.result_ids.length===0;
 if(!state.source_view_eligible){$('mapping').value='';$('reason').value='';$('confirm').checked=false;}
 text('result','');text('resultstatus','Select a saved result to revalidate current status.');
}
function action(id,fn){$(id).addEventListener('click',async()=>{const b=$(id);b.disabled=true;try{await fn();text('status','Completed')}catch(e){text('status',e.message)}finally{if(id==='login'||id==='logout'||id==='refresh' )b.disabled=false;else if(id==='read')b.disabled=!state||state.result_ids.length===0;else if(state){const role=state.identity.role;b.disabled=id==='withdraw'?role!=='admin':id==='calculate'?role!=='analyst'||!state.source_view_eligible:role!=='operative_reviewer'||!state.source_view_eligible;}}})}
action('login',async()=>{const v=$('credential').value;wipe();token=v;await refresh()});
action('logout',async()=>wipe());action('refresh',refresh);
$('document').addEventListener('change',showDoc);$('section').addEventListener('change',showSection);
action('reference',async()=>{const box=$('projection'),s=section();if(!s)throw Error('No eligible section');
 // Browser selection indices are UTF-16; the server uses Unicode codepoints.
 const a=Array.from(box.value.slice(0,box.selectionStart)).length,b=Array.from(box.value.slice(0,box.selectionEnd)).length;
 const ref=await api('/api/reference',{document_id:$('document').value,section_id:s.id,start:a,end:b});if(ref.quote!==box.value.slice(box.selectionStart,box.selectionEnd))throw Error('Selection changed or does not map exactly');text('anchor',JSON.stringify(ref,null,2))});
async function review(decision){
 const confirm=$('confirm').checked;$('confirm').checked=false;
 await api('/api/review',{decision,mapping:decision==='approve'?JSON.parse($('mapping').value):null,reason:$('reason').value,expected_previous:state.reviews[0]?.id??null,confirm});await refresh();
}
action('approve',()=>review('approve'));action('unresolved',()=>review('unresolved'));
action('calculate',async()=>{const ids=$('reviewids').value.split(',').map(x=>Number(x.trim()));await api('/api/calculate',{review_ids:ids});await refresh()});
action('read',async()=>{text('result','');text('resultstatus','Checking current dependencies…');const r=await api('/api/result/'+$('results').value);
 text('resultstatus',r.current?'Current at check — conditional scheduled arithmetic':'Historical only — '+r.invalidity_reason);text('result',JSON.stringify(r,null,2))});
action('withdraw',async()=>{const confirm=$('withdrawconfirm').checked;$('withdrawconfirm').checked=false;await api('/api/withdraw',{review_id:Number($('withdrawid').value),reason:$('withdrawreason').value,confirm});await refresh()});
window.addEventListener('pagehide',wipe);
