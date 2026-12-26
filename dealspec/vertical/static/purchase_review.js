// DealSpec · Review Purchase Terms (Claude 1 workstream: product UX & purchase review).
//
// Loaded before app.js. Functions here run only at render/event time, so they can
// use the shared app.js helpers (report, state, api, render, toast, esc, tag, btn,
// heading, $, exactRational) without redefining them.
//
// Display rules:
//   * Values are formatted for people ("$2.01 per share", "$20.00", "10 shares") but
//     always from the backend's exact decimal strings — never via floating point.
//   * Internal identifiers (candidate IDs, document IDs, hashes, offsets) stay in DOM
//     data attributes and in "Audit details" disclosures, not in ordinary display.
//   * Nothing is presented as verified. "Approve" records the reviewer's decision to
//     use a value in a preliminary calculation; the backend keeps assurance_state
//     "not_verified".

const PR_TERMS = {
  price: {label: 'Price', detail: 'per share'},
  shares: {label: 'Shares', detail: 'number purchased'},
  cash: {label: 'Cash', detail: 'total amount'},
};
const PR_TERM_KEYS = ['price', 'shares', 'cash'];

// Display labels mapped to the backend's supported decision vocabulary
// (provisional_schedule.DECISIONS). "needs_more_information" is a real, stored,
// blocking state — not an alias for reject or for "no decision".
const PR_DECISIONS = [
  ['accepted', 'Approve'],
  ['rejected', 'Reject'],
  ['needs_more_information', 'Needs More Information'],
];
const PR_DECISION_LABEL = Object.fromEntries(PR_DECISIONS);

// Transaction Details fields (backend scope keys) in reviewer language.
const PR_DETAILS = [
  ['issuer', 'Company', 'The company issuing the shares'],
  ['investor', 'Buyer', 'Who is purchasing in this closing'],
  ['security_class', 'Security', 'The class of stock being purchased'],
  ['financing_round', 'Financing round', 'The round this purchase belongs to'],
  ['closing_tranche', 'Closing', 'Which closing these terms belong to'],
];

const PR_DOCUMENT_ROLES = {
  spa: 'Stock Purchase Agreement',
  charter: 'Certificate of Incorporation',
  ira: 'Investors’ Rights Agreement',
  side: 'Side Letter',
  ic: 'Investment Committee Memo',
  voting: 'Voting Agreement',
  rofr: 'Right of First Refusal Agreement',
  closing: 'Closing Statement',
};

const prState = {refs: {}};

// ---------- formatting (exact strings only) ----------

function prDecimal(value) {
  let s = String(value ?? '').trim();
  if (typeof exactRational === 'function') s = String(exactRational(s));
  s = s.replace(/^\$/, '').replaceAll(',', '');
  const m = s.match(/^(-?)(\d+)(?:\.(\d+))?$/);
  if (!m) return null;
  return {negative: m[1] === '-', whole: m[2].replace(/^0+(?=\d)/, ''), fraction: m[3] || ''};
}
function prGroup(whole) { return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ','); }
function prIsZero(d) { return !/[1-9]/.test(d.whole + d.fraction); }

function prMoney(value, {signed = false, currency = 'USD'} = {}) {
  const d = prDecimal(value);
  if (!d) return String(value ?? '');
  const fraction = d.fraction.replace(/0+$/, '').padEnd(2, '0');
  const sign = prIsZero(d) ? '' : d.negative ? '−' : signed ? '+' : '';
  const symbol = !currency || currency === 'USD' ? '$' : currency + ' ';
  return sign + symbol + prGroup(d.whole) + '.' + fraction;
}
function prShares(value) {
  const d = prDecimal(value);
  if (!d) return String(value ?? '');
  const fraction = d.fraction.replace(/0+$/, '');
  const n = (d.negative ? '−' : '') + prGroup(d.whole) + (fraction ? '.' + fraction : '');
  return n + (n === '1' ? ' share' : ' shares');
}
function prFormat(key, value, currency) {
  if (key === 'price') return prMoney(value, {currency}) + ' per share';
  if (key === 'shares') return prShares(value);
  return prMoney(value, {currency});
}
function prCurrency(candidate) {
  const c = candidate?.identity?.currency;
  return c && c !== 'USD' ? c : 'USD';
}
function prValue(text) { return '<span class="pr-value">' + esc(text) + '</span>'; }

// ---------- source helpers ----------

function prDocument(id) { return (report.documents || []).find(d => d.id === id); }
function prDocumentName(id) {
  const d = prDocument(id);
  return d?.display_name || PR_DOCUMENT_ROLES[d?.role] || 'Uploaded document';
}

// The heading immediately preceding the purchase table that contains a value
// (e.g. "Initial Closing"). This is a source location, not a reviewed fact.
function prClosingOf(candidate) {
  if (candidate.identity?.closing_tranche) return candidate.identity.closing_tranche;
  const projection = prDocument(candidate.document_id)?.review_projection;
  const start = (candidate.evidence || [])[0]?.start;
  if (!projection || typeof start !== 'number') return '';
  const text = projection.text || '';
  for (const group of projection.table_groups || []) {
    const cells = (group.rows || []).flat().filter(c => typeof c?.start === 'number');
    if (!cells.length) continue;
    const lo = Math.min(...cells.map(c => c.start)), hi = Math.max(...cells.map(c => c.end));
    if (start < lo || start >= hi) continue;
    const before = text.slice(0, lo).replace(/\s+$/, '');
    const line = before.slice(before.lastIndexOf('\n') + 1).trim();
    if (line && line.length <= 80) return line;
    // A long descriptive paragraph can sit between the closing's heading and its
    // table (e.g. a conditional Milestone Closing); fall back to the line above it.
    const above = before.slice(0, before.lastIndexOf('\n')).replace(/\s+$/, '');
    const heading = above.slice(above.lastIndexOf('\n') + 1).trim();
    return line && heading && heading.length <= 80 && /closing/i.test(heading) ? heading : '';
  }
  return '';
}

// Canonical buyer identities. Prefers report.investors from the source-evidence
// workstream (contract C1); otherwise numbers buyers by first appearance.
function prBuyers(candidates) {
  const canonical = Array.isArray(report.investors) && report.investors.length ? report.investors : (prHistory()?.investors || []);
  const buyers = new Map();
  for (const inv of canonical) {
    if (inv?.investor_id) buyers.set(inv.investor_id, {key: inv.investor_id, name: inv.display_name || inv.investor_id, number: inv.buyer_number || null});
  }
  const keyOf = c => {
    const id = c.identity?.investor_id, holder = c.identity?.holder;
    if (id) return id;
    if (!holder) return '';
    const match = canonical.find(inv => inv.display_name === holder) || canonical.find(inv => (inv.name_variants || []).some(v => v?.text === holder));
    return match ? match.investor_id : 'holder:' + holder;
  };
  for (const c of candidates) {
    const key = keyOf(c);
    if (key && !buyers.has(key)) buyers.set(key, {key, name: c.identity?.holder || key, number: null});
  }
  const list = [...buyers.values()];
  const taken = new Set(list.map(b => b.number).filter(Boolean));
  let next = 0;
  for (const b of list) if (!b.number) { do next++; while (taken.has(next)); b.number = next; }
  list.sort((a, b) => a.number - b.number);
  return {list, keyOf, byKey: new Map(list.map(b => [b.key, b]))};
}

