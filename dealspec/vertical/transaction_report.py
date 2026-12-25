"""Deterministic, printable report for one persisted workspace snapshot."""
from __future__ import annotations

from html import escape
import json


def _text(value):
    if value is None:
        return "Not established"
    if isinstance(value, (dict, list, tuple)):
        return str(value)
    return str(value)


def _e(value):
    return escape(_text(value), quote=True)


def _list(items):
    return "<ul>" + "".join(f"<li>{_e(item)}</li>" for item in items) + "</ul>"


def render_html(snapshot):
    """Render findings without interpreting provider text or embedding source HTML."""
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("documents"), list):
        raise ValueError("workspace snapshot required")
    mode = snapshot.get("storage_mode", snapshot.get("mode", "synthetic"))
    real = mode == "real"
    transaction = snapshot.get("transaction")
    title = transaction if isinstance(transaction, str) else (
        (snapshot.get("context") or {}).get("company") or "Unassigned packet")
    status = snapshot.get("transaction_verification", "unknown") if real else (
        (snapshot.get("risk") or {}).get("triage", "unknown"))
    banner = ("Real document review. Literal mentions and source text do not establish legal effect, "
              "transaction identity, or closing status." if real else
              "Synthetic scenario. Modeled economics are conditional scenario outputs, not legal or investment conclusions.")
    document_rows = []
    for doc in snapshot["documents"]:
        if not isinstance(doc, dict):
            continue
        document_rows.append(
            "<tr>" + "".join(f"<td>{_e(v)}</td>" for v in (
                doc.get("id"), doc.get("role", doc.get("title")), doc.get("format"),
                doc.get("projection_state", "available" if doc.get("text") else "unavailable"),
                doc.get("raw_sha256"), doc.get("projection_sha256"))) + "</tr>")

    facts = snapshot.get("facts", [])
    fact_rows = []
    for fact in facts if isinstance(facts, list) else []:
        if not isinstance(fact, dict):
            continue
        state = fact.get("state", "unknown")
        labels = {"verified": "Operator-confirmed source mention",
                  "extracted": "Unreviewed literal candidate",
                  "disputed": "Conflicting source mentions",
                  "unknown": "Not established"}
        evidence = fact.get("evidence") if isinstance(fact.get("evidence"), list) else []
        citations = []
        for ref in evidence:
            if not isinstance(ref, dict):
                continue
            coordinates = ""
            if type(ref.get("start")) is int and type(ref.get("end")) is int:
                coordinates = f" · code-point offsets {ref['start']}–{ref['end']}"
            citations.append("<blockquote><p>“" + _e(ref.get("quote")) + "”</p><small>" +
                             _e(ref.get("document_id")) + " · § " + _e(ref.get("section_id")) +
                             coordinates + " · raw SHA-256 " + _e(ref.get("raw_sha256")) +
                             "</small></blockquote>")
        scope = fact.get("scope")
        fact_rows.append("<tr><td>" + _e(fact.get("id", fact.get("key"))) +
                         ("<small>" + _e(scope) + "</small>" if scope else "") +
                         "</td><td>" + _e(fact.get("value") if state in ("verified", "extracted") else None) +
                         "</td><td>" + _e(labels.get(state, state)) + "</td><td>" +
                         ("".join(citations) if citations else "No source evidence available") + "</td></tr>")

    checks = snapshot.get("checks", [])
    check_rows = []
    for check in checks if isinstance(checks, list) else []:
        if not isinstance(check, dict):
            continue
        refs = check.get("evidence") if isinstance(check.get("evidence"), list) else []
        citation = "<br>".join(_e((r.get("document_id", "source") + " · § " +
                                   str(r.get("section_id", "unknown")) + " · " +
                                   str(r.get("quote", "")))) for r in refs if isinstance(r, dict))
        fact_ids = check.get("fact_ids") if isinstance(check.get("fact_ids"), list) else []
        check_rows.append("<tr><td>" + _e(check.get("term", check.get("id"))) + "</td><td>" +
                          _e(check.get("state", "unknown")) + "</td><td>" +
                          _e(check.get("approved")) + "</td><td>" + _e(check.get("observed")) +
                          "</td><td>" + _e(", ".join(str(item) for item in fact_ids)) +
                          "</td><td>" + (citation or "No source evidence available") + "</td></tr>")

    diagnostics = []
    reference_rows = []
    for item in snapshot.get("reference_diagnostics", []) if isinstance(snapshot.get("reference_diagnostics", []), list) else []:
        if not isinstance(item, dict):
            continue
        diagnostics.append(f"{item.get('document_id', 'Document')}: {len(item.get('definitions', []))} definition candidates; "
                           f"{len(item.get('references', []))} references; truncated={bool(item.get('truncated'))}")
        for ref in item.get("references", []) if isinstance(item.get("references"), list) else []:
            if not isinstance(ref, dict):
                continue
            evidence = ref.get("reference") if isinstance(ref.get("reference"), dict) else {}
            coords = ""
            if type(evidence.get("start")) is int and type(evidence.get("end")) is int:
                coords = f" · code-point offsets {evidence['start']}–{evidence['end']}"
            source = (_e(evidence.get("document_id")) + " · § " + _e(evidence.get("section_id")) +
                      coords + " · raw SHA-256 " + _e(evidence.get("raw_sha256")) +
                      "<blockquote>“" + _e(evidence.get("quote")) + "”</blockquote>")
            targets = ref.get("targets") if isinstance(ref.get("targets"), list) else []
            candidate_text = "; ".join(
                (_text(t.get("document_id", "")) + " § " + _text(t.get("section_id", "")) +
                 (" — " + _text(t.get("quote")) if t.get("quote") else "")) if isinstance(t, dict) else _text(t)
                for t in targets) or "None located"
            reference_rows.append("<tr><td>" + _e(ref.get("kind")) + " " + _e(ref.get("label")) +
                                  "</td><td>" + _e(ref.get("state", "unknown")) + "</td><td>" + source +
                                  "</td><td>" + _e(candidate_text) + "</td><td>" +
                                  _e(ref.get("interpretation", "No legal conclusion")) + "</td></tr>")
    completeness = snapshot.get("packet_completeness")
    if isinstance(completeness, dict):
        diagnostics.append("Packet completeness: " + _text(completeness.get("status", "unknown")))
    limitations = [snapshot.get("limitations", "No additional limitations recorded.")]
    if isinstance(snapshot.get("provisional"), list):
        limitations.extend(snapshot["provisional"])

    waterfall = snapshot.get("waterfall") if isinstance(snapshot.get("waterfall"), dict) else {}
    economics = ("<p>Not calculated for a real-document packet. The current extraction mode does not "
                 "promote literal mentions into financing inputs.</p>" if real else
                 ("<p>Status: " + _e(waterfall.get("status", "unknown")) + "</p>" +
                  ("<p>Conditional Series B difference: $" + _e(waterfall.get("difference_B")) +
                   " at $" + _e(waterfall.get("net_proceeds")) + " modeled net proceeds.</p>"
                   if waterfall.get("status") == "modeled" else
                   "<p>Unsupported or unresolved inputs prevent a modeled result.</p>") +
                  ("<p>" + _e(waterfall.get("assumption")) + "</p>" if waterfall.get("assumption") else "")))

    table = lambda headers, rows: "<table><thead><tr>" + "".join("<th>" + _e(h) + "</th>" for h in headers) + "</tr></thead><tbody>" + ("".join(rows) or "<tr><td colspan='6'>None recorded</td></tr>") + "</tbody></table>"
    return ("""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>DealSpec transaction review report</title><style>
body{font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;color:#172033;max-width:1040px;margin:40px auto;padding:0 24px}h1{font-size:30px;margin-bottom:4px}h2{font-size:19px;margin-top:30px;border-bottom:1px solid #d5dce5;padding-bottom:7px}.muted,small{color:#5b6575}.banner{padding:14px 18px;background:#fff7dc;border-left:4px solid #bf8a00;margin:22px 0}table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;vertical-align:top;border-bottom:1px solid #d9dee7;padding:9px;overflow-wrap:anywhere}th{background:#f3f5f8}blockquote{border-left:2px solid #aab5c3;margin:6px 0;padding:3px 10px}blockquote p{margin:3px 0}td small{display:block;margin-top:5px}@media print{body{margin:0;max-width:none}h2{break-after:avoid}tr,blockquote{break-inside:avoid}}
</style></head><body><p class="muted">DEALSPEC · TRANSACTION REVIEW</p><h1>""" + _e(title) + "</h1><p class='muted'>Snapshot " + _e(snapshot.get("snapshot_id", "unversioned")) +
        " · Review status: " + _e(status) + "</p><div class='banner'>" + _e(banner) + "</div><h2>Document inventory</h2>" +
        table(("Document ID", "Role / title", "Format", "Projection", "Raw SHA-256", "Projection SHA-256"), document_rows) +
        "<h2>Source-linked terms</h2>" + table(("Term", "Value", "Evidence status", "Source evidence"), fact_rows) +
        "<h2>Cross-document checks</h2>" + table(("Term", "State", "Baseline", "Observed", "Fact IDs", "Evidence"), check_rows) +
        "<h2>Economic analysis</h2>" + economics +
        "<h2>Document references</h2>" + table(("Reference", "Location state", "Exact source evidence", "Textual target candidates", "Interpretation boundary"), reference_rows) +
        "<h2>Unresolved references and coverage</h2>" +
        (_list(diagnostics) if diagnostics else "<p>No reference diagnostics recorded. This is not a completeness finding.</p>") +
        "<h2>Limitations</h2>" + _list(limitations) +
        "<p class='muted'>Generated from one current local DealSpec snapshot. Preserve the source packet and snapshot ID with this report. Use the browser print dialog to save a PDF. A source quote, operator review, arithmetic result, or textual link does not by itself establish operative legal effect or transaction assurance.</p></body></html>")


