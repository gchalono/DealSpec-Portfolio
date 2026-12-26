"""Provider-isolated, opt-in model interpretation boundary for Ask DealSpec.

A model may only *rephrase* an answer DealSpec has already grounded. It sees
the question, the deterministic answer and the cited quotes, and must return
JSON paragraphs that cite those quotes by reference. Each paragraph is
validated locally:

* every citation must name a supplied evidence reference (spans are the
  re-verified spans, never model-supplied offsets);
* every number in the text must occur in a cited quote or in the grounded
  answer;
* every entity name (``... LP``, ``LLC``, ``Inc.``) must be a stated investor
  or party in the cited quotes.

Paragraphs that fail are rejected and reported. Accepted output is labelled
``live_model`` with ``review.state = "model_generated"`` and
``interpretation.status = "proposed"``. Model text is rendered as text only:
it cannot run code, change documents or findings, or record a review.

Nothing here runs unless the operator configures it explicitly (see
``from_environment``). Tests, CI and the public demo use no live provider.
"""
import json
import os
import re
import urllib.request

INTERPRETATION_SCHEMA = "dealspec-legal-interpretation-0.1"
RESPONSE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["paragraphs"],
    "properties": {"paragraphs": {"type": "array", "maxItems": 12, "items": {
        "type": "object", "additionalProperties": False, "required": ["text", "citations"],
        "properties": {"text": {"type": "string", "maxLength": 1200},
                       "citations": {"type": "array", "items": {"type": "string"}, "maxItems": 8}}}}},
}
INSTRUCTIONS = ("Rewrite the grounded answer to the question in plain English for an investor. Use only the facts in the "
                "grounded answer and the numbered quotes. Cite quote references (for example E1) for every paragraph. "
                "Do not add facts, numbers, parties, legal conclusions, or advice. Do not say an action is authorized. "
                "Keep every stated uncertainty. Return JSON matching the schema.")
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
ENTITY = re.compile(r"\b[A-Z][\w&'-]*(?:[ ,]+[A-Z0-9][\w&'.-]*){0,6}?,? (?:L\.?P\.?|LLC|Inc\.?)(?=\W|$)")


def _numbers(text):
    return {n.replace(",", "").rstrip(".") for n in NUMBER.findall(text or "")}