function prSlug(text) {
  return String(text || '').toLowerCase().replace(/\s*closing$/, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
}

// A candidate's financing round: the source's round name if stated, otherwise its
// security class. Values that name neither appear with every round.
// Financing history supplied by the documents module (Claude 2, `report.financing_history`,
// packet schema dealspec-sample-packet-0.2): company, rounds, securities, investors with
// stable IDs, and documents with their round. These are fixture facts about the packet,
// labelled as such; nothing here is inferred from absence.
function prHistory() {
  const h = typeof report !== 'undefined' && report?.financing_history;
  if (!h || !Array.isArray(h.rounds) || !h.rounds.length) return null;
  if (h.__normalized) return h.__normalized;
  const securities = new Map((h.securities || []).map(x => [x.security_class_id, x]));
  const docRound = new Map((h.documents || []).filter(d => d.document_id && d.round_id).map(d => [d.document_id, d.round_id]));
  const rounds = h.rounds.map(r => {
    const sec = securities.get(r.security_class_id);
    return {key: r.round_id, name: r.name || r.round_id, security: sec?.name || '', securityId: r.security_class_id || '',
      originalIssuePrice: sec?.original_issue_price || '', date: r.closing_date || r.closings?.find(x => x.date)?.date || '',
      closings: r.closings || [], documents: (h.documents || []).filter(d => d.round_id === r.round_id)};
  });
  const investors = (h.investors || []).filter(i => i.investor_id).map((i, n) => ({investor_id: i.investor_id, display_name: i.display_name || i.investor_id,
    buyer_number: i.buyer_number || null, rounds: i.rounds || [], name_variants: i.name_variants || []}));
  const out = {company: h.company || null, rounds, investors, docRound, securities, holdings: h.holdings || [], designedIssues: h.designed_issues || []};
  Object.defineProperty(h, '__normalized', {value: out, enumerable: false, configurable: true});
  return out;
}
function prRoundKeyOf(c) {
  const h = prHistory();
  if (h) {
    const byDoc = h.docRound.get(c?.document_id);
    if (byDoc) return byDoc;
    const sec = c?.identity?.security_class;
    const bySec = sec && h.rounds.find(r => r.security === sec || r.name === c?.identity?.financing_round);
    if (bySec) return bySec.key;
  }
  return c?.identity?.financing_round || c?.identity?.security_class || '';
}
function prSelectedRound() { return typeof DealSpecShell !== 'undefined' ? DealSpecShell.selectedRound() : null; }

// Build a review model from the report's review-only candidates, limited to one
// financing round when a round is selected. Buyer numbers stay stable across rounds.
function prModel(roundKey = prSelectedRound()) {
  const all = report.review_only_candidates || [];
  const buyers = prBuyers(all);
  const candidates = all.filter(c => !roundKey || !prRoundKeyOf(c) || prRoundKeyOf(c) === roundKey);
  const items = candidates.map((c, index) => {
    const buyer = buyers.byKey.get(buyers.keyOf(c)) || null;
    return {c, index, key: c.key, buyer, closing: prClosingOf(c), currency: prCurrency(c)};
  });
  const roundLevel = items.filter(i => !i.buyer);
  // Each reviewable purchase line is one buyer in one closing.
  let lines = [];
  for (const item of items) {
    if (!item.buyer || !['shares', 'cash'].includes(item.key)) continue;
    let line = lines.find(l => l.buyer.key === item.buyer.key && l.closing === item.closing);
    if (!line) lines.push(line = {buyer: item.buyer, closing: item.closing, items: []});
    line.items.push(item);
  }
  const single = buyers.list.length <= 1;
  lines.forEach((line, n) => {
    const slug = prSlug(line.closing) || 'closing-' + (n + 1);
    line.row = single ? slug : 'buyer-' + line.buyer.number + '-' + slug;
    const closing = line.closing || 'Closing ' + (n + 1);
    line.title = single ? closing : 'Buyer ' + line.buyer.number + ' — ' + line.buyer.name + ' · ' + closing;
  });
  // Fallback: keep the two-closing review shape when no purchase table is mapped.
  if (!lines.length) {
    for (const [title, row] of [['Initial Closing', 'initial'], ['Milestone Closing', 'milestone']]) lines.push({buyer: null, closing: title, items: [], row, title});
  }
  const first = items.find(i => i.c.identity?.company)?.c.identity;
  const security = [...new Set(items.map(i => i.c.identity?.security_class).filter(Boolean))];
  const round = [...new Set(items.map(i => i.c.identity?.financing_round).filter(Boolean))];
  const documents = [...new Set(items.map(i => i.c.document_id))];
  const inRound = new Set(items.map(i => i.buyer?.key).filter(Boolean));
  return {items, roundLevel, lines, buyers: buyers.list.filter(b => inRound.has(b.key)), company: first?.company || '', security, round, documents, roundKey};
}

// Exact sum of decimal strings (no floating point). Null if any value is not a plain decimal.
function prSum(values) {
  const ds = values.map(prDecimal);
  if (!ds.length || ds.some(d => !d)) return null;
  const scale = Math.max(0, ...ds.map(d => d.fraction.length));
  let total = 0n;
  for (const d of ds) { const v = BigInt(d.whole + d.fraction.padEnd(scale, '0')); total += d.negative ? -v : v; }
  const negative = total < 0n, digits = (negative ? -total : total).toString().padStart(scale + 1, '0');
  return (negative ? '-' : '') + (scale ? digits.slice(0, -scale) + '.' + digits.slice(-scale) : digits);
}

// Current decisions: live selects when the page is open, otherwise the values the
// app last saved for this page (cleared by app.js whenever the source revision changes).
function prDecisions() {
  const out = {}, selects = document.querySelectorAll('.purchase-review .schedule-decision');
  if (selects.length) { selects.forEach(s => { if (s.value) out[s.dataset.id] = s.value; }); return out; }
  const cache = (typeof state !== 'undefined' && state.formCache?.['packet-analysis']) || {};
  for (const [id, v] of Object.entries(cache)) if (id.startsWith('pr-decision-') && v?.value) out[id.slice('pr-decision-'.length)] = v.value;
  return out;
}

function prDescribe(item) {
  return (PR_TERMS[item.key]?.label || label(item.key)) + ' ' + prFormat(item.key, item.c.value, item.currency) +
    (item.buyer ? ' — ' + item.buyer.name : '') + (item.closing ? ', ' + item.closing : '');
}

// Facts for one round, taken only from source candidates and the saved backend
// result. Stated totals are exact sums of the agreement's own amounts, labelled as such.
function prRoundSummary(model = prModel()) {
  const decisions = prDecisions();
  const prices = [...new Map(model.items.filter(i => i.key === 'price').map(i => [i.c.value, i])).values()];
  const cash = model.items.filter(i => i.buyer && i.key === 'cash'), shares = model.items.filter(i => i.buyer && i.key === 'shares');
  const issues = [];
  if (prices.length > 1) issues.push({kind: 'conflict', text: 'The agreement states different prices per share: ' + prices.map(i => prFormat('price', i.c.value, i.currency)).join(' and ') + '.', items: prices});
  if (!prices.length && model.items.length) issues.push({kind: 'missing', text: 'No price per share is stated for this round.'});
  for (const line of model.lines) {
    if (!line.buyer) continue;
    for (const key of ['shares', 'cash']) {
      const found = [...new Set(line.items.filter(i => i.key === key).map(i => i.c.value))];
      const who = line.buyer.name + (line.closing ? ' (' + line.closing + ')' : '');
      if (!found.length) issues.push({kind: 'missing', text: PR_TERMS[key].label + ' not stated for ' + who + '.'});
      if (found.length > 1) issues.push({kind: 'conflict', text: 'More than one ' + PR_TERMS[key].label + ' value is stated for ' + who + '.', items: line.items.filter(i => i.key === key)});
    }
  }
  const saved = typeof state !== 'undefined' ? state.provisionalSchedule : null;
  const savedRows = (saved?.result?.rows || []).filter(r => !model.roundKey || r.scope?.financing_round === model.roundKey || r.scope?.security_class === model.roundKey);
  if (saved?.current) for (const r of savedRows) {
    const d = prDecimal(r.calculation?.difference_calculated_minus_stated);
    if (d && !prIsZero(d)) issues.push({kind: 'difference', text: 'For ' + (r.scope?.investor || 'a buyer') + (r.scope?.closing_tranche ? ' (' + r.scope.closing_tranche + ')' : '') + ', shares × price is ' + prMoney(r.calculation.calculated_consideration) + ' but the agreement states ' + prMoney(r.calculation.stated_consideration) + ' (difference ' + prMoney(r.calculation.difference_calculated_minus_stated, {signed: true}) + ').'});
  }
  const counts = {accepted: 0, rejected: 0, needs_more_information: 0};
  for (const i of model.items) if (decisions[i.c.candidate_id] in counts) counts[decisions[i.c.candidate_id]]++;
  const reviewed = counts.accepted + counts.rejected + counts.needs_more_information;
  return {
    model, prices, issues, counts, reviewed, total: model.items.length, decisions,
    investors: model.buyers,
    totalStated: cash.length ? prSum(cash.map(i => i.c.value)) : null,
    sharesStated: shares.length ? prSum(shares.map(i => i.c.value)) : null,
    currency: cash[0]?.currency || 'USD',
    summaryState: !saved ? 'not_calculated' : saved.current ? 'current' : 'historical',
    pending: model.items.filter(i => !decisions[i.c.candidate_id]),
    flagged: model.items.filter(i => decisions[i.c.candidate_id] === 'needs_more_information'),
    rejected: model.items.filter(i => decisions[i.c.candidate_id] === 'rejected'),
  };
}

function prReviewStatusText(sum) {
  const calc = {not_calculated: 'Purchase Summary not yet calculated', current: 'Purchase Summary calculated (preliminary · not verified)', historical: 'Purchase Summary is historical — the source changed'}[sum.summaryState];
  return sum.reviewed + ' of ' + sum.total + ' values reviewed · ' + calc;
}

function prIssueList(issues, emptyText) {
  if (!issues.length) return '<p class="pr-help">' + esc(emptyText) + '</p>';
  const chip = {conflict: ['Conflicting values', 'block'], missing: ['Missing', 'warn'], difference: ['Stated total differs', 'warn']};
  return '<ul class="pr-issues">' + issues.map(i => '<li>' + tag(chip[i.kind][0], chip[i.kind][1]) + ' <span>' + esc(i.text) + '</span>' +
    (i.items?.length ? ' ' + i.items.map(x => '<button class="button ghost" data-pr-goto-source="' + esc(x.c.candidate_id) + '">View Source</button>').join(' ') : '') + '</li>').join('') + '</ul>';
}

// ISO date (YYYY-MM-DD) → "March 12, 2025". Anything else is shown as given.
function prDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
  if (!m) return String(iso || '');
  const months = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  return months[Number(m[2]) - 1] + ' ' + Number(m[3]) + ', ' + m[1];
}