def _conclusions(analysis,current=True):
    rows=analysis.get("conclusions") if isinstance(analysis,dict) else None
    if not rows:return "<p>No conclusion labels recorded.</p>"
    label={"verified":"VERIFIED","provisional":"PROVISIONAL — explicit assumptions","withheld":"WITHHELD — unresolved or conflicting"}
    if not current:
        # AI-11: a superseded record never presents a conclusion as current.
        label={k:"SUPERSEDED — recorded before a dependency changed; not a current conclusion" for k in label}
    body="".join("<tr><td>"+_e(r.get("conclusion"))+"</td><td><strong>"+_e(label.get(r.get("status"),r.get("status")))+"</strong></td><td>"+
                 (_e(r.get("basis")) if current else "not a current basis")+"</td></tr>" for r in rows)
    consistency=analysis.get("operative_consistency") or {}
    terms="".join("<tr><td>"+_e(t.get("class"))+"</td><td>"+_e(t.get("field"))+"</td><td>"+_e(t.get("state"))+"</td><td>"+_e(t.get("operative_value",""))+"</td><td>"+_e(t.get("model_value",""))+"</td></tr>"
                  for t in consistency.get("terms",[]))
    extra=("<h3>Operative class terms used by the calculation</h3><table><tr><th>Class</th><th>Field</th><th>State</th><th>Operative</th><th>Model</th></tr>"+terms+"</table>") if terms else ""
    amendments=consistency.get("amendments") if consistency else analysis.get("amendment_dispositions")
    if amendments:
        cls={"resolved":"RESOLVED","irrelevant":"IRRELEVANT — affirmative target evidence","unresolved":"UNRESOLVED — withholds affected conclusions"}
        extra+=("<h3>Amendment dispositions</h3><table><tr><th>Provision</th><th>Disposition</th><th>Basis or reason</th><th>Affects</th></tr>"+
                "".join("<tr><td>"+_e(a.get("document_id"))+": "+_e(a.get("provision"))+"</td><td><strong>"+_e(cls.get(a.get("classification"),a.get("classification")))+
                        "</strong></td><td>"+_e(a.get("basis") or a.get("reason"))+"</td><td>"+_e(", ".join(a.get("affects") or []))+"</td></tr>" for a in amendments)+"</table>")
    return "<table><tr><th>Conclusion</th><th>Status</th><th>Basis</th></tr>"+body+"</table>"+extra