class LegalInterpreter:
    def __init__(self, transport, *, model, authorized=False, source_processing_permitted=False, provider="custom"):
        if not isinstance(model, str) or not model:
            raise ValueError("explicit model identifier required")
        self.transport, self.model, self.provider = transport, model, provider
        self.authorized, self.source_processing_permitted = authorized, source_processing_permitted

    def _evidence(self, result):
        refs, seen = {}, {}
        for p in result["answer"]["paragraphs"]:
            for c in p["citations"]:
                key = (c["document_id"], c["start"], c["end"])
                if key not in seen:
                    seen[key] = f"E{len(seen) + 1}"
                    refs[seen[key]] = c
        return refs

    def validate(self, raw, refs, grounded_text, known_parties):
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return [], [{"reason": "response is not JSON"}]
        if not isinstance(data, dict) or not isinstance(data.get("paragraphs"), list) or set(data) != {"paragraphs"}:
            return [], [{"reason": "response does not match the schema"}]
        accepted, rejected = [], []
        allowed_numbers = _numbers(grounded_text)
        for i, p in enumerate(data["paragraphs"][:12]):
            if not isinstance(p, dict) or set(p) != {"text", "citations"} or not isinstance(p["text"], str) \
                    or not isinstance(p["citations"], list) or not all(isinstance(c, str) for c in p["citations"]):
                rejected.append({"index": i, "reason": "paragraph does not match the schema"}); continue
            text = re.sub(r"\s+", " ", p["text"]).strip()[:1200]
            cites = [refs[c] for c in dict.fromkeys(p["citations"]) if c in refs]
            if not text or not cites or len(cites) != len(set(p["citations"])):
                rejected.append({"index": i, "text": text, "reason": "missing or unknown citation"}); continue
            quotes = " ".join(c["quote"] for c in cites)
            extra = _numbers(text) - _numbers(quotes) - allowed_numbers
            if extra:
                rejected.append({"index": i, "text": text, "reason": f"numbers not in cited evidence: {sorted(extra)}"}); continue
            names = {m.group(0).strip(" ,") for m in ENTITY.finditer(text)}
            unknown = {n for n in names if not any(n in k or k in n for k in known_parties) and n not in quotes}
            if unknown:
                rejected.append({"index": i, "text": text, "reason": f"parties not stated in the packet: {sorted(unknown)}"}); continue
            accepted.append({"text": text, "citations": cites, "basis": "model_interpretation", "supported": True})
        return accepted, rejected

    def rephrase(self, result, documents, analysis):
        if self.authorized is not True or self.source_processing_permitted is not True:
            raise PermissionError("model interpretation not authorized for these documents")
        refs = self._evidence(result)
        grounded = " ".join(p["text"] for p in result["answer"]["paragraphs"])
        request = {"model": self.model, "instructions": INSTRUCTIONS, "schema": RESPONSE_SCHEMA,
                   "input": {"question": result["question"], "grounded_answer": [p["text"] for p in result["answer"]["paragraphs"]],
                             "uncertainty": [u["text"] for u in result["uncertainty"]],
                             "quotes": [{"ref": r, "document_id": c["document_id"], "quote": c["quote"]} for r, c in refs.items()]}}
        try:
            raw = self.transport(request)
        except Exception as exc:  # provider failures never break the grounded answer
            return {**result, "uncertainty": result["uncertainty"] + [{"text": f"Live model unavailable ({type(exc).__name__}); showing the deterministic answer."}]}
        parties = {i["name"] for i in analysis["investors"]} | {"Company"}
        accepted, rejected = self.validate(raw, refs, grounded, parties)
        interp = {"schema": INTERPRETATION_SCHEMA, "provider": self.provider, "model": self.model, "status": "proposed",
                  "accepted": len(accepted), "rejected": rejected,
                  "input_document_versions": result["provenance"]["document_versions"]}
        if not accepted:
            return {**result, "interpretation": interp,
                    "uncertainty": result["uncertainty"] + [{"text": "Model output failed validation; showing the deterministic answer."}]}
        return {**result, "mode": "live_model", "mode_note": "Model interpretation of DealSpec's grounded answer. Provisional; not legal advice.",
                "answer": {"paragraphs": accepted, "grounding_paragraphs": result["answer"]["paragraphs"]},
                "review": {"state": "model_generated"}, "interpretation": interp}


def openai_transport(*, api_key_env="OPENAI_API_KEY", timeout=30):
    """Server-side OpenAI Chat Completions transport. The key is read from the server environment at call time."""
    def call(request):
        key = os.environ.get(api_key_env)
        if not key:
            raise PermissionError("provider credential not configured")
        body = {"model": request["model"], "temperature": 0,
                "messages": [{"role": "system", "content": request["instructions"]},
                             {"role": "user", "content": json.dumps(request["input"], ensure_ascii=False)}],
                "response_format": {"type": "json_schema", "json_schema": {"name": "grounded_answer", "strict": True, "schema": request["schema"]}}}
        req = urllib.request.Request("https://api.openai.com/v1/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = json.loads(r.read())
        return payload["choices"][0]["message"]["content"]
    return call


def from_environment(*, public_demo):
    """Return a configured interpreter, or None. Never enabled in the public demo.

    Requires all of: ``DEALSPEC_LEGAL_LLM_PROVIDER=openai``, an explicit
    ``DEALSPEC_LEGAL_LLM_MODEL``, ``DEALSPEC_LEGAL_LLM_AUTHORIZED=1`` (the
    owner has approved paid inference), ``DEALSPEC_LEGAL_LLM_SOURCE_PROCESSING_PERMITTED=1``
    (the loaded documents may be sent to the provider) and ``OPENAI_API_KEY``.
    """
    if public_demo:
        return None
    env = os.environ
    if env.get("DEALSPEC_LEGAL_LLM_PROVIDER") != "openai" or not env.get("DEALSPEC_LEGAL_LLM_MODEL"):
        return None
    if env.get("DEALSPEC_LEGAL_LLM_AUTHORIZED") != "1" or env.get("DEALSPEC_LEGAL_LLM_SOURCE_PROCESSING_PERMITTED") != "1":
        return None
    if not env.get("OPENAI_API_KEY"):
        return None
    return LegalInterpreter(openai_transport(), model=env["DEALSPEC_LEGAL_LLM_MODEL"], authorized=True,
                            source_processing_permitted=True, provider="openai")
