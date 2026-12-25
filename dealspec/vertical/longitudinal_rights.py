"""Read-only historical clause inventory; never feeds live rights replay."""
from pathlib import Path
import re
from .longitudinal_reconcile import pinned
from .longitudinal_view import digest, read_local, MAX_SOURCE, text, iso
from .runtime.portfolio import RIGHT_KINDS

CATEGORIES = RIGHT_KINDS | {"drag_along", "registration", "assignment", "amendment", "termination_survival"}
DIMENSIONS = ("historical_existence", "investor_possession", "current_eligibility",
              "trigger_satisfaction", "procedural_compliance", "legal_enforceability")


def load_rights(path, expected_sha, source_dir):
    packet = pinned(path, expected_sha)
    if set(packet) != {"version", "transaction", "corpus_commit", "sources", "rights"} or type(packet["version"]) is not int or packet["version"] != 1:
        raise ValueError("unsupported rights packet")
    if not re.fullmatch(r"[0-9a-f]{40}", packet["corpus_commit"]):
        raise ValueError("exact corpus commit required")
    if not isinstance(packet["sources"], list) or not 1 <= len(packet["sources"]) <= 20:
        raise ValueError("invalid source count")
    files = {}
    root = Path(source_dir).resolve(strict=True)
    for s in packet["sources"]:
        if set(s) != {"id","filename","accession","exhibit","execution_date","filing_date","reading_aid_sha256","original_sha256_manifest"}:
            raise ValueError("unexpected source fields")
        sid = text(s["id"],100)
        if sid in files or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}",s["filename"]):
            raise ValueError("duplicate or invalid source")
        if not re.fullmatch(r"[0-9a-f]{64}",s["original_sha256_manifest"]) or iso(s["execution_date"]) > iso(s["filing_date"]):
            raise ValueError("invalid source metadata")
        text(s["accession"],100); text(s["exhibit"],100)
        raw = read_local(root/s["filename"],MAX_SOURCE)
        if digest(raw) != s["reading_aid_sha256"]:
            raise ValueError("reading aid digest mismatch")
        files[sid] = (s,raw)
    rows, seen = [], set()
    if not isinstance(packet["rights"],list) or not 1 <= len(packet["rights"]) <= 100:
        raise ValueError("invalid rights count")
    for r in packet["rights"]:
        if set(r) != {"id","kind","investor","description","conditions","missing_evidence","refs"}:
            raise ValueError("unexpected right fields")
        rid = text(r["id"],100)
        if rid in seen or r["kind"] not in CATEGORIES:
            raise ValueError("invalid or duplicate right")
        seen.add(rid)
        for k in ("conditions","missing_evidence"):
            if not isinstance(r[k],list) or not 1 <= len(r[k]) <= 30:
                raise ValueError("explicit conditions and gaps required")
            for value in r[k]: text(value,500)
        refs = []
        if not isinstance(r["refs"],list) or len(r["refs"]) > 20:
            raise ValueError("invalid references")
        for ref in r["refs"]:
            if set(ref) != {"source","start","end","span_sha256"} or ref["source"] not in files:
                raise ValueError("unknown clause source")
            s,raw = files[ref["source"]]
            a,b = ref["start"],ref["end"]
            if type(a) is not int or type(b) is not int or not 0 <= a < b <= len(raw) or b-a > 32000 or digest(raw[a:b]) != ref["span_sha256"]:
                raise ValueError("clause interval mismatch")
            refs.append({**ref,**{k:s[k] for k in ("accession","exhibit","execution_date","filing_date","reading_aid_sha256","original_sha256_manifest")},
                         "coordinate_kind":"normalized_reading_aid_bytes","original_hash_reverified":False,
                         "quote":raw[a:b].decode("utf-8")})
        dimensions = {k:"not_established" for k in DIMENSIONS}
        # This is a candidate clause annotation, not an established right.
        if refs: dimensions["historical_existence"]="source_clause_candidate_review_only"
        rows.append({"id":rid,"kind":r["kind"],"investor":text(r["investor"]),"description":text(r["description"],500),
                     "conditions":r["conditions"],"missing_evidence":r["missing_evidence"],"references":refs,
                     "dimensions":dimensions,"assurance_eligible":False})
    return {"transaction":text(packet["transaction"]),"corpus_commit":packet["corpus_commit"],
            "packet_sha256":expected_sha,"status":"review_only_historical_clause_inventory",
            "assurance_eligible":False,"rights":rows,
            "limitations":["Reading-aid digest and quoted byte intervals checked; original visibility and operative legal interpretation not reviewed.",
                           "No automatic historical holding, continuation, eligibility, trigger, deadline, vote or enforceability inference.",
                           "Conditions are annotations, not executable rules. Missing clauses mean not established, never absence."]}