def _cite(ref):
    if not isinstance(ref,dict):return ""
    return ("<small>“"+_e(ref.get("quote"))+"” · "+_e(ref.get("document_id"))+" § "+_e(ref.get("section_id"))+
            " · "+_e(str(ref.get("start"))+"–"+str(ref.get("end")))+"</small>")


def _closing(analysis):
    """Scheduled, stated-at-closing and payment evidence, kept in separate rows."""
    cross=analysis.get("closing_cross_check")
    if not isinstance(cross,dict):return ""
    payment={"not_evidenced":"NOT EVIDENCED — no payment or receipt statement",
             "asserted_by_closing_statement":"ASSERTED BY CLOSING STATEMENT — not verified (no bank or escrow confirmation reviewed)",
             "asserted_amount_differs":"ASSERTED AMOUNT DIFFERS — payment not established"}
    rows=[("Scheduled consideration (agreement)",cross.get("scheduled_consideration") or [],"amount"),
          ("Stated closing amount (closing statement)",cross.get("stated_closing_amounts") or [],"amount")]
    body="".join("<tr><td>"+_e(label)+"</td><td>"+(", ".join("USD "+_e(i.get(k)) for i in items) or "none stated")+
                 "</td><td>"+"".join(_cite((i.get("evidence") or [None])[0]) for i in items)+"</td></tr>" for label,items,k in rows)
    receipts=[i for i in cross.get("investor_payments") or [] if i.get("basis")=="payment_asserted"]+list(cross.get("receipts") or [])
    body+=("<tr><td>Payment of consideration</td><td><strong>"+_e(payment.get(cross.get("payment_status"),cross.get("payment_status")))+
           "</strong></td><td>"+"".join(_cite(i.get("evidence")) for i in receipts)+"</td></tr>")
    out=("<h3>Closing statement cross-check · "+_e(str(cross.get("status")).upper())+"</h3>"
         "<table><tr><th>Amount</th><th>Value</th><th>Evidence</th></tr>"+body+"</table>")
    investors=cross.get("investor_payments") or []
    if investors:
        out+=("<h4>Investor payments</h4><table><tr><th>Investor</th><th>Class</th><th>Shares</th><th>USD</th><th>Basis</th><th>Evidence</th></tr>"+
              "".join("<tr><td>"+_e(i.get("holder"))+"</td><td>"+_e(i.get("security_class"))+"</td><td>"+_e(i.get("shares"))+"</td><td>"+_e(i.get("amount"))+
                      "</td><td>"+_e({"scheduled":"scheduled (payable)","payment_asserted":"payment asserted"}.get(i.get("basis"),i.get("basis")))+
                      "</td><td>"+_cite(i.get("evidence"))+"</td></tr>" for i in investors)+"</table>")
    flow=cross.get("funds_flow") or {}
    fees=cross.get("fees_and_expenses") or []
    if fees or cross.get("net_proceeds"):
        out+=("<h4>Funds flow · "+_e(flow.get("state"))+"</h4><table><tr><th>Item</th><th>USD</th><th>Treatment</th><th>Evidence</th></tr>"+
              "".join("<tr><td>"+_e(f.get("label"))+(" → "+_e(f.get("payee")) if f.get("payee") else "")+"</td><td>"+_e(f.get("amount"))+"</td><td>"+
                      _e(f.get("treatment"))+"</td><td>"+_cite(f.get("evidence"))+"</td></tr>" for f in fees)+
              "".join("<tr><td>Net proceeds (stated)</td><td>"+_e(n.get("amount"))+"</td><td>"+
                      _e("calculated "+str(flow.get("calculated_net")) if flow.get("calculated_net") else "not reconciled")+"</td><td>"+_cite(n.get("evidence"))+"</td></tr>"
                      for n in cross.get("net_proceeds") or [])+"</table>")
    if cross.get("exceptions"):
        out+="<h4>Closing exceptions</h4>"+_list(e.get("severity","")+" · "+e.get("kind","")+": "+e.get("detail","") for e in cross["exceptions"])
    return out+"<p class='muted'>"+_e(cross.get("limitations"))+"</p>"


