"""OpenAI-generated legal analysis for the demo packet, cached, with basic safeguards.

* One model pass over the packet's documents produces plain-language analysis
  sections tagged for the UI (rights, comparison, history, consents). The
  result is cached in ``ai_cache/legal_analysis.json`` and served from there;
  the public demo makes no live call for it.
* Ask DealSpec sends the documents and a question to the model. Answers are
  cached per question and packet.
* Safeguards: every reference quote must occur verbatim (whitespace and quote
  style aside) in the cited document, otherwise it is dropped; uncertainty is
  shown; output is labelled provisional AI analysis, not legal advice.
* Spend: a server-side ledger refuses any call whose worst-case cost would
  take aggregate spend over the cap (at most USD 10). The API key is read from
  the server environment (``OPENAI_API_KEY``) and never stored or returned.
"""
import datetime as _dt
import hashlib
import json
import os
import re
import threading
import urllib.request
from pathlib import Path

from .legal_rights import LABEL

SCHEMA = "dealspec-ai-legal-analysis-0.1"
ANSWER_SCHEMA = "dealspec-legal-answer-0.1"
CACHE_DIR = Path(__file__).with_name("ai_cache")
ANALYSIS_CACHE = CACHE_DIR / "legal_analysis.json"
ASK_CACHE = CACHE_DIR / "ask_answers.json"
HARD_CAP_USD = 10.0
# USD per 1M tokens (input, output). Unknown models need DEALSPEC_OPENAI_PRICE_IN/OUT.
PRICES = {"gpt-4.1": (2.00, 8.00), "gpt-4.1-mini": (0.40, 1.60), "gpt-4o": (2.50, 10.00), "gpt-4o-mini": (0.15, 0.60)}
DEFAULT_MODEL = "gpt-4.1"
DISCLAIMER = "AI-generated analysis of the fictional Larkspur documents. Provisional; not legal advice and not verified by a lawyer."
UI_TOPICS = {
    "economics": ["financing_terms", "investor_economics"],
    "rights": ["liquidation_preference", "anti_dilution", "information_inspection", "pro_rata", "board_governance",
               "protective_provisions", "transfer_rofr_cosale", "drag_along", "registration", "side_letter_mfn",
               "voting_consent", "amendment_waiver_termination"],
    "consents": ["new_financing", "sale_of_company", "charter_amendment", "senior_securities", "board_change", "liquidation"],
    "compare": ["investor_comparison"],
    "history": ["round_changes", "amendments_side_letters"],
}


class BudgetExceeded(Exception):
    pass


# ------------------------------------------------------------------ spend ledger

class Budget:
    """Aggregate spend ledger (JSON file). Thread-safe within one process."""

    def __init__(self, path=None, cap_usd=None):
        self.path = Path(path or os.environ.get("DEALSPEC_OPENAI_SPEND_LEDGER") or CACHE_DIR / "spend_ledger.json")
        cap = float(cap_usd if cap_usd is not None else os.environ.get("DEALSPEC_OPENAI_BUDGET_USD", HARD_CAP_USD))
        self.cap = min(cap, HARD_CAP_USD)
        self.lock = threading.Lock()

    def _read(self):
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {"spent_usd": 0.0, "calls": []}

    def spent(self):
        return float(self._read().get("spent_usd", 0.0))

    def charge(self, worst_case_usd, call):
        """Reserve the worst case, run ``call()`` -> (result, actual_usd, meta), record the actual."""
        with self.lock:
            data = self._read()
            if data.get("spent_usd", 0.0) + worst_case_usd > self.cap:
                raise BudgetExceeded(f"spend cap ${self.cap:.2f} would be exceeded (spent ${data.get('spent_usd', 0.0):.4f})")
            result, actual, meta = call()
            data["spent_usd"] = round(data.get("spent_usd", 0.0) + actual, 6)
            data.setdefault("calls", []).append({"at": _now(), "cost_usd": round(actual, 6), **meta})
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1))
            tmp.replace(self.path)
            return result