// Round facts shared by Company Overview, Financing Rounds and Purchase Terms.
function prRoundFacts(sum) {
  const m = sum.model, missing = t => '<span class="pr-missing">' + esc(t) + '</span>';
  const closings = [...new Set(m.lines.map(l => l.closing).filter(Boolean))];
  const hr = prHistory()?.rounds.find(r => r.key === m.roundKey) || null;
  const roundName = m.round.length ? m.round.join(', ') : '';
  const fixture = 'From the sample packet\u2019s index of rounds, not extracted from the agreement text';
  const dateText = hr?.date ? prDate(hr.date) : '';
  return [
    prFact('Company', m.company ? esc(m.company) : missing('Not identified in the documents')),
    hr && !roundName ? prFact('Financing round', esc(hr.name), fixture)
      : prFact('Financing round', roundName ? esc(roundName) : m.security.length ? esc(m.security.join(', ')) : missing('Not identified'), roundName ? '' : m.security.length ? 'Named by the security sold; the documents do not name the round separately' : ''),
    prFact('Financing date', dateText ? esc(dateText) : missing('Not stated in the supplied documents'), dateText ? 'Closing date ' + (hr.closings.length > 1 ? 'of the first closing ' : '') + '· ' + fixture.charAt(0).toLowerCase() + fixture.slice(1) : ''),
    prFact('Security', m.security.length ? esc(m.security.join(', ')) : missing('Not identified in the documents')),
    prFact('Investors', m.buyers.length ? m.buyers.map(b => esc('Buyer ' + b.number + ' — ' + b.name)).join('<br>') : missing('None identified')),
    prFact('Total amount invested (as scheduled)', sum.totalStated !== null ? prValue(prMoney(sum.totalStated, {currency: sum.currency})) : missing('Not stated'), sum.totalStated !== null ? 'Sum of every purchase amount the agreement states, across all closings' + (closings.length > 1 ? ' (including any conditional closing)' : '') + '. Not evidence of payment · not yet reviewed' : ''),
    prFact('Price per share', sum.prices.length ? sum.prices.map(i => prValue(prFormat('price', i.c.value, i.currency))).join(' · ') : missing('Not found'), sum.prices.length > 1 ? 'Conflicting values — see discrepancies' : sum.prices.length ? 'Stated once in the agreement, not tied to a specific buyer' : ''),
    prFact('Aggregate shares', sum.sharesStated !== null ? prValue(prShares(sum.sharesStated)) : missing('Not stated'), sum.sharesStated !== null ? 'Sum of the share numbers the agreement states · not yet reviewed' : ''),
    prFact('Closings', closings.length ? esc(closings.join(', ')) : missing('Not identified')),
    prFact('Source document', esc(m.documents.map(prDocumentName).join(', ') || 'None')),
    prFact('Review status', esc(prReviewStatusText(sum))),
  ].join('');
}

