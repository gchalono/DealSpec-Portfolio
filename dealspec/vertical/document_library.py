"""Financing document library and source-citation resolver.

This module turns parser evidence (projection offsets, original-source
intervals) into readable citations: agreement title, section number, section
heading and the exact original-source span. It never changes evidence
identity. Every citation is derived from the bytes of the current snapshot, so
a source revision produces new citations and old ones stop resolving.

Contract: ``dealspec-source-citation-0.1`` (see docs/document-evidence.md).
"""
from html.parser import HTMLParser
from pathlib import Path
import copy
import hashlib
import json
import re

CITATION_SCHEMA = "dealspec-source-citation-0.1"
LIBRARY_SCHEMA = "dealspec-document-library-0.1"
PACKET_DIR = Path(__file__).resolve().parents[2] / "examples" / "synthetic_financing" / "packet"
SPAN_UNIT = "decoded Unicode code points in original bytes"
BLOCK_TAGS = {"h1", "h2", "h3", "h4", "p", "li", "td", "th"}
HEADING_TAGS = {"h2", "h3", "h4"}
SKIP_TAGS = {"head", "script", "style", "title"}

ROLE_TITLES = {"spa": "Stock Purchase Agreement", "charter": "Certificate of Incorporation",
               "ira": "Investors’ Rights Agreement", "voting": "Voting Agreement",
               "rofr": "Right of First Refusal and Co-Sale Agreement", "side": "Side Letter",
               "consent": "Stockholder Consent", "ic": "Investment Committee Memo",
               "seriesa": "Prior Financing Document", "closing": "Closing Statement", "other": "Financing Document"}
ROLE_GROUPS = {"spa": "Purchase agreement and exhibits", "other": "Purchase agreement and exhibits",
               "charter": "Charter", "ira": "Investor agreements", "voting": "Investor agreements",
               "rofr": "Investor agreements", "side": "Side letters"}
GROUP_ORDER = ("Purchase agreement and exhibits", "Charter", "Investor agreements", "Side letters", "Other documents")


def load_manifest():
    return json.loads((PACKET_DIR / "packet.json").read_text(encoding="utf-8"))


def load_packet():
    """Return (manifest, ingest documents) for the canonical sample packet."""
    manifest = load_manifest()
    docs = {}
    for entry in manifest["documents"]:
        docs[entry["document_id"]] = {"role": entry["role"], "format": "html",
                                      "content": (PACKET_DIR / entry["file"]).read_text(encoding="utf-8")}
    return manifest, docs


# --------------------------------------------------------------------------
# Parsing: original text -> blocks with exact original offsets -> sections

class _Blocks(HTMLParser):
    def __init__(self, text):
        super().__init__(convert_charrefs=False)
        self.lines = [0]
        for m in re.finditer("\n", text):
            self.lines.append(m.end())
        self.blocks = []
        self.current = None
        self.skip = 0
        self.table = None
        self.row = None

    def _offset(self):
        line, col = self.getpos()
        return self.lines[line - 1] + col

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.skip += 1
        elif tag == "table":
            self.table = {"kind": "table", "rows": []}
        elif tag == "tr" and self.table is not None:
            self.row = []
        elif tag in BLOCK_TAGS and not self.skip:
            self.current = {"kind": tag, "runs": []}

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS:
            self.skip = max(0, self.skip - 1)
        elif tag in BLOCK_TAGS and self.current is not None and self.current["kind"] == tag:
            block, self.current = self.current, None
            if self.row is not None and tag in {"td", "th"}:
                self.row.append(block)
            elif block["runs"]:
                self.blocks.append(block)
        elif tag == "tr" and self.table is not None and self.row is not None:
            self.table["rows"].append(self.row)
            self.row = None
        elif tag == "table" and self.table is not None:
            self.blocks.append(self.table)
            self.table = None

    def handle_data(self, data):
        if self.skip or self.current is None or not data.strip():
            return
        start = self._offset()
        lead = len(data) - len(data.lstrip())
        self.current["runs"].append({"start": start + lead, "end": start + len(data.rstrip()),
                                     "text": data.strip()})

    def handle_entityref(self, name):
        self.handle_data("&" + name + ";")

    def handle_charref(self, name):
        self.handle_data("&#" + name + ";")