def _now():
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def _prices(model):
    if os.environ.get("DEALSPEC_OPENAI_PRICE_IN") and os.environ.get("DEALSPEC_OPENAI_PRICE_OUT"):
        return float(os.environ["DEALSPEC_OPENAI_PRICE_IN"]), float(os.environ["DEALSPEC_OPENAI_PRICE_OUT"])
    if model not in PRICES:
        raise BudgetExceeded(f"no price configured for model {model!r}; refusing to call")
    return PRICES[model]


def openai_transport(model, messages, max_tokens, timeout=180):
    """Chat Completions call. Returns (content, usage)."""
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise PermissionError("OPENAI_API_KEY is not configured on the server")
    body = {"model": model, "temperature": 0.1, "max_tokens": max_tokens, "messages": messages,
            "response_format": {"type": "json_object"}}
    req = urllib.request.Request("https://api.openai.com/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        payload = json.loads(r.read())
    return payload["choices"][0]["message"]["content"], payload.get("usage") or {}


def _call(transport, budget, model, messages, max_tokens, purpose):
    pin, pout = _prices(model)
    est_in = sum(len(m["content"]) for m in messages) / 3.0  # conservative: ~3 characters per token
    worst = (est_in * pin + max_tokens * pout) / 1e6

    def run():
        content, usage = transport(model, messages, max_tokens)
        tin, tout = usage.get("prompt_tokens", est_in), usage.get("completion_tokens", max_tokens)
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0
        cost = ((tin - cached) * pin + cached * pin * 0.25 + tout * pout) / 1e6
        return content, cost, {"purpose": purpose, "model": model, "input_tokens": tin, "cached_input_tokens": cached, "output_tokens": tout}
    return budget.charge(worst, run)


# ------------------------------------------------------------------ documents and references

def _versions(documents):
    return [{"document_id": d["id"], "raw_sha256": d["raw_sha256"]} for d in documents]


def packet_key(documents):
    return hashlib.sha256(json.dumps(sorted((d["id"], d["raw_sha256"]) for d in documents)).encode()).hexdigest()


def _doc_meta(report):
    fh = (report or {}).get("financing_history") or {}
    return {d.get("document_id"): d for d in fh.get("documents", []) if isinstance(d, dict)}


def _render_documents(report, documents):
    meta = _doc_meta(report)
    out = []
    for d in documents:
        m = meta.get(d["id"], {})
        head = f"=== DOCUMENT id={d['id']} role={d['role']}"
        for k in ("round_id", "version_label", "effective_date"):
            if m.get(k):
                head += f" {k}={m[k]}"
        out.append(head + "\n" + d["text"].strip() + "\n=== END " + d["id"])
    return "\n\n".join(out)


_TRANS = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "\u00a0": " "})


def _normalized(text):
    chars, index = [], []
    prev_space = False
    for i, ch in enumerate(text.translate(_TRANS)):
        if ch.isspace():
            if prev_space:
                continue
            ch, prev_space = " ", True
        else:
            prev_space = False
        chars.append(ch.lower())
        index.append(i)
    return "".join(chars), index


def resolve_reference(ref, docs_by_id):
    """Exact span for a model-supplied ``{document_id, quote}``, or None if the quote is not in that document."""
    if not isinstance(ref, dict):
        return None
    d = docs_by_id.get(ref.get("document_id"))
    quote = ref.get("quote")
    if d is None or not isinstance(quote, str):
        return None
    q = re.sub(r"\s+", " ", quote.translate(_TRANS)).strip().strip('"').strip(" .").lower()
    if len(q) < 12:
        return None
    norm, index = _normalized(d["text"])
    at = norm.find(q)
    if at < 0:
        return None
    start, end = index[at], index[at + len(q) - 1] + 1
    line_start = d["text"].rfind("\n", 0, start) + 1
    line_end = d["text"].find("\n", line_start)
    lm = LABEL.match(d["text"][line_start:line_end if line_end >= 0 else len(d["text"])])
    section = next((s for s in d.get("sections", []) if s["start"] <= start < s["end"]), None)
    out = {"document_id": d["id"], "section_id": section["id"] if section else None, "start": start, "end": end,
           "quote": d["text"][start:end], "raw_sha256": d["raw_sha256"]}
    if lm:
        out["label"] = lm["b"] or lm["n"]
    return out