// ---------- rendering ----------

function prTable(headers, rows, cls = '') {
  return '<div class="tablewrap pr-table ' + cls + '"><table><thead><tr>' +
    headers.map(h => '<th scope="col">' + esc(h) + '</th>').join('') + '</tr></thead><tbody>' + rows.join('') + '</tbody></table></div>';
}
function prStatusChip(candidateId) {
  return '<span class="pr-status" data-status-for="' + esc(candidateId) + '">Not reviewed</span>';
}
function prSection(id, step, title, intro, body, extra = '') {
  return '<section class="pr-card" id="' + id + '" aria-labelledby="' + id + '-title"><div class="pr-card-head"><div><p class="pr-step">Step ' + step + ' of 4</p><h2 id="' + id + '-title">' + esc(title) + '</h2><p class="pr-intro">' + intro + '</p></div>' + extra + '</div>' + body + '</section>';
}
function prFact(labelText, value, note = '') {
  return '<div class="pr-fact"><dt>' + esc(labelText) + '</dt><dd>' + value + (note ? '<span class="pr-note">' + esc(note) + '</span>' : '') + '</dd></div>';
}

function prOverview(model) {
  const sum = prRoundSummary(model);
  return prSection('pr-overview', 1, 'Transaction Overview',
    'The deal at a glance, as written in the agreement. These details are shown once here instead of on every row below.',
    '<dl class="pr-facts">' + prRoundFacts(sum) + '</dl><h3 class="pr-subhead pr-issues-head">Important discrepancies</h3>' +
    prIssueList(sum.issues, sum.summaryState === 'current' ? 'No conflicting or missing purchase terms were found, and the stated totals match shares × price.' : 'No conflicting or missing purchase terms were found. Stated totals are checked against shares × price when you calculate the Purchase Summary.'),
    tag('Not yet verified', 'warn'));
}

function prBuyerDetails(model) {
  if (!model.buyers.length) {
    return prSection('pr-buyers', 2, 'Buyer Purchase Details', 'What each buyer is purchasing.',
      '<p class="pr-empty">No buyer-specific purchase lines were found in this document. Nothing is assumed.</p>');
  }
  const price = model.roundLevel.filter(i => i.key === 'price');
  const priceCell = price.length === 1
    ? prValue(prFormat('price', price[0].c.value, price[0].currency)) + '<sup class="pr-mark" aria-label="see note">*</sup>'
    : '<span class="pr-missing">' + (price.length ? 'More than one price found' : 'Not stated') + '</span>';
  const cards = model.buyers.map(buyer => {
    const lines = model.lines.filter(l => l.buyer?.key === buyer.key);
    const securities = [...new Set(lines.flatMap(l => l.items.map(i => i.c.identity?.security_class)).filter(Boolean))];
    const oneSecurity = securities.length <= 1;
    const value = (line, key) => {
      const found = line.items.filter(i => i.key === key);
      if (!found.length) return '<span class="pr-missing">Not stated</span>';
      return found.map(i => prValue(prFormat(key, i.c.value, i.currency)) + ' ' + prStatusChip(i.c.candidate_id)).join('<br>');
    };
    const rows = lines.map(line => '<tr><th scope="row">' + esc(line.closing || 'Closing') + '</th>' +
      (oneSecurity ? '' : '<td>' + esc([...new Set(line.items.map(i => i.c.identity?.security_class).filter(Boolean))].join(', ') || 'Not stated') + '</td>') +
      '<td class="pr-num">' + value(line, 'shares') + '</td><td class="pr-num">' + priceCell + '</td><td class="pr-num">' + value(line, 'cash') + '</td></tr>');
    const headers = ['Closing', ...(oneSecurity ? [] : ['Security']), 'Shares', 'Price per share', 'Total purchase amount'];
    return '<article class="pr-buyer" data-buyer="' + esc(buyer.key) + '"><header><span class="pr-buyer-number">Buyer ' + esc(buyer.number) + '</span><h3>' + esc(buyer.name) + '</h3>' +
      (oneSecurity && securities.length ? '<p>Purchasing ' + esc(securities[0]) + '</p>' : '') + '</header>' +
      prTable(headers, rows, 'pr-buyer-table') + '</article>';
  }).join('');
  const chosen = typeof DealSpecShell !== 'undefined' ? DealSpecShell.selection().investor_id : null;
  const switcher = model.buyers.length > 1 ? '<div class="pr-switch" role="group" aria-label="Show buyer">' +
    [['', 'All buyers'], ...model.buyers.map(b => [b.key, 'Buyer ' + b.number + ' — ' + b.name])].map(([key, text]) =>
      '<button class="pr-switch-btn" data-pr-buyer="' + esc(key) + '" aria-pressed="' + String((chosen || '') === key) + '">' + esc(text) + '</button>').join('') + '</div>' : '';
  const note = price.length === 1 ? '<p class="pr-footnote">* The agreement states one price per share for the round. Whether it applies to every closing is part of your review.</p>' : '';
  return prSection('pr-buyers', 2, 'Buyer Purchase Details',
    'What each buyer is purchasing, closing by closing. Totals are the amounts the agreement states; DealSpec recalculates them only after you approve the values.',
    switcher + '<div class="pr-buyers">' + cards + '</div>' + note);
}

function prDecisionSelect(item) {
  const c = item.c, term = PR_TERMS[item.key]?.label || label(item.key);
  const name = term + ' ' + prFormat(item.key, c.value, item.currency) + (item.buyer ? ' for ' + item.buyer.name : '') + (item.closing ? ', ' + item.closing : '');
  return '<select id="pr-decision-' + esc(c.candidate_id) + '" class="schedule-decision" data-id="' + esc(c.candidate_id) + '" aria-label="Your review of ' + esc(name) + '"><option value="">Select a decision</option>' +
    PR_DECISIONS.map(([value, text]) => '<option value="' + value + '">' + esc(text) + '</option>').join('') + '</select>';
}

function prReviewRow(item, multipleDocuments) {
  const c = item.c, evidence = (c.evidence || [])[0], term = PR_TERMS[item.key] || {label: label(item.key), detail: ''};
  // Prefer the readable citation from the documents workstream (contract C3).
  const cited = c.citation?.display || evidence?.citation?.display;
  const where = cited || (item.closing ? 'Listed under “' + item.closing + '”' : 'Stated in the purchase terms');
  const source = evidence
    ? '<div class="pr-source">' + (multipleDocuments ? '<span class="pr-source-doc">' + esc(prDocumentName(c.document_id)) + '</span>' : '') + '<span class="pr-source-where">' + esc(where) + '</span><button class="button ghost" data-source-candidate="' + esc(c.candidate_id) + '" aria-pressed="false">View Source</button></div>'
    : '<span class="pr-missing">No source excerpt available</span>';
  return '<tr data-review-row="' + esc(c.candidate_id) + '"><th scope="row"><span class="pr-term">' + esc(term.label) + '</span><span class="pr-term-detail">' + esc(term.detail) + '</span></th><td class="pr-num">' +
    prValue(prFormat(item.key, c.value, item.currency)) + '</td><td>' + source + '</td><td>' + prDecisionSelect(item) + '</td></tr>';
}