def _block_text(block):
    return " ".join(r["text"] for r in block["runs"])


def _block_start(block):
    if block["kind"] == "table":
        for row in block["rows"]:
            for cell in row:
                if cell["runs"]:
                    return cell["runs"][0]["start"]
        return None
    return block["runs"][0]["start"]


NUMERIC = re.compile(r"^(?P<num>\d+(?:\.\d+)*)(?P<sub>\([a-z]\))?\.?(?:\s+(?P<title>.*))?$")


def _heading_identity(text, part):
    """Return (id, label, heading, kind) for a heading's literal text."""
    m = re.match(r"^Article\s+(\w+)$", text)
    if m:
        return "Article " + m.group(1), "Article " + m.group(1), "", "article"
    m = re.match(r"^Part\s+([A-Z])\.\s*(.*)$", text)
    if m:
        return "Part " + m.group(1), "Part " + m.group(1), m.group(2).rstrip("."), "part"
    m = re.match(r"^(Schedule|Exhibit)\s+([A-Z])\b\s*(?:—|-)?\s*(.*)$", text)
    if m:
        name = m.group(1) + " " + m.group(2)
        return name, name, m.group(3).rstrip("."), "schedule"
    m = NUMERIC.match(text)
    if m:
        num = m.group("num") + (m.group("sub") or "")
        title = (m.group("title") or "").strip().rstrip(".")
        if part:
            letter = part.split()[-1]
            return letter + "." + num, part + ", Section " + num, title, "section"
        return num, "Section " + num, title, "section"
    return text, text, "", "heading"


def parse_source(text):
    """Parse an HTML source into blocks and a flat, ordered section index.

    Offsets are decoded Unicode code points of ``text`` (the original source).
    Only literal headings create sections; nothing is inferred from layout.
    """
    parser = _Blocks(text)
    parser.feed(text)
    parser.close()
    blocks = parser.blocks
    title = next((_block_text(b) for b in blocks if b["kind"] == "h1"), None)
    sections = [{"id": "Preamble", "label": "Preamble", "heading": "", "kind": "preamble",
                 "start": 0, "parent": None}]
    part = None
    numeric_parents = {}
    article = None
    for block in blocks:
        if block["kind"] not in HEADING_TAGS:
            continue
        literal = _block_text(block)
        sid, label, heading, kind = _heading_identity(literal, part if not literal.startswith("Article") else None)
        if kind == "article":
            article, part = sid, None
            parent = None
        elif kind == "part":
            part = sid
            parent = article
        elif kind == "section":
            base = sid.rsplit(".", 1)[0] if "." in sid else None
            if base and part and base == part.split()[-1]:
                parent = part
            elif base:
                parent = base if base in numeric_parents else (part or article)
            else:
                parent = part or article
            sub = re.match(r"^(.*)\([a-z]\)$", sid)
            if sub and sub.group(1) in numeric_parents:
                parent = sub.group(1)
            numeric_parents[sid] = True
        else:
            part = None if kind == "schedule" else part
            parent = None
        if any(s["id"] == sid for s in sections):
            sid = sid + " (" + str(sum(1 for s in sections if s["id"].startswith(sid)) + 1) + ")"
        sections.append({"id": sid, "label": label, "heading": heading, "kind": kind,
                         "start": block["runs"][0]["start"], "parent": parent})
    for i, section in enumerate(sections):
        section["end"] = sections[i + 1]["start"] if i + 1 < len(sections) else len(text)
    by_id = {s["id"]: s for s in sections}
    for section in sections:
        path, cursor, seen = [], section, set()
        while cursor and cursor["id"] not in seen:
            seen.add(cursor["id"])
            path.append(cursor["id"])
            cursor = by_id.get(cursor["parent"])
        section["path"] = list(reversed(path))
    for block in blocks:
        start = _block_start(block)
        block["section_id"] = section_at(sections, start)["id"] if start is not None else "Preamble"
    return {"title": title, "blocks": blocks, "sections": sections}