def render_financing_analysis(record):
    """Render one persisted resolver-to-finance review with full provenance."""
    analysis=record.get("analysis",{}) if isinstance(record.get("analysis"),dict) else {}
    state="Current for this exact workspace revision" if record.get("current") else "Historical only · dependencies changed"
    banner=("Source status: operator-provided; authenticity not independently established. Resolver output is a proposed textual reading. Human review and model inputs are explicit assertions. Conditional arithmetic does not establish completeness, execution, legal effect, closing, or payment.")
    if not record.get("current"):
        banner+=" This report is stale and superseded by a later workspace revision. Financial conclusions are invalidated: "+str(record.get("invalidity_reason") or "source version changed")+"."
    term_cards=[]
    identities=record.get("authenticated_identities") if isinstance(record.get("authenticated_identities"),dict) else {}
    operative_identity=identities.get("operative") if isinstance(identities.get("operative"),dict) else None
    def identity_label(name):
        # AI-02: a reviewer is shown as authenticated only when the transport
        # authenticated that exact declared identity.
        if operative_identity and " ".join(str(operative_identity.get("actor","")).split()).casefold()==" ".join(str(name).split()).casefold():
            return " (authenticated: "+_e(operative_identity.get("method"))+", credential "+_e(operative_identity.get("credential_id"))+")"
        return " (asserted identity, unauthenticated)"
    for item in record.get("operative_term_reviews",[]) if isinstance(record.get("operative_term_reviews"),list) else []:
        result=item.get("result",{}) if isinstance(item.get("result"),dict) else {}
        provision=result.get("operative_provision",{}) if isinstance(result.get("operative_provision"),dict) else {}
        review_scope=item.get("financial_scope",{})
        term_cards.append("<article><h3>"+_e(item.get("term"))+" · "+_e(result.get("value",provision.get("value")))+"</h3><p>Review: "+_e(item.get("review_status"))+" · "+_e(item.get("reviewer"))+identity_label(item.get("reviewer"))+" · "+_e(review_scope.get("financing_event"))+" · "+_e(review_scope.get("security_class"))+"</p><p>Interpretation: "+_e(item.get("interpretation"))+"</p><p>Resolver: "+_e(provision.get("status"))+" · "+_e(provision.get("reason"))+" · as of "+_e(provision.get("as_of"))+" · effective "+_e(provision.get("effective_date"))+" · "+_e(provision.get("interpretation_status"))+"</p>")
        history=provision.get("amendment_history",[]) if isinstance(provision.get("amendment_history"),list) else []
        if history:
            term_cards.append("<h4>Amendment history</h4><table><thead><tr><th>Amendment value</th><th>Effective</th><th>Until</th><th>Conditional</th><th>Source</th></tr></thead><tbody>"+
                "".join("<tr><td>"+_e(h.get("value"))+"</td><td>"+_e(h.get("effective_date"))+"</td><td>"+_e(h.get("effective_until"))+"</td><td>"+_e(h.get("conditional"))+"</td><td>"+_e((h.get("evidence") or {}).get("document_id"))+" § "+_e((h.get("evidence") or {}).get("section_id"))+"</td></tr>" for h in history)+"</tbody></table>")
        refs=[]
        for ref in (provision.get("evidence",[])+provision.get("historical_provisions",[])+provision.get("future_changes_not_applied",[])+[h.get("evidence") for h in history if h.get("evidence")]):
            if isinstance(ref,dict) and ref not in refs:refs.append(ref)
        refs.extend(x.get("reference") for x in result.get("scope_provenance",[]) if isinstance(x,dict) and isinstance(x.get("reference"),dict))
        term_cards.append("".join("<blockquote><p>“"+_e(ref.get("quote"))+"”</p><small>"+_e(ref.get("document_id"))+" · § "+_e(ref.get("section_id"))+" · offsets "+_e(str(ref.get("start"))+"–"+str(ref.get("end")))+" · raw SHA-256 "+_e(ref.get("raw_sha256"))+" · projection SHA-256 "+_e(ref.get("projection_sha256"))+"</small></blockquote>" for ref in refs)+"</article>")
    unresolved=[]
    if analysis.get("reason"):unresolved.append(analysis["reason"])
    for item in record.get("operative_term_reviews",[]) if isinstance(record.get("operative_term_reviews"),list) else []:
        if item.get("review_status")!="reviewed_operative":unresolved.append(item.get("result",{}).get("reason","operative term review unresolved"))
    for key in ("issuance","valuation","preference","waterfall_scenarios"):
        value=analysis.get(key)
        if isinstance(value,dict) and value.get("status")=="unresolved":unresolved.append(key+": "+str(value.get("reason","unresolved")))
    unresolved=list(dict.fromkeys(str(x) for x in unresolved if x))
    assumptions=record.get("reviewed_assumptions",{})
    payload=json.dumps(analysis,indent=2,ensure_ascii=False,sort_keys=True)
    model=json.dumps(assumptions,indent=2,ensure_ascii=False,sort_keys=True)
    input_rows=[]
    for item in record.get("input_provenance",[]) if isinstance(record.get("input_provenance"),list) else []:
        evidence=item.get("evidence",{}) if isinstance(item,dict) else {}
        position=evidence.get("table_position",{}) if isinstance(evidence,dict) else {}
        source_spans=evidence.get("source_spans",[]) if isinstance(evidence,dict) else []
        coordinates="table "+str(position.get("table_index"))+" · row "+str(position.get("row_index"))+" · cell "+str(position.get("column_index"))
        spans="; ".join(str(s.get("start"))+"–"+str(s.get("end"))+" · "+str(s.get("quote"))+" · SHA-256 "+str(s.get("sha256")) for s in source_spans if isinstance(s,dict))
        uncertain=", ".join(evidence.get("renderer_uncertainties",[])) or "none recorded"
        input_rows.append("<tr><td>"+_e(item.get("input"))+" · issuer "+_e(item.get("issuer"))+" · "+_e(item.get("financing_event"))+" · "+_e(item.get("holder"))+" · "+_e(item.get("security_class"))+"</td><td>"+_e(item.get("reviewer"))+" · "+_e(item.get("reviewed_at"))+" · "+_e(item.get("state"))+"</td><td>"+_e(evidence.get("document_id"))+" · raw SHA-256 "+_e(evidence.get("raw_sha256"))+" · extraction SHA-256 "+_e(evidence.get("extraction_projection_sha256"))+" · renderer SHA-256 "+_e(evidence.get("renderer_projection_sha256"))+" · analysis SHA-256 "+_e(evidence.get("analysis_sha256"))+"</td><td>"+_e(coordinates)+"<br>"+_e(spans)+"<br>Renderer uncertainty: "+_e(uncertain)+" · eligible for assurance: "+_e(item.get("assurance_eligible"))+"</td></tr>")
    evidence_table=("<table><thead><tr><th>Reviewed input</th><th>Review history</th><th>Exact identities and hashes</th><th>Cell coordinates and original spans</th></tr></thead><tbody>"+("".join(input_rows) or "<tr><td colspan='4'>None recorded</td></tr>")+"</tbody></table>")
    input_provenance=("<h2>Per-input renderer evidence</h2><p>These joins preserve review-only status and do not promote renderer or extraction evidence into assurance-eligible facts.</p>"+evidence_table if input_rows else "")
    return ("<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
        "<title>DealSpec unified legal and financial analysis</title><style>body{font:15px/1.5 system-ui;max-width:1100px;margin:32px auto;padding:0 20px;color:#172033}"
        "h1,h2,h3{line-height:1.2}h2{margin-top:30px}.banner{padding:14px;background:#fff3cb}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f6f8;padding:14px}"
        "table{width:100%;border-collapse:collapse}td,th{text-align:left;vertical-align:top;border-bottom:1px solid #d9dee7;padding:8px}th{background:#f3f5f8}blockquote{border-left:2px solid #9aa7b5;margin:10px 0;padding:4px 12px}small{color:#566173;overflow-wrap:anywhere}article{border:1px solid #d9dee7;padding:14px;margin:14px 0}</style><body>"
        "<p>DEALSPEC · UPLOADED PACKET ANALYSIS · UNIFIED LEGAL-TO-FINANCIAL REVIEW</p><h1>"+_e(record.get("reviewer"))+" · "+_e(record.get("scope",{}).get("company") if isinstance(record.get("scope"),dict) else "Reviewed financing packet")+"</h1>"
        "<div class='banner'>"+_e(banner)+"</div><p>Workspace snapshot "+_e(record.get("snapshot_id"))+" · "+_e(state)+" · recorded "+_e(record.get("recorded_at"))+" · packet fingerprint "+_e(record.get("packet_fingerprint"))+"</p>"
        "<h2>Conclusions</h2>"+_conclusions(analysis,bool(record.get("current")))+(_closing(analysis) if record.get("current") else "")+
        input_provenance+
        "<h2>Operative provisions and review decisions</h2>"+("".join(term_cards) or "<p>No operative-term review recorded.</p>")+
        "<h2>Reviewed assumptions</h2><pre>"+_e(model)+"</pre><h2>Financial calculations</h2>"+
        ("<pre>"+_e(payload)+"</pre>" if record.get("current") else
         "<p>Superseded calculations are not rendered as findings; the stored historical record is unchanged and available through the analysis API.</p>")+
        "<h2>Unresolved issues</h2>"+(_list(unresolved) if unresolved else "<p>No recorded unresolved prerequisite for this conditional model.</p>")+
        ("<details><summary>Complete calculation record</summary><pre>"+_e(json.dumps(record,indent=2,ensure_ascii=False,sort_keys=True))+"</pre></details>"
         if record.get("current") else "")+
        "<p class='muted'>A resolver result is a proposed textual reading. A review decision, exact citation or financial calculation does not establish legal effect, packet completeness, enforceability, closing or payment.</p></body></html>")


