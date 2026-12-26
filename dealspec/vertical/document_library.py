"""Financing document library and source-citation resolver.

This module turns parser evidence (projection offsets, original-source
intervals) into readable citations: agreement title, section number, section
heading and the exact original-source span. It never changes evidence
identity. Every citation is derived from the bytes of the current snapshot, so
a source revision produces new citations and old ones stop resolving.

Contract: ``dealspec-source-citation-0.2`` (see docs/document-evidence.md).
Historical versions are served from the append-only store by ``raw_sha256``;
a citation is never redirected from the version it was made against.
"""
from html.parser import HTMLParser
from pathlib import Path
import copy
import hashlib
import json
import re

CITATION_SCHEMA = "dealspec-source-citation-0.2"
LIBRARY_SCHEMA = "dealspec-document-library-0.2"
HISTORY_SCHEMA = "dealspec-financing-history-0.1"
SYNTHETIC_PROVENANCE = {"synthetic": True, "label": "Sample document — fictional, unexecuted, unfiled",
                        "authored_for": "DealSpec public demonstration"}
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


def load_expected_answers():
    manifest = load_manifest()
    return json.loads((PACKET_DIR / manifest["expected_answers"]).read_text(encoding="utf-8"))


def entry_for(manifest, document_id):
    return next((e for e in manifest.get("documents", []) if e["document_id"] == document_id), None)


def round_for(manifest, round_id):
    return next((r for r in manifest.get("rounds", []) if r["round_id"] == round_id), None)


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


def section_text(source, section_id):
    """Literal text of a section's blocks (table cells joined by tabs/newlines)."""
    out = []
    for block in source["blocks"]:
        if block.get("section_id") != section_id:
            continue
        if block["kind"] == "table":
            out.extend("\t".join(_block_text(c) for c in row) for row in block["rows"])
        else:
            out.append(_block_text(block))
    return "\n".join(out)


def locate(raw, section_id, quote):
    """Exact (start, end) of ``quote`` in original text within one section.

    Fails closed (ValueError) when the section is unknown or the quote is
    absent or occurs more than once in it.
    """
    if not isinstance(quote, str) or not quote:
        raise ValueError("quote required")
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
    return hits[0], hits[0] + len(quote)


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


VERSION_FIELDS = ("version_label", "execution_date", "effective_date", "date_basis", "status",
                  "supersedes", "superseded_by", "exhibit_of")


def _version(meta):
    return {("version_status" if k == "status" else k): meta.get(k) for k in VERSION_FIELDS}


def _meta(doc, manifest_entry, source, manifest=None):
    entry = manifest_entry or {}
    title = (source or {}).get("title") or entry.get("short_title") or ROLE_TITLES.get(doc.get("role"), doc.get("id"))
    rnd = round_for(manifest or {}, entry.get("round_id")) if entry.get("round_id") else None
    return {"display_name": title,
            "short_title": entry.get("short_title") or title,
            "document_type": entry.get("document_type") or doc.get("role"),
            "group": entry.get("group") or ROLE_GROUPS.get(doc.get("role"), "Other documents"),
            "company_id": ((manifest or {}).get("company") or {}).get("company_id") if entry else None,
            "round_id": entry.get("round_id"), "round_name": (rnd or {}).get("name"),
            **{k: entry.get(k) for k in VERSION_FIELDS}}


def _relationship_ids(manifest, document_id):
    def touches(value):
        return value == document_id or (isinstance(value, list) and document_id in value)
    return [r["relationship_id"] for r in (manifest or {}).get("relationships", [])
            if touches(r.get("from")) or touches(r.get("to"))]