def section_at(sections, offset):
    found = sections[0]
    for section in sections:
        if section["start"] <= offset:
            found = section
        else:
            break
    return found


_CACHE = {}


def parsed(raw_text):
    key = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
    if key not in _CACHE:
        if len(_CACHE) > 256:
            _CACHE.clear()
        _CACHE[key] = parse_source(raw_text)
    return _CACHE[key]


# --------------------------------------------------------------------------
# Citations

def _projection(doc):
    review = doc.get("review_projection") or {}
    if review.get("text"):
        return review.get("text"), (review.get("source_location") or {}).get("runs") or [], review.get("projection_sha256")
    return doc.get("text") or "", (doc.get("source_location") or {}).get("runs") or [], doc.get("projection_sha256")


def _raw_span(raw, projection_text, runs, start, end):
    """Map projection offsets to original offsets through exact text runs."""
    hit = [r for r in runs if r["projection_start"] < end and start < r["projection_end"]]
    if not hit:
        return None
    first, last = hit[0], hit[-1]

    def exact(run):
        return raw[run["source_start"]:run["source_end"]] == projection_text[run["projection_start"]:run["projection_end"]]

    raw_start = first["source_start"] + max(0, start - first["projection_start"]) if exact(first) else first["source_start"]
    raw_end = last["source_start"] + (min(end, last["projection_end"]) - last["projection_start"]) if exact(last) else last["source_end"]
    return raw_start, raw_end


def citation_key(document_id, start, end):
    return "%s:%s:%s" % (document_id, start, end)


def _display(short_title, section):
    if section["kind"] == "preamble":
        return short_title + " — Preamble"
    if section["kind"] == "heading":
        return short_title + " — " + section["label"]
    text = short_title + " § " + section["id"] if section["kind"] == "section" else short_title + ", " + section["label"]
    if section["kind"] == "section" and "." in section["id"] and section["id"][0].isalpha():
        text = short_title + ", " + section["label"].replace(", Section ", " § ")
    return text + (" — " + section["heading"] if section["heading"] else "")


def _meta(doc, manifest_entry, source):
    title = (source or {}).get("title") or (manifest_entry or {}).get("short_title") or ROLE_TITLES.get(doc.get("role"), doc.get("id"))
    return {"display_name": title,
            "short_title": (manifest_entry or {}).get("short_title") or title,
            "document_type": (manifest_entry or {}).get("document_type") or doc.get("role"),
            "group": (manifest_entry or {}).get("group") or ROLE_GROUPS.get(doc.get("role"), "Other documents")}


def make_citation(doc, raw, meta, start, end, snapshot_id, packet_version=None, quote=None):
    source = parsed(raw)
    section = section_at(source["sections"], start)
    original = raw[start:end]
    return {"schema": CITATION_SCHEMA,
            "citation_id": hashlib.sha256("|".join([doc["id"], doc["raw_sha256"], str(start), str(end)]).encode()).hexdigest(),
            "document_id": doc["id"], "document_title": meta["display_name"], "short_title": meta["short_title"],
            "document_type": meta["document_type"],
            "revision": {"raw_sha256": doc["raw_sha256"], "snapshot_id": snapshot_id,
                         "packet_version": packet_version, "status": "Sample document — fictional"},
            "section": {"id": section["id"], "label": section["label"], "heading": section["heading"],
                        "path": section["path"], "anchor": doc["id"] + "/" + section["id"]},
            "span": {"start": start, "end": end, "unit": SPAN_UNIT, "quote": original,
                     "exact": quote is None or original == quote},
            "display": _display(meta["short_title"], section)}


def _evidence_refs(value):
    if isinstance(value, dict):
        if {"document_id", "start", "end", "quote"} <= set(value) and type(value["start"]) is int and type(value["end"]) is int:
            yield value
        for item in value.values():
            yield from _evidence_refs(item)
    elif isinstance(value, list):
        for item in value:
            yield from _evidence_refs(item)