def render_provisional_schedule(record):
    """Render the persisted source-linked provisional schedule result."""
    if not isinstance(record,dict) or not isinstance(record.get("result"),dict):
        raise ValueError("saved provisional schedule record required")
    result=record["result"]
    rows=[]
    for row in result.get("rows",[]):
        calc=row.get("calculation",{});terms=row.get("terms",{});citations=[]
        for key,term in terms.items():
            citations.append("<h4>"+_e(key)+" · "+_e(term.get("value"))+"</h4>")
            if term.get("original_value") is not None:
                citations.append("<p>Original candidate: "+_e(term.get("original_value"))+"; corrected value: "+_e(term.get("value"))+".</p>")
            for ref in term.get("evidence",[]):
                citations.append("<blockquote>“"+_e(ref.get("quote"))+"”<small>"+_e(ref.get("document_id"))+" · "+_e(ref.get("section_id"))+" · ["+_e(ref.get("start"))+", "+_e(ref.get("end"))+") · raw SHA-256 "+_e(ref.get("raw_sha256"))+"</small></blockquote>")
            renderer_evidence=term.get("renderer_cell_evidence")
            if isinstance(renderer_evidence,dict):
                pos=renderer_evidence.get("table_position",{})
                citations.append("<p><strong>Renderer cell evidence · review only.</strong> Table "+
                    _e(pos.get("table_index"))+", row "+_e(pos.get("row_index"))+", cell "+
                    _e(pos.get("column_index"))+" · renderer projection SHA-256 "+
                    _e(renderer_evidence.get("renderer_projection_sha256"))+" · not assurance-eligible.</p>")
                citations.append("<p>Renderer uncertainties: "+
                    _e(", ".join(renderer_evidence.get("renderer_uncertainties",[])) or "none recorded")+
                    "</p>")
                for span in renderer_evidence.get("source_spans",[]):
                    citations.append("<blockquote>Renderer source interval ["+_e(span.get("start"))+
                        ", "+_e(span.get("end"))+") · SHA-256 "+_e(span.get("sha256"))+
                        " · “"+_e(span.get("quote"))+"”</blockquote>")
            correction=term.get("correction")
            if correction:
                citations.append("<p>Correction rationale: "+_e(correction.get("rationale"))+"</p>")
                for ref in correction.get("evidence",[]):
                    citations.append("<blockquote>“"+_e(ref.get("quote"))+"”<small>"+_e(ref.get("document_id"))+" · ["+_e(ref.get("start"))+", "+_e(ref.get("end"))+")</small></blockquote>")
        inputs=calc.get("inputs") or {}
        shares=(inputs.get("shares") or {}).get("amount")
        price=(inputs.get("price") or {}).get("amount")
        rows.append("<section><h2>"+_e(row.get("scope",{}).get("closing_tranche"))+"</h2><p>"+
                    _e(row.get("scope",{}).get("issuer"))+" · "+_e(row.get("scope",{}).get("investor"))+" · "+
                    _e(row.get("scope",{}).get("security_class"))+" · "+_e(row.get("scope",{}).get("financing_round"))+"</p>"+
                    "<p>"+_e(shares)+" shares × USD "+_e(price)+" = USD "+
                    _e(calc.get("calculated_consideration"))+"; stated USD "+_e(calc.get("stated_consideration"))+"; difference USD "+
                    _e(calc.get("difference_calculated_minus_stated"))+".</p><p>"+
                    _e("; ".join(row.get("assumptions",[])))+"</p>"+"".join(citations)+"</section>")
    status="CURRENT PROVISIONAL RESULT" if record.get("current") else "HISTORICAL — SOURCE REVISION CHANGED"
    content=("<h1>DealSpec provisional financing schedule</h1><p><strong>"+status+"</strong></p><p>Analysis ID "+
        _e(record.get("id"))+" · source snapshot "+_e(record.get("source_snapshot_id"))+" · saved "+
        _e(record.get("recorded_at"))+"</p><p>Provisional interpretation; not independently verified. This report does not establish payment, issuance, closing, milestone satisfaction, contractual rounding, or legal effect.</p>"+"".join(rows))
    style="<style>body{font:16px system-ui;max-width:980px;margin:3rem auto;padding:0 1rem;color:#17202a}section{border-top:1px solid #aaa;padding:1rem 0}blockquote{margin:.5rem 0;padding:.6rem 1rem;background:#f3f5f7}small{display:block;color:#555;margin-top:.4rem}p{line-height:1.5}</style>"
    return "<!doctype html><html><head><meta charset='utf-8'><title>DealSpec provisional schedule</title>"+style+"</head><body>"+content+"</body></html>"
