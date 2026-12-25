"""Read-only operator view of a pinned, explicitly provisional disclosure timeline.

Byte checks establish correspondence to the reviewed local artifacts, not
visibility, legal meaning, payment, or operative evidence. No journal writes,
source rendering, external fetch, or original admission.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from datetime import date
from decimal import Decimal

MAX_PACKET = 256_000
MAX_SOURCE = 8_000_000
KINDS = {
    "equity_purchase_reported": "Reported equity purchase",
    "equity_impairment_reported": "Reported equity carrying-value impairment",
    "asset_acquisition_reported": "Reported asset acquisition",
    "license_termination_reported": "Reported license termination",
    "asset_milestone_accrued": "Reported asset milestone accrual",
}

def digest(data):
    return hashlib.sha256(data).hexdigest()

def read_local(path, limit):
    # No symlink traversal in the supplied filename, no special file reads.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError("regular local file required")
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("file exceeds bound")
    return raw

def text(value, limit=400):
    if not isinstance(value, str) or not value or len(value) > limit or not value.isprintable():
        raise ValueError("invalid display label")
    return value

def iso(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("invalid date")
    return date.fromisoformat(value)

def load_view(packet, expected_sha256, source_dir):
    """Read explicit operator-selected data; require every reference to replay."""
    raw = read_local(packet, MAX_PACKET)
    if digest(raw) != expected_sha256:
        raise ValueError("packet digest mismatch")
    obj = json.loads(raw)
    if set(obj) != {"version", "transaction", "sources", "events"} or obj["version"] != 1:
        raise ValueError("unknown packet version or fields")
    sources = obj["sources"]
    events = obj["events"]
    if not isinstance(sources, list) or not 1 <= len(sources) <= 16 or not isinstance(events, list) or not 1 <= len(events) <= 100:
        raise ValueError("invalid packet size")
    files = {}
    root = Path(source_dir).resolve(strict=True)
    for s in sources:
        if set(s) != {"id", "file", "sha256", "accession", "coordinate_kind"}:
            raise ValueError("invalid source fields")
        name = s["file"]
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,100}", name):
            raise ValueError("source filename must be a single local name")
        if s["coordinate_kind"] not in {"original_bytes", "normalized_reading_aid_bytes"}:
            raise ValueError("unsupported coordinates")
        sid = text(s["id"], 100)
        if sid in files:
            raise ValueError("duplicate source identity")
        body = read_local(root / name, MAX_SOURCE)
        if digest(body) != s["sha256"]:
            raise ValueError("source digest mismatch")
        text(s["accession"], 100)
        files[sid] = (s, body)
    rows = []
    seen = set()
    for e in events:
        if set(e) != {"id", "period_start", "period_end", "recorded_date", "kind", "scope", "amount", "shares", "qualification", "references"}:
            raise ValueError("invalid event fields")
        eid = text(e["id"], 100)
        if eid in seen:
            raise ValueError("duplicate event")
        seen.add(eid)
        if e["kind"] not in KINDS:
            raise ValueError("unsupported event category")
        if not iso(e["period_start"]) <= iso(e["period_end"]) <= iso(e["recorded_date"]):
            raise ValueError("invalid event chronology")
        amount = e["amount"]
        if amount is not None and (not isinstance(amount, str) or not re.fullmatch(r"[0-9]{1,15}(?:\.[0-9]{1,8})?", amount)):
            raise ValueError("invalid USD display amount")
        shares = e["shares"]
        if shares is not None and (type(shares) is not int or not 0 < shares <= 10**15 or e["kind"] != "equity_purchase_reported"):
            raise ValueError("invalid equity quantity")
        refs = []
        if not isinstance(e["references"], list) or not 1 <= len(e["references"]) <= 12:
            raise ValueError("event lacks bounded references")
        for r in e["references"]:
            if set(r) != {"source", "start", "end", "span_sha256"} or r["source"] not in files:
                raise ValueError("invalid event reference")
            s, body = files[r["source"]]
            a, b = r["start"], r["end"]
            if type(a) is not int or type(b) is not int or not 0 <= a < b <= len(body) or digest(body[a:b]) != r["span_sha256"]:
                raise ValueError("invalid source interval")
            refs.append({**r, "accession": s["accession"], "source_sha256": s["sha256"],
                         "coordinate_kind": s["coordinate_kind"]})
        rows.append({"id":eid, "period_start":e["period_start"], "period_end":e["period_end"],
                     "recorded_date":e["recorded_date"], "kind":e["kind"], "scope":text(e["scope"]),
                     "amount_usd":amount, "shares":shares, "qualification":text(e["qualification"]),
                     "references":refs, "assurance_eligible":False})
    return {"transaction":text(obj["transaction"]), "status":"review_only_operator_annotations_byte_checked",
            "assurance_eligible":False, "events":sorted(rows,key=lambda e:(e["period_end"],e["recorded_date"],e["id"]))}

def format_view(view):
    lines = ["REVIEW ONLY — operator annotations with byte-checked references; not legal or payment assurance.",
             view["transaction"], ""]
    for e in view["events"]:
        period = e["period_end"] if e["period_start"] == e["period_end"] else e["period_start"]+" to "+e["period_end"]
        amount = "" if e["amount_usd"] is None else f" | USD {Decimal(e['amount_usd']):,f}"
        shares = "" if e["shares"] is None else f" | {e['shares']:,} shares"
        lines.append(f"{period} | filed {e['recorded_date']} | {KINDS[e['kind']]}{amount}{shares}")
        lines.append(f"  {e['scope']}: {e['qualification']}")
        for ref in e["references"]:
            lines.append(f"  Evidence: {ref['accession']} | {ref['coordinate_kind']} [{ref['start']},{ref['end']}) | SHA-256 {ref['source_sha256']}")
    return "\n".join(lines)