def build_index(report, raw_by_id, manifest=None):
    """Documents metadata and a citation for every evidence ref in ``report``."""
    manifest = manifest if manifest is not None else load_manifest()
    entries = {e["document_id"]: e for e in manifest.get("documents", [])}
    docs, sources, metas = {}, {}, {}
    for doc in report.get("documents") or []:
        raw = raw_by_id.get(doc.get("id"))
        source = None
        if isinstance(raw, str) and doc.get("format") == "html":
            try:
                source = parsed(raw)
            except Exception:
                source = None
        docs[doc["id"]], sources[doc["id"]] = doc, source
        entry = entries.get(doc["id"])
        metas[doc["id"]] = _meta(doc, entry, source)
    citations = {}
    for ref in _evidence_refs({k: v for k, v in report.items() if k != "documents"}):
        doc = docs.get(ref["document_id"])
        key = citation_key(ref["document_id"], ref["start"], ref["end"])
        if key in citations or doc is None or sources.get(doc["id"]) is None:
            continue
        if ref.get("raw_sha256") and ref["raw_sha256"] != doc.get("raw_sha256"):
            continue
        raw = raw_by_id[doc["id"]]
        text, runs, _ = _projection(doc)
        span = _raw_span(raw, text, runs, ref["start"], ref["end"])
        if span is None:
            continue
        citations[key] = make_citation(doc, raw, metas[doc["id"]], span[0], span[1], report.get("snapshot_id"),
                                       manifest.get("packet_version"), ref.get("quote"))
    return docs, sources, metas, citations


def cite(report, raw_by_id, document_id, section_id, quote, manifest=None):
    """Citation for an exact quote inside a readable section; fails closed."""
    manifest = manifest if manifest is not None else load_manifest()
    doc = next((d for d in report.get("documents") or [] if d.get("id") == document_id), None)
    raw = raw_by_id.get(document_id)
    if doc is None or not isinstance(raw, str) or not quote:
        raise ValueError("document not in current snapshot")
    source = parsed(raw)
    sections = [s for s in source["sections"] if section_id is None or s["id"] == section_id]
    if not sections:
        raise ValueError("section not found")
    hits = []
    for section in sections:
        segment = raw[section["start"]:section["end"]]
        hits.extend(section["start"] + m.start() for m in re.finditer(re.escape(quote), segment))
    if len(hits) != 1:
        raise ValueError("quote absent or ambiguous in section")
    entry = next((e for e in manifest.get("documents", []) if e["document_id"] == document_id), None)
    return make_citation(doc, raw, _meta(doc, entry, source), hits[0], hits[0] + len(quote),
                         report.get("snapshot_id"), manifest.get("packet_version"), quote)


def _investors(report, raw_by_id, manifest):
    """Canonical investors found verbatim in the current Schedule of Purchasers."""
    schedule = next((d for d in report.get("documents") or []
                     if d.get("id") == "spa-exhibit-a-purchasers"), None)
    raw = raw_by_id.get(schedule["id"]) if schedule else None
    if not isinstance(raw, str):
        return []
    found = []
    for investor in manifest.get("investors", []):
        name = investor["display_name"]
        positions = [m.start() for m in re.finditer(re.escape(name), raw)]
        if positions:
            found.append((positions[0], investor, positions))
    found.sort(key=lambda item: item[0])
    out = []
    source = parsed(raw)
    for number, (_, investor, positions) in enumerate(found, 1):
        evidence = [{"document_id": schedule["id"], "raw_sha256": schedule["raw_sha256"], "start": p,
                     "end": p + len(investor["display_name"]), "quote": investor["display_name"],
                     "unit": SPAN_UNIT, "section_id": section_at(source["sections"], p)["id"]} for p in positions]
        candidates = [c["candidate_id"] for c in report.get("review_only_candidates") or []
                      if (c.get("identity") or {}).get("holder") == investor["display_name"]]
        out.append({"investor_id": investor["investor_id"], "display_name": investor["display_name"],
                    "buyer_number": number, "kind": investor.get("kind"), "evidence": evidence,
                    "candidate_ids": candidates})
    return out