def make_citation(doc, raw, meta, start, end, snapshot_id, packet_version=None, quote=None,
                  manifest=None, current=True):
    source = parsed(raw)
    section = section_at(source["sections"], start)
    original = raw[start:end]
    sample = meta.get("round_id") is not None
    return {"schema": CITATION_SCHEMA,
            "citation_id": hashlib.sha256("|".join([doc["id"], doc["raw_sha256"], str(start), str(end)]).encode()).hexdigest(),
            "company_id": meta.get("company_id"), "round_id": meta.get("round_id"), "round_name": meta.get("round_name"),
            "document_id": doc["id"], "document_title": meta["display_name"], "short_title": meta["short_title"],
            "document_type": meta["document_type"],
            "revision": {"raw_sha256": doc["raw_sha256"], "snapshot_id": snapshot_id,
                         "packet_version": packet_version, "status": "Sample document — fictional",
                         "current_in_workspace": bool(current),
                         **_version(meta)},
            "relationships": _relationship_ids(manifest, doc["id"]) if sample else [],
            "provenance": SYNTHETIC_PROVENANCE if sample else {"synthetic": None, "label": "Supplied document"},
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
        metas[doc["id"]] = _meta(doc, entry, source, manifest)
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
                                       manifest.get("packet_version"), ref.get("quote"), manifest)
    return docs, sources, metas, citations


CITATION_LOCAL_FIELDS = ("citation_id", "document_id", "section", "span", "display")


def compact_index(citations, snapshot_id):
    """Wire form of the citation index: per-document fields are stored once.

    ``expand_citation`` (and ``DealSpecEvidence.resolve`` in the browser)
    rebuilds the full ``dealspec-source-citation-0.2`` object.
    """
    documents, compact = {}, {}
    for key, citation in citations.items():
        documents.setdefault(citation["document_id"],
                             {k: v for k, v in citation.items() if k not in CITATION_LOCAL_FIELDS})
        compact[key] = {k: citation[k] for k in CITATION_LOCAL_FIELDS}
    return {"schema": CITATION_SCHEMA, "form": "compact", "snapshot_id": snapshot_id,
            "documents": documents, "citations": compact}


def expand_citation(index, key):
    item = (index.get("citations") or {}).get(key)
    if item is None:
        return None
    if index.get("form") != "compact":
        return item
    return {**index["documents"][item["document_id"]], **item}


def cite(report, raw_by_id, document_id, section_id, quote, manifest=None):
    """Citation for an exact quote inside a readable section; fails closed."""
    manifest = manifest if manifest is not None else load_manifest()
    doc = next((d for d in report.get("documents") or [] if d.get("id") == document_id), None)
    raw = raw_by_id.get(document_id)
    if doc is None or not isinstance(raw, str) or not quote:
        raise ValueError("document not in current snapshot")
    start, end = locate(raw, section_id, quote)
    entry = entry_for(manifest, document_id)
    return make_citation(doc, raw, _meta(doc, entry, parsed(raw), manifest), start, end,
                         report.get("snapshot_id"), manifest.get("packet_version"), quote, manifest)


def _investors(report, raw_by_id, manifest, schedule_id=None):
    """Investors found verbatim in a Schedule of Purchasers (C1 contract).

    ``buyer_number`` follows order of first appearance in that schedule. With no
    ``schedule_id`` this is the current round's schedule.
    """
    schedule_id = schedule_id or _current_schedule_id(manifest)
    schedule = next((d for d in report.get("documents") or [] if d.get("id") == schedule_id), None)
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
    entry = entry_for(manifest, schedule_id) or {}
    for number, (_, investor, positions) in enumerate(found, 1):
        evidence = [{"document_id": schedule["id"], "raw_sha256": schedule["raw_sha256"], "start": p,
                     "end": p + len(investor["display_name"]), "quote": investor["display_name"],
                     "unit": SPAN_UNIT, "section_id": section_at(source["sections"], p)["id"]} for p in positions]
        candidates = [c["candidate_id"] for c in report.get("review_only_candidates") or []
                      if (c.get("identity") or {}).get("holder") == investor["display_name"]
                      and c.get("document_id", schedule_id) == schedule_id]
        out.append({"investor_id": investor["investor_id"], "display_name": investor["display_name"],
                    "buyer_number": number, "kind": investor.get("kind"), "round_id": entry.get("round_id"),
                    "rounds": investor.get("rounds", []), "evidence": evidence, "candidate_ids": candidates})
    return out