def _references(refs, docs_by_id):
    good, dropped = [], 0
    for r in refs if isinstance(refs, list) else []:
        span = resolve_reference(r, docs_by_id)
        if span and span not in good:
            good.append(span)
        elif not span:
            dropped += 1
    return good, dropped


# ------------------------------------------------------------------ one-pass analysis

ANALYSIS_PROMPT = """You are an experienced venture-financing lawyer preparing a provisional analysis of a FICTIONAL company's
financing documents (Seed and Series A rounds) for an investor-facing dashboard. Read every document below.
Write clear, substantive, plain-English analysis grounded only in these documents.

Return JSON only: {"sections": [ ... ]}. Each section:
  {"ui": one of "economics" | "rights" | "consents" | "compare" | "history",
   "topic": for "economics" one of %(economics)s; for "rights" one of %(rights)s; for "consents" one of %(consents)s;
            "investor_comparison" for "compare"; for "history" one of %(history)s,
   "title": short heading,
   "investors": investor names the section concerns ([] if it applies generally),
   "round_id": the round_id shown in the document headers if the section concerns one round, else null,
   "explanation": 2-6 sentences: what the terms are, who benefits or is bound, thresholds, conditions, exceptions,
                  and how documents interact (side letters, amendments, restatements, superseded agreements),
   "references": [{"document_id": "...", "quote": "text copied exactly, character for character, from that document (one or two sentences)"}],
   "uncertainty": null, or one sentence on anything unclear, inconsistent between documents, or not determinable}

Cover, in this order:
1. "economics": the financing terms of each round (security, price per share, amounts, closings, purchasers) and investor economics
   (liquidation preference, participation, conversion, dividends) as STATED in the documents. Do not perform new arithmetic or
   compute payouts; DealSpec's deterministic engines do all calculations. Quote stated figures only.
2. "rights": one section per topic the documents address (skip topics they do not address), including liquidation preference and
   anti-dilution, plus separate sections for each investor-specific side-letter right.
3. "consents": one section per action: which approvals the documents require (board, class or series votes, individual consents),
   and which named investors hold individual vetoes or, on their stated holdings, could block. Never say an action is authorized.
4. "compare": 3-6 sections comparing the named investors' rights: same rights, different rights, investor-specific rights,
   rights that depend on conditions.
5. "history": how rights changed from Seed to Series A (added, modified, continued, terminated, waived) and how amendments and
   side letters modify the standard terms. Treat a right as terminated or waived only if a document says so or expressly
   supersedes the agreement that granted it; if a later round simply does not mention it, say its status is unclear.

Every section needs at least one reference. Never paraphrase inside "quote". If you cannot determine something from the
documents, say so in "uncertainty" rather than guessing. Note any inconsistency between documents.
"""


def generate_analysis(report, *, transport=openai_transport, budget=None, model=None, max_tokens=16000):
    documents = [d for d in (report or {}).get("documents", []) if d.get("projection_state") == "available" and d.get("text")]
    if not documents:
        raise ValueError("no readable documents")
    model = model or os.environ.get("DEALSPEC_OPENAI_MODEL", DEFAULT_MODEL)
    budget = budget or Budget()
    prompt = ANALYSIS_PROMPT % {k: json.dumps(v) for k, v in UI_TOPICS.items()}
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": _render_documents(report, documents)}]
    raw = _call(transport, budget, model, messages, max_tokens, "legal_analysis")
    return build_analysis(raw, documents, model)