def annotate_report(report, raw_by_id, manifest=None):
    """Return a copy of ``report`` with read-time document/citation annotations.

    The stored report, its ``snapshot_id`` and every evidence object keep their
    identity; annotations are new top-level keys and new document fields only.
    """
    manifest = manifest if manifest is not None else load_manifest()
    docs, sources, metas, citations = build_index(report, raw_by_id, manifest)
    out = copy.copy(report)
    out["documents"] = []
    for doc in report.get("documents") or []:
        annotated = dict(doc)
        annotated.update(metas.get(doc["id"], {}))
        annotated["sample_label"] = manifest.get("label") if doc["id"] in {e["document_id"] for e in manifest.get("documents", [])} else None
        out["documents"].append(annotated)
    out["citation_index"] = {"schema": CITATION_SCHEMA, "snapshot_id": report.get("snapshot_id"), "citations": citations}
    out["investors"] = _investors(report, raw_by_id, manifest)
    sample_ids = {e["document_id"] for e in manifest.get("documents", [])}
    present = [d for d in report.get("documents") or [] if d.get("id") in sample_ids]
    out["sample_packet"] = ({"packet_id": manifest.get("packet_id"), "packet_version": manifest.get("packet_version"),
                             "label": manifest.get("label"), "company": manifest["company"]["name"],
                             "round": manifest["financing"]["round"], "documents_present": len(present),
                             "documents_expected": len(sample_ids)} if present else None)
    return out


def library(report, raw_by_id, manifest=None):
    """Document library grouped by agreement type, with outlines and provenance."""
    manifest = manifest if manifest is not None else load_manifest()
    docs, sources, metas, _ = build_index(report, raw_by_id, manifest)
    entries = {e["document_id"]: e for e in manifest.get("documents", [])}
    groups = {}
    for doc_id, doc in docs.items():
        entry = entries.get(doc_id) or {}
        source = sources.get(doc_id)
        item = {**metas[doc_id], "document_id": doc_id, "role": doc.get("role"), "format": doc.get("format"),
                "raw_sha256": doc.get("raw_sha256"), "projection_state": doc.get("projection_state"),
                "completeness": entry.get("completeness") or "unknown",
                "omitted": entry.get("omitted"),
                "sample": doc_id in entries,
                "outline": [{k: s[k] for k in ("id", "label", "heading", "kind", "path")}
                            for s in (source or {}).get("sections", [])],
                "viewer_available": source is not None}
        groups.setdefault(item["group"], []).append(item)
    order = {name: i for i, name in enumerate(GROUP_ORDER)}
    file_order = {e["document_id"]: i for i, e in enumerate(manifest.get("documents", []))}
    return {"schema": LIBRARY_SCHEMA, "snapshot_id": report.get("snapshot_id"),
            "packet": {k: manifest.get(k) for k in ("packet_id", "packet_version", "label", "status")},
            "company": manifest.get("company"), "financing": manifest.get("financing"),
            "provenance": manifest.get("provenance"),
            "designed_discrepancies": manifest.get("designed_discrepancies"),
            "groups": [{"name": name, "documents": sorted(items, key=lambda d: file_order.get(d["document_id"], 99))}
                       for name, items in sorted(groups.items(), key=lambda kv: order.get(kv[0], 99))]}


def document_view(report, raw_by_id, document_id, manifest=None):
    """Blocks of one current document, each text run with original offsets."""
    manifest = manifest if manifest is not None else load_manifest()
    doc = next((d for d in report.get("documents") or [] if d.get("id") == document_id), None)
    raw = raw_by_id.get(document_id)
    if doc is None or not isinstance(raw, str) or doc.get("format") != "html":
        raise ValueError("document viewer unavailable")
    source = parsed(raw)
    entry = next((e for e in manifest.get("documents", []) if e["document_id"] == document_id), None)
    return {"schema": LIBRARY_SCHEMA, "document_id": document_id, **_meta(doc, entry, source),
            "revision": {"raw_sha256": doc["raw_sha256"], "snapshot_id": report.get("snapshot_id"),
                         "projection_state": doc.get("projection_state"),
                         "packet_version": manifest.get("packet_version") if entry else None},
            "completeness": (entry or {}).get("completeness"), "omitted": (entry or {}).get("omitted"),
            "sample": entry is not None,
            "sections": [{k: s[k] for k in ("id", "label", "heading", "kind", "path", "start", "end")} for s in source["sections"]],
            "blocks": source["blocks"]}
