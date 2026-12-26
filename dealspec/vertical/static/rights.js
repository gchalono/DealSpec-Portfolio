'use strict';
/*
 * DealSpec — Investor Rights presentation (Claude 4 workstream).
 *
 * This module renders structured rights findings supplied on the report as
 * `report.rights_analysis` (schema `dealspec.rights_analysis.v1`, produced by the
 * rights analysis workstream). It performs no legal extraction of its own:
 * every statement it shows is text supplied by a finding, and every finding must
 * carry evidence that resolves to a section of a document in the current packet.
 * Findings, conditions or statements whose evidence does not resolve are left out
 * of the dashboard and the narrative and are counted as "not traceable".
 */
(function(){
  // Rights findings contract owned by the legal-rights analysis workstream (Claude 3).
  const SCHEMA='dealspec-legal-rights-0.1';
  const ENDPOINT='/api/legal-rights';
  const PAGES=[['rights','Investor Rights'],['rights-compare','Rights Comparison']];
  // The analysis uses ten categories; the interface groups them into five reader-facing sections.
  const CATEGORY_GROUP={liquidation_preference:'economic',anti_dilution:'economic',board_governance:'governance',protective_provisions:'governance',information_inspection:'information',pro_rata:'information',transfer_rofr_cosale:'transfer_exit',drag_along:'transfer_exit',registration:'transfer_exit',side_letter_mfn:'side_letter'};
  const CATEGORY_TITLE={liquidation_preference:'Liquidation preference',anti_dilution:'Anti-dilution protection',board_governance:'Board and voting arrangements',protective_provisions:'Investor consent to major company actions',information_inspection:'Information and inspection rights',pro_rata:'Right to join future financings',transfer_rofr_cosale:'Transfer restrictions',drag_along:'Drag-along obligation',registration:'Registration rights',side_letter_mfn:'Side-letter protection'};
  // Plain-language titles for analysis subtypes. Unknown subtypes fall back to the category title.
  const SUBTYPE_TITLE={rofr:'Right of first refusal',rofo:'Right of first offer',co_sale:'Co-sale (tag-along) right',board_designation:'Board designation right',board_observer:'Board observer seat',voting_agreement:'Agreement on how shares are voted',protective_provisions:'Investor consent to major company actions',information_rights:'Financial information rights',financial_statements:'Financial statements',inspection:'Inspection right',management_rights:'Management rights letter',pro_rata:'Right to join future financings',preemptive:'Right to join future financings',demand_registration:'Demand registration right',piggyback_registration:'Piggyback registration right',s3_registration:'Short-form (Form S-3) registration right',form_s3_registration:'Short-form (Form S-3) registration right',broad_based_weighted_average:'Broad-based weighted-average anti-dilution',full_ratchet:'Full-ratchet anti-dilution',non_participating:'Non-participating liquidation preference',participating:'Participating liquidation preference',mfn:'Most-favoured-nation election',most_favored_nation:'Most-favoured-nation election',drag_along:'Drag-along obligation'};
  const CATEGORIES=[
    ['economic','Economic protections','How investors are protected on price, payout and dilution.'],
    ['governance','Governance and voting','Board seats, voting arrangements and decisions that need investor consent.'],
    ['information','Information and participation','Financial reporting, inspection and the right to join future financings.'],
    ['transfer_exit','Transfer and exit','Restrictions on selling shares and rights in a sale of the company.'],
    ['side_letter','Investor-specific side letters','Protections negotiated by individual investors outside the main agreements.']
  ];
  const STATUS={
    supported:['Established','ok'],
    conditional:['Conditional','warn'],
    disputed:['Sources conflict','block'],
    insufficient_evidence:['Needs more evidence','warn'],
    superseded:['Superseded','neutral'],
    ambiguous:['Ambiguous','warn']
  };
  const ANALYSIS_STATUS={supported:'supported',ambiguous:'ambiguous',missing:'insufficient_evidence',conflicting:'disputed'};
  const REVIEW={unreviewed:['Unreviewed','neutral'],human_reviewed:['Reviewed','info'],review_stale:['Review out of date','warn']};
  const CONDITION_FROM={ownership_threshold:'threshold',approval:'condition',timing:'condition',other:'condition'};
  const CONDITION_KIND={condition:'Condition',exception:'Exception',threshold:'Threshold',termination:'Ends when'};
  const ISSUE_KIND={conflict:'Conflict between documents',uncertainty:'Uncertain',unresolved:'Unresolved',missing_document:'Document not supplied',side_letter_override:'Side letter changes a standard term',amendment:'Amendment',supplement:'Supplement',mfn_election_candidate:'Possible most-favoured-nation election',cross_reference:'Cross-reference'};
  const ROLE_NAME={charter:'Certificate of incorporation',spa:'Stock purchase agreement',ira:'Investors’ rights agreement',voting:'Voting agreement',rofr:'Right of first refusal and co-sale agreement',side:'Side letter',consent:'Stockholder consent',other:'Supporting document'};
  const EFFECT={establishes:'Establishes rights',modifies:'Modifies rights',references:'Refers to rights'};
  const DRAG_FIELDS=[
    ['initiators','Who can require a sale?'],
    ['approvals','Whose approval is required?'],
    ['bound_holders','Which stockholders must participate?'],
    ['covered_transactions','Which transactions are covered?'],
    ['holder_obligations','What must participating stockholders do?'],
    ['conditions_exceptions','Important conditions and exceptions'],
    ['supporting_provisions','Supporting contractual provisions']
  ];

  const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const norm=s=>String(s??'').replace(/\s+/g,' ').trim().toLowerCase();
  const arr=x=>Array.isArray(x)?x:[];
  const text=x=>typeof x==='string'&&x.trim()?x.trim():'';
  const plural=(n,one,many)=>n+' '+(n===1?one:(many||one+'s'));
  const listJoin=xs=>xs.length<=1?xs.join(''):xs.length===2?xs[0]+' and '+xs[1]:xs.slice(0,-1).join(', ')+' and '+xs[xs.length-1];
  const tagHtml=(label,kind)=>'<span class="tag '+kind+'">'+esc(label)+'</span>';

  /* ---------- Evidence resolution ---------- */
  function documentIndex(report){
    const docs=new Map();
    for(const d of arr(report?.documents))docs.set(d.id,{doc:d,sections:new Map(arr(d.sections).map(s=>[String(s.id),s]))});
    return docs;
  }
  /*
   * Evidence resolves in one of two ways:
   *  - section anchor: {document_id, section_id[, quote]} where the section exists
   *    in the packet and, when a quote is supplied, contains it;
   *  - projection interval: {document_id, start, end, quote} where the document's
   *    review projection text, sliced at [start, end), equals the quote.
   * Anything else is unresolvable and the item it supports is not shown.
   */
  function resolveEvidence(ev,docs){
    if(!ev||typeof ev!=='object')return null;
    const entry=docs.get(ev.document_id);if(!entry)return null;
    const start=Number.isInteger(ev.start)?ev.start:null,end=Number.isInteger(ev.end)?ev.end:null,quote=text(ev.quote)||null;
    // A finding cut from a different revision of the document is not traceable to the current packet.
    if(text(ev.raw_sha256)&&ev.raw_sha256!==entry.doc.raw_sha256)return null;
    const base={document_id:ev.document_id,start,end,quote,raw_sha256:text(ev.raw_sha256)||null,title:entry.doc.display_name||entry.doc.title||ev.document_id};
    if(ev.section_id!==undefined&&ev.section_id!==null&&String(ev.section_id)!==''){
      const section=entry.sections.get(String(ev.section_id));if(!section)return null;
      if(quote&&!norm(section.text).includes(norm(quote)))return null;
      return {...base,section_id:String(ev.section_id),label:'§ '+String(ev.section_id),excerpt:section.text};
    }
    const projection=typeof entry.doc.review_projection?.text==='string'?entry.doc.review_projection.text:typeof entry.doc.text==='string'?entry.doc.text:'';
    if(start===null||end===null||!quote||start<0||end<=start||end>projection.length)return null;
    if(norm(projection.slice(start,end))!==norm(quote))return null;
    return {...base,section_id:'',label:'passage '+start+'–'+end,excerpt:quote};
  }

  /* ---------- Loading ---------- */
  // Findings are fetched once per snapshot. A missing route (404) or a failed
  // request is reported as "pending": nothing is rendered in its place.
  const cache={snapshot:null,state:'idle',data:null};
  function load(report){
    const snap=report?.snapshot_id??null;
    if(cache.snapshot===snap&&cache.state!=='idle')return cache;
    cache.snapshot=snap;cache.state='loading';cache.data=null;
    fetch(ENDPOINT,{headers:{Accept:'application/json'}}).then(async r=>{
      if(cache.snapshot!==snap)return;
      if(r.status===404){cache.state='missing';return}
      if(!r.ok){cache.state='error';return}
      cache.data=await r.json();cache.state='done';
    }).catch(()=>{if(cache.snapshot===snap)cache.state='error'}).finally(()=>{
      if(cache.snapshot===snap&&typeof state!=='undefined'&&PAGES.some(p=>p[0]===state.page)&&typeof window.render==='function')window.render();
    });
    return cache;
  }

  /*
   * Presentation adapter for `dealspec-legal-rights-0.1`. Only items with at
   * least one resolvable evidence reference survive. Nothing is synthesised:
   * the model is a filtered projection of the supplied findings, and every
   * string shown comes from the findings or from fixed interface labels.
   */
  function model(report){
    const c=load(report);
    if(c.state==='loading')return {state:'loading',reason:'Loading rights findings for this packet…'};
    if(c.state==='missing'||c.state==='error')return {state:'pending',reason:'Structured rights findings for this packet have not been produced yet.'};
    return modelFrom(c.data,report);
  }
  function modelFrom(lr,report){
    if(!lr||typeof lr!=='object')return {state:'pending',reason:'Structured rights findings for this packet have not been produced yet.'};
    if(lr.schema!==SCHEMA)return {state:'unavailable',reason:'The rights findings use an unsupported format ('+(text(lr.schema)||'no schema')+'), so they are not shown.'};
    if(lr.snapshot_id&&report?.snapshot_id&&lr.snapshot_id!==report.snapshot_id)return {state:'unavailable',reason:'The rights findings were produced for a different revision of this packet, so they are not shown.'};
    if(lr.status!=='analysis_review_only')return {state:lr.status==='pending'?'pending':'unavailable',reason:text(lr.status_reason)||'Rights analysis is unavailable for this packet.'};
    const docs=documentIndex(report);let dropped=0;
    const evidenceOf=xs=>arr(xs).map(e=>resolveEvidence(e,docs)).filter(Boolean);
    const one=e=>e&&!Array.isArray(e)?[e]:arr(e);
    const itemText=i=>typeof i==='string'?'':text(i?.text)||text(i?.party)||text(i?.description)||text(i?.value)||text(i?.explanation);
    const traced=(items,map)=>arr(items).map(item=>{const evidence=evidenceOf(one(item?.evidence));const t=itemText(item);if(!t||!evidence.length){dropped++;return null}return map?map(item,t,evidence):{text:t,evidence}}).filter(Boolean);
    const investors=arr(lr.investors).filter(i=>text(i?.name)).map(i=>({investor_id:i.name,display_name:i.name,classes:[...new Set(arr(i.holdings).map(h=>text(h?.security_class)).filter(Boolean))],designations:[]}));
    const investorIds=new Set(investors.map(i=>i.investor_id));
    const matrix=new Map();
    for(const row of arr(lr.investor_matrix)){if(!investorIds.has(row?.investor)||!row.finding_id)continue;const evidence=evidenceOf(row.evidence);if(!matrix.has(row.finding_id))matrix.set(row.finding_id,new Map());matrix.get(row.finding_id).set(row.investor,{applicability:text(row.applicability)||'unknown',reason:text(row.reason),evidence})}
    const findings=arr(lr.findings);
    const byId=new Map(findings.map(f=>[f?.id,f]));
    const rights=findings.map(f=>{
      const group=CATEGORY_GROUP[f?.category];
      const evidence=evidenceOf(arr(f?.source_spans).concat(one(f?.operative_rule?.evidence)));
      if(!f||!group||!evidence.length){dropped++;return null}
      const beneficiaries=traced(f.beneficiaries,(b,t,ev)=>({party:t,kind:text(b.kind),evidence:ev}));
      const rows=matrix.get(f.id)||new Map();
      const matrixIds=[...rows.entries()].filter(([,v])=>v.applicability==='applies'||v.applicability==='conditional').map(([k])=>k);
      const namedIds=beneficiaries.filter(b=>b.kind==='named_investor'&&investorIds.has(b.party)).map(b=>b.party);
      const holderIds=[...new Set(rows.size?matrixIds:namedIds)];
      const rule=text(f.operative_rule?.text)&&evidenceOf(one(f.operative_rule?.evidence)).length?{text:text(f.operative_rule.text),evidence:evidenceOf(one(f.operative_rule.evidence))}:null;
      const conditions=[
        ...traced(f.conditions,(x,t,ev)=>({kind:CONDITION_FROM[x.kind]||'condition',text:t,evidence:ev})),
        ...arr(f.thresholds).map(x=>{const ev=evidenceOf(one(x?.evidence));const parts=[text(x?.approving_body),[text(String(x?.value??'')),text(x?.measure)].filter(Boolean).join(' '),text(x?.basis)?'('+text(x.basis)+')':''].filter(Boolean);if(!parts.length||!ev.length){dropped++;return null}return {kind:'threshold',text:parts.join(': ').replace(': (',' ('),evidence:ev}}).filter(Boolean),
        ...traced(f.exceptions,(x,t,ev)=>({kind:'exception',text:t,evidence:ev}))
      ];
      const status=f.level==='threshold_conditioned'&&f.status==='supported'?'conditional':ANALYSIS_STATUS[f.status]||'insufficient_evidence';
      const modifiedBy=arr(f.modified_by).map(mb=>{const other=byId.get(mb?.finding_id);if(!other)return null;const ev=evidenceOf(arr(other.source_spans).concat(one(other.operative_rule?.evidence)));if(!ev.length){dropped++;return null}const otherTitle=SUBTYPE_TITLE[other.subtype]||CATEGORY_TITLE[other.category]||'another provision';const relation=text(mb.relation).replaceAll('_',' ');const docTitle=docs.get(ev[0].document_id)?.doc.display_name||docs.get(ev[0].document_id)?.doc.title||ev[0].document_id;return {document_id:ev[0].document_id,otherId:String(other.id),otherTitle,relation,docTitle,text:otherTitle+' in '+docTitle+(relation?' ('+relation+')':''),evidence:ev}}).filter(Boolean);
      return {
        id:String(f.id??''),category:group,sourceCategory:f.category,type:text(f.subtype)||f.category,
        title:SUBTYPE_TITLE[f.subtype]||CATEGORY_TITLE[f.category],summary:text(f.summary),rule,
        status,level:text(f.level),holderIds,holderText:beneficiaries.map(b=>b.party).join('; '),beneficiaries,
        obligations:f.level==='company_obligation'&&rule?[rule]:[],conditions,modifiedBy,matrix:rows,evidence,
        review:REVIEW[f.review?.state]?f.review.state:'unreviewed',uncertainty:arr(f.uncertainty).map(text).filter(Boolean),
        fields:f.fields&&typeof f.fields==='object'?f.fields:null,governing:f.governing_document||null,
        advanced:{fingerprint:f.fingerprint,level:f.level,governing_document:f.governing_document,review:f.review,assurance_eligible:f.assurance_eligible}
      };
    }).filter(Boolean);
    const rightIds=new Set(rights.map(r=>r.id));
    const issues=[
      ...traced(arr(lr.interactions).map(i=>({...i,text:text(i?.explanation)})),(i,t,ev)=>({kind:ISSUE_KIND[i.kind]?i.kind:'unresolved',text:t,evidence:ev,related:[i.from_finding,i.to_finding].filter(Boolean).map(String),interaction:true})),
      // Finding-level uncertainty is shown with the evidence of the finding it qualifies.
      ...rights.flatMap(r=>r.uncertainty.map(u=>({kind:'uncertainty',text:u,evidence:r.evidence,related:[r.id]})))
    ];
    // Drag-along panel from the drag_along finding's structured fields.
    let drag=null;
    const dragRight=rights.find(r=>r.sourceCategory==='drag_along');
    const dragCoverage=arr(lr.coverage).find(c=>c?.category==='drag_along');
    if(dragRight){
      const fd=dragRight.fields?.drag_along||{};
      const fields={
        initiators:arr(fd.initiators).length?traced(fd.initiators):dragRight.beneficiaries.map(b=>({text:b.party,evidence:b.evidence})),
        approvals:traced(fd.triggering_approvals),
        bound_holders:arr(fd.bound_stockholders).length?traced(fd.bound_stockholders):traced(findings.find(f=>f.id===dragRight.id)?.bound_parties),
        covered_transactions:traced(fd.covered_transactions),
        holder_obligations:traced(fd.obligations),
        conditions_exceptions:[...traced(fd.conditions),...traced(fd.limitations),...traced(fd.exceptions)],
        supporting_provisions:dragRight.rule?[dragRight.rule]:[]
      };
      const out={};for(const [k] of DRAG_FIELDS)out[k]={status:fields[k].length?'supported':'insufficient_evidence',statements:fields[k]};
      drag={status:Object.values(out).some(f=>f.statements.length)?'supported':'insufficient_evidence',fields:out};
    }else if(dragCoverage&&dragCoverage.state==='missing')drag={status:'not_found',fields:{}};
    const docList=arr(lr.documents_considered).filter(d=>d?.read!==false&&docs.has(d?.document_id)).map(d=>({id:d.document_id,title:docs.get(d.document_id).doc.display_name||docs.get(d.document_id).doc.title||d.document_id,role:ROLE_NAME[d.role]?d.role:'other',effect:d.role==='side'?'modifies':rights.some(r=>r.evidence.some(e=>e.document_id===d.document_id))?'establishes':'references'}));
    return {state:'available',lr,fixture:lr.fixture===true,synthetic:true,investors,rights,issues,drag,documents:docList,dropped,limitations:arr(lr.limitations).map(text).filter(Boolean),rightIds};
  }

  /* ---------- Small renderers ---------- */
  const investorName=(m,id)=>m.investors.find(i=>i.investor_id===id)?.display_name||'';
  function holdersLine(m,r){
    if(r.holderText)return esc(r.holderText);
    if(r.holderIds.length)return esc(listJoin(r.holderIds.map(id=>investorName(m,id))));
    return '<span class="rx-muted">Holders not stated in the findings</span>';
  }
  // Inline View Source chips (no label); used inside cards, lists and the drag-along panel.
  function sourceButtons(evidence,limit=4){
    const html=citeChips(evidence,limit);
    return html.replace('<div class="rx-chips"><span class="rx-chips-label">Sources</span>','<span class="rx-chips inline">').replace(/<\/div>$/,'</span>');
  }
  // Compact citation chips for prose: first few inline, the rest behind a disclosure.
  function citeChips(evidence,show=3){
    const seen=new Set(),out=[];
    for(const e of evidence){const k=e.document_id+'|'+e.section_id+'|'+e.start;if(!seen.has(k)){seen.add(k);out.push(e)}}
    if(!out.length)return '';
    const chip=e=>'<button class="rx-chip rx-source" data-doc="'+esc(e.document_id)+'" data-sec="'+esc(e.section_id)+'"'+(e.start!==null?' data-start="'+e.start+'"':'')+(e.end!==null?' data-end="'+e.end+'"':'')+(e.raw_sha256?' data-raw="'+esc(e.raw_sha256)+'"':'')+(e.quote?' data-quote="'+esc(e.quote)+'"':'')+' aria-label="View source: '+esc(e.title)+', '+esc(e.label)+'">'+esc(shortTitle(e.title))+' '+esc(e.label)+'</button>';
    return '<div class="rx-chips"><span class="rx-chips-label">Sources</span>'+out.slice(0,show).map(chip).join('')+(out.length>show?'<details class="rx-chips-more"><summary>'+(out.length-show)+' more</summary>'+out.slice(show).map(chip).join('')+'</details>':'')+'</div>';
  }
  const shortTitle=t=>String(t).replace(/\s*\(design fixture\)\s*/i,'');
  // A right is conditional when the finding says so or carries a condition/threshold; exceptions or end dates alone do not make it conditional.
  const isConditional=r=>r.status==='conditional'||r.conditions.some(c=>c.kind==='condition'||c.kind==='threshold');
  const statusTag=s=>tagHtml(STATUS[s][0],STATUS[s][1]);
  function assurance(m){
    return '<div class="rx-assurance" role="note"><span class="rx-dot" aria-hidden="true"></span><p><strong>Provisional analysis'+(m&&m.synthetic===false?'':' of a fictional packet')+'.</strong> Rights are described from the supplied documents only. This is not legal advice and does not establish that any agreement was signed, is in effect, or is enforceable. Items without traceable source evidence are left out.</p></div>'+
      (m?.limitations?.length?'<details class="rx-limits"><summary>Analysis limitations ('+m.limitations.length+')</summary><ul>'+m.limitations.map(l=>'<li>'+esc(l)+'</li>').join('')+'</ul></details>':'')+
      (m?.fixture?'<div class="rx-fixture" role="alert"><strong>Design fixture</strong> — illustrative data used to build this interface. It is not an analysis of this packet.</div>':'');
  }
  function emptyState(m,title){
    const head=m.state==='loading'?'Loading rights findings':m.state==='pending'?'Rights analysis pending':m.state==='insufficient'?'Not enough evidence':'Rights analysis unavailable';
    return heading(title)+assurance(null)+'<section class="card pad rx-empty" data-rights-state="'+esc(m.state)+'"><h2>'+head+'</h2><p>'+esc(m.reason)+'</p><p class="rx-muted">DealSpec shows investor rights only when each one can be traced to a passage in the supplied documents. No rights, thresholds or parties are displayed in the meantime.</p><div class="actionrow"><button class="button secondary" data-page="documents">Review supporting documents</button><button class="button ghost" data-page="overview">Back to overview</button></div></section>';
  }
  function heading(title,extra=''){
    const sub=title==='Rights Comparison'?'How the rights in this financing differ from one investor to the next.':'What the financing gives investors, what the company must do in return, and where each right comes from.';
    return '<div class="page-heading"><div><div class="eyebrow">Investor rights</div><h1>'+esc(title)+'</h1><p class="subtitle">'+esc(sub)+'</p></div>'+extra+'</div>';
  }
  function tech(r){
    const rows=[['Finding reference',r.id||'—'],['Right type',r.type.replaceAll('_',' ')],['Analysis status',r.status.replaceAll('_',' ')]];
    const ev=r.evidence.map(e=>e.document_id+' '+e.label+(e.start!==null&&e.section_id?' ['+e.start+'–'+(e.end??'')+']':'')).join('; ');
    rows.push(['Evidence references',ev]);
    if(r.advanced)rows.push(['Additional detail',JSON.stringify(r.advanced)]);
    return '<details class="rx-tech"><summary>Technical details</summary><dl>'+rows.map(([k,v])=>'<dt>'+esc(k)+'</dt><dd>'+esc(v)+'</dd>').join('')+'</dl></details>';
  }
  function rightCard(m,r){
    const list=(title,items,kindLabel)=>items.length?'<div class="rx-block"><h4>'+title+'</h4><ul>'+items.map(i=>'<li>'+(kindLabel?'<span class="rx-kind">'+esc(CONDITION_KIND[i.kind])+'</span> ':'')+esc(i.text)+' <span class="rx-cite">'+sourceButtons(i.evidence,2)+'</span></li>').join('')+'</ul></div>':'';
    return '<article class="rx-right" data-right-category="'+esc(r.category)+'"><header><h3>'+esc(r.title)+'</h3><span class="rx-tags">'+statusTag(r.status)+tagHtml(REVIEW[r.review][0],REVIEW[r.review][1])+'</span></header>'+
      (r.summary?'<p class="rx-summary">'+esc(r.summary)+'</p>':'')+
      '<p class="rx-holders"><span>Who receives it</span> '+holdersLine(m,r)+'</p>'+
      '<details class="rx-more"'+(r.status==='conditional'?' open':'')+'><summary>'+moreLabel(r)+'</summary>'+
        (r.rule?'<div class="rx-block"><h4>Contract language</h4><blockquote class="rx-quote">'+esc(r.rule.text)+'</blockquote><span class="rx-cite">'+sourceButtons(r.rule.evidence,2)+'</span></div>':'')+
        list('What the company must do',r.obligations)+list('Conditions and exceptions',r.conditions,true)+
        (r.uncertainty.length?'<div class="rx-block"><h4>Gaps noted by the analysis</h4><ul>'+r.uncertainty.map(u=>'<li>'+esc(u)+'</li>').join('')+'</ul></div>':'')+
        (r.modifiedBy.length?'<div class="rx-block"><h4>Changed by another document</h4><ul>'+r.modifiedBy.map(x=>'<li>'+esc(x.text)+' <span class="rx-cite">'+sourceButtons(x.evidence,2)+'</span></li>').join('')+'</ul></div>':'')+
        tech(r)+
      '</details><div class="rx-sources">'+sourceButtons(r.evidence)+'</div></article>';
  }
  function moreLabel(r){
    const parts=[];
    if(r.obligations.length)parts.push(plural(r.obligations.length,'company obligation'));
    if(r.conditions.length)parts.push(plural(r.conditions.length,'condition or exception','conditions and exceptions'));
    if(r.modifiedBy.length)parts.push(plural(r.modifiedBy.length,'modification'));
    return parts.length?'Details · '+parts.join(' · '):'Details';
  }

  /* ---------- Drag-along ---------- */
  function dragSection(m){
    const d=m.drag;
    const intro='<div class="rx-section-head"><h2 id="rx-drag-along">Drag-along rights</h2><p>Whether a group of holders can require everyone else to join a sale of the company, and on what terms.</p></div>';
    if(!d)return '<section class="card rx-drag" aria-labelledby="rx-drag-along">'+intro+'<p class="rx-pad rx-muted">The rights findings do not cover drag-along rights for this packet yet.</p></section>';
    if(d.status==='not_found')return '<section class="card rx-drag" aria-labelledby="rx-drag-along">'+intro+'<p class="rx-pad">No drag-along provision was identified in the supplied documents. This reflects the documents supplied, not a conclusion that none exists.</p></section>';
    const fields=DRAG_FIELDS.map(([key,label])=>{
      const f=d.fields[key];
      const body=f.statements.length?'<ul>'+f.statements.map(s=>'<li><p>'+esc(s.text)+'</p><div class="rx-cite">'+sourceButtons(s.evidence,3)+'</div></li>').join('')+'</ul>'
        :f.status==='not_addressed'?'<p class="rx-muted">The supplied documents do not address this.</p>'
        :'<p class="rx-muted rx-insufficient">Not enough traceable evidence to answer this.</p>';
      return '<div class="rx-drag-field" data-drag-field="'+key+'"><h3>'+esc(label)+'</h3>'+body+'</div>';
    }).join('');
    return '<section class="card rx-drag" aria-labelledby="rx-drag-along">'+intro+(d.status==='insufficient_evidence'?'<p class="rx-pad rx-insufficient">A drag-along provision was referenced, but none of its terms could be traced to source text.</p>':'')+'<div class="rx-drag-grid">'+fields+'</div></section>';
  }

  /* ---------- Transaction Rights Summary (evidence-grounded templates) ---------- */
  /*
   * Each paragraph is assembled only from supplied finding text (titles, summaries,
   * holder descriptions, conditions, modifications, issues). Connective phrases are
   * fixed templates that add no facts. A paragraph whose inputs are absent is
   * omitted; its citations are the evidence of the findings it uses.
   */
  function narrative(m){
    const byCat=cat=>m.rights.filter(r=>r.category===cat);
    const cites=rs=>sourceButtons(rs.flatMap(r=>r.evidence),5);
    const sentence=s=>{s=s.trim();return s&&!/[.!?]$/.test(s)?s+'.':s};
    const lower=s=>s.charAt(0).toLowerCase()+s.slice(1);
    const paras=[];
    const add=(title,html,rs,extraEvidence=[])=>{if(html)paras.push('<div class="rx-para"><h3>'+esc(title)+'</h3><p>'+html+'</p>'+citeChips(rs.flatMap(r=>r.evidence).concat(extraEvidence))+'</div>')};
    // 1. Structure
    const present=CATEGORIES.filter(c=>byCat(c[0]).length);
    if(present.length){
      const parts=present.map(c=>lower(c[1])+' ('+byCat(c[0]).length+')');
      const est=m.documents.filter(d=>d.effect==='establishes').map(d=>esc(d.title));
      const mod=m.documents.filter(d=>d.effect==='modifies').map(d=>esc(d.title));
      add('How investor protections are structured','The supplied findings identify '+plural(m.rights.length,'investor right')+' across '+esc(listJoin(parts))+'.'+(est.length?' They are set out in '+listJoin(est)+'.':'')+(mod.length?' '+listJoin(mod)+(mod.length===1?' modifies':' modify')+' those terms for particular investors.':''),m.rights);
    }
    // 2. Governance
    const gov=byCat('governance');
    if(gov.length)add('Who exercises governance rights',gov.map(r=>'<strong>'+esc(r.title)+'.</strong> Exercised by '+(r.holderText||r.holderIds.length?holdersLine(m,r).replace(/\.$/,''):'holders the findings do not state')+'. '+esc(sentence(r.summary))).join(' '),gov);
    // 3. Differences between investors, grouped by identical holder sets
    if(m.investors.length>1){
      const order=m.investors.map(i=>i.investor_id);
      const partial=m.rights.filter(r=>r.holderIds.length&&r.holderIds.length<m.investors.length);
      const shared=m.rights.filter(r=>r.holderIds.length===m.investors.length);
      const unattributed=m.rights.filter(r=>!r.holderIds.length).length;
      const groups=new Map();
      for(const r of partial){const key=[...r.holderIds].sort((a,b)=>order.indexOf(a)-order.indexOf(b)).join('|');if(!groups.has(key))groups.set(key,[]);groups.get(key).push(r)}
      const sorted=[...groups.entries()].sort((a,b)=>b[0].split('|').length-a[0].split('|').length);
      const lines=sorted.map(([key,rs])=>{const ids=key.split('|');const who=listJoin(ids.map(id=>investorName(m,id)));return (ids.length===1?'Only '+esc(who)+' receives ':esc(who)+(ids.length===2?' both':' all')+' receive ')+esc(listJoin(rs.map(r=>lower(r.title))))+'.'});
      const baseOnly=m.investors.filter(i=>!partial.some(r=>r.holderIds.includes(i.investor_id)));
      if(shared.length&&baseOnly.length)lines.push(esc(listJoin(baseOnly.map(i=>i.display_name)))+(baseOnly.length===1?' receives':' receive')+' only the shared rights.');
      if(lines.length||shared.length)add('How investors differ',(shared.length?'All '+m.investors.length+' identified investors share '+plural(shared.length,'right')+' ('+esc(listJoin(shared.map(r=>lower(r.title))))+'). ':'')+(lines.length?lines.join(' '):'No right is limited to particular investors.')+(unattributed?' '+plural(unattributed,'further right is','further rights are')+' described by holder class rather than by named investor and '+(unattributed===1?'is':'are')+' not attributed here.':''),partial.length?partial:shared);
    }
    // 4. Economic and exit
    const econ=byCat('economic'),exit=byCat('transfer_exit');
    const eeSentences=econ.concat(exit).filter(r=>r.summary).map(r=>esc(sentence(r.summary)));
    const dragEv=m.drag?.status==='supported'?DRAG_FIELDS.flatMap(([k])=>m.drag.fields[k].statements.flatMap(s=>s.evidence)):[];
    const dragLine=m.drag?.status==='supported'&&m.drag.fields.initiators.statements.length?' Under the drag-along terms: '+esc(sentence(lower(m.drag.fields.initiators.statements[0].text))):'';
    if(eeSentences.length||dragLine)add('Principal economic and exit protections',eeSentences.join(' ')+dragLine,econ.concat(exit),dragEv);
    // 5. Side letters
    const side=byCat('side_letter'),mods=m.rights.filter(r=>r.modifiedBy.length);
    if(side.length||mods.length){
      const s1=side.map(r=>'<strong>'+esc(r.title)+'</strong> ('+holdersLine(m,r)+'): '+esc(sentence(r.summary||r.title))).join(' ');
      // Fixed template over supplied links: "<right> is affected by <other right> in <document> (<relation>)."
      const s2=mods.map(r=>r.modifiedBy.map(x=>'The '+esc(lower(r.title))+' is affected by the '+esc(lower(x.otherTitle))+' in '+esc(shortTitle(x.docTitle))+(x.relation?' (recorded relation: '+esc(x.relation)+')':'')+'.').join(' ')).join(' ');
      add('How side letters modify the standard agreements',(s1?s1+' ':'')+s2,side.concat(mods),mods.flatMap(r=>r.modifiedBy.flatMap(x=>x.evidence)));
    }
    // 6. Exceptions, uncertainties, unresolved
    const cond=m.rights.filter(r=>r.status==='conditional'||r.conditions.length);
    const weak=m.rights.filter(r=>r.status==='disputed'||r.status==='insufficient_evidence');
    const bits=[];
    if(cond.length)bits.push(cond.length+' of the '+plural(m.rights.length,'right')+' carry conditions, thresholds or exceptions; each is shown with its right below.');
    if(weak.length)bits.push(esc(listJoin(weak.map(r=>r.title)))+(weak.length===1?' is':' are')+' not fully supported by the sources and should be reviewed.');
    if(m.issues.length)bits.push('The sources leave '+plural(m.issues.length,'point','points')+' open.');
    for(const i of m.issues)bits.push('<em>'+esc(ISSUE_KIND[i.kind])+':</em> '+esc(sentence(i.text)));
    if(m.drag&&m.drag.status==='supported'){const gaps=DRAG_FIELDS.filter(([k])=>!m.drag.fields[k].statements.length).map(([,l])=>lower(l.replace(/\?$/,'')));if(gaps.length)bits.push('For the drag-along provision, the sources do not answer: '+esc(listJoin(gaps))+'.')}
    if(m.dropped)bits.push(plural(m.dropped,'supplied finding was','supplied findings were')+' left out because '+(m.dropped===1?'its':'their')+' source evidence could not be located in this packet.');
    if(bits.length)add('Exceptions, uncertainties and unresolved issues',bits.join(' '),cond.concat(weak),m.issues.flatMap(i=>i.evidence));
    if(!paras.length)return '<section class="card rx-narrative" aria-labelledby="rx-summary-title"><div class="rx-section-head"><h2 id="rx-summary-title">Transaction Rights Summary</h2></div><p class="rx-pad rx-insufficient">No traceable rights findings are available to summarise.</p></section>';
    return '<section class="card rx-narrative" aria-labelledby="rx-summary-title"><div class="rx-section-head"><div><h2 id="rx-summary-title">Transaction Rights Summary</h2><p>A short explanation for someone reviewing this financing. Each paragraph is assembled from the structured findings below and links to its sources.</p></div>'+tagHtml('Provisional','warn')+'</div><div class="rx-paras">'+paras.join('')+'</div></section>';
  }

  /* ---------- Pages ---------- */
  function overviewPage(report){
    const m=model(report);
    if(m.state!=='available')return emptyState(m,'Investor Rights');
    const byCat=cat=>m.rights.filter(r=>r.category===cat);
    const jump=[['rx-summary-title','Summary'],...CATEGORIES.filter(c=>byCat(c[0]).length).map(c=>['rx-cat-'+c[0],c[1]]),['rx-drag-along','Drag-along'],...(m.issues.length?[['rx-issues','Open questions']]:[]),['rx-docs','Documents']];
    const tiles='<div class="rx-tiles">'+CATEGORIES.map(([id,title,blurb])=>{const rs=byCat(id);const holders=new Set(rs.flatMap(r=>r.holderIds));return '<button class="rx-tile" data-rx-jump="rx-cat-'+id+'"'+(rs.length?'':' disabled')+'><span class="rx-tile-count">'+rs.length+'</span><span class="rx-tile-title">'+esc(title)+'</span><span class="rx-tile-sub">'+(rs.length?(holders.size?plural(holders.size,'investor')+' named':'By holder class'):'None identified')+'</span></button>'}).join('')+'</div>';
    const sections=CATEGORIES.filter(c=>byCat(c[0]).length).map(([id,title,blurb])=>'<section class="rx-category" aria-labelledby="rx-cat-'+id+'"><div class="rx-section-head plain"><h2 id="rx-cat-'+id+'" tabindex="-1">'+esc(title)+'</h2><p>'+esc(blurb)+'</p></div><div class="rx-rights">'+byCat(id).map(r=>rightCard(m,r)).join('')+'</div></section>').join('');
    const issues=m.issues.length?'<section class="card rx-issues" aria-labelledby="rx-issues"><div class="rx-section-head"><h2 id="rx-issues" tabindex="-1">Open questions</h2><p>Points the sources leave unresolved or in tension. They are not resolved by this analysis.</p></div><ul>'+m.issues.map(i=>'<li><span class="rx-kind">'+esc(ISSUE_KIND[i.kind])+'</span><p>'+esc(i.text)+'</p><div class="rx-cite">'+sourceButtons(i.evidence,3)+'</div></li>').join('')+'</ul></section>':'';
    const docs='<section class="card rx-docs" aria-labelledby="rx-docs"><div class="rx-section-head"><h2 id="rx-docs" tabindex="-1">Documents that establish or modify these rights</h2></div>'+(m.documents.length?'<ul>'+m.documents.map(d=>{const n=m.rights.filter(r=>r.evidence.some(e=>e.document_id===d.id)||r.modifiedBy.some(x=>x.document_id===d.id)).length;return '<li><div><strong>'+esc(d.title)+'</strong><span>'+esc(ROLE_NAME[d.role])+' · '+esc(EFFECT[d.effect])+' · '+plural(n,'right')+'</span></div><button class="button secondary" data-doc="'+esc(d.id)+'" data-sec="">Open document</button></li>'}).join('')+'</ul>':'<p class="rx-pad rx-muted">No supporting documents were listed with the findings.</p>')+'</section>';
    const compare=m.investors.length>1?'<button class="button primary" data-page="rights-compare">Compare investors</button>':'';
    return heading('Investor Rights',compare)+assurance(m)+
      '<nav class="rx-jump" aria-label="Investor rights sections">'+jump.map(([id,l])=>'<button class="rx-jump-link" data-rx-jump="'+id+'">'+esc(l)+'</button>').join('')+'</nav>'+
      narrative(m)+tiles+sections+dragSection(m)+issues+docs+
      (m.dropped?'<p class="rx-muted rx-dropped">'+plural(m.dropped,'item was','items were')+' omitted because '+(m.dropped===1?'its':'their')+' evidence could not be traced to this packet.</p>':'');
  }

  function comparePage(report){
    const m=model(report);
    if(m.state!=='available')return emptyState(m,'Rights Comparison');
    const back='<button class="button secondary" data-page="rights">Back to Investor Rights</button>';
    if(m.investors.length<2)return heading('Rights Comparison',back)+assurance(m)+'<section class="card pad rx-empty" data-rights-state="single-investor"><h2>Comparison not meaningful</h2><p>'+(m.investors.length?'Only one investor is identified in the findings, so there is nothing to compare.':'The findings do not identify individual investors, so rights cannot be compared investor by investor.')+'</p></section>';
    const cell=(r,i)=>{
      const row=r.matrix.get(i.investor_id);
      if(row){
        const why=row.reason?'<small>'+esc(row.reason)+'</small>':'';
        if(row.applicability==='applies')return '<td class="rx-cell yes"><span>Receives</span>'+(r.conditions.some(c=>c.kind==='exception')&&!why?'<small>with exceptions</small>':why)+'</td>';
        if(row.applicability==='conditional')return '<td class="rx-cell cond"><span>Conditional</span>'+why+'</td>';
        if(row.applicability==='not_applicable')return '<td class="rx-cell no"><span aria-hidden="true">—</span><span class="rx-sr">Does not receive</span>'+why+'</td>';
        return '<td class="rx-cell unattributed"><span>Unclear</span>'+why+'</td>';
      }
      if(r.matrix.size)return '<td class="rx-cell unattributed"><span>Not assessed</span></td>';
      if(!r.holderIds.length)return '<td class="rx-cell unattributed"><span>Not attributed</span></td>';
      if(!r.holderIds.includes(i.investor_id))return '<td class="rx-cell no"><span aria-hidden="true">—</span><span class="rx-sr">Does not receive</span></td>';
      if(isConditional(r))return '<td class="rx-cell cond"><span>Conditional</span></td>';
      return r.conditions.length?'<td class="rx-cell yes"><span>Receives</span><small>with exceptions</small></td>':'<td class="rx-cell yes"><span>Receives</span></td>';
    };
    const head='<tr><th scope="col">Right</th>'+m.investors.map(i=>'<th scope="col"><span class="rx-inv">'+esc(i.display_name)+'</span>'+(arr(i.classes).length||arr(i.designations).length?'<small>'+esc(arr(i.classes).concat(arr(i.designations)).join(' · '))+'</small>':'')+'</th>').join('')+'</tr>';
    const body=CATEGORIES.map(([id,title])=>{const rs=m.rights.filter(r=>r.category===id);if(!rs.length)return '';return '<tr class="rx-group"><th scope="rowgroup" colspan="'+(m.investors.length+1)+'">'+esc(title)+'</th></tr>'+rs.map(r=>'<tr><th scope="row"><span>'+esc(r.title)+'</span><div class="rx-cite">'+sourceButtons(r.evidence,1)+'</div></th>'+m.investors.map(i=>cell(r,i)).join('')+'</tr>').join('')}).join('');
    const cards=m.investors.map(i=>{const own=m.rights.filter(r=>r.holderIds.includes(i.investor_id));const not=m.rights.filter(r=>r.holderIds.length&&!r.holderIds.includes(i.investor_id));return '<article class="card rx-inv-card"><h3>'+esc(i.display_name)+'</h3>'+(arr(i.classes).length?'<p class="rx-muted">'+esc(arr(i.classes).concat(arr(i.designations)).join(' · '))+'</p>':'')+'<h4>Receives ('+own.length+')</h4><ul>'+own.map(r=>'<li>'+esc(r.title)+(isConditional(r)?' '+tagHtml('Conditional','warn'):'')+'</li>').join('')+'</ul>'+(not.length?'<h4>Does not receive ('+not.length+')</h4><ul class="rx-not">'+not.map(r=>'<li>'+esc(r.title)+'</li>').join('')+'</ul>':'')+'</article>'}).join('');
    const partial=m.rights.filter(r=>r.holderIds.length&&r.holderIds.length<m.investors.length);
    const diffs=partial.length?'<section class="card pad rx-diffs"><h2>Key differences</h2><ul>'+partial.map(r=>'<li><strong>'+esc(r.title)+'</strong> — only '+esc(listJoin(r.holderIds.map(id=>investorName(m,id))))+'<div class="rx-cite">'+sourceButtons(r.evidence,2)+'</div></li>').join('')+'</ul></section>':'<section class="card pad rx-diffs"><h2>Key differences</h2><p>Every attributed right is held by all identified investors.</p></section>';
    const unattributed=m.rights.filter(r=>!r.holderIds.length).length;
    return heading('Rights Comparison',back)+assurance(m)+diffs+
      '<section class="card rx-matrix-card" aria-labelledby="rx-matrix-title"><div class="rx-section-head"><div><h2 id="rx-matrix-title">Investor-by-investor comparison</h2><p>“Conditional” means the right applies only if stated conditions or thresholds are met; “with exceptions” means stated carve-outs apply; open the right on the Investor rights page for details.'+(unattributed?' “Not attributed” means the findings describe holders by class, not by named investor.':'')+'</p></div></div><div class="rx-matrix-wrap"><table class="rx-matrix"><thead>'+head+'</thead><tbody>'+body+'</tbody></table></div></section>'+
      '<div class="rx-inv-cards">'+cards+'</div>';
  }

  function render(page,report){return page==='rights-compare'?comparePage(report):overviewPage(report)}
  function searchEntries(report){const m=model(report);if(m.state!=='available')return [];return m.rights.map(r=>['Investor right — '+r.title,'data-page="rights"'])}

  // View Source: prefer a richer evidence interface when one is registered.
  document.addEventListener('click',e=>{
    const jump=e.target.closest?.('[data-rx-jump]');
    if(jump){const target=document.getElementById(jump.dataset.rxJump);if(target){target.scrollIntoView({block:'start',behavior:'smooth'});if(target.tabIndex>=-1)target.focus({preventScroll:true})}return}
    const src=e.target.closest?.('.rx-source');
    if(src&&window.DealSpecEvidence&&typeof window.DealSpecEvidence.open==='function'){
      e.stopImmediatePropagation();e.preventDefault();
      window.DealSpecEvidence.open({document_id:src.dataset.doc,section_id:src.dataset.sec,start:src.dataset.start?Number(src.dataset.start):null,end:src.dataset.end?Number(src.dataset.end):null,quote:src.dataset.quote||null,raw_sha256:src.dataset.raw||null,origin:'rights'});
    }
  },true);

  window.DealSpecRights={SCHEMA,ENDPOINT,PAGES,isPage:id=>PAGES.some(p=>p[0]===id),render,model,modelFrom,searchEntries};
})();