function prRefOption(id, ref) {
  return '<option value="' + esc(id) + '">' + esc(prDocumentName(ref.document_id) + ' — “' + String(ref.quote || '').slice(0, 100) + '”') + '</option>';
}

function prTermOptions(model, line, key) {
  const items = model.items.filter(i => i.key === key);
  const rank = i => (i.buyer && line.buyer && i.buyer.key === line.buyer.key ? 0 : 1) + (i.closing === line.closing ? 0 : 2);
  items.sort((a, b) => rank(a) - rank(b) || a.index - b.index);
  return '<option value="">Choose the ' + esc(PR_TERMS[key].label) + ' value</option>' + items.map(i => {
    const context = [i.buyer?.name, i.closing].filter(Boolean).join(', ') || 'stated for the round';
    return '<option value="' + esc(i.c.candidate_id) + '">' + esc(prFormat(key, i.c.value, i.currency) + ' — ' + context) + '</option>';
  }).join('');
}

function prSuggestion(model, line, key) {
  if (key === 'issuer') return model.company;
  if (key === 'investor') return line.buyer?.name || '';
  if (key === 'security_class') return model.security.length === 1 ? model.security[0] : '';
  if (key === 'financing_round') return model.round.length === 1 ? model.round[0] : '';
  if (key === 'closing_tranche') return line.closing || '';
  return '';
}

function prClosingPanel(model, line, refOptions, open) {
  const row = line.row;
  const terms = PR_TERM_KEYS.map(key => {
    const id = 'pr-' + row + '-' + key;
    return '<div class="pr-term-block"><label for="' + id + '-term">' + esc(PR_TERMS[key].label) + ' <span>' + esc(PR_TERMS[key].detail) + '</span></label>' +
      '<select id="' + id + '-term" class="schedule-term" data-row="' + esc(row) + '" data-key="' + key + '">' + prTermOptions(model, line, key) + '</select>' +
      '<input type="checkbox" class="pr-correct-toggle" id="' + id + '-correct"><label class="pr-correct-label" for="' + id + '-correct">Correct this value</label>' +
      '<div class="pr-correction" role="group" aria-label="Correction for ' + esc(PR_TERMS[key].label) + '">' +
      '<p class="pr-help">Enter the value the agreement actually states, point to the sentence that supports it, and explain why.</p>' +
      '<label>Corrected ' + esc(PR_TERMS[key].label) + '<input id="' + id + '-correction-value" class="schedule-correction-value" data-row="' + esc(row) + '" data-key="' + key + '" inputmode="decimal"></label>' +
      '<label>Supporting text in the agreement<select id="' + id + '-correction-ref" class="schedule-correction-ref" data-row="' + esc(row) + '" data-key="' + key + '">' + refOptions + '</select></label>' +
      '<label>Reason for the correction<input id="' + id + '-correction-rationale" class="schedule-correction-rationale" data-row="' + esc(row) + '" data-key="' + key + '"></label></div></div>';
  }).join('');
  const details = PR_DETAILS.map(([key, name, help]) => {
    const id = 'pr-' + row + '-' + key, suggestion = prSuggestion(model, line, key);
    return '<div class="pr-detail"><label for="' + id + '-value">' + esc(name) + ' <span>' + esc(help) + '</span></label>' +
      '<div class="pr-detail-find"><input id="' + id + '-value" class="schedule-scope-value" data-row="' + esc(row) + '" data-key="' + key + '" value="' + esc(suggestion) + '" placeholder="Type the exact words used in the agreement">' +
      '<button class="button secondary" data-scope-search="' + esc(row) + '|' + key + '">Find in agreement</button></div>' +
      (suggestion ? '<p class="pr-help">Suggested from the document. Edit it if the agreement says something different.</p>' : '') +
      '<div class="smalltext schedule-scope-matches" data-row="' + esc(row) + '" data-key="' + key + '" aria-live="polite"></div>' +
      '<div class="pr-detail-source" data-source-for="' + esc(row) + '|' + key + '" hidden><label>Matching text<select id="' + id + '-ref" class="schedule-scope-ref" data-row="' + esc(row) + '" data-key="' + key + '"><option value="">Choose the matching text</option></select></label>' +
      '<label>Why this text supports it<input id="' + id + '-rationale" class="schedule-scope-rationale" data-row="' + esc(row) + '" data-key="' + key + '" placeholder="e.g. The agreement names this company as the issuer."></label></div></div>';
  }).join('');
  return '<details id="pr-closing-' + esc(row) + '" class="pr-closing"' + (open ? ' open' : '') + '><summary><span>' + esc(line.title) + '</span><small>Confirm values and details</small></summary><div class="pr-closing-body">' +
    '<h4>Purchase terms</h4><p class="pr-help">Choose the approved value for each term. Only values you approved above can be used.</p><div class="pr-terms">' + terms + '</div>' +
    '<h4>Transaction Details</h4><p class="pr-help">Confirm who is buying what in this closing. For each item, find the exact words in the agreement and say why they support it.</p><div class="pr-details">' + details + '</div>' +
    '<h4>Notes and assumptions</h4><label class="pr-notes" for="pr-' + esc(row) + '-assumptions">Explain anything the calculation relies on, such as which price applies to this closing.<textarea id="pr-' + esc(row) + '-assumptions" class="schedule-assumptions" data-key="' + esc(row) + '" rows="3" placeholder="e.g. The agreement states one price for the round; I assume it also applies to this closing."></textarea></label>' +
    '</div></details>';
}