def build_analysis(raw, documents, model):
    by_id = {d["id"]: d for d in documents}
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ValueError("model returned invalid JSON") from exc
    sections, dropped_total = [], 0
    for i, s in enumerate(data.get("sections", []) if isinstance(data, dict) else []):
        if not isinstance(s, dict) or s.get("ui") not in UI_TOPICS or not isinstance(s.get("explanation"), str):
            continue
        topic = s.get("topic") if s.get("topic") in UI_TOPICS[s["ui"]] else ("other" if s["ui"] in ("rights", "economics") else UI_TOPICS[s["ui"]][0])
        if s["ui"] == "consents" and s.get("topic") not in UI_TOPICS["consents"]:
            continue
        refs, dropped = _references(s.get("references"), by_id)
        dropped_total += dropped
        unc = s.get("uncertainty") if isinstance(s.get("uncertainty"), str) and s.get("uncertainty").strip() else None
        if not refs:
            unc = ((unc + " ") if unc else "") + "No supporting quote could be matched to the documents; treat this section as unsupported."
        sections.append({"id": f"ai-{s['ui']}-{i + 1}", "ui": s["ui"], "topic": topic, "title": str(s.get("title") or topic)[:160],
                         "investors": [x for x in s.get("investors", []) if isinstance(x, str)][:8] if isinstance(s.get("investors"), list) else [],
                         "round_id": s.get("round_id") if isinstance(s.get("round_id"), str) else None,
                         "explanation": s["explanation"].strip(), "references": refs, "uncertainty": unc,
                         "supported": bool(refs)})
    return {"schema": SCHEMA, "status": "available", "provisional": True, "mode": "model_generated", "disclaimer": DISCLAIMER,
            "model": model, "generated_at": _now(), "packet_key": packet_key(documents), "document_versions": _versions(documents),
            "dropped_references": dropped_total, "sections": sections}


def cached_analysis(report, path=ANALYSIS_CACHE):
    """The cached analysis if it was generated from exactly the current documents."""
    documents = (report or {}).get("documents") or []
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {"schema": SCHEMA, "status": "unavailable", "provisional": True, "sections": [],
                "reason": "No AI analysis has been generated for this packet."}
    if data.get("packet_key") != packet_key(documents):
        return {"schema": SCHEMA, "status": "stale", "provisional": True, "sections": [], "model": data.get("model"),
                "generated_at": data.get("generated_at"),
                "reason": "The cached AI analysis was generated from different document versions; it is not shown."}
    return data


# ------------------------------------------------------------------ Ask DealSpec

ASK_PROMPT = """You answer questions about a FICTIONAL company's venture-financing documents, for an investor.
Use only the documents below. Be clear and substantive. If the documents do not answer the question, say so.
Do not give legal advice; do not say an action is authorized or that a right is definitely enforceable.
Payout amounts and waterfall figures are calculated elsewhere in DealSpec; describe the contractual terms instead.
Return JSON: {"paragraphs": [{"text": "...", "references": [{"document_id": "...", "quote": "exact verbatim text from that document"}]}],
              "uncertainty": null or "one sentence", "answerable": true|false}
"""

_ask_memory = {}
_ask_lock = threading.Lock()


def _qkey(question, documents):
    return hashlib.sha256((packet_key(documents) + "\n" + re.sub(r"\s+", " ", question.strip().lower())).encode()).hexdigest()


def _envelope(question, report, documents, data, model, cached):
    by_id = {d["id"]: d for d in documents}
    paragraphs, dropped = [], 0
    for p in data.get("paragraphs", []) if isinstance(data, dict) else []:
        if not isinstance(p, dict) or not isinstance(p.get("text"), str) or not p["text"].strip():
            continue
        refs, n = _references(p.get("references"), by_id)
        dropped += n
        paragraphs.append({"text": p["text"].strip(), "citations": refs, "basis": "model_interpretation", "supported": bool(refs)})
    unc = []
    if isinstance(data.get("uncertainty"), str) and data["uncertainty"].strip():
        unc.append({"text": data["uncertainty"].strip()})
    if dropped:
        unc.append({"text": f"{dropped} quoted reference(s) could not be found in the documents and were removed."})
    if paragraphs and not any(p["supported"] for p in paragraphs):
        unc.append({"text": "No part of this answer could be matched to a quote in the documents."})
    status = "answered" if paragraphs and data.get("answerable", True) else "insufficient_evidence"
    return {"schema": ANSWER_SCHEMA, "question": question, "snapshot_id": report.get("snapshot_id"), "status": status,
            "mode": "live_model", "cached": cached, "model": model,
            "mode_note": "AI answer generated from the supplied documents. Provisional; not legal advice.",
            "answer": {"paragraphs": paragraphs}, "conditions": [], "exceptions": [], "uncertainty": unc,
            "supporting_finding_ids": [], "review": {"state": "model_generated"}, "assurance_eligible": False,
            "disclaimer": DISCLAIMER, "provenance": {"engine": "openai", "model": model, "document_versions": _versions(documents)}}


