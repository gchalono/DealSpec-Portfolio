'use strict';
/* Financing Documents: document library, viewer and source citations.
 *
 * Public entry points (contract dealspec-source-citation-0.1):
 *   DealSpecEvidence.open(ev)    open the cited passage in the viewer
 *   DealSpecEvidence.label(ev)   readable citation, e.g. "Investors’ Rights Agreement § 3.1 — …"
 *   DealSpecEvidence.resolve(ev) {citation, stale, reason}
 *   DealSpecEvidence.button(ev, text?) HTML for a "View Source" button
 * ev: {document_id, section_id?, start?, end?, quote?, raw_sha256?, origin?}
 *   start/end are parser projection offsets (as in report evidence), never trusted
 *   as original offsets; they are looked up in report.citation_index.
 *
 * Everything is rendered with DOM text nodes; no source text is parsed as HTML.
 * Uses app.js globals at call time: report, state, esc, tag, btn, heading, changePage.
 */
(function(){
  const cache = {library: null, librarySnapshot: null, views: new Map()};
  const h = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const node = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
  const currentDoc = (id) => (report?.documents || []).find(d => d.id === id);
  const shortTitle = (id) => { const d = currentDoc(id); return d?.short_title || d?.display_name || 'Source document'; };

  function resolve(ev){
    if (!ev || !ev.document_id) return {citation: null, stale: false, reason: 'No source reference'};
    const doc = currentDoc(ev.document_id);
    if (!doc) return {citation: null, stale: true, reason: 'This document is not in the current packet.'};
    if (ev.raw_sha256 && ev.raw_sha256 !== doc.raw_sha256) return {citation: null, stale: true, reason: 'The source changed after this finding was made.'};
    const index = report?.citation_index?.citations || {};
    if (Number.isInteger(ev.start) && Number.isInteger(ev.end)) {
      const citation = index[ev.document_id + ':' + ev.start + ':' + ev.end];
      if (citation) return {citation, stale: false, reason: ''};
    }
    return {citation: null, stale: false, reason: ''};
  }

  function label(ev){
    const r = resolve(ev);
    if (r.citation) return r.citation.display;
    if (r.stale) return shortTitle(ev.document_id) + ' — source changed';
    const sec = ev.section_id && !/^(review-only|canonical-html|page-|body-)/.test(ev.section_id) ? ' § ' + ev.section_id : '';
    return shortTitle(ev.document_id) + sec;
  }

  function button(ev, text){
    const payload = {document_id: ev.document_id, section_id: ev.section_id, start: ev.start, end: ev.end,
                     quote: ev.quote, raw_sha256: ev.raw_sha256, origin: ev.origin};
    return '<button class="linky view-source" data-evidence="' + h(JSON.stringify(payload)) + '" title="' + h(label(ev)) + '">' + h(text || label(ev)) + '</button>';
  }

  function open(ev){
    const r = resolve(ev);
    state.doc = ev.document_id;
    state.section = r.citation ? r.citation.section.id : (ev.section_id || null);
    state.docCite = {document_id: ev.document_id, section_id: state.section, quote: ev.quote || null,
                     start: r.citation ? r.citation.span.start : null, end: r.citation ? r.citation.span.end : null,
                     display: r.citation ? r.citation.display : label(ev), stale: r.stale, reason: r.reason,
                     origin: ev.origin || null};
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

  async function loadView(id){
    const doc = currentDoc(id), key = id + ':' + (doc?.raw_sha256 || '');
    if (cache.views.has(key)) return cache.views.get(key);
    const response = await fetch('/api/document?' + new URLSearchParams({id}));
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Document unavailable');
    cache.views.set(key, data);
    return data;
  }

  function page(){
    return heading('Documents', 'Financing Documents',
      'The financing packet as agreements you can read. Findings open here at the exact supporting passage.',
      '<span class="tag modeled">Sample Documents</span>') +
      '<div class="docs-layout"><nav class="docs-library card" id="docs-library" aria-label="Document library"><p class="smalltext">Loading document library…</p></nav>' +
      '<section class="docs-viewer card" id="docs-viewer" aria-label="Document viewer" aria-live="polite"><p class="smalltext">Select a document.</p></section>' +
      '<aside class="docs-refs card" id="docs-refs" aria-label="Passages cited by findings"></aside></div>';
  }

  function libraryPanel(lib){
    const panel = document.getElementById('docs-library'); if (!panel) return;
    panel.innerHTML = '<div class="docs-sample-note"><strong>Sample Documents</strong><span>' + h(lib.packet?.status || 'Fictional sample packet') + '</span></div>' +
      lib.groups.map(g => '<div class="docs-group"><h2>' + h(g.name) + '</h2><ul>' + g.documents.map(d =>
        '<li><button class="docs-item' + (d.document_id === state.doc ? ' active' : '') + '" data-doc-open="' + h(d.document_id) + '"' + (d.document_id === state.doc ? ' aria-current="true"' : '') + '><span class="docs-item-title">' + h(d.display_name) + '</span><span class="docs-item-meta">' + h(d.completeness) + (d.sample ? ' · sample' : '') + '</span></button></li>').join('') + '</ul></div>').join('');
  }

  function provenance(view, lib){
    const refs = (lib.provenance?.structural_references || []).map(r => '<li><a href="' + h(r.url) + '" rel="noopener noreferrer" target="_blank">' + h(r.name) + '</a> — ' + h(r.reuse_basis) + '</li>').join('');
    return '<details class="docs-provenance"><summary>Revision and provenance</summary><dl>' +
      '<dt>Status</dt><dd>' + h(view.sample ? 'Sample document — fictional, unexecuted' : 'Supplied document; authenticity not established') + '</dd>' +
      '<dt>Completeness</dt><dd>' + h(view.completeness || 'unknown') + (view.omitted && view.omitted !== 'none' ? ' — omitted: ' + h(view.omitted) : '') + '</dd>' +
      '<dt>Packet version</dt><dd>' + h(view.revision.packet_version || 'not a sample packet document') + '</dd>' +
      '<dt>Source SHA-256</dt><dd><code>' + h(view.revision.raw_sha256) + '</code></dd>' +
      '<dt>Workspace revision</dt><dd><code>' + h(view.revision.snapshot_id) + '</code></dd>' +
      '<dt>Text projection</dt><dd>' + h(view.revision.projection_state === 'available' ? 'Available to analysis' : 'Review only (tables need human review)') + '</dd>' +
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
    const mark = node('mark', 'doc-cite', run.text.slice(a, b));
    frag.append(mark);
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

  function citedBy(view, lib){
    const panel = document.getElementById('docs-refs'); if (!panel) return;
    const index = report.citation_index?.citations || {};
    const items = [];
    for (const c of report.review_only_candidates || []) {
      const ev = (c.evidence || [])[0];
      if (!ev || ev.document_id !== view.document_id) continue;
      const cite = index[ev.document_id + ':' + ev.start + ':' + ev.end];
      const holder = c.identity?.holder ? ' · ' + c.identity.holder : '';
      items.push({title: String(c.key).replaceAll('_', ' ') + ' ' + c.value + holder, where: cite ? cite.section.label : '', ev: {...ev, origin: 'purchase-review'}});
    }
    const planted = (lib.designed_discrepancies || []).filter(d => d.evidence.some(e => e.document_id === view.document_id));
    panel.innerHTML = '<h2>Cited passages</h2>' +
      (items.length ? '<p class="smalltext">Purchase-review values extracted from this document (review only, not verified).</p><ul class="docs-ref-list">' + items.map(i => '<li><span>' + h(i.title) + '</span>' + button(i.ev, 'View Source' + (i.where ? ' · ' + i.where : '')) + '</li>').join('') + '</ul>' : '<p class="smalltext">No purchase-review value cites this document.</p>') +
      (planted.length ? '<h3>Planted sample discrepancies</h3><p class="smalltext">Documented in the sample packet so DealSpec’s checks have something real to find. This list is packet documentation, not DealSpec analysis output.</p><ul class="docs-ref-list">' + planted.map(d => '<li><strong>' + h(d.id) + '</strong> <span>' + h(d.summary) + '</span><span class="docs-ref-actions">' + d.evidence.map(e => button({...e, origin: 'sample-discrepancy'}, 'View Source · ' + shortTitle(e.document_id) + (e.section_id ? ' § ' + e.section_id : ''))).join('') + '</span></li>').join('') + '</ul>' : '');
  }

  async function mount(){
    const viewer = document.getElementById('docs-viewer'); if (!viewer) return;
    let lib;
    try { lib = await loadLibrary(); } catch (error) { viewer.innerHTML = '<p class="calc-error" role="alert">' + h(error.message) + '</p>'; return; }
    const all = lib.groups.flatMap(g => g.documents);
    if (!all.some(d => d.document_id === state.doc)) state.doc = all[0]?.document_id;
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
    let view;
    try { view = await loadView(state.doc); } catch (error) { viewer.innerHTML = '<p class="calc-error" role="alert">' + h(error.message) + '</p>'; viewer.setAttribute('aria-busy', 'false'); return; }
    const cite = state.docCite && state.docCite.document_id === view.document_id ? state.docCite : null;
    let span = cite && Number.isInteger(cite.start) ? {start: cite.start, end: cite.end} : null;
    if (cite && !span && cite.quote && !cite.stale) span = findQuote(view, cite.section_id, cite.quote) || findQuote(view, null, cite.quote);
    const section = view.sections.find(s => s.id === (cite?.section_id || state.section));
    viewer.innerHTML = '<div class="docs-head"><div><p class="eyebrow">' + h(entry.group) + '</p><h2>' + h(view.display_name) + '</h2></div><div class="docs-tags">' + (view.sample ? '<span class="tag modeled">Sample · fictional</span>' : '') + '<span class="tag neutral">' + h(view.completeness || 'unknown') + '</span></div></div>' +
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
    if (t.dataset.docOpen) { state.doc = t.dataset.docOpen; state.section = null; state.docCite = null; mount(); document.getElementById('docs-viewer')?.scrollIntoView({block: 'start'}); return; }
    if (t.dataset.docSection) { state.section = t.dataset.docSection; state.docCite = null; mount(); return; }
    if (t.id === 'docs-clear-cite') { state.docCite = null; mount(); }
  }, true);

  window.DealSpecEvidence = {open, label, resolve, button};
  window.DealSpecDocuments = {page, mount};
})();