function prReview(model) {
  const groups = [];
  if (model.roundLevel.length) groups.push(['Applies to the whole round', model.roundLevel]);
  for (const buyer of model.buyers) groups.push(['Buyer ' + buyer.number + ' — ' + buyer.name, model.items.filter(i => i.buyer?.key === buyer.key)]);
  const cols = 4;
  const rows = groups.flatMap(([title, items]) => ['<tr class="pr-group"><th colspan="' + cols + '" scope="colgroup">' + esc(title) + '</th></tr>', ...items.map(i => prReviewRow(i, model.documents.length > 1))]);
  const refs = {};
  for (const c of report.review_only_candidates || []) {
    for (const group of ['evidence', 'header_evidence', 'provision_evidence', 'qualifier_evidence']) {
      const value = c[group];
      const list = Array.isArray(value) ? value : (value && typeof value === 'object' ? Object.values(value).flat() : []);
      for (const r of list || []) if (r && r.document_id) refs[c.candidate_id + '|' + group + '|' + Object.keys(refs).length] = r;
    }
  }
  prState.refs = refs;
  const refOptions = '<option value="">Choose the supporting text</option>' + Object.entries(refs).map(([id, r]) => prRefOption(id, r)).join('');
  const panels = model.lines.map((line, n) => prClosingPanel(model, line, refOptions, n === 0)).join('');
  const body = '<div class="review-workspace pr-workspace"><div class="pr-review-main">' +
    '<h3 class="pr-subhead">A. Check each value</h3><p class="pr-help">Compare each value with the agreement (use “View Source”), then choose <strong>Approve</strong> if it matches, <strong>Reject</strong> if it is wrong, or <strong>Needs More Information</strong> if you can’t tell yet. Only approved values can be used in the Purchase Summary.</p>' +
    '<p id="pr-progress" class="pr-progress" role="status" aria-live="polite"></p>' +
    prTable(['Term', 'Value', 'Source', 'Your Review'], rows, 'pr-review-table') +
    '<section class="schedule-map"><h3 class="pr-subhead">B. Assign values to each closing</h3><p class="pr-help">Open each closing, choose its approved values, and confirm the transaction details. Corrections stay hidden unless you choose to correct a value.</p>' + panels + '</section></div>' +
    '<aside id="original-source-evidence" class="evidence-inspector pr-inspector" aria-label="Source excerpt" aria-live="polite"><div class="inspector-empty">' + (typeof ico === 'function' ? ico('documents') : '') +
    '<strong>Source excerpt</strong><p>Choose “View Source” or a decision to see exactly where the value appears in the agreement.</p></div></aside></div>';
  return prSection('pr-review', 3, 'Review & Corrections',
    'Your decisions are recorded with the source text they rely on. Approving a value means you are comfortable using it in a preliminary calculation — it does not certify the value.',
    body);
}

function prSummary(model) {
  const saved = state.provisionalSchedule;
  let result = '';
  if (saved) {
    const current = !!saved.current;
    const rows = (saved.result?.rows || []).map(r => {
      const inputs = r.calculation?.inputs || {}, terms = r.terms || {};
      const corrected = PR_TERM_KEYS.filter(k => terms[k]?.review_state === 'corrected_by_operator');
      const shares = String(inputs.shares?.amount ?? ''), price = String(inputs.price?.amount ?? '');
      const calculated = r.calculation?.calculated_consideration, stated = r.calculation?.stated_consideration;
      const difference = r.calculation?.difference_calculated_minus_stated;
      return '<tr><th scope="row">' + esc(r.scope?.investor || '') + '<span class="pr-term-detail">' + esc(r.scope?.closing_tranche || '') + '</span></th><td>' + esc(r.scope?.security_class || '') + '</td>' +
        '<td class="pr-num"><div class="calculation-breakdown">' + prValue(prShares(shares) + ' × ' + prMoney(price) + ' per share') + '<span>= ' + prValue(prMoney(calculated)) + '</span></div></td>' +
        '<td class="pr-num">' + prValue(prMoney(stated)) + '</td><td class="pr-num">' + prValue(prMoney(difference, {signed: true})) + '</td>' +
        '<td>' + (corrected.length ? 'Corrected by you: ' + esc(corrected.map(k => PR_TERMS[k].label).join(', ')) : 'As stated in the agreement') + '</td></tr>';
    });
    const flagged = (saved.result?.needs_more_information_candidate_ids || []).length;
    const audit = '<details class="pr-audit"><summary>Audit details</summary><dl>' +
      [['Saved review record', saved.id], ['Document version', saved.snapshot_id || report.snapshot_id], ['Verification state', saved.result?.assurance_state || 'not_verified'],
        ['Values used', (saved.result?.used_candidate_ids || []).join(', ')], ['Values needing more information', (saved.result?.needs_more_information_candidate_ids || []).join(', ') || 'None'],
        ...(saved.invalidity_reason ? [['Why historical', saved.invalidity_reason]] : [])]
        .map(([k, v]) => '<dt>' + esc(k) + '</dt><dd><code>' + esc(v ?? '') + '</code></dd>').join('') + '</dl></details>';
    result = '<div class="saved-schedule pr-saved"><div class="row-between"><div><strong>' + (current ? 'Saved purchase summary' : 'Earlier purchase summary') + '</strong><p class="smalltext">' +
      esc(current ? 'This is the current provisional result for this document version.' : 'Historical after source revision — this result is historical and no longer reflects the current document.') + '</p></div>' +
      tag(current ? 'Preliminary · not verified' : 'Historical · not current', current ? 'warn' : 'neutral') + '</div>' +
      prTable(['Buyer', 'Security', 'Calculated total', 'Stated in agreement', 'Difference', 'Basis'], rows, 'pr-summary-table') +
      '<p class="pr-help calculation-explainer">Calculated total = shares × price per share. Difference = calculated total − amount stated in the agreement. Amounts use the exact values you approved.</p>' +
      (flagged ? '<p class="pr-help">' + esc(flagged === 1 ? '1 value is marked Needs More Information and was not used.' : flagged + ' values are marked Needs More Information and were not used.') + '</p>' : '') +
      '<div class="actionrow">' + btn('Open purchase report', 'id="provisional-schedule-report"', 'button secondary') + '</div>' + audit + '</div>';
  }
  return prSection('pr-summary', 4, 'Purchase Summary',
    'When the values are approved and each closing is complete, DealSpec multiplies shares by price and compares the result with the amount the agreement states. This is arithmetic only: it does not confirm that payment was made, shares were issued, or any condition was met.',
    '<div id="provisional-schedule-status" role="status" aria-live="polite"></div><div class="actionrow">' + btn('Calculate Purchase Summary', 'id="run-provisional-schedule"', 'button primary') + '</div>' +
    '<div id="provisional-schedule-result">' + result + '</div>');
}

function prIntro(model) {
  const steps = [['pr-overview', 'Transaction Overview'], ['pr-buyers', 'Buyer Purchase Details'], ['pr-review', 'Review & Corrections'], ['pr-summary', 'Purchase Summary']];
  return '<section class="pr-explainer" aria-label="How this review works"><div><h2>How this review works</h2><p>DealSpec read the agreement and found the purchase terms below: who is buying, how many shares, at what price, and for how much in total. ' +
    'Your job is to check each value against the agreement and decide whether it can be relied on. Nothing is treated as confirmed until you approve it, and even approved values remain a preliminary review — not legal verification.</p>' +
    (publicDemo ? '<p class="pr-note">This is a fictional sample. All companies, buyers and amounts are invented.</p>' : '') + '</div>' +
    '<ol class="pr-steps">' + steps.map(([id, t], n) => '<li><button class="pr-step-link" data-pr-jump="' + id + '"><span>' + (n + 1) + '</span>' + esc(t) + '</button></li>').join('') + '</ol></section>';
}

// Replaces the former engineering-oriented schedule panel. Kept under the same
// name because app.js calls it from the packet analysis page.
function provisionalSchedulePanel() {
  const candidates = report.review_only_candidates || [];
  if (!candidates.length) return '';
  const model = prModel();
  return '<div class="schedule-review purchase-review">' + prIntro(model) + prOverview(model) + prBuyerDetails(model) + prReview(model) + prSummary(model) + '</div>';
}