def ask(report, question, *, transport=openai_transport, budget=None, model=None, live=True, max_tokens=1800, cache_path=ASK_CACHE):
    """AI answer, or None when no cached answer exists and live inference is off or unavailable."""
    documents = [d for d in (report or {}).get("documents", []) if d.get("projection_state") == "available" and d.get("text")]
    if not documents:
        return None
    key = _qkey(question, documents)
    with _ask_lock:
        hit = _ask_memory.get(key)
    if hit is None:
        try:
            hit = json.loads(Path(cache_path).read_text()).get(key)
        except (OSError, ValueError):
            hit = None
    if hit is not None:
        return _envelope(question, report, documents, hit["data"], hit["model"], True)
    if not live:
        return None
    model = model or os.environ.get("DEALSPEC_OPENAI_ASK_MODEL") or os.environ.get("DEALSPEC_OPENAI_MODEL", DEFAULT_MODEL)
    messages = [{"role": "system", "content": ASK_PROMPT},
                {"role": "user", "content": _render_documents(report, documents) + "\n\nQUESTION: " + question}]
    raw = _call(transport, budget or Budget(), model, messages, max_tokens, "ask")
    try:
        data = json.loads(raw)
    except ValueError:
        data = {"paragraphs": [], "uncertainty": "The model returned an unreadable answer.", "answerable": False}
    with _ask_lock:
        _ask_memory[key] = {"model": model, "data": data}
    return _envelope(question, report, documents, data, model, False)


def store_ask_answers(report, questions, path=ASK_CACHE, **kw):
    """Generate and persist answers for suggested questions (operator step)."""
    documents = [d for d in report["documents"] if d.get("projection_state") == "available" and d.get("text")]
    try:
        store = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        store = {}
    for q in questions:
        key = _qkey(q, documents)
        if key in store:
            continue
        ask(report, q, cache_path=path, **kw)
        store[key] = {"question": q, **_ask_memory[key]}
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(store, indent=1, ensure_ascii=False))
    return store


def live_enabled(public_demo):
    """Live Ask calls need a server-side key; in the public demo they also need an explicit operator opt-in."""
    if not os.environ.get("OPENAI_API_KEY"):
        return False
    return (not public_demo) or os.environ.get("DEALSPEC_OPENAI_PUBLIC_ASK") == "1"


def main(argv=None):
    """Generate the cached analysis (and suggested answers) for the public demo packet."""
    import argparse
    from .server import PublicDemoWorkspaceRouter
    p = argparse.ArgumentParser(description=main.__doc__)
    p.add_argument("--model", default=None)
    p.add_argument("--questions", help="JSON file with a list of suggested questions to pre-answer")
    p.add_argument("--skip-analysis", action="store_true")
    a = p.parse_args(argv)
    router = PublicDemoWorkspaceRouter(max_sessions=1, idle_seconds=60)
    report = router._new_workspace().current()
    budget = Budget()
    if not a.skip_analysis:
        out = generate_analysis(report, budget=budget, model=a.model)
        CACHE_DIR.mkdir(exist_ok=True)
        ANALYSIS_CACHE.write_text(json.dumps(out, indent=1, ensure_ascii=False))
        print(f"analysis: {len(out['sections'])} sections, {out['dropped_references']} dropped references")
    if a.questions:
        store_ask_answers(report, json.loads(Path(a.questions).read_text()), budget=budget, model=a.model)
    print(f"aggregate spend: ${budget.spent():.4f} of ${budget.cap:.2f}")


if __name__ == "__main__":
    main()