def _current_schedule_id(manifest):
    rounds = manifest.get("rounds") or []
    current = rounds[-1]["round_id"] if rounds else None
    return next((e["document_id"] for e in manifest.get("documents", [])
                 if e.get("document_type") == "schedule_of_purchasers" and e.get("round_id") == current),
                "spa-exhibit-a-purchasers")


def _resolve_evidence(report, raw_by_id, manifest, evidence):
    """Citation for a manifest evidence quote, or an explicit unresolved marker."""
    try:
        return {"state": "resolved", **cite(report, raw_by_id, evidence["document_id"], evidence.get("section_id"),
                                           evidence["quote"], manifest)}
    except (ValueError, KeyError) as exc:
        return {"state": "unresolved", "document_id": evidence.get("document_id"),
                "section_id": evidence.get("section_id"), "quote": evidence.get("quote"), "reason": str(exc)}


def financing_history(report, raw_by_id, manifest=None):
    """Company, rounds, versions, relationships and planted issues, with citations.

    Every relationship comes from the manifest and is backed only by an express
    clause quoted from the packet; each quote is re-located in the current bytes
    and returned as a citation, or marked unresolved. No legal effect is inferred
    from silence; ambiguous items keep ``ambiguity_preserved``.
    """
    manifest = manifest if manifest is not None else load_manifest()
    present = {d.get("id"): d for d in report.get("documents") or []}
    titles = {e["document_id"]: e.get("short_title") for e in manifest.get("documents", [])}

    def resolve_all(items):
        return [_resolve_evidence(report, raw_by_id, manifest, ev) for ev in items or []]

    rounds = []
    for rnd in manifest.get("rounds", []):
        docs = []
        for doc_id in rnd.get("documents", []):
            entry = entry_for(manifest, doc_id) or {}
            docs.append({"document_id": doc_id, "short_title": entry.get("short_title"),
                         "document_type": entry.get("document_type"), "present": doc_id in present,
                         "raw_sha256": (present.get(doc_id) or {}).get("raw_sha256"),
                         **{k: entry.get(k) for k in VERSION_FIELDS}})
        first_closed = next((c.get("date") for c in rnd.get("closings") or [] if c.get("status") == "closed" and c.get("date")), None)
        # security_class_id and closing_date are aliases read by the shell and analysis
        # consumers (ledger #9); the manifest's own keys are kept unchanged.
        rounds.append({**{k: v for k, v in rnd.items() if k != "documents"},
                       "security_class_id": rnd.get("security_id"), "closing_date": first_closed, "documents": docs})
    # Flat document → round index for consumers that map candidates by document_id.
    documents = [{"round_id": rnd["round_id"], **doc} for rnd in rounds for doc in rnd["documents"]]
    relationships = []
    for rel in manifest.get("relationships", []):
        item = {k: v for k, v in rel.items() if k not in ("evidence", "consent_basis")}
        ends = [rel.get("from")] + (rel["to"] if isinstance(rel.get("to"), list) else [rel.get("to")])
        item["titles"] = {d: titles.get(d) for d in ends if d}
        item["evidence"] = resolve_all(rel.get("evidence"))
        if rel.get("consent_basis"):
            item["consent_basis"] = {k: _resolve_evidence(report, raw_by_id, manifest, v)
                                     for k, v in rel["consent_basis"].items()}
        relationships.append(item)
    issues = [{**{k: v for k, v in issue.items() if k != "evidence"}, "evidence": resolve_all(issue.get("evidence"))}
              for issue in manifest.get("designed_issues", [])]
    missing = []
    for ref in manifest.get("referenced_documents_not_included", []):
        item = dict(ref)
        if ref.get("quote"):
            item["evidence"] = resolve_all([{"document_id": ref["referenced_by"], "section_id": ref.get("section_id"),
                                             "quote": ref["quote"]}])
        missing.append(item)
    expected = [d["document_id"] for d in manifest.get("documents", [])]
    return {"schema": HISTORY_SCHEMA, "snapshot_id": report.get("snapshot_id"),
            "packet_id": manifest.get("packet_id"), "packet_version": manifest.get("packet_version"),
            "as_of": manifest.get("as_of"), "company": manifest.get("company"),
            "securities": [{**sec, "security_class_id": sec.get("security_id")} for sec in manifest.get("securities") or []],
            "rounds": rounds, "documents": documents,
            "investors": manifest.get("investors"), "key_holders": manifest.get("key_holders"),
            "holdings_timeline": manifest.get("holdings_timeline"),
            "relationships": relationships, "designed_issues": issues,
            "referenced_documents_not_included": missing,
            "documents_missing_from_workspace": [d for d in expected if d not in present],
            "provenance": SYNTHETIC_PROVENANCE}