// ---------- live review state ----------

function prApplyBuyerFilter() {
  const chosen = typeof DealSpecShell !== 'undefined' ? DealSpecShell.selection().investor_id : null;
  const cards = document.querySelectorAll('.purchase-review .pr-buyer');
  const valid = chosen && [...cards].some(c => c.dataset.buyer === chosen);
  cards.forEach(c => { c.hidden = !!valid && c.dataset.buyer !== chosen; });
  document.querySelectorAll('.purchase-review .pr-switch-btn').forEach(b => b.setAttribute('aria-pressed', String((valid ? chosen : '') === b.dataset.prBuyer)));
}

function prRefreshDecisions() {
  const selects = [...document.querySelectorAll('.purchase-review .schedule-decision')];
  if (!selects.length) return;
  const counts = {accepted: 0, rejected: 0, needs_more_information: 0};
  for (const s of selects) {
    if (s.value in counts) counts[s.value]++;
    s.closest('tr')?.setAttribute('data-decision', s.value || 'none');
    document.querySelectorAll('[data-status-for="' + CSS.escape(s.dataset.id) + '"]').forEach(chip => {
      chip.textContent = s.value ? PR_DECISION_LABEL[s.value] === 'Approve' ? 'Approved' : PR_DECISION_LABEL[s.value] === 'Reject' ? 'Rejected' : 'Needs more information' : 'Not reviewed';
      chip.dataset.decision = s.value || 'none';
    });
  }
  const reviewed = counts.accepted + counts.rejected + counts.needs_more_information;
  if (typeof DealSpecShell !== 'undefined' && typeof state !== 'undefined') $('#nav').innerHTML = DealSpecShell.navHtml(state.page);
  const progress = $('#pr-progress');
  if (progress) progress.textContent = reviewed + ' of ' + selects.length + ' values reviewed · ' + counts.accepted + ' approved · ' + counts.rejected + ' rejected · ' + counts.needs_more_information + ' need more information';
}

// Narrow screens stack table rows into cards; each cell carries its column name.
function prLabelCells() {
  document.querySelectorAll('.purchase-review .pr-table table').forEach(table => {
    const headers = [...table.querySelectorAll('thead th')].map(th => th.textContent);
    table.querySelectorAll('tbody tr:not(.pr-group)').forEach(tr => [...tr.children].forEach((cell, i) => {
      if (cell.tagName === 'TD' && headers[i]) cell.dataset.label = headers[i];
    }));
  });
}

async function inspectScheduleCandidate(candidateId) {
  const panel = $('#original-source-evidence');
  if (!panel) return;
  document.querySelectorAll('[data-source-candidate]').forEach(button => {
    const selected = button.dataset.sourceCandidate === candidateId;
    button.setAttribute('aria-pressed', String(selected));
    button.closest('tr')?.classList.toggle('candidate-selected', selected);
  });
  panel.setAttribute('aria-busy', 'true');
  panel.dataset.candidateId = candidateId;
  panel.innerHTML = '<p class="inspector-loading" role="status">Loading the source excerpt…</p>';
  const candidate = (report.review_only_candidates || []).find(c => c.candidate_id === candidateId);
  const term = PR_TERMS[candidate?.key]?.label || 'Value';
  try {
    const response = await fetch('/api/original-candidate-evidence?' + new URLSearchParams({candidate_id: candidateId}));
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Source excerpt unavailable');
    if (panel.dataset.candidateId !== candidateId) return;
    const closing = candidate ? prClosingOf(candidate) : '';
    panel.innerHTML = '<div class="inspector-head"><div><p class="eyebrow">Source excerpt</p><h3>' + esc(term) +
      (candidate ? ' · ' + prValue(prFormat(candidate.key, candidate.value, prCurrency(candidate))) : '') + '</h3></div>' + tag('Not yet verified', 'warn') + '</div>' +
      '<p class="inspector-doc">' + esc(prDocumentName(data.document_id)) + (closing ? ' · ' + esc(closing) : '') + ' · current version</p>' +
      '<p class="smalltext">Original source evidence — the exact words in the agreement where this value appears. It shows where the value came from; it does not confirm which buyer or closing it belongs to, or its legal effect.</p>' +
      data.source_intervals.map(interval => '<blockquote class="source-excerpt">“' + esc(interval.quote) + '”</blockquote>').join('') +
      (window.DealSpecEvidence?.open && candidate?.evidence?.[0] ? '<div class="actionrow">' + btn('Open in document', 'data-pr-open-document="' + esc(candidateId) + '"', 'button secondary') + '</div>' : '') +
      '<details class="provenance pr-audit"><summary>Audit details</summary><dl>' +
      [['Value record', data.candidate_id || candidateId], ['Document', data.document_id], ['Source location', data.source_intervals.map(i => i.start + '–' + i.end).join(', ') + ' (source code points)'],
        ['Text projection excerpt', '“' + (data.projection_quote || '') + '” at ' + data.projection_start + '–' + data.projection_end], ['Source SHA-256', data.raw_sha256], ['Projection SHA-256', data.projection_sha256 || '']]
        .map(([k, v]) => '<dt>' + esc(k) + '</dt><dd><code>' + esc(v) + '</code></dd>').join('') +
      '</dl><p>Rendered table position is not established.</p></details>';
  } catch (error) {
    if (panel.dataset.candidateId !== candidateId) return;
    panel.innerHTML = '<div class="inspector-head"><div><p class="eyebrow">Source excerpt</p><h3>Excerpt unavailable</h3></div>' + tag('Not yet verified', 'warn') + '</div><p class="calc-error" role="alert">' + esc(error.message) + '</p><p class="smalltext">The value stays unreviewed. Choose “View Source” again to retry.</p>';
  } finally {
    if (panel.dataset.candidateId === candidateId) panel.setAttribute('aria-busy', 'false');
  }
}

function prRowTitle(row) {
  const panel = document.getElementById('pr-closing-' + row);
  return panel?.querySelector('summary span')?.textContent || row;
}

