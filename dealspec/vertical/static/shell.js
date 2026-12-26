// DealSpec · product shell (Claude 1 workstream: core product experience & navigation).
//
// Company → Financing Round → Purchase Terms / Investor Rights / Economics / Documents / Review.
//
// Loaded after the feature modules (purchase_review.js, documents.js, rights.js) and
// before app.js. app.js asks the shell for its page list, navigation, header text and
// the pages the shell renders itself (Financing Rounds, Economics, Review, and a
// pending state for Investor Rights when that module is not loaded).
//
// Integration contract for other modules (ledger issue #9):
//   window.DealSpecRights = {PAGES, isPage(id), render(id, report), searchEntries(report), summary?(report, roundKey)}
//   DealSpecShell.selection() -> {round_key, investor_id}; DealSpecShell.select({...}) dispatches
//   a `dealspec:selection` event on document with the new selection as `detail`.
// Nothing here invents data: rounds, investors and amounts come from source candidates
// (or report.rounds / report.investors when the documents module supplies them).

const DealSpecShell = (() => {
  const isPublic = document.querySelector('meta[name="dealspec-public-demo"]')?.content === 'true';
  const selection = {round_key: null, investor_id: null, investors: null};

  const ICONS = {
    overview: '<path d="M3 11 12 4l9 7"/><path d="M5 10v10h14V10"/><path d="M10 20v-6h4v6"/>',
    rounds: '<path d="M4 19V9m6 10V5m6 14v-7m4 7H2"/>',
    'packet-analysis': '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/>',
    rights: '<path d="M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6l-8-3Z"/>',
    'rights-compare': '<path d="M7 4v16M17 4v16M3 8h8M13 16h8"/>',
    economics: '<path d="M3 3v18h18"/><path d="M7 15l4-4 3 3 5-6"/>',
    documents: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9zM14 3v6h6M8 13h8m-8 4h5"/>',
    review: '<path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/>',
  };
  const icon = id => '<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">' + (ICONS[id] || ICONS.documents) + '</svg>';

  const LEGACY = [['facts', 'Extracted facts'], ['findings', 'Discrepancies'], ['approval', 'IC verification'], ['waterfall', 'Liquidation waterfall'], ['timeline', 'Portfolio timeline']];
  const ROUND_SCOPED = new Set(['packet-analysis', 'rights', 'economics']);

  function rightsPages() {
    const pages = (window.DealSpecRights?.PAGES || []).filter(p => Array.isArray(p) && p[0]);
    const main = pages.find(p => p[0] === 'rights') || ['rights', 'Investor Rights'];
    return [main, ...pages.filter(p => p[0] !== 'rights')];
  }

  // [[id, label, group, child?]] in navigation order for the current mode.
  function structure() {
    const [rights, ...rightsChildren] = rightsPages();
    const out = [
      ['overview', 'Overview', 'company'],
      ['rounds', 'Financing Rounds', 'company'],
      ['packet-analysis', 'Purchase Terms', 'round'],
      ['economics', 'Economics', 'round'],
      ['documents', 'Documents', 'round'],
      [rights[0], rights[1], 'legal'],
      ...rightsChildren.map(p => [p[0], p[1], 'legal']),
      ['review', 'Review', 'review'],
    ];
    if (!isPublic) out.push(...LEGACY.map(([id, t]) => [id, t, 'advanced']));
    return out;
  }
  const pages = () => structure().map(([id, t]) => [id, t]);
  const allowed = id => structure().some(p => p[0] === id);
  const title = id => (structure().find(p => p[0] === id) || [])[1] || '';

  // ---------- company & rounds (from source data only) ----------
  const candidates = () => (typeof report !== 'undefined' && report?.review_only_candidates) || [];
  function company() {
    if (report?.company?.name) return report.company.name;
    const h = prHistory();
    if (h?.company?.name) return h.company.name;
    return candidates().find(c => c.identity?.company)?.identity.company || '';
  }
  function rounds() {
    const h = prHistory();
    if (h) return h.rounds;
    if (Array.isArray(report?.rounds) && report.rounds.length) {
      return report.rounds.map(r => ({key: r.round_key, name: r.display_name || r.round_key, security: r.security_class || '', date: r.closing_dates?.[0] || ''}));
    }
    const map = new Map();
    for (const c of candidates()) {
      const key = prRoundKeyOf(c);
      if (key && !map.has(key)) map.set(key, {key, name: c.identity?.financing_round || c.identity?.security_class, security: c.identity?.security_class || '', date: ''});
    }
    return [...map.values()];
  }
  function selectedRound() {
    const list = rounds();
    if (!list.length) return null;
    return list.some(r => r.key === selection.round_key) ? selection.round_key : list[0].key;
  }
  function selectedRoundInfo() { const key = selectedRound(); return rounds().find(r => r.key === key) || null; }
  // Shared selection (ledger #9): {company, round_id, round_key, investor_id, investors[]}.
  // round_id and round_key are the same value; investors[] is for multi-investor views.
  function currentSelection() {
    const round = selectedRound();
    return {company: company(), round_id: round, round_key: round, investor_id: selection.investor_id, investors: selection.investors ? [...selection.investors] : (selection.investor_id ? [selection.investor_id] : [])};
  }
  function select(change) {
    if ('round_id' in change && !('round_key' in change)) change = {...change, round_key: change.round_id};
    Object.assign(selection, change);
    if ('investor_id' in change && !('investors' in change)) selection.investors = null;
    const detail = currentSelection();
    if (typeof state !== 'undefined' && state) state.selection = detail;
    document.dispatchEvent(new CustomEvent('dealspec:selection', {detail}));
  }

  // ---------- header & navigation ----------
  function syncHeader() {
    if (!isPublic || typeof report === 'undefined' || !report) return;
    const name = company(), round = selectedRoundInfo();
    if (name) { $('#workspace-company').textContent = name; $('#crumb-company').textContent = name; document.querySelector('.company-icon').textContent = name.slice(0, 1).toUpperCase(); }
    $('#workspace-detail').textContent = (round ? round.name : 'No financing round identified') + ' · fictional sample';
  }

  function navHtml(current) {
    const groups = {company: 'COMPANY', round: 'SELECTED ROUND', legal: 'LEGAL ANALYSIS', review: 'REVIEW', advanced: 'ADVANCED TOOLS'};
    const items = structure(), round = selectedRoundInfo();
    const attention = typeof report !== 'undefined' && report ? reviewItems().length : 0;
    let html = '', group = null;
    for (const [id, text, g, child] of items) {
      if (g !== group) {
        group = g;
        html += '<div class="nav-label shell-nav-label">' + esc(groups[g]) + (g === 'round' ? '<span class="shell-nav-round">' + esc(round ? round.name : 'None identified') + '</span>' : '') + '</div>';
      }
      const active = current === id;
      html += '<button class="nav-item' + (active ? ' active' : '') + (child ? ' shell-nav-child' : '') + '" data-page="' + esc(id) + '"' + (active ? ' aria-current="page"' : '') + '><span class="nav-icon">' + icon(id) + '</span>' + esc(text) +
        (id === 'review' && attention ? '<span class="nav-count" aria-label="' + attention + ' items need attention">' + attention + '</span>' : '') + '</button>';
    }
    return html;
  }

  // Slim context line above round-scoped pages, with a round switcher only when the
  // documents contain more than one round.
  function contextBar(page) {
    if (!ROUND_SCOPED.has(page)) return '';
    const list = rounds(), current = selectedRound(), name = company();
    const where = '<span class="shell-context-company">' + esc(name || 'Company not identified') + '</span><span aria-hidden="true">›</span>';
    if (list.length <= 1) return '<nav class="shell-context" aria-label="Current financing">' + where + '<span class="shell-context-round">' + esc(list[0]?.name || 'No financing round identified') + '</span></nav>';
    return '<nav class="shell-context" aria-label="Current financing">' + where + '<label class="shell-round-picker">Financing round <select id="shell-round-select">' +
      list.map(r => '<option value="' + esc(r.key) + '"' + (r.key === current ? ' selected' : '') + '>' + esc(r.name) + '</option>').join('') + '</select></label></nav>';
  }

  // ---------- shared pieces ----------
  const status = (text, kind) => '<span class="shell-chip shell-chip-' + kind + '">' + esc(text) + '</span>';
  const pageHead = (eyebrow, h1, sub, extra = '') => heading(eyebrow, h1, sub, extra);
  function rightsSummary(roundKey) {
    if (!window.DealSpecRights) return {state: 'pending', text: 'Investor rights analysis is not connected in this version.'};
    try {
      const s = window.DealSpecRights.summary?.(report, roundKey);
      if (s && typeof s === 'object') return {state: s.status || 'available', text: s.text || (s.rights_count != null ? s.rights_count + ' rights identified' + (s.needs_review ? ' · ' + s.needs_review + ' need review' : '') : 'Open Investor Rights to see the analysis.'), raw: s};
    } catch (e) { /* fall through to a neutral state */ }
    return {state: 'available', text: 'Open Investor Rights to see the analysis.'};
  }

  function reviewItems(roundKey = selectedRound()) {
    if (!candidates().length) return [];
    const sum = prRoundSummary(prModel(roundKey)), out = [];
    if (sum.pending.length) out.push({kind: 'pending', text: sum.pending.length + (sum.pending.length === 1 ? ' purchase value has' : ' purchase values have') + ' not been reviewed', items: []});
    for (const i of sum.flagged) out.push({kind: 'nmi', text: prDescribe(i) + ' — marked Needs More Information', items: [i]});
    for (const i of sum.rejected) out.push({kind: 'rejected', text: prDescribe(i) + ' — rejected', items: [i]});
    for (const issue of sum.issues) out.push({kind: issue.kind, text: issue.text, items: issue.items || []});
    if (sum.summaryState === 'historical') out.push({kind: 'historical', text: 'The saved Purchase Summary is historical because the source document changed. Review and calculate again.', items: []});
    return out;
  }

  // ---------- pages ----------
  function companyOverview() {
    const name = company(), list = rounds(), round = selectedRoundInfo();
    const sum = candidates().length ? prRoundSummary(prModel(round?.key || null)) : null;
    const items = reviewItems(), rights = rightsSummary(round?.key);
    const saved = state.provisionalSchedule;
    const revision = '<section class="card pad source-revision-card"><h2>Source revision check</h2><p>A saved calculation stays tied to the document version it used. Simulate a source update to see the earlier result kept as historical.</p>' +
      (saved ? btn('Simulate source revision', 'id="revise-demo-source"', 'button secondary') : '<p class="smalltext">Available after you calculate a Purchase Summary.</p>') + '</section>';
    const roundsLine = list.length === 0 ? 'No financing round could be identified in the supplied documents.' : list.length === 1 ? 'One financing round appears in the supplied documents: ' + list[0].name + '.' : list.length + ' financing rounds appear in the supplied documents.';
    const where = [
      ['packet-analysis', 'Purchase Terms', 'Who bought what, at what price, and your review of each value.', sum ? (sum.reviewed + ' of ' + sum.total + ' values reviewed') : 'No purchase terms found', sum && sum.reviewed === sum.total && sum.total ? 'reviewed' : 'proposed'],
      ['rights', 'Investor Rights', 'Contractual rights each investor received.', rights.state === 'pending' ? 'Pending' : rights.text, rights.state === 'pending' ? 'unavailable' : 'proposed'],
      ['economics', 'Economics', 'Purchase arithmetic and what financial models are available.', saved?.current ? 'Purchase arithmetic calculated' : 'Purchase arithmetic not yet calculated', saved?.current ? 'proposed' : 'unavailable'],
      ['documents', 'Documents', 'The agreements themselves, with source excerpts.', (report.documents || []).length + ((report.documents || []).length === 1 ? ' document' : ' documents'), 'proposed'],
      ['review', 'Review', 'Everything that still needs a decision or more information.', items.length ? items.length + (items.length === 1 ? ' item needs attention' : ' items need attention') : 'Nothing outstanding', items.length ? 'nmi' : 'reviewed'],
    ];
    return '<section class="welcome shell-company"><div class="welcome-copy"><p class="eyebrow">Company overview</p><h1>' + esc(name || 'Company not identified') + '</h1>' +
      '<p class="welcome-lede">' + esc(roundsLine) + ' Start with the purchase terms: who invested, what they bought and what they paid. Each value links to the sentence in the agreement it comes from.</p>' +
      '<p class="welcome-note">This walkthrough uses one fictional ' + esc(name || 'sample') + ' financing packet. Nothing here establishes payment, issuance, closing, or legal advice.</p>' +
      '<div class="actionrow">' + btn('Review Purchase Terms', 'data-page="packet-analysis"', 'button primary') + btn('Open Documents', 'data-page="documents"') + '</div></div>' +
      '<div class="welcome-side"><div class="side-kicker">Selected financing round</div><h2>' + esc(round?.name || 'None identified') + '</h2>' +
      (sum ? '<div class="welcome-divider"></div><div class="welcome-stat"><span>Investors</span><strong>' + esc(sum.investors.length) + '</strong></div><div class="welcome-stat"><span>Total scheduled in the agreement</span><strong>' + (sum.totalStated !== null ? prValue(prMoney(sum.totalStated, {currency: sum.currency})) : 'Not stated') + '</strong></div><div class="welcome-stat"><span>Review status</span><strong>' + esc(sum.reviewed + ' of ' + sum.total + ' values reviewed') + '</strong></div>' : '') +
      '<span class="tag modeled">Fictional source</span></div></section>' +
      '<div class="shell-grid">' +
      '<section class="card pad shell-card shell-wide"><h2>Financing history</h2><p class="smalltext">Rounds found in the supplied documents. DealSpec does not add rounds that the documents do not show.</p>' + roundsTable(list) + '</section>' +
      (sum ? '<section class="card pad shell-card purchase-review"><h2>Transaction overview · ' + esc(round?.name || '') + '</h2><dl class="pr-facts">' + prRoundFacts(sum) + '</dl><h3 class="pr-subhead pr-issues-head">Important discrepancies</h3>' + prIssueList(sum.issues, sum.summaryState === 'current' ? 'None found.' : 'None found yet. Stated totals are checked against shares × price when you calculate the Purchase Summary.') + '</section>' : '') +
      '<section class="card pad shell-card"><h2>Where to find things</h2><ul class="shell-where">' + where.map(([id, t, d, s, k]) => '<li><div><strong>' + esc(t) + '</strong><p>' + esc(d) + '</p></div>' + status(s, k) + btn('Open ' + t, 'data-page="' + id + '"', 'button ghost') + '</li>').join('') + '</ul></section>' +
      '<section class="card pad shell-card"><h2>What needs review</h2>' + reviewList(items.slice(0, 5)) + (items.length > 5 ? '<div class="actionrow">' + btn('See all ' + items.length + ' items', 'data-page="review"', 'button ghost') + '</div>' : '') + '</section>' +
      revision + '</div>';
  }

  function roundsTable(list) {
    if (!list.length) return '<p class="pr-missing">No financing round identified.</p>';
    const current = selectedRound();
    return '<div class="tablewrap pr-table shell-rounds"><table><thead><tr><th scope="col">Round</th><th scope="col">Closing date</th><th scope="col">Security</th><th scope="col">Investors</th><th scope="col">Total stated</th><th scope="col">Review</th><th scope="col"><span class="sr-only">Open</span></th></tr></thead><tbody>' +
      list.map(r => {
        const s = prRoundSummary(prModel(r.key));
        return '<tr' + (r.key === current ? ' class="shell-current"' : '') + '><th scope="row">' + esc(r.name) + (r.key === current ? ' ' + status('Selected', 'reviewed') : '') + '</th><td data-label="Closing date">' + (r.date ? esc(prDate(r.date)) : '<span class="pr-missing">Not stated</span>') + '</td><td>' + esc(r.security || 'Not stated') + '</td><td>' + esc(s.investors.length) + '</td><td class="pr-num">' +
          (s.totalStated !== null ? prValue(prMoney(s.totalStated, {currency: s.currency})) : '<span class="pr-missing">Not stated</span>') + '</td><td>' + esc(s.reviewed + ' of ' + s.total + ' reviewed') + '</td><td>' +
          '<button class="button secondary" data-round="' + esc(r.key) + '" data-page="rounds"' + (r.key === current ? ' aria-pressed="true"' : ' aria-pressed="false"') + '>' + (r.key === current ? 'Selected' : 'Select') + '</button></td></tr>';
      }).join('') + '</tbody></table></div>';
  }

  function roundsPage() {
    const list = rounds(), round = selectedRoundInfo();
    const head = pageHead('Financing history', 'Financing Rounds', list.length > 1 ? 'Choose a round to see its purchase terms, investor rights, economics and documents.' : 'The rounds found in the supplied documents. Additional rounds appear here when their documents are added.');
    if (!list.length) return head + '<section class="card pad shell-card"><p class="pr-missing">No financing round could be identified in the supplied documents.</p></section>';
    const sum = prRoundSummary(prModel(round.key));
    const links = [['packet-analysis', 'Purchase Terms'], ['rights', 'Investor Rights'], ['economics', 'Economics'], ['documents', 'Documents']];
    return head + '<div class="shell-grid"><section class="card pad shell-card shell-wide"><h2>Rounds</h2>' + (list.length === 1 ? '<p class="smalltext">Only one financing round appears in the supplied documents.</p>' : '') + roundsTable(list) + '</section>' +
      '<section class="card pad shell-card purchase-review" aria-labelledby="shell-round-title"><h2 id="shell-round-title">' + esc(round.name) + '</h2><dl class="pr-facts">' + prRoundFacts(sum) + '</dl>' +
      '<h3 class="pr-subhead pr-issues-head">Important discrepancies</h3>' + prIssueList(sum.issues, 'None found yet.') +
      '<div class="actionrow">' + links.map(([id, t], n) => btn('Open ' + t, 'data-page="' + id + '"', n ? 'button secondary' : 'button primary')).join('') + '</div></section></div>';
  }

  function economicsPage() {
    const saved = state.provisionalSchedule, round = selectedRoundInfo();
    const rows = (saved?.result?.rows || []).filter(r => !round || r.scope?.security_class === round.key || r.scope?.financing_round === round.key);
    const purchase = saved
      ? '<p class="smalltext">' + esc(saved.current ? 'From your saved Purchase Summary · preliminary · not verified.' : 'Historical — the source changed after this Purchase Summary was saved.') + '</p>' +
        '<div class="tablewrap pr-table"><table><thead><tr><th scope="col">Buyer</th><th scope="col">Closing</th><th scope="col">Shares × price</th><th scope="col">Stated in agreement</th><th scope="col">Difference</th></tr></thead><tbody>' +
        rows.map(r => '<tr><th scope="row">' + esc(r.scope?.investor || '') + '</th><td>' + esc(r.scope?.closing_tranche || '') + '</td><td class="pr-num">' + prValue(prMoney(r.calculation?.calculated_consideration)) + '</td><td class="pr-num">' + prValue(prMoney(r.calculation?.stated_consideration)) + '</td><td class="pr-num">' + prValue(prMoney(r.calculation?.difference_calculated_minus_stated, {signed: true})) + '</td></tr>').join('') +
        '</tbody></table></div>'
      : '<p class="pr-help">Not yet calculated. Approve the purchase values and complete each closing in Purchase Terms; DealSpec then multiplies shares by price and compares the result with the stated amount.</p>';
    const synthetic = !isPublic && typeof isReal === 'function' && !isReal();
    const models = [
      ['Purchase price arithmetic', 'available', 'Available', 'Shares × price per share compared with the amount each agreement states, using only values you approved.', purchase, btn('Open Purchase Terms', 'data-page="packet-analysis"', 'button secondary')],
      ['Cap table and ownership', 'unavailable', 'Unavailable', 'Needs a reviewed capitalization table for the company.', '<p class="pr-help">' + esc(isPublic ? 'The sample documents do not include a capitalization table, so ownership percentages cannot be shown.' : 'Capitalization positions can be reviewed from uploaded tables under Purchase Terms; ownership results are not yet connected here.') + '</p>', ''],
      ['Dilution', 'unavailable', 'Unavailable', 'Needs a reviewed pre- and post-financing capitalization.', '<p class="pr-help">No dilution model is connected in this version.</p>', ''],
      ['Anti-dilution adjustments', 'unavailable', 'Not connected', 'A calculation engine exists, but it is not yet connected to reviewed contract terms (method, conversion price and later issuance).', '<p class="pr-help">No adjustment is shown until the anti-dilution terms are extracted and reviewed.</p>', ''],
      ['Liquidation waterfall', synthetic ? 'available' : 'unavailable', synthetic ? 'Available (sample data)' : 'Unavailable', 'Needs a complete reviewed model: every class, preference, conversion term and holding.', synthetic ? '' : '<p class="pr-help">' + esc(isPublic ? 'Disabled for this sample because the documents do not supply the complete model.' : 'Disabled for uploaded documents because this version does not collect the complete model.') + '</p>', synthetic ? btn('Open liquidation waterfall', 'data-page="waterfall"', 'button secondary') : ''],
      ['Investor-level outcomes', 'unavailable', 'Unavailable', 'Depends on the cap table and waterfall above.', '<p class="pr-help">Not available until those models are connected.</p>', ''],
    ];
    return pageHead('Economics', 'Economics', 'Financial results for ' + (round?.name || 'this company') + '. DealSpec shows a result only when a calculation engine is connected to reviewed inputs; otherwise it says what is missing.') +
      '<div class="shell-econ">' + models.map(([t, k, s, need, body, action]) => '<section class="card pad shell-card shell-econ-card" data-availability="' + k + '"><div class="row-between"><h2>' + esc(t) + '</h2>' + status(s, k === 'available' ? 'reviewed' : 'unavailable') + '</div><p class="smalltext">' + esc(need) + '</p>' + body + (action ? '<div class="actionrow">' + action + '</div>' : '') + '</section>').join('') + '</div>';
  }

  function reviewList(items) {
    if (!items.length) return '<p class="pr-help">Nothing needs attention right now.</p>';
    const chip = {pending: ['Not reviewed', 'proposed'], nmi: ['Needs more information', 'nmi'], rejected: ['Rejected', 'conflict'], conflict: ['Conflicting values', 'conflict'], missing: ['Missing', 'nmi'], difference: ['Stated total differs', 'nmi'], historical: ['Historical', 'unavailable']};
    return '<ul class="shell-review">' + items.map(i => '<li>' + status(...chip[i.kind]) + '<span>' + esc(i.text) + '</span><span class="shell-review-actions">' +
      (i.items.length ? i.items.map(x => '<button class="button ghost" data-pr-goto-source="' + esc(x.c.candidate_id) + '">View Source</button>').join('') : btn('Go to Purchase Terms', 'data-page="packet-analysis"', 'button ghost')) + '</span></li>').join('') + '</ul>';
  }

  function reviewPage() {
    const round = selectedRoundInfo(), items = reviewItems(), rights = rightsSummary(round?.key);
    const sum = candidates().length ? prRoundSummary(prModel(round?.key || null)) : null;
    return pageHead('Review', 'Review', 'What still needs a decision or more information for ' + (round?.name || 'this company') + '. Approved values remain a preliminary review, not legal verification.') +
      '<div class="shell-grid"><section class="card pad shell-card"><div class="row-between"><h2>Purchase terms</h2>' + (sum ? status(sum.reviewed + ' of ' + sum.total + ' reviewed', sum.reviewed === sum.total && sum.total ? 'reviewed' : 'proposed') : '') + '</div>' +
      (sum ? '<p class="smalltext">' + esc(sum.counts.accepted + ' approved · ' + sum.counts.rejected + ' rejected · ' + sum.counts.needs_more_information + ' need more information · ' + prReviewStatusText(sum).split(' · ')[1]) + '</p>' : '') + reviewList(items) + '</section>' +
      '<section class="card pad shell-card"><div class="row-between"><h2>Investor rights</h2>' + status(rights.state === 'pending' ? 'Pending' : 'See Investor Rights', rights.state === 'pending' ? 'unavailable' : 'proposed') + '</div><p class="pr-help">' + esc(rights.text) + '</p><div class="actionrow">' + btn('Open Investor Rights', 'data-page="rights"', 'button ghost') + '</div></section>' +
      '<section class="card pad shell-card"><div class="row-between"><h2>Documents</h2>' + status((report.documents || []).length + ' supplied', 'proposed') + '</div><p class="pr-help">Source text is shown exactly as supplied. Table layout and visibility in the original files have not been independently verified.</p><div class="actionrow">' + btn('Open Documents', 'data-page="documents"', 'button ghost') + '</div></section></div>';
  }

  function rightsPending(id) {
    return pageHead('Investor rights', title(id) || 'Investor Rights', 'Contractual rights each investor received, with the provisions that grant them.') +
      '<section class="card pad shell-card shell-pending" role="status"><div class="row-between"><h2>Investor rights analysis pending</h2>' + status('Pending', 'unavailable') + '</div><p class="pr-help">The investor rights analysis is not connected in this version of the workspace. No rights are shown rather than placeholder results. The source documents are available now.</p><div class="actionrow">' + btn('Open Documents', 'data-page="documents"', 'button secondary') + '</div></section>';
  }

  // Returns page HTML for pages the shell owns, or null to let app.js render.
  function render(id) {
    if (typeof report === 'undefined' || !report) return null;
    let body = null;
    if (id === 'overview' && isPublic) body = companyOverview();
    else if (id === 'rounds') body = roundsPage();
    else if (id === 'economics') body = economicsPage();
    else if (id === 'review') body = reviewPage();
    else if (id === 'rights' || id === 'rights-compare' || window.DealSpecRights?.isPage?.(id)) {
      if (window.DealSpecRights?.isPage?.(id)) return window.DealSpecRights.render(id, report); // Claude 4 owns this markup and styling
      body = rightsPages().some(p => p[0] === id) ? rightsPending(id) : null;
    }
    // Shell pages share the purchase-review type scale (values, tables, help text).
    return body === null || body === undefined ? null : '<div class="purchase-review shell-page">' + body + '</div>';
  }
  const frame = (id, fallback) => contextBar(id) + (render(id) ?? fallback());

  // ---------- events ----------
  document.addEventListener('click', e => {
    const t = e.target.closest?.('button[data-round]');
    if (!t) return;
    select({round_key: t.dataset.round, investor_id: null});
    syncHeader();
    if (!t.dataset.page && typeof render === 'function') window.render?.();
  });
  document.addEventListener('change', e => {
    if (e.target?.id !== 'shell-round-select') return;
    select({round_key: e.target.value, investor_id: null});
    syncHeader();
    window.render?.();
  });

  return {pages, allowed, title, navHtml, frame, render, contextBar, syncHeader, rounds, selectedRound, select, company, reviewItems,
    selection: currentSelection, isPublic};
})();
window.DealSpecShell = DealSpecShell;