def annotate_report(report, raw_by_id, manifest=None):
    """Return a copy of ``report`` with read-time document/citation annotations.

    The stored report, its ``snapshot_id`` and every evidence object keep their
    identity; annotations are new top-level keys and new document fields only.
    """
    manifest = manifest if manifest is not None else load_manifest()
    docs, sources, metas, citations = build_index(report, raw_by_id, manifest)
    sample_ids = {e["document_id"] for e in manifest.get("documents", [])}
    out = copy.copy(report)
    out["documents"] = []
    for doc in report.get("documents") or []:
        annotated = dict(doc)
        annotated.update(metas.get(doc["id"], {}))
        annotated["sample_label"] = manifest.get("label") if doc["id"] in sample_ids else None
        out["documents"].append(annotated)
    out["citation_index"] = compact_index(citations, report.get("snapshot_id"))
    out["investors"] = _investors(report, raw_by_id, manifest)
    present = [d for d in report.get("documents") or [] if d.get("id") in sample_ids]
    if present:
        rounds = manifest.get("rounds") or []
        current = rounds[-1] if rounds else {}
        out["sample_packet"] = {"packet_id": manifest.get("packet_id"), "packet_version": manifest.get("packet_version"),
                                "label": manifest.get("label"), "company": manifest["company"]["name"],
                                "company_id": manifest["company"].get("company_id"),
                                "round": " and ".join(r["name"] for r in rounds) or manifest.get("financing", {}).get("round"),
                                "current_round_id": current.get("round_id"),
                                "rounds": [{"round_id": r["round_id"], "name": r["name"], "agreement_date": r.get("agreement_date")}
                                           for r in rounds],
                                "documents_present": len(present), "documents_expected": len(sample_ids)}
        out["financing_history"] = financing_history(report, raw_by_id, manifest)
    else:
        out["sample_packet"] = None
    return out


def _library_item(doc_id, doc, meta, entry, source):
    return {**meta, "document_id": doc_id, "role": doc.get("role"), "format": doc.get("format"),
            "raw_sha256": doc.get("raw_sha256"), "projection_state": doc.get("projection_state"),
            "completeness": entry.get("completeness") or "unknown", "omitted": entry.get("omitted"),
            "sample": bool(entry),
            "outline": [{k: s[k] for k in ("id", "label", "heading", "kind", "path")}
                        for s in (source or {}).get("sections", [])],
            "viewer_available": source is not None}


def _grouped(items, file_order):
    order = {name: i for i, name in enumerate(GROUP_ORDER)}
    groups = {}
    for item in items:
        groups.setdefault(item["group"], []).append(item)
    return [{"name": name, "documents": sorted(docs, key=lambda d: file_order.get(d["document_id"], 99))}
            for name, docs in sorted(groups.items(), key=lambda kv: order.get(kv[0], 99))]


