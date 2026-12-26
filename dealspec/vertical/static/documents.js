'use strict';
/* Financing Documents: round-by-round document library, viewer and source citations.
 *
 * Public entry points (contract dealspec-source-citation-0.2, docs/document-evidence.md):
 *   DealSpecEvidence.open(ev)    open the cited passage in the viewer
 *   DealSpecEvidence.label(ev)   readable citation, e.g. "Investors’ Rights Agreement § 3.1 — …"
 *   DealSpecEvidence.resolve(ev) {citation, stale, historical, reason}
 *   DealSpecEvidence.button(ev, text?) HTML for a "View Source" button
 * ev: {document_id, section_id?, start?, end?, quote?, raw_sha256?, span?, origin?}
 *   start/end are parser projection offsets (as in report evidence); they are only
 *   used as keys into report.citation_index. span {start,end} is an original-source
 *   span from a resolved citation (financing_history, cite()).
 *   An ev whose raw_sha256 differs from the current document opens that stored
 *   version, labelled as historical, or reports it unavailable. It is never
 *   silently redirected to the current text.
 *
 * Everything is rendered with DOM text nodes; no source text is parsed as HTML.
 * Uses app.js globals at call time: report, state, heading, changePage.
 */
(function(){
  const cache = {library: null, librarySnapshot: null, views: new Map()};
  const ui = {round: 'all'};
  const h = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const node = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
  const currentDoc = (id) => (report?.documents || []).find(d => d.id === id);
  const shortTitle = (id) => { const d = currentDoc(id); return d?.short_title || d?.display_name || 'Source document'; };
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const day = (iso) => { const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || ''); return m ? MONTHS[+m[2] - 1] + ' ' + (+m[3]) + ', ' + m[1] : ''; };
  const STATUS = {current: ['Current', 'ok'], superseded: ['Superseded', 'neutral'], historical: ['Historical', 'neutral'],
                  partly_terminated_partly_unresolved: ['Partly terminated · open question', 'warn']};
  const REL = {amends_and_restates: ['Amends and restates', 'Amended and restated by'], waives: ['Waives a provision of', 'Provision waived by'],
               expressly_does_not_amend: ['Expressly does not amend', 'Expressly not amended by'], incorporates_definitions_from: ['Uses definitions from', 'Definitions used by'],
               references: ['Cross-references', 'Cross-referenced by'], acknowledges: ['Acknowledges', 'Acknowledged by'],
               termination_trigger: ['Triggers termination terms of', 'Termination terms triggered by'], exhibit_of: ['Exhibit to', 'Has exhibit']};

  function indexed(key){
    const index = report?.citation_index || {};
    const item = (index.citations || {})[key];
    if (!item) return null;
    return index.form === 'compact' ? {...(index.documents || {})[item.document_id], ...item} : item;
  }

  function resolve(ev){
    if (!ev || !ev.document_id) return {citation: null, stale: false, historical: false, reason: 'No source reference'};
    const doc = currentDoc(ev.document_id);
    if (!doc) return {citation: null, stale: true, historical: false, reason: 'This document is not in the current packet.'};
    if (ev.raw_sha256 && ev.raw_sha256 !== doc.raw_sha256) return {citation: null, stale: true, historical: true, reason: 'The cited version differs from the current document.'};
    if (ev.span && Number.isInteger(ev.span.start)) return {citation: null, span: ev.span, stale: false, historical: false, reason: ''};
    if (Number.isInteger(ev.start) && Number.isInteger(ev.end)) {
      const citation = indexed(ev.document_id + ':' + ev.start + ':' + ev.end);
      if (citation) return {citation, stale: false, historical: false, reason: ''};
    }
    return {citation: null, stale: false, historical: false, reason: ''};
  }

  function label(ev){
    const r = resolve(ev);
    if (r.citation) return r.citation.display;
    if (ev.display) return ev.display;
    if (r.historical) return shortTitle(ev.document_id) + ' — earlier version';
    if (r.stale) return shortTitle(ev.document_id) + ' — source changed';
    const sec = ev.section_id && !/^(review-only|canonical-html|page-|body-)/.test(ev.section_id) ? ' § ' + ev.section_id : '';
    return shortTitle(ev.document_id) + sec;
  }

  function button(ev, text){
    const payload = {document_id: ev.document_id, section_id: ev.section_id, start: ev.start, end: ev.end,
                     quote: ev.quote, raw_sha256: ev.raw_sha256, span: ev.span, display: ev.display, origin: ev.origin};
    return '<button class="linky view-source" data-evidence="' + h(JSON.stringify(payload)) + '" title="' + h(label(ev)) + '">' + h(text || label(ev)) + '</button>';
  }

  // A resolved financing-history citation as a View Source payload.
  const citeEv = (c, origin) => c.state === 'resolved'
    ? {document_id: c.document_id, section_id: c.section.id, quote: c.span.quote, raw_sha256: c.revision.raw_sha256, span: {start: c.span.start, end: c.span.end}, display: c.display, origin}
    : {document_id: c.document_id, section_id: c.section_id, quote: c.quote, origin};

  function open(ev){
    const r = resolve(ev);
    state.doc = ev.document_id;
    state.section = r.citation ? r.citation.section.id : (ev.section_id || null);
    const span = r.citation ? r.citation.span : (r.span || null);
    state.docCite = {document_id: ev.document_id, section_id: state.section, quote: ev.quote || null,
                     start: span ? span.start : null, end: span ? span.end : null,
                     display: r.citation ? r.citation.display : label(ev), stale: r.stale && !r.historical, reason: r.reason,
                     version: r.historical ? ev.raw_sha256 : null, origin: ev.origin || null};
    state.docVersion = r.historical ? ev.raw_sha256 : null;
    if (state.page === 'documents') { mount(); } else { changePage('documents'); }
  }

  async function loadLibrary(){
    if (cache.library && cache.librarySnapshot === report.snapshot_id) return cache.library;
    const response = await fetch('/api/documents');
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Document library unavailable');
    cache.library = data; cache.librarySnapshot = report.snapshot_id;
    return data;
  }

  async function loadView(id, version){
    const doc = currentDoc(id), key = id + ':' + (version || doc?.raw_sha256 || '');
    if (cache.views.has(key)) return cache.views.get(key);
    const params = {id}; if (version) params.raw_sha256 = version;
    const response = await fetch('/api/document?' + new URLSearchParams(params));
    const data = await response.json();
    if (!response.ok) throw Error(version ? 'The cited earlier version is not stored in this workspace, so it cannot be shown. DealSpec does not substitute the current text.' : (data.error || 'Document unavailable'));
    cache.views.set(key, data);
    return data;
  }

  function page(){
    const sp = report?.sample_packet;
    return heading('Documents', 'Financing Documents',
      (sp ? sp.company + ' — the ' + sp.round + ' agreements, round by round. ' : 'The financing packet as agreements you can read. ') + 'Findings open here at the exact supporting passage.',
      '<span class="tag modeled">Sample Documents</span>') +
      '<section class="docs-history card" id="docs-history" aria-label="Financing history"></section>' +
      '<div class="docs-layout"><nav class="docs-library card" id="docs-library" aria-label="Document library"><p class="smalltext">Loading document library…</p></nav>' +
      '<section class="docs-viewer card" id="docs-viewer" aria-label="Document viewer" aria-live="polite"><p class="smalltext">Select a document.</p></section>' +
      '<aside class="docs-refs card" id="docs-refs" aria-label="Related documents and cited passages"></aside></div>';
  }

  function historyStrip(lib){
    const panel = document.getElementById('docs-history'); if (!panel) return;
    const fh = report.financing_history;
    const rounds = (lib.rounds || []).filter(r => r.round_id);
    if (!rounds.length) { panel.remove(); return; }
    const investors = fh?.investors || [];
    const events = (fh?.relationships || []).filter(r => r.type === 'amends_and_restates');
    panel.innerHTML = '<div class="docs-history-head"><div><p class="eyebrow">Company</p><h2>' + h(lib.company?.name || '') + '</h2><p class="smalltext">' + h(lib.packet?.status || '') + '</p></div>' +
      '<div class="docs-round-filter" role="group" aria-label="Show documents for round">' +
      [['all', 'All rounds']].concat(rounds.map(r => [r.round_id, r.name])).map(([id, name]) => '<button class="button ' + (ui.round === id ? 'primary' : 'ghost') + '" data-docs-round="' + h(id) + '" aria-pressed="' + (ui.round === id) + '">' + h(name) + '</button>').join('') + '</div></div>' +
      '<ol class="docs-timeline">' + rounds.map(r => {
        const who = investors.filter(i => (i.rounds || []).includes(r.round_id)).map(i => i.display_name);
        const closings = (r.closings || []).map(c => c.label + ': ' + (c.date ? day(c.date) : (c.status === 'not_occurred_as_of' ? 'not yet occurred' + (c.deadline ? ' (deadline ' + day(c.deadline) + ')' : '') : c.status))).join(' · ');
        return '<li><p class="eyebrow">' + h(day(r.agreement_date)) + '</p><h3>' + h(r.name) + ' · $' + h(r.price_per_share) + ' per share</h3><p class="smalltext">' + h(closings) + '</p><p class="smalltext">Investors: ' + h(who.join('; ')) + '</p></li>';
      }).join('') + '</ol>' +
      (events.length ? '<p class="smalltext docs-history-events">' + events.map(e => h(e.titles[e.from] + ' amends and restates ' + e.titles[e.to] + (e.effective_date ? ' (effective ' + day(e.effective_date) + ')' : ''))).join(' · ') + '</p>' : '');
  }

  function statusTag(item){
    const s = STATUS[item.version_status || item.status];
    return s ? '<span class="tag ' + s[1] + '">' + h(s[0]) + '</span>' : '';
  }

  function libraryPanel(lib){
    const panel = document.getElementById('docs-library'); if (!panel) return;
    const rounds = (lib.rounds && lib.rounds.length ? lib.rounds : [{round_id: null, name: '', groups: lib.groups}])
      .filter(r => ui.round === 'all' || r.round_id === ui.round || r.round_id === null && ui.round === 'all');
    panel.innerHTML = '<div class="docs-sample-note"><strong>Sample Documents</strong><span>Fictional, abridged and unexecuted. Omitted provisions are marked in each document.</span></div>' +
      rounds.map(r => '<div class="docs-round">' + (r.name ? '<h2 class="docs-round-name">' + h(r.name) + (r.agreement_date ? ' <span>' + h(day(r.agreement_date)) + '</span>' : '') + '</h2>' : '') +
        r.groups.map(g => '<div class="docs-group"><h3>' + h(g.name) + '</h3><ul>' + g.documents.map(d =>
          '<li><button class="docs-item' + (d.document_id === state.doc ? ' active' : '') + '" data-doc-open="' + h(d.document_id) + '"' + (d.document_id === state.doc ? ' aria-current="true"' : '') + '><span class="docs-item-title">' + h(d.short_title || d.display_name) + '</span><span class="docs-item-meta">' + h(d.completeness) + (d.effective_date ? ' · ' + h(day(d.effective_date)) : '') + '</span>' + statusTag(d) + '</button></li>').join('') + '</ul></div>').join('') + '</div>').join('');
  }

  function provenance(view, lib){
    const refs = (lib.provenance?.structural_references || []).map(r => '<li><a href="' + h(r.url) + '" rel="noopener noreferrer" target="_blank">' + h(r.name) + '</a> — ' + h(r.reuse_basis) + '</li>').join('');
    const rv = view.revision;
    return '<details class="docs-provenance"><summary>Revision and provenance</summary><dl>' +
      '<dt>Status</dt><dd>' + h(view.sample ? 'Sample document — fictional, unexecuted' : 'Supplied document; authenticity not established') + '</dd>' +
      (rv.version_label ? '<dt>Version</dt><dd>' + h(rv.version_label) + (rv.version_status ? ' · ' + h((STATUS[rv.version_status] || [rv.version_status])[0]) : '') + '</dd>' : '') +
      (rv.execution_date ? '<dt>Agreement date</dt><dd>' + h(day(rv.execution_date)) + '</dd>' : '') +
      (rv.effective_date ? '<dt>Effective date</dt><dd>' + h(day(rv.effective_date)) + (rv.date_basis ? ' — ' + h(rv.date_basis) : '') + '</dd>' : '') +
      '<dt>Completeness</dt><dd>' + h(view.completeness || 'unknown') + (view.omitted && view.omitted !== 'none' ? ' — omitted: ' + h(view.omitted) : '') + '</dd>' +
      '<dt>Packet version</dt><dd>' + h(rv.packet_version || 'not a sample packet document') + '</dd>' +
      '<dt>Source SHA-256</dt><dd><code>' + h(rv.raw_sha256) + '</code></dd>' +
      '<dt>Workspace revision</dt><dd><code>' + h(rv.snapshot_id) + '</code></dd>' +
      '<dt>Text projection</dt><dd>' + h(rv.projection_state === 'available' ? 'Available to analysis' : 'Review only (tables need human review)') + '</dd>' +
      '</dl>' + (view.sample ? '<p class="smalltext">' + h(lib.provenance?.authorship || '') + '</p><ul class="docs-prov-list">' + refs + '</ul>' : '') + '</details>';
  }

  function findQuote(view, sectionId, quote){
    const hits = [];
    for (const block of view.blocks) {
      if (sectionId && block.section_id !== sectionId) continue;
      const runs = block.kind === 'table' ? block.rows.flat().flatMap(c => c.runs) : block.runs;
      for (const run of runs) {
        let at = run.text.indexOf(quote);
        while (at >= 0) { hits.push({start: run.start + at, end: run.start + at + quote.length}); at = run.text.indexOf(quote, at + 1); }
      }
    }
    return hits.length === 1 ? hits[0] : null;
  }

  function runNode(run, span){
    if (!span || run.end <= span.start || span.end <= run.start) return document.createTextNode(run.text);
    const frag = document.createDocumentFragment();
    const a = Math.max(0, span.start - run.start), b = Math.min(run.text.length, span.end - run.start);
    if (a > 0) frag.append(run.text.slice(0, a));
    frag.append(node('mark', 'doc-cite', run.text.slice(a, b)));
    if (b < run.text.length) frag.append(run.text.slice(b));
    return frag;
  }

  function body(view, span){
    const wrap = node('div', 'docs-body');
    const headingIds = new Map(view.sections.map(s => [s.start, s.id]));
    for (const block of view.blocks) {
      let el;
      if (block.kind === 'table') {
        el = node('div', 'docs-table-wrap'); const table = node('table', 'docs-table');
        block.rows.forEach((row, i) => { const tr = node('tr'); row.forEach(cell => { const c = node(i === 0 ? 'th' : 'td'); if (i === 0) c.scope = 'col'; cell.runs.forEach((r, k) => { if (k) c.append(' '); c.append(runNode(r, span)); }); tr.append(c); }); table.append(tr); });
        el.append(table);
      } else {
        el = node(block.kind === 'li' ? 'p' : block.kind, 'docs-block docs-' + block.kind);
        block.runs.forEach((r, k) => { if (k) el.append(' '); el.append(runNode(r, span)); });
        const sid = headingIds.get(block.runs[0]?.start);
        if (sid !== undefined && /^h[1-4]$/.test(block.kind)) { el.id = 'doc-sec-' + view.document_id + '-' + sid.replace(/[^A-Za-z0-9.()-]/g, '_'); el.tabIndex = -1; }
      }
      if (block.section_id === state.section && state.docCite && !span) el.classList.add('docs-section-focus');
      wrap.append(el);
    }
    return wrap;
  }

  function relationsHtml(view, lib){
    const rels = (lib.relationships || []).filter(r => r.from === view.document_id || r.to === view.document_id || (Array.isArray(r.to) && r.to.includes(view.document_id)));
    if (!rels.length) return '';
    return '<h2>How this document relates</h2><ul class="docs-ref-list">' + rels.map(r => {
      const outgoing = r.from === view.document_id;
      const others = outgoing ? (Array.isArray(r.to) ? r.to : [r.to]) : [r.from];
      const verb = (REL[r.type] || [r.type, r.type])[outgoing ? 0 : 1];
      const scope = r.target_section ? (outgoing ? ' § ' + r.target_section : ' (this document § ' + r.target_section + ')') : '';
      const state_ = r.status === 'unresolved' ? ' <span class="tag warn">Unresolved</span>' : (r.status === 'triggered' ? ' <span class="tag neutral">Triggered</span>' : '');
      const ev = (r.evidence || []).map(c => button(citeEv(c, 'relationship'), 'View Source · ' + (c.state === 'resolved' ? c.display : shortTitle(c.document_id) + ' (not located)'))).join('');
      return '<li><span>' + h(verb) + ' ' + others.map(o => '<button class="linky" data-doc-open="' + h(o) + '">' + h((r.titles || {})[o] || shortTitle(o)) + '</button>').join(', ') + h(scope) + (r.effective_date ? ' · ' + h(day(r.effective_date)) : '') + state_ + '</span><span class="docs-ref-actions">' + ev + '</span></li>';
    }).join('') + '</ul>';
  }

  function citedBy(view, lib){
    const panel = document.getElementById('docs-refs'); if (!panel) return;
    const items = [];
    for (const c of report.review_only_candidates || []) {
      const ev = (c.evidence || [])[0];
      if (!ev || ev.document_id !== view.document_id || !view.revision.current_in_workspace) continue;
      const cite = indexed(ev.document_id + ':' + ev.start + ':' + ev.end);
      const holder = c.identity?.holder ? ' · ' + c.identity.holder : '';
      items.push({title: String(c.key).replaceAll('_', ' ') + ' ' + c.value + holder, where: cite ? cite.section.label : '', ev: {...ev, origin: 'purchase-review'}});
    }
    const planted = (lib.designed_issues || []).filter(d => d.evidence.some(e => e.document_id === view.document_id));
    const missing = (lib.referenced_documents_not_included || []).filter(m => m.referenced_by === view.document_id);
    panel.innerHTML = relationsHtml(view, lib) +
      '<h2>Cited passages</h2>' +
      (items.length ? '<p class="smalltext">Purchase-review values extracted from this document (review only, not verified).</p><ul class="docs-ref-list">' + items.map(i => '<li><span>' + h(i.title) + '</span>' + button(i.ev, 'View Source' + (i.where ? ' · ' + i.where : '')) + '</li>').join('') + '</ul>' : '<p class="smalltext">No purchase-review value cites this document.</p>') +
      (missing.length ? '<h3>Referenced but not in the packet</h3><ul class="docs-ref-list">' + missing.map(m => '<li><span>' + h(m.label) + (m.note ? ' — ' + h(m.note) : '') + '</span></li>').join('') + '</ul>' : '') +
      (planted.length ? '<h3>Planted sample issues</h3><p class="smalltext">The packet’s answer key for its deliberately planted issues. This is documentation, not DealSpec analysis output.</p><ul class="docs-ref-list">' + planted.map(d => '<li><strong>' + h(d.id) + '</strong> <span>' + h(d.expected_finding) + '</span><span class="smalltext">Expected review state: ' + h(String(d.expected_review_state).replaceAll('_', ' ')) + '</span><span class="docs-ref-actions">' + d.evidence.map(c => button(citeEv(c, 'sample-issue'), 'View Source · ' + (c.state === 'resolved' ? c.display : shortTitle(c.document_id)))).join('') + '</span></li>').join('') + '</ul>' : '');
  }

  async function mount(){
    const viewer = document.getElementById('docs-viewer'); if (!viewer) return;
    let lib;
    try { lib = await loadLibrary(); } catch (error) { viewer.innerHTML = '<p class="calc-error" role="alert">' + h(error.message) + '</p>'; return; }
    historyStrip(lib);
    const all = (lib.groups || []).flatMap(g => g.documents);
    if (!all.some(d => d.document_id === state.doc)) {
      const cited = state.docCite && state.docCite.document_id === state.doc ? state.doc : null;
      state.doc = all[0]?.document_id; state.docVersion = null;
      if (cited) {
        // Fail closed: never show a different document in place of the one cited.
        state.docCite = null; libraryPanel(lib);
        viewer.innerHTML = '<div class="docs-cite stale" role="status" data-doc-missing="' + h(cited) + '"><strong>Cited document not in this packet</strong><p>The cited source (' + h(cited) + ') is not among the documents in this workspace, so it cannot be shown. DealSpec does not substitute another document.</p></div>';
        return;
      }
    }
    libraryPanel(lib);
    const entry = all.find(d => d.document_id === state.doc);
    if (!entry) { viewer.innerHTML = '<p>No documents in this packet.</p>'; return; }
    if (!entry.viewer_available) {
      const doc = currentDoc(entry.document_id);
      viewer.innerHTML = '<h2>' + h(entry.display_name) + '</h2><p class="smalltext">No formatted viewer for this format; showing the parser text projection by section.</p>' +
        (doc?.sections || []).map(s => '<section class="clause"><h3>' + h(s.id) + '</h3><p>' + h(s.text) + '</p></section>').join('');
      return;
    }
    viewer.setAttribute('aria-busy', 'true');
    const version = state.docVersion || null;
    let view;
    try { view = await loadView(state.doc, version); }
    catch (error) {
      viewer.innerHTML = '<div class="docs-cite stale" role="status"><strong>Cited version unavailable</strong><p>' + h(error.message) + '</p><button class="button ghost" data-doc-current="' + h(state.doc) + '">Open the current version instead</button></div>';
      viewer.setAttribute('aria-busy', 'false'); return;
    }
    const historical = view.revision.current_in_workspace === false;
    const cite = state.docCite && state.docCite.document_id === view.document_id ? state.docCite : null;
    let span = cite && Number.isInteger(cite.start) ? {start: cite.start, end: cite.end} : null;
    if (cite && !span && cite.quote && !cite.stale) span = findQuote(view, cite.section_id, cite.quote) || findQuote(view, null, cite.quote);
    const section = view.sections.find(s => s.id === (cite?.section_id || state.section));
    const rv = view.revision;
    viewer.innerHTML = '<div class="docs-head"><div><p class="eyebrow">' + h([view.round_name, entry.group].filter(Boolean).join(' · ')) + '</p><h2>' + h(view.display_name) + '</h2>' +
      '<p class="smalltext docs-version">' + h([rv.version_label, rv.execution_date ? 'dated ' + day(rv.execution_date) : '', rv.effective_date && rv.effective_date !== rv.execution_date ? 'effective ' + day(rv.effective_date) : ''].filter(Boolean).join(' · ')) + '</p></div>' +
      '<div class="docs-tags">' + (view.sample ? '<span class="tag modeled">Sample · fictional</span>' : '') + statusTag(rv) + '<span class="tag neutral">' + h(view.completeness || 'unknown') + '</span></div></div>' +
      (historical ? '<div class="docs-cite stale" role="status"><strong>Earlier version</strong> <span>This is the stored version the citation was made against, not the current text.</span><button class="button ghost" data-doc-current="' + h(view.document_id) + '">Open current version</button></div>' : '') +
      (view.sample ? '<p class="docs-banner">Sample document for demonstration. Not an executed or filed agreement' + (view.completeness === 'abridged' || view.completeness === 'excerpt' ? '; provisions are omitted where marked' : '') + '.</p>' : '') +
      (cite ? '<div class="docs-cite' + (cite.stale ? ' stale' : '') + '" role="status"><strong>' + h(cite.stale ? 'Source changed' : 'Cited passage') + '</strong> <span>' + h(cite.display || '') + '</span>' + (cite.stale ? '<p>' + h(cite.reason) + ' The current version is shown without a highlight.</p>' : (!span ? '<p>The exact span could not be located; showing the cited section.</p>' : '')) + '<button class="button ghost" id="docs-clear-cite">Clear</button></div>' : '') +
      provenance(view, lib) +
      '<details class="docs-outline"><summary>Contents (' + view.sections.length + ' sections)</summary><ol>' + view.sections.filter(s => s.kind !== 'preamble').map(s => '<li><button class="linky" data-doc-section="' + h(s.id) + '">' + h(s.label + (s.heading ? ' — ' + s.heading : '')) + '</button></li>').join('') + '</ol></details>';
    viewer.append(body(view, span));
    viewer.setAttribute('aria-busy', 'false');
    citedBy(view, lib);
    const target = viewer.querySelector('mark.doc-cite') || (section ? document.getElementById('doc-sec-' + view.document_id + '-' + section.id.replace(/[^A-Za-z0-9.()-]/g, '_')) : null);
    if (target) { target.scrollIntoView({block: 'center'}); if (target.tagName === 'MARK') target.closest('.docs-block, td, th')?.setAttribute('data-cited', 'true'); }
  }

  document.addEventListener('click', (e) => {
    const t = e.target.closest('button'); if (!t || typeof report === 'undefined' || !report) return;
    if (t.dataset.evidence) { e.stopPropagation(); try { open(JSON.parse(t.dataset.evidence)); } catch (_) { /* malformed button payload */ } return; }
    if (t.dataset.docOpen) { state.doc = t.dataset.docOpen; state.docVersion = null; state.section = null; state.docCite = null; mount(); document.getElementById('docs-viewer')?.scrollIntoView({block: 'start'}); return; }
    if (t.dataset.docCurrent) { state.doc = t.dataset.docCurrent; state.docVersion = null; state.docCite = null; mount(); return; }
    if (t.dataset.docsRound) { ui.round = t.dataset.docsRound; mount(); return; }
    if (t.dataset.docSection) { state.section = t.dataset.docSection; state.docCite = null; mount(); return; }
    if (t.id === 'docs-clear-cite') { state.docCite = null; mount(); }
  }, true);

  window.DealSpecEvidence = {open, label, resolve, button};
  window.DealSpecDocuments = {page, mount};
})();