function prCollectMapping() {
  const rows = [...document.querySelectorAll('.purchase-review details.pr-closing')].map(d => d.id.slice('pr-closing-'.length));
  const decisions = {};
  document.querySelectorAll('.purchase-review .schedule-decision').forEach(x => { if (x.value) decisions[x.dataset.id] = x.value; });
  const q = (cls, row, key) => document.querySelector('.' + cls + '[data-row="' + CSS.escape(row) + '"][data-key="' + key + '"]');
  const mapped = rows.map(row => {
    const title = prRowTitle(row), terms = {};
    for (const key of PR_TERM_KEYS) {
      const name = PR_TERMS[key].label, candidate = q('schedule-term', row, key).value;
      if (!candidate) throw Error('Select a ' + name + ' value for the ' + title + '.');
      const decision = decisions[candidate];
      if (decision !== 'accepted') {
        throw Error(decision === 'needs_more_information'
          ? 'The ' + name + ' value chosen for the ' + title + ' is marked Needs More Information. Approve it once resolved, or choose another value.'
          : decision === 'rejected'
            ? 'The ' + name + ' value chosen for the ' + title + ' was rejected and can’t be used.'
            : 'Approve the ' + name + ' value chosen for the ' + title + ' before calculating.');
      }
      const toggle = document.getElementById('pr-' + row + '-' + key + '-correct');
      const corrected = toggle?.checked ? q('schedule-correction-value', row, key).value.trim() : '';
      if (toggle?.checked && !corrected) throw Error('Enter the corrected ' + name + ' for the ' + title + ', or untick “Correct this value”.');
      if (corrected) {
        const refId = q('schedule-correction-ref', row, key).value, rationale = q('schedule-correction-rationale', row, key).value.trim();
        if (!refId || !rationale) throw Error('The corrected ' + name + ' for the ' + title + ' needs supporting text from the agreement and a reason.');
        const normalized = corrected.replace(/^\$?([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(\.[0-9]+)?$/, (_, whole, fraction = '') => whole.replaceAll(',', '') + fraction);
        terms[key] = {candidate_id: candidate, value: normalized, evidence: [prState.refs[refId]], rationale};
      } else terms[key] = candidate;
    }
    const scope = {};
    for (const [key, name] of PR_DETAILS) {
      const value = q('schedule-scope-value', row, key).value.trim(), refId = q('schedule-scope-ref', row, key).value, rationale = q('schedule-scope-rationale', row, key).value.trim();
      if (!value || !refId || !rationale) throw Error('Confirm the ' + name + ' for the ' + title + ': find it in the agreement, choose the matching text, and say why it supports it.');
      scope[key] = {value, evidence: [prState.refs[refId]], rationale};
    }
    return {terms, scope, assumptions: []};
  });
  mapped.forEach((m, n) => {
    const box = document.querySelector('.schedule-assumptions[data-key="' + CSS.escape(rows[n]) + '"]');
    const text = box?.value.trim();
    if (!text) throw Error('Add notes and assumptions for the ' + prRowTitle(rows[n]) + '.');
    m.assumptions = [text];
  });
  return {rows: mapped, candidate_decisions: decisions};
}

document.addEventListener('change', e => {
  const t = e.target;
  if (!t?.closest?.('.purchase-review')) return;
  if (t.classList.contains('schedule-decision')) { prRefreshDecisions(); if (t.value) inspectScheduleCandidate(t.dataset.id); }
  if (t.classList.contains('schedule-term') && t.value) inspectScheduleCandidate(t.value);
});

// "View Source" from any page: open Purchase Terms and show that value's source excerpt.
document.addEventListener('click', async e => {
  const t = e.target.closest?.('button[data-pr-goto-source]');
  if (!t || typeof report === 'undefined' || !report) return;
  const id = t.dataset.prGotoSource;
  if (state.page !== 'packet-analysis') changePage('packet-analysis');
  await inspectScheduleCandidate(id);
  document.getElementById('original-source-evidence')?.scrollIntoView({block: 'center'});
});

document.addEventListener('click', async e => {
  const t = e.target.closest?.('button');
  if (!t || !t.closest('.purchase-review') || typeof report === 'undefined' || !report) return;
  if (t.dataset.prJump) { document.getElementById(t.dataset.prJump)?.scrollIntoView({behavior: 'smooth', block: 'start'}); return; }
  if (t.dataset.prBuyer !== undefined) {
    if (typeof DealSpecShell !== 'undefined') DealSpecShell.select({investor_id: t.dataset.prBuyer || null});
    prApplyBuyerFilter();
    return;
  }
  if (t.dataset.prOpenDocument) {
    const c = (report.review_only_candidates || []).find(x => x.candidate_id === t.dataset.prOpenDocument);
    if (c?.evidence?.[0] && window.DealSpecEvidence?.open) window.DealSpecEvidence.open({...c.evidence[0], origin: 'purchase-review'});
    return;
  }
  if (t.dataset.sourceCandidate) { await inspectScheduleCandidate(t.dataset.sourceCandidate); $('#original-source-evidence')?.scrollIntoView({block: 'nearest'}); return; }
  if (t.dataset.scopeSearch) {
    const [row, key] = t.dataset.scopeSearch.split('|');
    const q = cls => document.querySelector('.' + cls + '[data-row="' + CSS.escape(row) + '"][data-key="' + key + '"]');
    const input = q('schedule-scope-value'), select = q('schedule-scope-ref'), target = q('schedule-scope-matches');
    const holder = document.querySelector('[data-source-for="' + CSS.escape(row + '|' + key) + '"]');
    try {
      if (!input?.value.trim()) throw Error('Type the words to look for in the agreement.');
      t.disabled = true;
      const found = await api('source-evidence-options', {snapshot_id: report.snapshot_id, query: input.value.trim()});
      while (select.options.length > 1) select.remove(1);
      found.matches.forEach((match, i) => {
        const ref = match.reference, id = 'scope-search|' + row + '|' + key + '|' + i;
        prState.refs[id] = ref;
        select.add(new Option(prDocumentName(ref.document_id) + ' — “' + match.context.replaceAll('\n', ' ').slice(0, 200) + '”', id));
      });
      target.textContent = found.matches.length
        ? 'Found ' + found.matches.length + (found.matches.length === 1 ? ' exact match' : ' exact matches') + ' in the agreement. Choose the one that supports this detail.' + (found.truncated ? ' Showing the first results; use more specific words to narrow them.' : '')
        : 'No exact match in the agreement. Leave this detail unconfirmed or try the exact wording.';
      if (holder) holder.hidden = !found.matches.length;
      if (found.matches.length) select.focus();
    } catch (err) {
      if (target) target.textContent = err.message;
      toast(err.message);
    } finally { t.disabled = false; }
    return;
  }
  if (t.id === 'run-provisional-schedule') {
    const status = $('#provisional-schedule-status');
    status.innerHTML = '<p class="smalltext">Checking your decisions, source text and notes…</p>';
    try {
      const mapping = prCollectMapping();
      t.disabled = true;
      state.provisionalSchedule = await api('provisional-schedule-analysis', {snapshot_id: report.snapshot_id, ...mapping});
      render();
      toast('Purchase summary saved with its source text.');
      document.getElementById('pr-summary')?.scrollIntoView({block: 'start'});
    } catch (err) {
      t.disabled = false;
      status.innerHTML = '<p class="calc-error" role="alert">Calculation not saved: ' + esc(err.message) + '</p>';
      toast(err.message);
    }
    return;
  }
  // "Open purchase report" (#provisional-schedule-report) is handled by app.js.
});

// Re-apply live status after a page render. app.js replaces #content's children
// and restores form values synchronously, so this callback (a microtask) sees the
// restored decisions. Only direct children are observed, so status updates made
// here cannot re-trigger the observer.
const prContent = document.getElementById('content');
if (prContent) new MutationObserver(() => { if (prContent.querySelector('.purchase-review')) { prLabelCells(); prRefreshDecisions(); prApplyBuyerFilter(); } })
  .observe(prContent, {childList: true});