def library(report, raw_by_id, manifest=None):
    """Document library by round, then agreement type, with outlines and provenance."""
    manifest = manifest if manifest is not None else load_manifest()
    docs, sources, metas, _ = build_index(report, raw_by_id, manifest)
    entries = {e["document_id"]: e for e in manifest.get("documents", [])}
    file_order = {e["document_id"]: i for i, e in enumerate(manifest.get("documents", []))}
    items = [_library_item(i, d, metas[i], entries.get(i) or {}, sources.get(i)) for i, d in docs.items()]
    rounds = []
    for rnd in manifest.get("rounds", []):
        members = [it for it in items if it.get("round_id") == rnd["round_id"]]
        rounds.append({"round_id": rnd["round_id"], "name": rnd["name"], "agreement_date": rnd.get("agreement_date"),
                       "price_per_share": rnd.get("price_per_share"), "closings": rnd.get("closings"),
                       "groups": _grouped(members, file_order)})
    others = [it for it in items if it.get("round_id") is None]
    if others:
        rounds.append({"round_id": None, "name": "Other documents", "groups": _grouped(others, file_order)})
    history = financing_history(report, raw_by_id, manifest) if any(i in entries for i in docs) else None
    return {"schema": LIBRARY_SCHEMA, "snapshot_id": report.get("snapshot_id"),
            "packet": {k: manifest.get(k) for k in ("packet_id", "packet_version", "label", "status", "as_of")},
            "company": manifest.get("company"), "provenance": manifest.get("provenance"),
            "rounds": rounds, "groups": _grouped(items, file_order),
            "relationships": (history or {}).get("relationships", []),
            "designed_issues": (history or {}).get("designed_issues", []),
            "referenced_documents_not_included": (history or {}).get("referenced_documents_not_included", [])}


def document_view(report, raw_by_id, document_id, manifest=None, historical=None):
    """Blocks of one document version, each text run with original offsets.

    ``historical`` is ``(document_json, raw_text)`` for a stored earlier version;
    such a view is marked ``current_in_workspace: false`` and is never merged
    with the current version.
    """
    manifest = manifest if manifest is not None else load_manifest()
    if historical is not None:
        doc, raw = historical
        current = next((d for d in report.get("documents") or [] if d.get("id") == document_id), None)
        is_current = current is not None and current.get("raw_sha256") == doc.get("raw_sha256")
    else:
        doc = next((d for d in report.get("documents") or [] if d.get("id") == document_id), None)
        raw = raw_by_id.get(document_id)
        is_current = True
    if doc is None or not isinstance(raw, str) or doc.get("format") != "html":
        raise ValueError("document viewer unavailable")
    source = parsed(raw)
    entry = entry_for(manifest, document_id)
    meta = _meta(doc, entry, source, manifest)
    titles = {e["document_id"]: e.get("short_title") for e in manifest.get("documents", [])}
    rels = []
    for rel in manifest.get("relationships", []) if entry else []:
        if rel["relationship_id"] in _relationship_ids(manifest, document_id):
            others = [rel.get("from")] + (rel["to"] if isinstance(rel.get("to"), list) else [rel.get("to")])
            rels.append({k: rel.get(k) for k in ("relationship_id", "type", "from", "to", "target_section", "status",
                                                 "effective_date", "designed_issue")}
                        | {"titles": {d: titles.get(d) for d in others if d}})
    return {"schema": LIBRARY_SCHEMA, "document_id": document_id, **meta,
            "revision": {"raw_sha256": doc["raw_sha256"], "snapshot_id": report.get("snapshot_id"),
                         "projection_state": doc.get("projection_state"),
                         "packet_version": manifest.get("packet_version") if entry else None,
                         "current_in_workspace": is_current,
                         **_version(meta)},
            "completeness": (entry or {}).get("completeness"), "omitted": (entry or {}).get("omitted"),
            "sample": entry is not None, "relationships": rels,
            "provenance": SYNTHETIC_PROVENANCE if entry else None,
            "sections": [{k: s[k] for k in ("id", "label", "heading", "kind", "path", "start", "end")} for s in source["sections"]],
            "blocks": source["blocks"]}
