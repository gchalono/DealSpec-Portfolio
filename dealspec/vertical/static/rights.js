'use strict';
/*
 * DealSpec — Legal intelligence presentation (Claude 4 workstream).
 *
 * Renders the structured legal analysis produced by the rights-analysis
 * workstream (Claude 3). This module performs no extraction, interpretation or
 * calculation of its own:
 *   - Investor Rights, Compare Investors and Drag-Along read the canonical
 *     `dealspec-legal-rights-0.1` object from GET /api/legal-rights;
 *   - Rights History reads `dealspec-rights-history-0.1` (GET /api/rights-history);
 *   - Approvals & Consents reads `dealspec-consent-analysis-0.1` (GET /api/consent-analysis);
 *   - Ask DealSpec posts to POST /api/ask and renders `dealspec-legal-answer-0.1`.
 * Every displayed statement must carry evidence that resolves to a section (or an
 * exact projection interval) of a document in the current report. Anything that
 * does not resolve is omitted and counted, never shown as a fact. A missing
 * route renders an explicit pending/unavailable state, never simulated output.
 */
(function(){
  const SCHEMA='dealspec-legal-rights-0.1';
  const HISTORY_SCHEMA='dealspec-rights-history-0.1';
  const CONSENT_SCHEMA='dealspec-consent-analysis-0.1';
  const ANSWER_SCHEMA='dealspec-legal-answer-0.1';
  const AI_SCHEMA='dealspec-ai-legal-analysis-0.1',AI_ENDPOINT='/api/ai-legal-analysis',SUGGEST_ENDPOINT='/api/ask-suggestions';
  const ENDPOINT='/api/legal-rights',HISTORY_ENDPOINT='/api/rights-history',CONSENT_ENDPOINT='/api/consent-analysis',ASK_ENDPOINT='/api/ask';
  const PAGES=[['rights','Investor Rights'],['rights-compare','Compare Investors'],['rights-history','Rights History'],['consents','Approvals & Consents'],['ask','Ask DealSpec']];

  /* ---------- Vocabulary (fixed interface labels; never legal conclusions) ---------- */
  // Ten analysis categories grouped into six reader-facing sections.
  const CATEGORY_GROUP={liquidation_preference:'economic',anti_dilution:'economic',board_governance:'governance',protective_provisions:'voting',drag_along:'transfer_exit',information_inspection:'information',pro_rata:'information',transfer_rofr_cosale:'transfer_exit',registration:'transfer_exit',side_letter_mfn:'side_letter',voting_consent:'voting',amendment_waiver_termination:'voting'};
  const CATEGORIES=[
    ['economic','Economic protections','How investors are protected on payout, conversion and dilution.'],
    ['governance','Governance and board rights','Board seats, observers and arrangements for how directors are elected.'],
    ['voting','Voting and consent rights','Company actions that need investor approval, and how the agreements can be amended, waived or ended.'],
    ['information','Information and participation','Financial reporting, inspection and the right to join future financings.'],
    ['transfer_exit','Transfer and exit','Restrictions on selling shares, registration, and obligations in a sale of the company.'],
    ['side_letter','Investor-specific protections','Rights negotiated by individual investors, usually in side letters.']
  ];
  const CATEGORY_TITLE={liquidation_preference:'Liquidation preference',anti_dilution:'Anti-dilution protection',board_governance:'Board rights',protective_provisions:'Investor consent to major company actions',information_inspection:'Information rights',pro_rata:'Right to join future financings',transfer_rofr_cosale:'Transfer restrictions',drag_along:'Drag-along obligation',registration:'Registration rights',side_letter_mfn:'Side-letter right',voting_consent:'Investor consent right',amendment_waiver_termination:'Amendment, waiver and termination'};
  const SUBTYPE_TITLE={preference:'Liquidation preference',participation:'Participation in remaining proceeds',conversion:'Conversion into common stock',deemed_conversion:'Treatment as if converted',price_adjustment:'Anti-dilution price adjustment',exempted_securities:'Issuances excluded from anti-dilution',information_rights:'Financial information rights',inspection_rights:'Inspection right',participation_right:'Right to join future financings',participation_exclusions:'Exclusions from the participation right',board_designation:'Board designation right',observer:'Board observer seat',consent_right:'Investor consent to major company actions',rofr:'Right of first refusal',co_sale:'Co-sale (tag-along) right',exempt_transfers:'Transfers excluded from transfer restrictions',drag_along:'Drag-along obligation',demand_registration:'Demand registration right',piggyback_registration:'Piggyback registration right',registration_expenses:'Registration expenses',mfn:'Most-favoured-nation election',side_letter_right:'Side-letter right',side_letter_consent:'Investor consent right (side letter)',termination:'When these rights end',amendment_waiver:'How these terms can be amended or waived',
    // labels kept for older/alternative subtype names
    non_participating:'Non-participating liquidation preference',broad_based_weighted_average:'Broad-based weighted-average anti-dilution',financial_statements:'Financial statements',inspection:'Inspection right',pro_rata:'Right to join future financings',management_rights:'Management rights letter',board_observer:'Board observer seat',protective_provisions:'Investor consent to major company actions'};
  const STATUS={supported:['Established','ok'],conditional:['Conditional','warn'],disputed:['Sources conflict','block'],ambiguous:['Ambiguous','warn'],insufficient_evidence:['Needs more evidence','warn']};
  const ANALYSIS_STATUS={supported:'supported',ambiguous:'ambiguous',conflicting:'disputed'};
  const REVIEW={unreviewed:['Not yet reviewed','neutral'],human_reviewed:['Human-reviewed','info'],review_stale:['Review out of date','warn']};
  const CONDITION_FROM={ownership_threshold:'threshold',timing:'timing',limitation:'limitation',approval:'condition',other:'condition'};
  const CONDITION_KIND={condition:'Condition',threshold:'Threshold',timing:'Timing',limitation:'Limitation',exception:'Exception'};
  const ISSUE_KIND={conflict:'Conflict between documents',reference_mismatch:'Cross-reference points elsewhere',side_letter_override:'Side letter changes a standard term',amendment:'Amendment',supplement:'Additional investor-specific right',mfn_election_candidate:'Possible most-favoured-nation election',cross_reference:'Cross-reference',uncertainty:'Uncertain',unresolved:'Unresolved'};
  const ROLE_NAME={charter:'Certificate of incorporation',spa:'Stock purchase agreement',ira:'Investors’ rights agreement',voting:'Voting agreement',rofr:'Right of first refusal and co-sale agreement',side:'Side letter',consent:'Stockholder consent',ic:'Investment committee record',other:'Supporting document'};
  const COVERAGE={found:'Found',not_found_in_supplied_documents:'Not found in the supplied documents',expected_document_not_supplied:'Expected document not supplied'};
  const DRAG_FIELDS=[['initiators','Who can trigger a sale?'],['approvals','Whose approval is required?'],['bound_holders','Which stockholders are bound?'],['covered_transactions','Which transactions are covered?'],['holder_obligations','What must participating holders do?'],['conditions_exceptions','Important conditions and exceptions'],['supporting_provisions','Supporting contractual provisions']];
  const COMBINATION={none_identified:'No contractual approval was identified in the supplied documents. This is not a finding that no approval is required.',all_required:'All of these approvals are required.',any_sufficient:'Any one of these approvals is sufficient.',single:'This single approval is required.',unclear:'The documents do not make clear whether all of these approvals are required.'};
  const RELATION={same:['Same right','ok'],different:['Different right','info'],investor_specific:['Investor-specific','modeled'],conditional:['Conditional difference','warn'],indeterminate:['Indeterminate','neutral']};
  const BOUND_LABEL={applies:'Bound by it',does_not_apply:'Not bound',conditional_unknown:'Depends on facts not established'};
  const APPLICABILITY={applies:'Receives',does_not_apply:'Does not receive',conditional_unknown:'Depends on facts not established'};
  const CHANGE={added:['Added','ok'],modified:['Modified','info'],continued:['Continued','neutral'],terminated:['Terminated','block'],waived:['Waived','warn'],indeterminate:['Indeterminate','neutral']};
  const COMPLETENESS={complete:['Analysis complete','ok'],conditional:['Conditional','warn'],unresolved:['Unresolved','block']};
  const ACTION_ORDER=['new_financing','sale_of_company','charter_amendment','senior_securities','board_change','liquidation'];
  const ACTION_LABEL={new_financing:'New financing',sale_of_company:'Sale or acquisition',charter_amendment:'Charter amendment',senior_securities:'Issuing senior securities',board_change:'Board composition change',liquidation:'Liquidation or dissolution'};
  const ASK_MODE={live_model:['Model interpretation · not legal advice','warn'],deterministic_demo:['Deterministic demonstration','modeled'],unavailable:['Unavailable','neutral']};
  const SAMPLE_QUESTIONS=['Can a single investor block a sale of the company?','What rights does one investor have that another does not?','How did an investor’s rights change after the latest round?','What approvals are required to issue new preferred stock?','Does the side letter modify the standard Investors’ Rights Agreement?','Which investors have the strongest information rights?'];

  /* ---------- Utilities ---------- */
  const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const norm=s=>String(s??'').replace(/\s+/g,' ').trim().toLowerCase();
  const arr=x=>Array.isArray(x)?x:[];
  const one=e=>e&&!Array.isArray(e)?[e]:arr(e);
  const text=x=>typeof x==='string'&&x.trim()?x.trim():'';
  const plural=(n,o,m)=>n+' '+(n===1?o:(m||o+'s'));
  const listJoin=xs=>xs.length<=1?xs.join(''):xs.length===2?xs[0]+' and '+xs[1]:xs.slice(0,-1).join(', ')+' and '+xs[xs.length-1];
  const lower=s=>s?s.charAt(0).toLowerCase()+s.slice(1):s;
  const sentence=s=>{s=String(s||'').trim();return s&&!/[.!?]$/.test(s)?s+'.':s};
  const tagHtml=(label,kind)=>'<span class="tag '+kind+'">'+esc(label)+'</span>';
  const shortTitle=t=>String(t).replace(/\s*\(design fixture\)\s*/i,'');
  const ui={compare:null,historyInvestor:null,action:null,ask:{question:'',investors:[],round:'',state:'idle',result:null,error:''}};
  const rerender=()=>{if(typeof state!=='undefined'&&PAGES.some(p=>p[0]===state.page)&&typeof window.render==='function')window.render()};
  const currentReport=()=>typeof report!=='undefined'?report:null;

  /* ---------- Evidence resolution ---------- */
  function documentIndex(rep){
    const docs=new Map();
    for(const d of arr(rep?.documents))docs.set(d.id,{doc:d,sections:new Map(arr(d.sections).map(s=>[String(s.id),s]))});
    return docs;
  }
  /*
   * Evidence resolves only as
   *  - a section anchor {document_id, section_id[, quote]} whose section exists and contains the quote, or
   *  - a projection interval {document_id, start, end, quote} whose projection slice equals the quote;
   * and, when raw_sha256 is supplied, only against that exact document revision.
   */
  function resolveEvidence(ev,docs){
    if(!ev||typeof ev!=='object')return null;
    const entry=docs.get(ev.document_id);if(!entry)return null;
    if(text(ev.raw_sha256)&&ev.raw_sha256!==entry.doc.raw_sha256)return null;
    const start=Number.isInteger(ev.start)?ev.start:null,end=Number.isInteger(ev.end)?ev.end:null,quote=text(ev.quote)||null;
    const base={document_id:ev.document_id,start,end,quote,raw_sha256:text(ev.raw_sha256)||null,title:entry.doc.display_name||entry.doc.title||ev.document_id,short:text(entry.doc.short_title)||shortTitle(entry.doc.display_name||entry.doc.title||ev.document_id),earlier:!!entry.doc.superseded_by,version:text(entry.doc.version_label),clauseHint:typeof ev.label==='string'&&/^[A-Z]?[\d.()a-z]+$/i.test(ev.label.trim())?ev.label.trim():''};
    const projection=typeof entry.doc.review_projection?.text==='string'?entry.doc.review_projection.text:typeof entry.doc.text==='string'?entry.doc.text:'';
    const spanMatches=()=>start!==null&&end!==null&&!!quote&&start>=0&&end>start&&end<=projection.length&&norm(projection.slice(start,end))===norm(quote);
    if(ev.section_id!==undefined&&ev.section_id!==null&&String(ev.section_id)!==''){
      const section=entry.sections.get(String(ev.section_id));if(!section)return null;
      // A long quote may run past its starting section; accept it only when the exact span matches the document text.
      if(quote&&!norm(section.text).includes(norm(quote))&&!spanMatches())return null;
      const sid=String(ev.section_id);
      // Whole-document sections carry no useful number; label them by the passage quoted instead.
      const label=/^canonical-[a-z-]*\d+$/.test(sid)?(quote?'“'+(quote.length>34?quote.slice(0,32).trim()+'…':quote)+'”':'full text'):'§ '+sid;
      return {...base,section_id:sid,label};
    }
    if(!spanMatches())return null;
    return {...base,section_id:'',label:'passage '+start+'–'+end};
  }
  // A small resolver with a drop counter, shared by every adapter.
  function resolver(rep){
    const docs=documentIndex(rep);const r={docs,dropped:0};
    r.evidence=xs=>one(xs).map(e=>resolveEvidence(e,docs)).filter(Boolean);
    r.traced=(items,textOf,map)=>arr(items).map(item=>{const ev=r.evidence(item?.evidence);const t=textOf(item);if(!t||!ev.length){r.dropped++;return null}return map?map(item,t,ev):{text:t,evidence:ev}}).filter(Boolean);
    return r;
  }
  const itemText=i=>typeof i==='string'?'':text(i?.text)||text(i?.party)||text(i?.description)||text(i?.explanation)||(typeof i?.value==='string'?text(i.value):'');
  // A threshold row, rendered only from the fields supplied; a missing vote standard is said to be missing.
  function thresholdText(x){
    const body=text(x?.approving_body);if(!body)return '';
    const value=x?.value!==null&&x?.value!==undefined?text(String(x.value)):'';
    const comp=value==='majority'&&x?.comparator==='at_least'?'':({at_least:'at least',more_than:'more than',at_most:'at most',less_than:'less than',equal:'exactly'}[x?.comparator]||text(x?.comparator).replaceAll('_',' '));
    const standard=value?[comp,value==='majority'?'a majority':value,text(x?.measure)?'of '+text(x.measure):''].filter(Boolean).join(' '):'';
    return body+(standard?' — '+standard:' — vote standard not stated in the documents')+(text(x?.basis)?' ('+text(x.basis)+')':'')+(x?.unresolved?' · unresolved':'');
  }

  /* ---------- Loading ---------- */
  const caches={};
  function load(key,url,rep){
    const snap=rep?.snapshot_id??null;const c=caches[key]||(caches[key]={snapshot:undefined,state:'idle',data:null});
    if(c.snapshot===snap&&c.state!=='idle')return c;
    c.snapshot=snap;c.state='loading';c.data=null;
    fetch(url,{headers:{Accept:'application/json'}}).then(async r=>{
      if(c.snapshot!==snap)return;
      if(r.status===404||r.status===405||r.status===501){c.state='missing';return}
      if(!r.ok){c.state='error';return}
      c.data=await r.json();c.state='done';
    }).catch(()=>{if(c.snapshot===snap)c.state='error'}).finally(()=>{if(c.snapshot===snap)rerender()});
    return c;
  }
  function gate(c,schema,rep,what){
    if(c.state==='loading')return {state:'loading',reason:'Loading '+what+' for this packet…'};
    if(c.state==='missing'||c.state==='error'||!c.data||typeof c.data!=='object')return {state:'pending',reason:'The '+what+' service is not available for this packet yet.'};
    const d=c.data;
    if(d.schema!==schema)return {state:'unavailable',reason:'The '+what+' use an unsupported format ('+(text(d.schema)||'no schema')+'), so they are not shown.'};
    if(d.snapshot_id&&rep?.snapshot_id&&d.snapshot_id!==rep.snapshot_id)return {state:'unavailable',reason:'The '+what+' were produced for a different revision of this packet, so they are not shown.'};
    return null;
  }

  /* ---------- Rights adapter (dealspec-legal-rights-0.1) ---------- */
  function model(rep){
    const c=load('rights',ENDPOINT,rep);
    if(c.state==='missing'||c.state==='error')return {state:'pending',reason:'Structured rights findings for this packet have not been produced yet.'};
    const g=gate(c,SCHEMA,rep,'rights findings');if(g)return g;
    return modelFrom(c.data,rep);
  }
  function modelFrom(lr,rep){
    if(!lr||lr.schema!==SCHEMA)return {state:'unavailable',reason:'The rights findings use an unsupported format, so they are not shown.'};
    if(lr.status!=='analysis_review_only')return {state:'unavailable',reason:text(lr.status_reason)||'Rights analysis is unavailable for this packet.'};
    const R=resolver(rep);
    const investors=arr(lr.investors).filter(i=>text(i?.name)).map(i=>({investor_id:i.name,display_name:i.name,classes:[...new Set(arr(i.holdings).map(h=>text(h?.security_class)).filter(Boolean))],holdings_state:text(i.holdings_state)}));
    const investorIds=new Set(investors.map(i=>i.investor_id));
    const matrix=new Map(),approvers=new Map(),boundRows=new Map();
    for(const row of arr(lr.investor_matrix)){
      if(!investorIds.has(row?.investor)||!row.finding_id)continue;
      const entry={applicability:APPLICABILITY[row.applicability]?row.applicability:'conditional_unknown',reason:text(row.reason),evidence:R.evidence(row.evidence),role:text(row.role)||'beneficiary'};
      const target=entry.role==='approver'?approvers:entry.role==='bound'?boundRows:matrix;
      if(!target.has(row.finding_id))target.set(row.finding_id,new Map());
      target.get(row.finding_id).set(row.investor,entry);
    }
    const findings=arr(lr.findings),byId=new Map(findings.map(f=>[f?.id,f]));
    const coverage=arr(lr.coverage).map(c=>({category:c?.category,label:text(c?.label)||CATEGORY_TITLE[c?.category]||c?.category,state:COVERAGE[c?.state]?c.state:'not_found_in_supplied_documents'}));
    const docMeta=new Map(arr(lr.documents_considered).map(d=>[d?.document_id,d]));
    const effectiveOf=f=>{const d=docMeta.get(f.governing_document?.document_id);if(!d||d.effective_date_state!=='stated'||!text(d.effective_date))return null;const ev=R.evidence(d.effective_date_evidence);return ev.length?{text:text(d.effective_date),evidence:ev}:null};
    const rights=[];
    for(const f of findings){
      if(!f||f.status==='missing')continue; // absence is reported through coverage, never as a right
      const group=CATEGORY_GROUP[f.category];
      const evidence=R.evidence(arr(f.source_spans).concat(one(f.operative_rule?.evidence)));
      if(!group||!evidence.length){R.dropped++;continue}
      const beneficiaries=R.traced(f.beneficiaries,itemText,(b,t,ev)=>({party:t,kind:text(b.kind),evidence:ev}));
      const bound=R.traced(f.bound_parties,itemText,(b,t,ev)=>({party:t,kind:text(b.kind),evidence:ev}));
      const ruleEv=R.evidence(f.operative_rule?.evidence);
      const rule=text(f.operative_rule?.text)&&ruleEv.length?{text:text(f.operative_rule.text),evidence:ruleEv}:null;
      const conditions=[
        ...R.traced(f.conditions,itemText,(x,t,ev)=>({kind:CONDITION_FROM[x.kind]||'condition',text:t,evidence:ev})),
        ...R.traced(f.thresholds,thresholdText,(x,t,ev)=>({kind:'threshold',text:t,evidence:ev}))
      ];
      const exceptions=R.traced(f.exceptions,itemText,(x,t,ev)=>({kind:'exception',text:t,evidence:ev}));
      const conditioned=f.threshold_conditioned===true||f.level==='threshold_conditioned'||conditions.some(c=>c.kind==='threshold'||c.kind==='condition');
      const status=f.status==='supported'?(conditioned?'conditional':'supported'):ANALYSIS_STATUS[f.status]||'ambiguous';
      const boundOnly=!matrix.has(f.id)&&boundRows.has(f.id);
      const rows=matrix.get(f.id)||boundRows.get(f.id)||new Map();
      const namedIds=beneficiaries.filter(b=>b.kind==='named_investor'&&investorIds.has(b.party)).map(b=>b.party);
      const holderIds=rows.size&&!boundOnly?[...rows.entries()].filter(([,v])=>v.applicability==='applies').map(([k])=>k):namedIds;
      const modifiedBy=arr(f.modified_by).map(mb=>{const other=byId.get(mb?.finding_id);if(!other)return null;const ev=R.evidence(arr(other.source_spans).concat(one(other.operative_rule?.evidence)));if(!ev.length){R.dropped++;return null}return {otherTitle:SUBTYPE_TITLE[other.subtype]||CATEGORY_TITLE[other.category]||'another provision',relation:text(mb.relation).replaceAll('_',' '),scope:text(mb.scope),docTitle:ev[0].title,document_id:ev[0].document_id,evidence:ev}}).filter(Boolean);
      rights.push({
        id:String(f.id??''),category:group,sourceCategory:f.category,subtype:text(f.subtype),level:text(f.level),
        title:SUBTYPE_TITLE[f.subtype]||CATEGORY_TITLE[f.category]||text(f.category_label)||'Investor right',
        summary:text(f.summary),rule,status,beneficiaries,bound,holderIds,holderText:beneficiaries.map(b=>b.party).join('; '),
        boundOnly,obligations:f.level==='company_obligation'&&rule?[rule]:[],conditions,exceptions,modifiedBy,matrix:rows,approvers:approvers.get(f.id)||new Map(),evidence,
        review:REVIEW[f.review?.state]?f.review.state:'unreviewed',reviewer:text(f.review?.reviewer),
        uncertainty:arr(f.uncertainty).map(u=>typeof u==='string'?readableIds(u):u).concat(arr(f.missing_fields).map(x=>typeof x==='string'?'Not stated: '+x.replaceAll('_',' '):'')).map(text).filter(Boolean),
        round:text(f.round?.label)||text(f.financing_round),effective:effectiveOf(f),
        fields:f.fields&&typeof f.fields==='object'?f.fields:{},
        governing:f.governing_document||null,
        advanced:{finding:f.id,fingerprint:f.fingerprint,level:f.level,status:f.status,governing_document:f.governing_document,review:f.review}
      });
    }
    // Interaction explanations name findings by internal id; show the right's title and source document instead.
    const titleOf=new Map(rights.map(r=>[r.id,r.title+' ('+shortTitle(r.evidence[0]?.title||'')+')']));
    const humanize=t=>t.replace(/[\w.-]+:[\w.-]+:[\w]+(?:#\d+)?/g,id=>titleOf.has(id)?'the '+lower(titleOf.get(id)):readableIds(id));
    const issues=[
      ...R.traced(arr(lr.interactions).filter(i=>i?.kind!=='cross_reference'),i=>humanize(text(i?.explanation)),(i,t,ev)=>({kind:ISSUE_KIND[i.kind]?i.kind:'unresolved',text:t,evidence:ev,related:[i.from_finding,i.to_finding].filter(Boolean).map(String)})),
      ...rights.filter(r=>r.status==='ambiguous'||r.status==='disputed').flatMap(r=>r.uncertainty.map(u=>({kind:'uncertainty',text:u,evidence:r.evidence,related:[r.id]})))
    ];
    const dragRight=rights.find(r=>r.sourceCategory==='drag_along');
    const dragCoverage=coverage.find(c=>c.category==='drag_along');
    let drag=null;
    if(dragRight){
      const fd=dragRight.fields.drag_along||{};
      const label=fd.triggering_party_label&&R.evidence(fd.triggering_party_label.evidence).length&&text(fd.triggering_party_label.value)?[{text:'The approving group, defined together as the “'+text(fd.triggering_party_label.value)+'”.',evidence:R.evidence(fd.triggering_party_label.evidence)}]:[];
      const approvals=R.traced(fd.triggering_approvals,thresholdText);
      const fields={
        initiators:label,
        approvals,
        bound_holders:R.traced(fd.bound_stockholders,itemText),
        covered_transactions:R.traced(fd.covered_transactions,x=>[text(x?.term),text(x?.definition?.text)].filter(Boolean).join(' — ')+(x?.unresolved?' (definition unresolved)':'')),
        holder_obligations:R.traced(fd.obligations,itemText),
        conditions_exceptions:[...R.traced(fd.conditions,itemText),...R.traced(fd.limitations,itemText),...R.traced(fd.exceptions,itemText),...R.traced(fd.exception_overrides,x=>thresholdText(x)?'Approval that overrides the exception: '+thresholdText(x):'')],
        supporting_provisions:dragRight.rule?[dragRight.rule]:[]
      };
      const combination=COMBINATION[fd.approval_combination]?fd.approval_combination:(approvals.length?'unclear':null);
      drag={status:Object.values(fields).some(f=>f.length)?'supported':'insufficient_evidence',fields,combination,right:dragRight};
    }else if(dragCoverage&&dragCoverage.state!=='found')drag={status:'not_found',coverage:dragCoverage};
    const documents=arr(lr.documents_considered).filter(d=>d?.read!==false&&R.docs.has(d?.document_id)).map(d=>({id:d.document_id,title:R.docs.get(d.document_id).doc.display_name||R.docs.get(d.document_id).doc.title||d.document_id,role:ROLE_NAME[d.role]?d.role:'other',qualifier:text(d.execution_qualifier),rights:rights.filter(r=>r.evidence.some(e=>e.document_id===d.document_id)).length}));
    const base={lr,fixture:lr.fixture===true,investors,rights,issues,drag,documents,coverage,dropped:R.dropped,limitations:arr(lr.limitations).map(text).filter(Boolean)};
    if(!rights.length)return {...base,state:'insufficient',reason:'No investor right could be traced to the supplied documents.'};
    return {...base,state:'available'};
  }

  /* ---------- Readable references inside analysis text ---------- */
  // Analysis text sometimes names findings by internal id (document:clause:subtype). Show the
  // document, clause and right instead; ids for documents not in this packet read "another provision".
  function readableIds(t){
    const rep=currentReport();const docs=new Map(arr(rep?.documents).map(d=>[d.id,d]));
    return String(t||'').replace(/\b([a-z0-9][a-z0-9-]*):([A-Za-z0-9.()-]+):([a-z_]+)(?:#\d+)?/g,(m,doc,label,sub)=>{
      const d=docs.get(doc);if(!d)return 'another provision';
      const name=text(d.short_title)||shortTitle(d.display_name||d.title||doc);
      return name+(/^canonical-/.test(label)?'':' § '+label)+' ('+lower(SUBTYPE_TITLE[sub]||CATEGORY_TITLE[sub]||sub.replaceAll('_',' '))+')';
    });
  }

  /* ---------- Readable clause labels ---------- */
  // Clause numbers come from the documents workstream's document view (numbered headings),
  // matched by the cited quote. Nothing is guessed: without a match the chip names the
  // document and quotes the passage instead.
  const clauseIndex={};
  function clauseOf(e){
    const rep=currentReport();if(!rep||!e.quote)return null;
    const c=load('doc:'+e.document_id,'/api/document?id='+encodeURIComponent(e.document_id),rep);
    if(c.state!=='done'||!c.data||!Array.isArray(c.data.blocks))return null;
    if(e.raw_sha256&&c.data.revision?.raw_sha256&&c.data.revision.raw_sha256!==e.raw_sha256)return null;
    const key=e.document_id+'|'+(rep.snapshot_id||'');
    const idx=clauseIndex[key]||(clauseIndex[key]={secs:new Map(arr(c.data.sections).map(x=>[x.id,x])),blocks:c.data.blocks.map(b=>({sid:b.section_id,t:norm(arr(b.runs).map(r=>r.text).join(' '))}))});
    const q=norm(e.quote).slice(0,70);if(q.length<8)return null;
    const hit=idx.blocks.find(b=>b.t.includes(q));const sec=hit&&idx.secs.get(hit.sid);
    return sec&&text(sec.label)&&sec.kind!=='preamble'?{label:text(sec.label).replace(/,?\s*Section\s+/,' § ').replace(/^ § /,'§ '),heading:text(sec.heading)}:null;
  }
  function chipLabel(e){
    const cl=clauseOf(e);
    const where=cl?cl.label+(cl.heading&&!/\d\.\d/.test(cl.label)&&cl.heading.length<=40?' ('+cl.heading+')':''):e.section_id&&!/^canonical-/.test(e.section_id)?'§ '+e.section_id:e.clauseHint?'§ '+e.clauseHint:e.label;
    return {text:e.short+' '+where+(e.earlier?' · earlier version':''),full:e.title+(e.version?' ('+e.version+')':'')+', '+(cl?cl.label+(cl.heading?' — '+cl.heading:''):where)};
  }

  /* ---------- Shared renderers ---------- */
  function citeChips(evidence,show=3,labelled=true){
    const seen=new Set(),out=[];
    for(const e of evidence){const k=e.document_id+'|'+e.section_id+'|'+e.start;if(!seen.has(k)){seen.add(k);out.push(e)}}
    if(!out.length)return labelled?'<div class="rx-chips"><span class="rx-unavailable" role="note">Source unavailable</span></div>':'<span class="rx-unavailable" role="note">Source unavailable</span>';
    const chip=e=>{const l=chipLabel(e);return '<button class="rx-chip rx-source" data-doc="'+esc(e.document_id)+'" data-sec="'+esc(e.section_id)+'"'+(e.start!==null?' data-start="'+e.start+'"':'')+(e.end!==null?' data-end="'+e.end+'"':'')+(e.raw_sha256?' data-raw="'+esc(e.raw_sha256)+'"':'')+(e.quote?' data-quote="'+esc(e.quote)+'"':'')+' title="'+esc(l.full)+'" aria-label="View source: '+esc(l.full)+'">'+esc(l.text)+'</button>'};
    const body=out.slice(0,show).map(chip).join('')+(out.length>show?'<details class="rx-chips-more"><summary>'+(out.length-show)+' more</summary>'+out.slice(show).map(chip).join('')+'</details>':'');
    return labelled?'<div class="rx-chips"><span class="rx-chips-label">Sources</span>'+body+'</div>':'<span class="rx-chips inline">'+body+'</span>';
  }
  const sourceButtons=(ev,limit=4)=>citeChips(ev,limit,false);
  const statusTag=s=>tagHtml(STATUS[s][0],STATUS[s][1]);
  const isConditional=r=>r.status==='conditional';
  const investorName=(m,id)=>m.investors.find(i=>i.investor_id===id)?.display_name||id;
  function holdersLine(m,r){
    if(r.holderText)return esc(r.holderText);
    if(r.holderIds.length)return esc(listJoin(r.holderIds.map(id=>investorName(m,id))));
    return '<span class="rx-muted">Not stated in the findings</span>';
  }
  function assurance(m,extra=''){
    return '<div class="rx-assurance" role="note"><span class="rx-dot" aria-hidden="true"></span><p><strong>Provisional analysis of a fictional packet.</strong> Rights are described from the supplied documents only. This is not legal advice and does not establish that any agreement was signed, is in effect, or is enforceable. Items without traceable source evidence are left out.'+extra+'</p></div>'+
      (m?.limitations?.length?'<details class="rx-limits"><summary>Analysis limitations ('+m.limitations.length+')</summary><ul>'+m.limitations.map(l=>'<li>'+esc(l)+'</li>').join('')+'</ul></details>':'')+
      (m?.fixture?'<div class="rx-fixture" role="alert"><strong>Design fixture</strong> — illustrative data used to build this interface. It is not an analysis of this packet.</div>':'');
  }
  const SUBTITLE={'Investor Rights':'What the financing gives investors, what the company must do in return, and where each right comes from.','Compare Investors':'Choose investors to see where their contractual rights are the same, where they differ, and why.','Rights History':'How an investor’s rights changed from one financing round to the next.','Approvals & Consents':'Who must approve important company actions, and what remains unresolved.','Ask DealSpec':'Ask a question about the financing documents. Answers cite the passages they rely on.'};
  const heading=(title,extra='')=>'<div class="page-heading"><div><div class="eyebrow">Legal analysis</div><h1>'+esc(title)+'</h1><p class="subtitle">'+esc(SUBTITLE[title]||'')+'</p></div>'+extra+'</div>';
  function emptyState(m,title,body){
    const head=m.state==='loading'?'Loading':m.state==='pending'?(title==='Investor Rights'||title==='Compare Investors'?'Rights analysis pending':'Not available yet'):m.state==='insufficient'?'Not enough evidence':'Analysis unavailable';
    return heading(title)+assurance(m.state==='insufficient'?m:null)+'<section class="card pad rx-empty" data-rights-state="'+esc(m.state)+'"><h2>'+head+'</h2><p>'+esc(m.reason)+'</p>'+(body||'<p class="rx-muted">DealSpec shows legal analysis only when each statement can be traced to a passage in the supplied documents. Nothing is displayed in the meantime.</p>')+'<div class="actionrow"><button class="button secondary" data-page="documents">Review supporting documents</button><button class="button ghost" data-page="overview">Back to overview</button></div></section>';
  }
  function coverageList(m){
    if(!m.coverage?.length)return '';
    return '<div class="rx-coverage"><h3>What DealSpec looked for</h3><ul>'+m.coverage.map(c=>'<li data-coverage="'+esc(c.state)+'"><span>'+esc(c.label)+'</span>'+tagHtml(COVERAGE[c.state],c.state==='found'?'ok':c.state==='expected_document_not_supplied'?'warn':'neutral')+'</li>').join('')+'</ul><p class="rx-muted">“Not found” reflects the documents supplied; it is not a conclusion that a right does not exist.</p></div>';
  }
  function tech(r){
    const rows=[['Finding reference',r.id||'—'],['Category',r.sourceCategory],['Type',r.subtype||'—'],['Evidence',r.evidence.map(e=>chipLabel(e).full).join('; ')]];
    return '<details class="rx-tech"><summary>Technical details</summary><dl>'+rows.map(([k,v])=>'<dt>'+esc(k)+'</dt><dd>'+esc(v)+'</dd>').join('')+'</dl></details>';
  }
  const kindList=(title,items)=>items.length?'<div class="rx-block"><h4>'+title+'</h4><ul>'+items.map(i=>'<li><span class="rx-kind">'+esc(CONDITION_KIND[i.kind]||'Condition')+'</span> '+esc(i.text)+' '+sourceButtons(i.evidence,2)+'</li>').join('')+'</ul></div>':'';
  function rightCard(m,r){
    const parts=[];if(r.conditions.length)parts.push(plural(r.conditions.length,'condition'));if(r.exceptions.length)parts.push(plural(r.exceptions.length,'exception'));if(r.modifiedBy.length)parts.push(plural(r.modifiedBy.length,'modification'));
    return '<article class="rx-right" data-right-category="'+esc(r.category)+'" data-right-status="'+esc(r.status)+'"><header><h3>'+esc(r.title)+'</h3><span class="rx-tags">'+statusTag(r.status)+tagHtml(REVIEW[r.review][0],REVIEW[r.review][1])+'</span></header>'+
      (r.summary?'<p class="rx-summary">'+esc(r.summary)+'</p><p class="rx-wording">DealSpec summary — see the contract language for the operative text.</p>':'')+
      '<dl class="rx-facts"><div><dt>Who benefits</dt><dd>'+holdersLine(m,r)+'</dd></div>'+(r.bound.length?'<div><dt>Who is bound</dt><dd>'+esc(r.bound.map(b=>b.party).join('; '))+'</dd></div>':'')+
      '<div><dt>Financing round</dt><dd>'+(r.round?esc(r.round):'<span class="rx-muted">Not established by the analysis</span>')+'</dd></div><div><dt>Effective date</dt><dd>'+(r.effective?esc(r.effective.text)+' '+sourceButtons(r.effective.evidence,1):'<span class="rx-muted">Not stated in the governing document</span>')+'</dd></div></dl>'+
      '<details class="rx-more"'+(r.status==='conditional'||r.status==='disputed'?' open':'')+'><summary>'+(parts.length?'Details · '+parts.join(' · '):'Details')+'</summary>'+
        (r.rule?'<div class="rx-block"><h4>Contract language</h4><blockquote class="rx-quote">'+esc(r.rule.text)+'</blockquote>'+sourceButtons(r.rule.evidence,2)+'</div>':'')+
        kindList('What the company must do',r.obligations.map(o=>({...o,kind:'condition'}))).replace('>Condition<','>Obligation<')+
        kindList('Conditions and thresholds',r.conditions)+kindList('Exceptions and limitations',r.exceptions)+
        (r.uncertainty.length?'<div class="rx-block"><h4>Gaps noted by the analysis</h4><ul>'+r.uncertainty.map(u=>'<li>'+esc(u)+'</li>').join('')+'</ul></div>':'')+
        (r.modifiedBy.length?'<div class="rx-block"><h4>Changed by another document</h4><ul>'+r.modifiedBy.map(x=>'<li>'+esc(x.otherTitle)+' in '+esc(shortTitle(x.docTitle))+(x.relation?' ('+esc(x.relation)+(x.scope?', '+esc(x.scope):'')+')':'')+' '+sourceButtons(x.evidence,2)+'</li>').join('')+'</ul></div>':'')+
        (r.review==='human_reviewed'?'<p class="rx-muted">Reviewed by '+esc(r.reviewer||'a reviewer')+' (reviewer identity not authenticated). Review does not make this a verified legal conclusion.</p>':'')+
        tech(r)+
      '</details><div class="rx-sources">'+sourceButtons(r.evidence)+'</div></article>';
  }

  /* ---------- Provisional AI analysis (dealspec-ai-legal-analysis-0.1) ---------- */
  /*
   * Model-written explanations produced and cached by the analysis workstream.
   * Shown only when the cache matches the served documents (status "available"),
   * only for sections whose references resolve to this packet's exact document
   * revisions, and always labelled as provisional AI output, never as verified.
   */
  function aiModel(rep){
    const c=load('ai',AI_ENDPOINT,rep);
    if(c.state!=='done'||!c.data||c.data.schema!==AI_SCHEMA)return null;
    const d=c.data;
    if(d.status!=='available')return {status:text(d.status)||'unavailable',sections:[],dropped:0};
    const R=resolver(rep);
    const sections=arr(d.sections).map(x=>{
      const refs=R.evidence(x?.references);
      if(!text(x?.explanation)||!refs.length||x.supported===false){R.dropped++;return null}
      const unc=(Array.isArray(x.uncertainty)?x.uncertainty:[x.uncertainty]).map(u=>text(u)||itemText(u)).filter(Boolean);
      return {id:String(x.id??''),ui:text(x.ui),topic:text(x.topic),title:text(x.title)||'Analysis',investors:arr(x.investors).map(text).filter(Boolean),round:text(x.round_id),explanation:readableIds(text(x.explanation)),uncertainty:unc.map(readableIds),refs};
    }).filter(Boolean);
    return {status:'available',model:text(d.model),generated:text(d.generated_at),disclaimer:text(d.disclaimer),sections,dropped:R.dropped};
  }
  const aiOf=(ai,ui,pred)=>ai?.status==='available'?ai.sections.filter(x=>x.ui===ui&&(!pred||pred(x))):[];
  const aiInvestors=ai=>[...new Set(aiOf(ai,'investors').flatMap(x=>x.investors).concat(aiOf(ai,'compare').flatMap(x=>x.investors)))];
  const aiTag=()=>'<span class="tag rx-ai-tag">AI analysis · provisional · not legal advice</span>';
  function aiMeta(ai){return '<p class="rx-ai-meta">'+esc(ai.disclaimer||'AI-generated analysis. Provisional; not legal advice.')+' Written by '+esc(ai.model||'a language model')+(ai.generated?' on '+esc(ai.generated.slice(0,10)):'')+' and stored with the packet; it is not regenerated when this page opens. Check each passage it cites.</p>'}
  function aiItems(secs,openCount=1){
    return '<div class="rx-ai-list">'+secs.map((x,i)=>'<details class="rx-ai-item" data-ai-section="'+esc(x.id)+'" data-ai-ui="'+esc(x.ui)+'"'+(i<openCount?' open':'')+'><summary><span>'+esc(x.title)+'</span>'+(x.investors.length&&x.investors.length<4?'<small>'+esc(x.investors.join(' · '))+'</small>':'')+'</summary><p>'+esc(x.explanation)+'</p>'+(x.uncertainty.length?'<p class="rx-ai-unc"><strong>Uncertain:</strong> '+esc(x.uncertainty.join(' '))+'</p>':'')+citeChips(x.refs,4)+'</details>').join('')+'</div>';
  }
  function aiBlock(ai,secs,title,intro,openCount=1,id){
    if(!secs.length)return '';
    return '<section class="card rx-ai" aria-labelledby="'+esc(id||('rx-ai-'+secs[0].id))+'"><div class="rx-section-head"><div><h2 id="'+esc(id||('rx-ai-'+secs[0].id))+'" tabindex="-1">'+esc(title)+'</h2><p>'+esc(intro)+'</p></div>'+aiTag()+'</div>'+aiMeta(ai)+aiItems(secs,openCount)+'</section>';
  }
  function aiNote(ai){
    if(!ai||ai.status==='available')return ai?.dropped?'<p class="rx-muted rx-dropped">'+plural(ai.dropped,'AI explanation was','AI explanations were')+' left out because '+(ai.dropped===1?'its':'their')+' cited passages could not be found in these documents.</p>':'';
    return '<p class="rx-muted rx-ai-off" data-ai-status="'+esc(ai.status)+'">AI explanations are not shown: '+(ai.status==='stale'?'they were generated from a different set of documents than the ones loaded now.':'they are not available for this packet.')+'</p>';
  }

  /* ---------- Drag-along ---------- */
  function dragSection(m){
    const d=m.drag;
    const intro='<div class="rx-section-head"><div><h2 id="rx-drag-along" tabindex="-1">Drag-along rights</h2><p>Whether a group of holders can require everyone else to join a sale of the company, and on what terms.</p></div>'+(d?.right?statusTag(d.right.status):'')+'</div>';
    if(!d)return '<section class="card rx-drag" aria-labelledby="rx-drag-along">'+intro+'<p class="rx-pad rx-muted">The rights findings do not cover drag-along rights for this packet.</p></section>';
    if(d.status==='not_found')return '<section class="card rx-drag" aria-labelledby="rx-drag-along">'+intro+'<p class="rx-pad">No drag-along provision was identified ('+esc(lower(COVERAGE[d.coverage.state]))+'). This reflects the documents supplied, not a conclusion that none exists.</p></section>';
    const body=key=>{
      const items=d.fields[key];
      if(key==='initiators'){
        if(items.length)return '<ul>'+items.map(s=>'<li><p>'+esc(s.text)+'</p>'+sourceButtons(s.evidence,2)+'</li>').join('')+'</ul><p class="rx-muted">A sale can be triggered only with the approvals listed alongside.</p>';
        return d.fields.approvals.length?'<p>The documents do not name a separate triggering party. The provision applies when the approvals listed alongside are given.</p>':'<p class="rx-muted rx-insufficient">Not enough traceable evidence to answer this.</p>';
      }
      if(!items.length)return '<p class="rx-muted rx-insufficient">Not enough traceable evidence to answer this.</p>';
      return (key==='approvals'&&d.combination?'<p class="rx-combination" data-combination="'+esc(d.combination)+'"><strong>'+esc(COMBINATION[d.combination])+'</strong></p>':'')+'<ul>'+items.map(s=>'<li><p>'+esc(s.text)+'</p>'+sourceButtons(s.evidence,2)+'</li>').join('')+'</ul>';
    };
    return '<section class="card rx-drag" aria-labelledby="rx-drag-along">'+intro+'<div class="rx-drag-grid">'+DRAG_FIELDS.map(([k,l])=>'<div class="rx-drag-field" data-drag-field="'+k+'"><h3>'+esc(l)+'</h3>'+body(k)+'</div>').join('')+'</div></section>';
  }

  /* ---------- Transaction Rights Summary ---------- */
  /*
   * Constrained templates over supplied finding text only (DealSpec summaries,
   * party names, threshold rows, modifications, interactions, uncertainty).
   * Connective phrases add no facts; a paragraph with no inputs is omitted; each
   * paragraph cites the evidence of the findings it uses.
   */
  function narrative(m){
    const by=cat=>m.rights.filter(r=>r.category===cat);
    const paras=[];
    const add=(title,html,rs,extra=[])=>{if(html)paras.push('<div class="rx-para"><h3>'+esc(title)+'</h3><p>'+html+'</p>'+citeChips(rs.flatMap(r=>r.evidence).concat(extra))+'</div>')};
    // Supplied summaries, de-duplicated; template sentences that only say a beneficiary is not established add nothing and are counted instead.
    const informative=r=>r.summary&&!/beneficiary not established/i.test(r.summary);
    const summaries=(rs,max)=>[...new Set(rs.filter(informative).map(r=>sentence(r.summary)))].slice(0,max).map(esc).join(' ');
    const tally=rs=>{const c=new Map();for(const r of rs)c.set(r.title,(c.get(r.title)||0)+1);return listJoin([...c].map(([t,n])=>lower(t)+(n>1?' ('+n+' provisions)':'')))};
    const present=CATEGORIES.filter(c=>by(c[0]).length);
    const docs=m.documents.filter(d=>d.rights);
    add('Overall structure','The analysis identifies '+plural(m.rights.length,'investor right or obligation','investor rights and obligations')+' across '+esc(listJoin(present.map(c=>lower(c[1])+' ('+by(c[0]).length+')')))+'.'+(docs.length?' They are drawn from '+(docs.length<=4?listJoin(docs.map(d=>esc(shortTitle(d.title)))):plural(docs.length,'document'))+'.':''),m.rights);
    const econ=by('economic');
    if(econ.length)add('Economic rights',(summaries(econ,3)||'Recorded: '+esc(tally(econ))+'.'),econ);
    const gov=by('governance').concat(by('voting'));
    if(gov.length){const lead=summaries(gov,3);const thr=[...new Set(gov.flatMap(r=>r.conditions.filter(c=>c.kind==='threshold').map(c=>c.text)))].slice(0,3);
      add('Governance and control',(lead?lead+' ':'')+'Recorded: '+esc(tally(gov))+'.'+(thr.length?' Approval thresholds stated: '+esc(thr.join('; '))+'.':''),gov)}
    if(m.investors.length>1){
      const partial=m.rights.filter(r=>r.matrix.size&&!r.boundOnly&&r.holderIds.length&&r.holderIds.length<m.investors.length);
      const uncertain=m.rights.filter(r=>[...r.matrix.values()].some(v=>v.applicability==='conditional_unknown'));
      const lines=partial.map(r=>esc(r.title)+': '+esc(listJoin(r.holderIds.map(id=>investorName(m,id)))));
      if(lines.length||uncertain.length)add('Investor-specific differences',(lines.length?'Rights that apply to some investors but not others — '+lines.join('; ')+'.':'')+(uncertain.length?' For '+esc(listJoin([...new Set(uncertain.map(r=>lower(r.title)))]))+', whether a particular investor qualifies depends on facts the documents do not establish.':''),partial.concat(uncertain));
    }
    const side=by('side_letter'),mods=m.rights.filter(r=>r.modifiedBy.length);
    if(side.length||mods.length){
      const perDoc=new Map();for(const r of side){const t=shortTitle(r.evidence[0]?.title||'a side letter');perDoc.set(t,(perDoc.get(t)||[]).concat(r))}
      const sideText=[...perDoc].map(([t,rs])=>esc(t)+' records '+esc(tally(rs))+'.').join(' ');
      const modText=[...new Set(mods.flatMap(r=>r.modifiedBy.map(x=>'The '+lower(r.title)+' is affected by the '+lower(x.otherTitle)+' in '+shortTitle(x.docTitle)+(x.relation?' (recorded as '+x.relation+(x.scope?', '+x.scope:'')+')':'')+'.')))].slice(0,4).map(esc).join(' ');
      add('Side-letter modifications',[sideText,modText].filter(Boolean).join(' '),side.concat(mods),mods.flatMap(r=>r.modifiedBy.flatMap(x=>x.evidence)));
    }
    const exc=m.rights.filter(r=>r.exceptions.length);
    if(exc.length){const seen=new Set(),picks=[];for(const r of exc){if(!seen.has(r.title)&&picks.length<3){seen.add(r.title);picks.push(r)}}
      add('Significant exceptions',picks.map(r=>'<strong>'+esc(r.title)+'</strong> — the documents carve out: “'+esc(r.exceptions[0].text.replace(/\s+/g,' ').slice(0,220))+(r.exceptions[0].text.length>220?'…':'')+'”').join(' ')+(exc.length>picks.length?' '+plural(exc.length-picks.length,'further right has','further rights have')+' stated exceptions.':''),picks)}
    const bits=[];
    const conflicting=m.rights.filter(r=>r.status==='disputed'),ambiguous=m.rights.filter(r=>r.status==='ambiguous');
    if(conflicting.length)bits.push('The sources conflict on '+esc(tally(conflicting))+'.');
    if(ambiguous.length)bits.push(plural(ambiguous.length,'provision is','provisions are')+' recorded but not clearly established by the drafting: '+esc(tally(ambiguous))+'.');
    const real=m.issues.filter(i=>i.kind!=='uncertainty'&&i.kind!=='cross_reference');
    for(const i of real.slice(0,4))bits.push('<em>'+esc(ISSUE_KIND[i.kind])+':</em> '+esc(sentence(i.text)));
    if(real.length>4)bits.push(plural(real.length-4,'further issue is','further issues are')+' listed under Open questions.');
    const notFound=m.coverage.filter(c=>c.state!=='found');
    if(notFound.length)bits.push('No finding was produced for '+esc(listJoin(notFound.map(c=>lower(c.label))))+'; that reflects the documents supplied, not the absence of a right.');
    if(m.dropped)bits.push(plural(m.dropped,'supplied statement was','supplied statements were')+' left out because '+(m.dropped===1?'its':'their')+' source evidence could not be located in this packet.');
    if(bits.length)add('Uncertainties and potential conflicts',bits.join(' '),conflicting.concat(ambiguous).slice(0,6),real.flatMap(i=>i.evidence));
    return '<section class="card rx-narrative" aria-labelledby="rx-summary-title"><div class="rx-section-head"><div><h2 id="rx-summary-title" tabindex="-1">Transaction Rights Summary</h2><p>A concise explanation for someone reviewing this financing, assembled by fixed rules from the structured findings below. Each paragraph links to its sources.</p></div>'+tagHtml('Provisional','warn')+'</div><div class="rx-paras">'+paras.join('')+'</div></section>';
  }

  /* ---------- Investor Rights page ---------- */
  function overviewPage(rep){
    const m=model(rep),ai=aiModel(rep);
    const aiCat=cid=>aiOf(ai,'rights',x=>CATEGORY_GROUP[x.topic]===cid).concat(cid==='economic'?aiOf(ai,'economics'):[]);
    const aiIssues=aiBlock(ai,aiOf(ai,'issues'),'Issues to resolve','Inconsistencies and open points found by the AI review of the documents. DealSpec has not resolved them.',2,'rx-ai-issues');
    if(m.state==='insufficient')return emptyState(m,'Investor Rights',coverageList(m))+aiIssues+CATEGORIES.map(([id,title])=>aiBlock(ai,aiCat(id),title,'AI explanation of these rights.',0)).join('')+aiNote(ai);
    if(m.state!=='available')return emptyState(m,'Investor Rights');
    const by=cat=>m.rights.filter(r=>r.category===cat);
    const jump=[['rx-summary-title','Summary'],...(aiIssues?[['rx-ai-issues','Issues to resolve']]:[]),...CATEGORIES.filter(c=>by(c[0]).length||aiCat(c[0]).length).map(c=>['rx-cat-'+c[0],c[1]]),['rx-drag-along','Drag-along'],...(m.issues.length?[['rx-issues','Open questions']]:[]),['rx-docs','Documents']];
    const tiles='<div class="rx-tiles">'+CATEGORIES.map(([id,title])=>{const rs=by(id);const cond=rs.filter(isConditional).length;return '<button class="rx-tile" data-rx-jump="rx-cat-'+id+'"'+(rs.length?'':' disabled')+'><span class="rx-tile-count">'+rs.length+'</span><span class="rx-tile-title">'+esc(title)+'</span><span class="rx-tile-sub">'+(rs.length?(cond?cond+' conditional':'No conditions recorded'):'None identified')+'</span></button>'}).join('')+'</div>';
    const aiInline=secs=>secs.length?'<div class="rx-ai-inline"><div class="rx-ai-inline-head"><strong>AI explanation</strong>'+aiTag()+'</div>'+aiItems(secs,0)+'</div>':'';
    const sections=CATEGORIES.filter(c=>by(c[0]).length||aiCat(c[0]).length).map(([id,title,blurb])=>'<section class="rx-category" aria-labelledby="rx-cat-'+id+'"><div class="rx-section-head plain"><h2 id="rx-cat-'+id+'" tabindex="-1">'+esc(title)+'</h2><p>'+esc(blurb)+'</p></div>'+aiInline(aiCat(id))+'<div class="rx-rights">'+by(id).map(r=>rightCard(m,r)).join('')+'</div></section>').join('');
    const issues=m.issues.length?'<section class="card rx-issues" aria-labelledby="rx-issues"><div class="rx-section-head"><div><h2 id="rx-issues" tabindex="-1">Open questions</h2><p>Points the sources leave unresolved or in tension. This analysis does not resolve them.</p></div></div><ul>'+m.issues.map(i=>'<li><span class="rx-kind">'+esc(ISSUE_KIND[i.kind])+'</span><p>'+esc(i.text)+'</p>'+sourceButtons(i.evidence,3)+'</li>').join('')+'</ul></section>':'';
    const docs='<section class="card rx-docs" aria-labelledby="rx-docs"><div class="rx-section-head"><h2 id="rx-docs" tabindex="-1">Documents that establish or modify these rights</h2></div>'+(m.documents.length?'<ul>'+m.documents.map(d=>'<li><div><strong>'+esc(d.title)+'</strong><span>'+esc(ROLE_NAME[d.role])+(d.qualifier?' · '+esc(d.qualifier.replaceAll('_',' ')):'')+' · '+plural(d.rights,'right')+'</span></div><button class="button secondary" data-doc="'+esc(d.id)+'" data-sec="">Open document</button></li>').join('')+'</ul>':'<p class="rx-pad rx-muted">No supporting documents were listed with the findings.</p>')+'</section>';
    const actions=(m.investors.length>1||aiInvestors(ai).length>1?'<button class="button primary" data-page="rights-compare">Compare investors</button>':'')+'<button class="button secondary" data-page="ask">Ask DealSpec</button>';
    return heading('Investor Rights','<div class="actionrow rx-head-actions">'+actions+'</div>')+assurance(m,ai?.status==='available'?' Sections marked “AI analysis” were written by a language model and are provisional.':'')+
      '<nav class="rx-jump" aria-label="Investor rights sections">'+jump.map(([id,l])=>'<button class="rx-jump-link" data-rx-jump="'+id+'">'+esc(l)+'</button>').join('')+'</nav>'+
      narrative(m)+aiIssues+tiles+sections+dragSection(m)+issues+docs+aiNote(ai)+
      (m.dropped?'<p class="rx-muted rx-dropped">'+plural(m.dropped,'item was','items were')+' omitted because '+(m.dropped===1?'its':'their')+' evidence could not be traced to this packet.</p>':'');
  }

  /* ---------- Compare Investors ---------- */
  /*
   * Row relation, computed mechanically from the analysis's per-investor
   * applicability (beneficiary rows) for the selected investors only:
   *   same              every selected investor: applies
   *   investor_specific applies for some, does_not_apply for others, and the right is named / investor-specific
   *   different         applies for some, does_not_apply for others on a class or threshold right
   *   conditional       mixes applies or does_not_apply with conditional_unknown
   *   indeterminate     no assessment for some investor, or conditional_unknown for all
   * Rows where no selected investor receives the right are hidden.
   */
  function relationFor(r,sel){
    const vals=sel.map(id=>r.matrix.get(id)?.applicability||null);
    if(vals.every(v=>v==='does_not_apply'))return null;
    if(vals.some(v=>v===null)||vals.every(v=>v==='conditional_unknown'))return 'indeterminate';
    if(vals.includes('conditional_unknown'))return 'conditional';
    if(vals.every(v=>v==='applies'))return 'same';
    return r.level==='investor_specific'||r.beneficiaries.some(b=>b.kind==='named_investor')?'investor_specific':'different';
  }
  function comparePage(rep){
    const m=model(rep),ai=aiModel(rep);
    if(m.state==='insufficient'&&!aiInvestors(ai).length)return emptyState(m,'Compare Investors',coverageList(m));
    if(m.state!=='available'&&m.state!=='insufficient')return emptyState(m,'Compare Investors');
    const back='<button class="button secondary" data-page="rights">Back to Investor Rights</button>';
    const structured=m.state==='available'&&m.investors.length>=2;
    const pool=structured?m.investors:aiInvestors(ai).map(n=>({investor_id:n,display_name:n,classes:[]}));
    if(pool.length<2)return heading('Compare Investors',back)+assurance(m)+'<section class="card pad rx-empty" data-rights-state="single-investor"><h2>Comparison not available</h2><p>'+(pool.length?'Only one investor is identified, so there is nothing to compare.':'The findings do not identify individual investors, so rights cannot be compared investor by investor.')+'</p></section>';
    const all=pool.map(i=>i.investor_id);
    const shared=typeof state!=='undefined'&&Array.isArray(state.selection?.investors)?state.selection.investors.filter(id=>all.includes(id)):null;
    if(!ui.compare||ui.compare.some(id=>!all.includes(id)))ui.compare=(shared&&shared.length>=2?shared:all).slice(0,4);
    const sel=ui.compare;
    const picker='<fieldset class="rx-picker"><legend>Investors to compare <span class="rx-muted">(choose two or more)</span></legend>'+pool.map(i=>'<label class="rx-pick'+(sel.includes(i.investor_id)?' on':'')+'"><input type="checkbox" data-rx-compare="'+esc(i.investor_id)+'"'+(sel.includes(i.investor_id)?' checked':'')+'><span>'+esc(i.display_name)+'</span>'+(i.classes.length?'<small>'+esc(i.classes.join(' · '))+'</small>':'')+'</label>').join('')+'<label class="rx-diff-only"><input type="checkbox" data-rx-diff-only'+(ui.diffOnly?' checked':'')+'> Show differences only</label></fieldset>';
    const aiCmp=aiBlock(ai,aiOf(ai,'compare',x=>!x.investors.length||x.investors.some(i=>sel.includes(i))),'How these investors differ','AI comparison of the selected investors’ rights across the documents.',2,'rx-ai-compare')+aiBlock(ai,aiOf(ai,'investors',x=>sel.includes(x.investors[0])),'Investor profiles','AI summary of each selected investor’s position.',0,'rx-ai-profiles')+aiNote(ai);
    if(!structured&&sel.length>=2)return heading('Compare Investors',back)+assurance(m,' Sections marked “AI analysis” were written by a language model and are provisional.')+picker+'<section class="card pad rx-empty" data-rights-state="no-matrix"><h2>No side-by-side table for this packet</h2><p>The structured findings do not attribute rights to individual investors here (holdings are not stated in a form DealSpec’s rules recognise), so a rule-based comparison table is not shown. The AI comparison below is provisional.</p></section>'+aiCmp;
    if(sel.length<2)return heading('Compare Investors',back)+assurance(m)+picker+'<section class="card pad rx-empty" data-rights-state="select-more"><h2>Choose at least two investors</h2><p>Select investors above to compare their rights side by side.</p></section>';
    const rows=m.rights.map(r=>({r,rel:relationFor(r,sel)})).filter(x=>x.rel&&(!ui.diffOnly||x.rel!=='same'));
    const counts={};for(const x of rows)counts[x.rel]=(counts[x.rel]||0)+1;
    const legend='<div class="rx-legend">'+Object.keys(RELATION).map(k=>'<span class="rx-legend-item">'+tagHtml(RELATION[k][0],RELATION[k][1])+'<b>'+(counts[k]||0)+'</b></span>').join('')+'</div>';
    const cell=(r,id)=>{
      const v=r.matrix.get(id);
      if(!v)return '<td class="rx-cell na" data-cell="none"><span>Not assessed</span></td>';
      const cls=v.applicability==='applies'?(isConditional(r)?'cond':'yes'):v.applicability==='does_not_apply'?'no':'unk';
      const label=r.boundOnly?BOUND_LABEL[v.applicability]:v.applicability==='applies'&&isConditional(r)?'Receives, subject to conditions':APPLICABILITY[v.applicability];
      return '<td class="rx-cell '+cls+'" data-cell="'+esc(v.applicability)+'"><span>'+esc(label)+'</span>'+(v.reason?'<small>'+esc(v.reason)+'</small>':'')+(v.evidence.length?sourceButtons(v.evidence,1):'')+'</td>';
    };
    const head='<tr><th scope="col">Right</th>'+sel.map(id=>'<th scope="col">'+esc(investorName(m,id))+'</th>').join('')+'</tr>';
    const body=CATEGORIES.map(([cid,title])=>{const rs=rows.filter(x=>x.r.category===cid);if(!rs.length)return '';return '<tr class="rx-group"><th scope="rowgroup" colspan="'+(sel.length+1)+'">'+esc(title)+'</th></tr>'+rs.map(({r,rel})=>'<tr data-relation="'+rel+'"><th scope="row"><span>'+esc(r.title)+'</span>'+tagHtml(RELATION[rel][0],RELATION[rel][1])+sourceButtons(r.evidence,1)+'</th>'+sel.map(id=>cell(r,id)).join('')+'</tr>').join('')}).join('');
    const cards=rows.map(({r,rel})=>'<article class="card rx-cmp-card" data-relation="'+rel+'"><header><h3>'+esc(r.title)+'</h3>'+tagHtml(RELATION[rel][0],RELATION[rel][1])+'</header><ul>'+sel.map(id=>{const v=r.matrix.get(id);return '<li><strong>'+esc(investorName(m,id))+'</strong><span>'+esc(v?(r.boundOnly?BOUND_LABEL[v.applicability]:v.applicability==='applies'&&isConditional(r)?'Receives, subject to conditions':APPLICABILITY[v.applicability]):'Not assessed')+'</span>'+(v?.reason?'<small>'+esc(v.reason)+'</small>':'')+'</li>'}).join('')+'</ul>'+sourceButtons(r.evidence,2)+'</article>').join('');
    const explainer='<p class="rx-muted rx-cmp-note">Relations are derived from the analysis’s per-investor applicability; contract terms themselves are not compared here. “Depends on facts not established” means the documents do not settle whether the investor qualifies (for example, holdings are not stated). Open a right on the Investor Rights page for its full terms.</p>';
    return heading('Compare Investors',back)+assurance(m)+picker+legend+
      (rows.length?'<section class="card rx-matrix-card" aria-labelledby="rx-matrix-title"><div class="rx-section-head"><div><h2 id="rx-matrix-title">Side-by-side rights</h2></div></div><div class="rx-matrix-wrap"><table class="rx-matrix"><thead>'+head+'</thead><tbody>'+body+'</tbody></table></div></section><div class="rx-cmp-cards">'+cards+'</div>':'<section class="card pad"><p>No differences between the selected investors.</p></section>')+explainer+aiCmp;
  }

  /* ---------- Rights History (dealspec-rights-history-0.1) ---------- */
  function historyModel(rep){
    const c=load('history',HISTORY_ENDPOINT,rep);
    const g=gate(c,HISTORY_SCHEMA,rep,'rights history');if(g)return g;
    const h=c.data,R=resolver(rep);
    const rounds=arr(h.rounds).filter(r=>text(r?.round_id)&&text(r?.label)).map(r=>{const dateEv=R.evidence(r.date_evidence);return {id:r.round_id,label:text(r.label),security:text(r.security_class),date:text(r.closing_date)&&dateEv.length?text(r.closing_date):'',indexDate:r.effective_date_state==='packet_index'?text(r.effective_date):'',dateEv,documents:arr(r.documents).filter(d=>R.docs.has(d?.document_id)&&(!d.raw_sha256||d.raw_sha256===R.docs.get(d.document_id).doc.raw_sha256)).map(d=>({id:d.document_id,title:text(d.title)||R.docs.get(d.document_id).doc.display_name||R.docs.get(d.document_id).doc.title||d.document_id}))}});
    const roundIds=new Set(rounds.map(r=>r.id));
    const events=[];
    for(const e of arr(h.events)){
      if(!roundIds.has(e?.round_id)||!CHANGE[e?.change]){R.dropped++;continue}
      const ev=R.evidence(e.evidence),prior=R.evidence(e.prior_evidence);
      let change=e.change,note='';
      // A right is never shown as ended merely because a later document is silent.
      if((change==='terminated'||change==='waived')&&(e.basis==='absence_only'||!text(e.basis)||!ev.length)){change='indeterminate';note='Not found in the later documents. Silence is not treated as termination.'}
      if(!ev.length&&!(change==='indeterminate'&&prior.length)){R.dropped++;continue}
      events.push({investor:text(e.investor)||null,category:e.category,title:SUBTYPE_TITLE[e.subtype]||CATEGORY_TITLE[e.category]||'Investor right',round:e.round_id,change,original:e.change,basis:text(e.basis),explanation:readableIds(text(e.explanation)),note,evidence:ev,prior,uncertainty:arr(e.uncertainty).map(u=>readableIds(text(u)||itemText(u))).filter(Boolean)});
    }
    const investors=[...new Set(arr(h.investors).map(text).filter(Boolean).concat(events.map(e=>e.investor).filter(Boolean)))];
    if(!rounds.length)return {state:'insufficient',reason:'The rights history does not identify any financing round supported by the supplied documents.'};
    return {state:'available',fixture:h.fixture===true,company:text(h.company),rounds,events,investors,dropped:R.dropped,limitations:arr(h.limitations).map(text).filter(Boolean)};
  }
  function historyPage(rep){
    const m=historyModel(rep),ai=aiModel(rep);
    const aiHist=aiBlock(ai,aiOf(ai,'history'),'What changed between rounds','AI summary of how the financing documents changed from round to round.',1,'rx-ai-history');
    if(m.state!=='available')return emptyState(m,'Rights History',aiHist+'<p class="rx-muted">Rights History needs the analysis to compare documents from successive financing rounds. DealSpec does not infer additional rounds or changes to fill the timeline.</p>');
    if(!ui.historyInvestor||!m.investors.includes(ui.historyInvestor))ui.historyInvestor=(typeof state!=='undefined'&&state.selection?.investors?.find(i=>m.investors.includes(i)))||m.investors[0]||'';
    const inv=ui.historyInvestor;
    const picker='<div class="rx-hist-controls"><label>Investor <select data-rx-history-investor aria-label="Investor">'+m.investors.map(i=>'<option'+(i===inv?' selected':'')+'>'+esc(i)+'</option>').join('')+'</select></label>'+(m.company?'<span class="rx-muted">'+esc(m.company)+'</span>':'')+'</div>';
    const forInv=m.events.filter(e=>!e.investor||e.investor===inv);
    const timeline='<ol class="rx-timeline">'+m.rounds.map(r=>{const evs=forInv.filter(e=>e.round===r.id);return '<li class="rx-round" data-round="'+esc(r.id)+'"><div class="rx-round-head"><span class="rx-round-dot" aria-hidden="true"></span><h3>'+esc(r.label)+'</h3><p>'+(r.security?esc(r.security)+' · ':'')+(r.date?esc(r.date)+' '+sourceButtons(r.dateEv,1):r.indexDate?esc(r.indexDate)+' <span class="rx-muted">(from the packet index, not a document)</span>':'<span class="rx-muted">Date not established</span>')+'</p></div>'+
      (evs.length?'<ul class="rx-events">'+evs.map(e=>'<li class="rx-event" data-change="'+esc(e.change)+'"><div class="rx-event-head">'+tagHtml(CHANGE[e.change][0],CHANGE[e.change][1])+'<strong>'+esc(e.title)+'</strong>'+(e.investor?'':'<span class="rx-muted"> · all holders</span>')+'</div>'+(e.explanation?'<p>'+esc(e.explanation)+'</p>':'')+(e.note?'<p class="rx-insufficient">'+esc(e.note)+'</p>':'')+(e.uncertainty.length?'<p class="rx-muted">'+esc(e.uncertainty.join(' '))+'</p>':'')+(e.evidence.length?sourceButtons(e.evidence,2):'')+(e.prior.length?'<span class="rx-prior">Earlier provision '+sourceButtons(e.prior,1)+'</span>':'')+'</li>').join('')+'</ul>':'<p class="rx-muted rx-pad-s">No change to this investor’s rights is recorded for this round.</p>')+
      (r.documents.length?'<p class="rx-round-docs">Documents: '+r.documents.map(d=>'<button class="linky" data-doc="'+esc(d.id)+'" data-sec="">'+esc(shortTitle(d.title))+'</button>').join(' · ')+'</p>':'')+'</li>'}).join('')+'</ol>';
    const counts={};for(const e of forInv)counts[e.change]=(counts[e.change]||0)+1;
    const summary='<div class="rx-legend">'+Object.keys(CHANGE).map(k=>'<span class="rx-legend-item">'+tagHtml(CHANGE[k][0],CHANGE[k][1])+'<b>'+(counts[k]||0)+'</b></span>').join('')+'</div>';
    return heading('Rights History','<button class="button secondary" data-page="rights">Back to Investor Rights</button>')+assurance(m)+picker+aiHist+summary+'<section class="card rx-history">'+timeline+'</section>'+(m.dropped?'<p class="rx-muted rx-dropped">'+plural(m.dropped,'change was','changes were')+' omitted because '+(m.dropped===1?'its':'their')+' evidence could not be traced to this packet.</p>':'');
  }

  /* ---------- Approvals & Consents (dealspec-consent-analysis-0.1) ---------- */
  function consentModel(rep){
    const c=load('consent',CONSENT_ENDPOINT,rep);
    const g=gate(c,CONSENT_SCHEMA,rep,'consent analysis');if(g)return g;
    const d=c.data,R=resolver(rep);
    const actions=arr(d.actions).filter(a=>text(a?.action_key)).map(a=>{
      const before=R.dropped;
      const groups=R.traced(a.approval_groups,x=>thresholdText(x.threshold&&typeof x.threshold==='object'?{...x.threshold,approving_body:x.threshold.approving_body||x.approving_body}:x),(x,t,ev)=>({text:t,evidence:ev}));
      const consents=arr(a.investor_consents).filter(x=>text(x?.investor)).map(x=>({investor:x.investor,applicability:APPLICABILITY[x.applicability]?x.applicability:'conditional_unknown',role:text(x.role),reason:text(x.reason),evidence:R.evidence(x.evidence)}));
      const omitted=R.dropped-before;
      let completeness=COMPLETENESS[a.completeness]?a.completeness:'unresolved';
      if(omitted&&completeness==='complete')completeness='unresolved';
      return {key:a.action_key,label:text(a.label)||ACTION_LABEL[a.action_key]||a.action_key,completeness,groups,combination:COMBINATION[a.approval_combination]&&(a.approval_combination!=='none_identified'||!groups.length)?a.approval_combination:(groups.length>1?'unclear':null),consents,
        conditions:R.traced(a.conditions,itemText),exceptions:R.traced(a.exceptions,itemText),
        conclusion:readableIds(text(a.conclusion_text)),prerequisites:arr(a.missing_prerequisites).map(p=>({text:readableIds(itemText(p)||text(p)),evidence:R.evidence(p?.evidence)})).filter(p=>p.text),omitted};
    }).sort((x,y)=>(ACTION_ORDER.indexOf(x.key)+99)%99-(ACTION_ORDER.indexOf(y.key)+99)%99);
    if(!actions.length)return {state:'insufficient',reason:'The consent analysis does not cover any company action for this packet.'};
    return {state:'available',fixture:d.fixture===true,actions,dropped:R.dropped,limitations:arr(d.limitations).map(text).filter(Boolean)};
  }
  function consentPage(rep){
    const m=consentModel(rep),ai=aiModel(rep);
    if(m.state!=='available')return emptyState(m,'Approvals & Consents','<p class="rx-muted">Approval requirements are shown only as determined by the analysis. DealSpec’s interface never decides on its own whether an approval is satisfied or who can block an action.</p>');
    if(!ui.action||!m.actions.some(a=>a.key===ui.action))ui.action=m.actions[0].key;
    const a=m.actions.find(x=>x.key===ui.action);
    const tabs='<div class="rx-actions" role="tablist" aria-label="Company actions">'+m.actions.map(x=>'<button role="tab" class="rx-action'+(x.key===a.key?' on':'')+'" aria-selected="'+(x.key===a.key)+'" data-rx-action="'+esc(x.key)+'"><span>'+esc(x.label)+'</span>'+tagHtml(COMPLETENESS[x.completeness][0],COMPLETENESS[x.completeness][1])+'</button>').join('')+'</div>';
    const list=(title,items,empty)=>'<div class="rx-consent-block"><h3>'+esc(title)+'</h3>'+(items.length?'<ul>'+items.map(i=>'<li><p>'+esc(i.text)+'</p>'+(i.evidence?.length?sourceButtons(i.evidence,2):'')+'</li>').join('')+'</ul>':'<p class="rx-muted">'+esc(empty)+'</p>')+'</div>';
    const consents='<div class="rx-consent-block"><h3>Individual investor consent rights</h3>'+(a.consents.length?'<ul class="rx-consent-inv">'+a.consents.map(x=>'<li><strong>'+esc(x.investor)+'</strong><span>'+esc(x.role==='approver'?(x.applicability==='applies'?'Votes in an approval group':x.applicability==='does_not_apply'?'Not in an approval group':'Participation not established'):APPLICABILITY[x.applicability])+'</span>'+(x.reason?'<small>'+esc(x.reason)+'</small>':'')+(x.evidence.length?sourceButtons(x.evidence,1):'')+'</li>').join('')+'</ul><p class="rx-muted">Participation in a vote is not the same as being able to block it; the analysis does not compute voting outcomes.</p>':'<p class="rx-muted">No investor-specific consent right is recorded for this action.</p>')+'</div>';
    const detail='<section class="card rx-consent" data-action="'+esc(a.key)+'" data-completeness="'+esc(a.completeness)+'"><div class="rx-section-head"><div><h2>'+esc(a.label)+'</h2><p>'+esc({complete:'The analysis identifies every approval requirement it looked for.',conditional:'Requirements depend on conditions or facts listed below.',unresolved:'The analysis could not fully determine the approval requirements.'}[a.completeness])+'</p></div>'+tagHtml(COMPLETENESS[a.completeness][0],COMPLETENESS[a.completeness][1])+'</div><div class="rx-consent-grid">'+
      '<div class="rx-consent-block"><h3>Required approvals and thresholds</h3>'+(a.combination?'<p class="rx-combination"><strong>'+esc(COMBINATION[a.combination])+'</strong></p>':'')+(a.groups.length?'<ul>'+a.groups.map(g=>'<li><p>'+esc(g.text)+'</p>'+sourceButtons(g.evidence,2)+'</li>').join('')+'</ul>':(a.combination==='none_identified'?'':'<p class="rx-muted rx-insufficient">No approval requirement could be traced to the supplied documents.</p>'))+(a.conclusion&&a.combination!=='none_identified'?'<p class="rx-muted">'+esc(a.conclusion)+'</p>':'')+(a.omitted?'<p class="rx-insufficient">'+plural(a.omitted,'requirement was','requirements were')+' omitted because the cited source could not be located; the analysis is therefore shown as unresolved.</p>':'')+'</div>'+
      consents+list('Conditions',a.conditions,'No conditions recorded.')+list('Exceptions',a.exceptions,'No exceptions recorded.')+
      '<div class="rx-consent-block rx-prereq"><h3>Missing factual prerequisites</h3>'+(a.prerequisites.length?'<ul>'+a.prerequisites.map(p=>'<li><p>'+esc(p.text)+'</p>'+(p.evidence.length?sourceButtons(p.evidence,1):'')+'</li>').join('')+'</ul>':'<p class="rx-muted">None recorded.</p>')+'</div></div></section>';
    return heading('Approvals & Consents','<button class="button secondary" data-page="ask">Ask DealSpec</button>')+assurance(m)+tabs+detail+aiBlock(ai,aiOf(ai,'consents',x=>x.topic===a.key),'AI reading of these approvals','A language model’s provisional reading of the approvals for this action, across all the documents.',1,'rx-ai-consent')+aiNote(ai);
  }

  /* ---------- Ask DealSpec (POST /api/ask → dealspec-legal-answer-0.1) ---------- */
  function answerModel(res,rep){
    if(!res||res.schema!==ANSWER_SCHEMA)return {state:'unavailable',reason:'The answer used an unsupported format and is not shown.'};
    if(res.snapshot_id&&rep?.snapshot_id&&res.snapshot_id!==rep.snapshot_id)return {state:'unavailable',reason:'The answer was produced for a different revision of this packet and is not shown.'};
    const R=resolver(rep);
    const paragraphs=arr(res.answer?.paragraphs).map(p=>({text:readableIds(text(p?.text)),citations:p?.supported===false?[]:R.evidence(p?.citations)})).filter(p=>p.text);
    const supported=paragraphs.filter(p=>p.citations.length),omitted=paragraphs.length-supported.length;
    const status=['answered','insufficient_evidence','out_of_scope','unavailable'].includes(res.status)?res.status:'unavailable';
    const mode=ASK_MODE[res.mode]?res.mode:'unavailable';
    const review=res.review?.state==='human_reviewed'?'human_reviewed':'model_generated';
    return {state:status==='answered'&&!supported.length?'insufficient_evidence':status,mode,review,cached:res.cached===true,model:text(res.model)||text(res.provenance?.model),reviewer:text(res.review?.reviewer),fixture:res.fixture===true,paragraphs:supported,omitted,
      conditions:R.traced(res.conditions,itemText),exceptions:R.traced(res.exceptions,itemText),uncertainty:arr(res.uncertainty).map(u=>readableIds(text(u)||itemText(u))).filter(Boolean),disclaimer:text(res.disclaimer)};
  }
  async function submitAsk(){
    const q=ui.ask.question.trim();if(!q)return;
    const rep=currentReport();ui.ask.state='loading';ui.ask.result=null;rerender();
    try{
      const r=await fetch(ASK_ENDPOINT,{method:'POST',headers:{'Content-Type':'application/json',Accept:'application/json'},body:JSON.stringify({question:q,snapshot_id:rep?.snapshot_id??null,investors:ui.ask.investors,round_id:ui.ask.round||null})});
      if(r.status===404||r.status===405||r.status===501||r.status===403){ui.ask.state='unavailable';ui.ask.result=null}
      else if(!r.ok){ui.ask.state='error';ui.ask.error='The question could not be answered ('+r.status+').'}
      else{ui.ask.state='done';ui.ask.result=answerModel(await r.json(),rep)}
    }catch{ui.ask.state='error';ui.ask.error='The question service could not be reached.'}
    rerender();
  }
  function askPage(rep){
    const m=model(rep),ai=aiModel(rep);const investors=(m.investors&&m.investors.length?m.investors:aiInvestors(ai).map(n=>({investor_id:n,display_name:n})));
    const sg=load('suggest',SUGGEST_ENDPOINT,rep);const sgList=sg.state==='done'?(Array.isArray(sg.data)?sg.data:arr(sg.data?.questions)).map(q=>text(q)||text(q?.question)).filter(Boolean).slice(0,10):[];const suggested=sgList.length?sgList:null;
    const a=ui.ask;
    // data-rx-busy="1" while any packet data this page depends on is still loading; its arrival redraws the page.
    const form='<form class="card rx-ask-form" data-rx-ask data-rx-busy="'+(Object.values(caches).some(c=>c.state==='loading')?'1':'0')+'" novalidate><label class="rx-ask-label"><span>Your question</span><textarea data-rx-ask-q rows="3" maxlength="600" aria-label="Question about the financing documents" placeholder="For example: What approvals are required to issue new preferred stock?">'+esc(a.question)+'</textarea></label>'+
      '<div class="rx-ask-context">'+(investors.length?'<fieldset><legend>Investors (optional)</legend>'+investors.map(i=>'<label class="rx-pick'+(a.investors.includes(i.investor_id)?' on':'')+'"><input type="checkbox" data-rx-ask-inv="'+esc(i.investor_id)+'"'+(a.investors.includes(i.investor_id)?' checked':'')+'><span>'+esc(i.display_name)+'</span></label>').join('')+'</fieldset>':'')+
      '<button class="button primary" type="submit"'+(a.state==='loading'?' disabled':'')+'>'+(a.state==='loading'?'Asking…':'Ask')+'</button></div>'+
      '<div class="rx-samples"><span>'+(suggested?'Prepared questions with stored AI answers:':'Try:')+'</span>'+(suggested||SAMPLE_QUESTIONS).map(s=>'<button type="button" class="rx-sample" data-rx-sample="'+esc(s)+'"'+(suggested?' data-rx-cached="1"':'')+'>'+esc(s)+'</button>').join('')+'</div></form>';
    let out='';
    if(a.state==='loading')out='<section class="card pad rx-answer" aria-busy="true"><p class="rx-muted">Finding the relevant provisions…</p></section>';
    else if(a.state==='unavailable')out='<section class="card pad rx-answer rx-empty" data-ask-state="unavailable"><h2>Ask DealSpec is not available in this demonstration</h2><p>No question-answering service is connected to this packet, and live model inference is disabled in the public demo. DealSpec does not simulate an answer.</p><p class="rx-muted">You can still explore the structured findings on <button class="linky" data-page="rights">Investor Rights</button>, <button class="linky" data-page="rights-compare">Compare Investors</button> and <button class="linky" data-page="consents">Approvals &amp; Consents</button>.</p></section>';
    else if(a.state==='error')out='<section class="card pad rx-answer rx-empty" data-ask-state="error"><h2>No answer</h2><p>'+esc(a.error)+'</p></section>';
    else if(a.state==='done'&&a.result){
      const r=a.result;
      if(r.state==='unavailable'&&!r.paragraphs)out='<section class="card pad rx-answer rx-empty" data-ask-state="unavailable"><h2>Answer not shown</h2><p>'+esc(r.reason)+'</p></section>';
      else{
        const live=r.mode==='live_model';
        const badge=r.review==='human_reviewed'?tagHtml('Human-reviewed','info'):live&&r.cached?'<span class="tag rx-ai-tag">Cached AI answer · provisional</span>':live?'<span class="tag rx-ai-tag">AI answer · provisional</span>':tagHtml(ASK_MODE[r.mode][0],ASK_MODE[r.mode][1]);
        const head={answered:'Answer',insufficient_evidence:'Not enough evidence to answer',out_of_scope:'Outside the scope of these documents',unavailable:'Answer unavailable'}[r.state];
        const blocks=(t,items)=>items.length?'<div class="rx-block"><h4>'+t+'</h4><ul>'+items.map(i=>'<li>'+esc(i.text)+' '+sourceButtons(i.evidence,2)+'</li>').join('')+'</ul></div>':'';
        out='<section class="card rx-answer" data-ask-state="'+esc(r.state)+'" data-ask-mode="'+esc(r.mode)+'"><div class="rx-section-head"><div><h2>'+esc(head)+'</h2><p class="rx-muted">'+(r.review==='human_reviewed'?'Reviewed by '+esc(r.reviewer||'a reviewer')+' (identity not authenticated). Still not legal advice.':r.mode==='deterministic_demo'?'Assembled deterministically from the structured findings for demonstration. Not a live model answer and not legal advice.':live&&r.cached?'Written earlier by '+esc(r.model||'a language model')+' from these documents and replayed from storage — no model was called for this question. Not verified and not legal advice.':'Written by '+esc(r.model||'a language model')+' from these documents just now. Not verified and not legal advice.')+'</p></div>'+badge+'</div>'+
          (r.fixture?'<div class="rx-fixture rx-pad-s" role="alert"><strong>Design fixture</strong> — illustrative answer used to build this interface.</div>':'')+
          '<div class="rx-paras">'+r.paragraphs.map(p=>'<div class="rx-para"><p>'+esc(p.text)+'</p>'+citeChips(p.citations)+'</div>').join('')+
          (r.state!=='answered'&&!r.paragraphs.length?'<p class="rx-pad-s">The supplied documents do not contain enough traceable evidence to answer this question.</p>':'')+'</div>'+
          '<div class="rx-pad">'+blocks('Important conditions',r.conditions)+blocks('Exceptions',r.exceptions)+(r.uncertainty.length?'<div class="rx-block"><h4>Uncertainty</h4><ul>'+r.uncertainty.map(u=>'<li>'+esc(u)+'</li>').join('')+'</ul></div>':'')+
          (r.omitted?'<p class="rx-insufficient" data-ask-omitted="'+r.omitted+'">'+plural(r.omitted,'statement was','statements were')+' omitted because '+(r.omitted===1?'its':'their')+' cited source could not be located.</p>':'')+'</div></section>';
      }
    }
    return heading('Ask DealSpec')+assurance(null,' Answers are interpretations of the cited provisions, not verified legal conclusions.')+form+out;
  }

  /* ---------- Dispatch ---------- */
  function render(page,rep){
    switch(page){case 'rights-compare':return comparePage(rep);case 'rights-history':return historyPage(rep);case 'consents':return consentPage(rep);case 'ask':return askPage(rep);default:return overviewPage(rep)}
  }
  function searchEntries(rep){const m=model(rep);if(m.state!=='available')return [];return m.rights.map(r=>['Investor right — '+r.title,'data-page="rights"'])}

  /* ---------- Events ---------- */
  document.addEventListener('click',e=>{
    const t=e.target;
    const jump=t.closest?.('[data-rx-jump]');
    if(jump){const el=document.getElementById(jump.dataset.rxJump);if(el){el.scrollIntoView({block:'start',behavior:'smooth'});el.focus({preventScroll:true})}return}
    const act=t.closest?.('[data-rx-action]');if(act){ui.action=act.dataset.rxAction;rerender();return}
    const sample=t.closest?.('[data-rx-sample]');if(sample){ui.ask.question=sample.dataset.rxSample;if(sample.dataset.rxCached){ui.ask.investors=[];submitAsk()}else{rerender();document.querySelector('[data-rx-ask-q]')?.focus()}return}
    const src=t.closest?.('.rx-source');
    if(src&&window.DealSpecEvidence&&typeof window.DealSpecEvidence.open==='function'){
      e.stopImmediatePropagation();e.preventDefault();
      window.DealSpecEvidence.open({document_id:src.dataset.doc,section_id:src.dataset.sec,start:src.dataset.start?Number(src.dataset.start):null,end:src.dataset.end?Number(src.dataset.end):null,quote:src.dataset.quote||null,raw_sha256:src.dataset.raw||null,origin:'rights'});
    }
  },true);
  document.addEventListener('change',e=>{
    const t=e.target;
    if(t.matches?.('[data-rx-compare]')){const id=t.dataset.rxCompare;ui.compare=t.checked?[...new Set([...(ui.compare||[]),id])]:(ui.compare||[]).filter(x=>x!==id);rerender()}
    else if(t.matches?.('[data-rx-diff-only]')){ui.diffOnly=t.checked;rerender()}
    else if(t.matches?.('[data-rx-history-investor]')){ui.historyInvestor=t.value;rerender()}
    else if(t.matches?.('[data-rx-ask-inv]')){const id=t.dataset.rxAskInv;ui.ask.investors=t.checked?[...new Set([...ui.ask.investors,id])]:ui.ask.investors.filter(x=>x!==id);ui.ask.question=document.querySelector('[data-rx-ask-q]')?.value??ui.ask.question;rerender()}
  });
  document.addEventListener('input',e=>{if(e.target.matches?.('[data-rx-ask-q]'))ui.ask.question=e.target.value});
  document.addEventListener('submit',e=>{if(e.target.matches?.('[data-rx-ask]')){e.preventDefault();submitAsk()}});

  window.DealSpecRights={SCHEMA,ENDPOINT,PAGES,isPage:id=>PAGES.some(p=>p[0]===id),render,model,modelFrom,relationFor,searchEntries};
})();
