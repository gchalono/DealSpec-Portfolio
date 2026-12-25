"""Bind renderer output to an extraction document as review-only evidence.

This adapter does not authorize rendering, infer visibility, promote facts, or
change the extraction document's canonical projection state. A caller must
obtain renderer output from the isolated launcher and renderer identity from
trusted deployment configuration. The original-rendering gate remains outside
this module.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re

SCHEMA = "dealspec-renderer-review-projection-0.1"
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_COMMIT = re.compile(r"[0-9a-f]{40}\Z")
_ALLOWED_STATES = {"quarantined", "mapped_geometry_review_candidate"}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hex(value, pattern=_SHA):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _canonical_sha(value):
    """Renderer analysis hash excludes its own field, as in the launcher."""
    body = {k: v for k, v in value.items() if k != "analysis_sha256"}
    encoded = json.dumps(body, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
    return _sha(encoded)


def bind_review_projection(document_id, raw, renderer_result, renderer_identity, *, source_format="html"):
    """Validate and bind isolated renderer output to an extraction document.

    ``renderer_identity`` is trusted deployment configuration, not data from
    the upload or browser request. The result remains review-only because the
    present renderer does not issue independently accepted authentic evidence.
    """
    if not isinstance(document_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,70}", document_id):
        raise ValueError("invalid document identity")
    if source_format != "html":
        raise ValueError("isolated geometry projection currently supports HTML only")
    if not isinstance(raw, bytes) or len(raw) > 8_000_000:
        raise ValueError("invalid bounded source bytes")
    try:
        source = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError("renderer source encoding unsupported") from exc
    if (not isinstance(renderer_result, dict)
            or renderer_result.get("state") not in {
                None, "quarantined", "mapped_geometry_review_candidate"}):
        raise ValueError("renderer output unavailable or unsupported")
    if not isinstance(renderer_identity, dict) or set(renderer_identity) != {
            "candidate_commit", "qualification_evidence_sha256", "runtime_manifest_sha256"}:
        raise ValueError("trusted renderer identity binding required")
    if (not _hex(renderer_identity.get("candidate_commit"), _COMMIT)
            or not _hex(renderer_identity.get("qualification_evidence_sha256"))
            or not _hex(renderer_identity.get("runtime_manifest_sha256"))):
        raise ValueError("invalid trusted renderer identity binding")

    original_sha = _sha(raw)
    source_sha = _sha(source.encode("utf-8"))
    if renderer_result.get("source_sha256") != source_sha:
        raise ValueError("renderer source identity mismatch")
    if renderer_result.get("assurance_eligible") is not False or renderer_result.get("operative_eligible") is not False:
        raise ValueError("renderer output attempted unsupported promotion")
    regions = renderer_result.get("regions")
    if not isinstance(regions, list) or not regions:
        raise ValueError("renderer output has no mapped regions")
    if renderer_result.get("analysis_sha256") != _canonical_sha(renderer_result):
        raise ValueError("renderer analysis digest mismatch")

    renderer_runtime = {
        "browser_version": renderer_result.get("browser_version"),
        "deployment_manifest_sha256": renderer_result.get("deployment_manifest_sha256"),
        "renderer_candidate_commit": renderer_identity["candidate_commit"],
        "qualification_evidence_sha256": renderer_identity["qualification_evidence_sha256"],
        "runtime_manifest_sha256": renderer_identity["runtime_manifest_sha256"],
    }
    if not isinstance(renderer_runtime["browser_version"], str) or not renderer_runtime["browser_version"]:
        raise ValueError("renderer runtime identity missing")
    if not _hex(renderer_runtime["deployment_manifest_sha256"]):
        raise ValueError("renderer deployment manifest identity missing")
    auth_keys = ("source_authorization_id", "source_authorization_scope",
                 "source_authorization_sha256",
                 "source_authorization_renderer_candidate_commit",
                 "source_authorization_qualification_evidence_sha256",
                 "source_authorization_runtime_manifest_sha256")
    present = [key in renderer_result for key in auth_keys]
    if any(present) and not all(present):
        raise ValueError("incomplete source authorization provenance")
    source_authorization = None
    if all(present):
        if (not isinstance(renderer_result[auth_keys[0]], str)
                or renderer_result[auth_keys[1]] not in {"synthetic", "authentic_pilot"}
                or not _hex(renderer_result[auth_keys[2]])
                or not _hex(renderer_result[auth_keys[3]], _COMMIT)
                or not _hex(renderer_result[auth_keys[4]])
                or not _hex(renderer_result[auth_keys[5]])
                or renderer_result[auth_keys[3]] != renderer_identity["candidate_commit"]
                or renderer_result[auth_keys[4]] != renderer_identity["qualification_evidence_sha256"]
                or renderer_result[auth_keys[5]] != renderer_identity["runtime_manifest_sha256"]
                or renderer_result[auth_keys[5]] != renderer_runtime["deployment_manifest_sha256"]):
            raise ValueError("invalid source authorization provenance")
        source_authorization = {"authorization_id": renderer_result[auth_keys[0]],
                                "scope": renderer_result[auth_keys[1]],
                                "manifest_sha256": renderer_result[auth_keys[2]],
                                "renderer_candidate_commit": renderer_result[auth_keys[3]],
                                "qualification_evidence_sha256": renderer_result[auth_keys[4]],
                                "runtime_manifest_sha256": renderer_result[auth_keys[5]]}

    bound_regions = []
    for index, region in enumerate(regions):
        if (not isinstance(region, dict) or region.get("state") not in _ALLOWED_STATES
                or region.get("assurance_eligible") is not False):
            raise ValueError("invalid or promoted renderer region")
        spans, digests = region.get("source_intervals"), region.get("raw_interval_sha256")
        if not isinstance(spans, list) or not spans or not isinstance(digests, list) or len(spans) != len(digests):
            raise ValueError("renderer region source mapping missing")
        checked = []
        for span, digest in zip(spans, digests):
            if (not isinstance(span, list) or len(span) != 2
                    or any(type(v) is not int for v in span)
                    or not 0 <= span[0] < span[1] <= len(source)
                    or not _hex(digest)
                    or _sha(source[span[0]:span[1]].encode("utf-8")) != digest):
                raise ValueError("renderer source mapping mismatch")
            checked.append({"start": span[0], "end": span[1], "sha256": digest,
                            "quote": source[span[0]:span[1]]})
        text = region.get("text")
        if not isinstance(text, str) or _sha(text.encode("utf-8")) != region.get("dom_text_sha256"):
            raise ValueError("renderer visible text digest mismatch")
        reasons = region.get("reasons")
        if not isinstance(reasons, list) or any(not isinstance(x, str) for x in reasons):
            raise ValueError("renderer ambiguity indicators missing")
        table = region.get("table")
        if table is not None and (not isinstance(table, dict) or any(
                type(table.get(k)) is not int or table[k] < 0 for k in ("table", "row", "cell"))):
            raise ValueError("invalid renderer table coordinates")
        table_position = None if table is None else {
            "table_index": table["table"],
            "row_index": table["row"],
            "column_index": table["cell"],
        }
        bound_regions.append({
            "region_id": f"renderer-region-{index + 1}",
            "text": text,
            "text_sha256": region["dom_text_sha256"],
            "source_spans": checked,
            "structural_context": copy.deepcopy(region.get("structural_table_context")),
            "table_coordinates": copy.deepcopy(table),
            "table_position": table_position,
            "rects_by_viewport": copy.deepcopy(region.get("rects_by_viewport")),
            "unsupported_or_ambiguous": sorted(set(reasons)),
            "renderer_state": region["state"],
            "assurance_eligible": False,
        })

    payload = {
        "schema": SCHEMA,
        "document_id": document_id,
        "source_format": source_format,
        "original_sha256": original_sha,
        "renderer_source_sha256": source_sha,
        "renderer_analysis_sha256": renderer_result["analysis_sha256"],
        "renderer_identity": renderer_runtime,
        "source_authorization": source_authorization,
        "projection_version": SCHEMA,
        "offset_unit": "decoded UTF-8 Unicode code points",
        "state": "review_only",
        "assurance_eligible": False,
        "operative_eligible": False,
        "regions": bound_regions,
    }
    payload["projection_sha256"] = _sha(json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return payload


def attach_review_projection(document, projection):
    """Attach without changing canonical extraction eligibility or evidence."""
    if not isinstance(document, dict) or not isinstance(projection, dict):
        raise ValueError("document and projection required")
    if document.get("id") != projection.get("document_id"):
        raise ValueError("renderer projection document identity mismatch")
    if document.get("raw_sha256") != projection.get("original_sha256"):
        raise ValueError("renderer projection original hash mismatch")
    if (projection.get("schema") != SCHEMA or projection.get("state") != "review_only"
            or projection.get("assurance_eligible") is not False
            or projection.get("operative_eligible") is not False):
        raise ValueError("renderer projection must remain review-only")
    claimed = projection.get("projection_sha256")
    body = {k: v for k, v in projection.items() if k != "projection_sha256"}
    actual = _sha(json.dumps(body, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":")).encode("utf-8"))
    if not _hex(claimed) or claimed != actual:
        raise ValueError("renderer projection digest mismatch")
    result = copy.deepcopy(document)
    result["renderer_review_projection"] = copy.deepcopy(projection)
    return result


def bind_table_candidate_to_renderer(candidate, extraction_review_projection,
                                     renderer_review_projection, *, cell_role="value"):
    """Join a review-only extraction cell to renderer evidence by position and quote.

    Candidate positions may be explicit or deterministically derived from the
    extractor's one-table, unspanned ``table_rows`` projection by exact citation
    coordinates. Ambiguous/nested/spanned layouts abstain. Header cells use row
    zero, including the header row in the renderer's row indexing. This only
    binds evidence; it never changes candidate status.
    """
    if cell_role not in {"value", "header", "holder", "security_class"}:
        raise ValueError("unsupported table candidate role")
    if (not isinstance(candidate, dict)
            or candidate.get("schema") != "dealspec-extraction-review-candidate-0.1"
            or candidate.get("assurance_eligible") is not False):
        raise ValueError("review-only table candidate required")
    if (not isinstance(extraction_review_projection, dict)
            or not isinstance(renderer_review_projection, dict)
            or renderer_review_projection.get("schema") != SCHEMA
            or renderer_review_projection.get("state") != "review_only"
            or renderer_review_projection.get("assurance_eligible") is not False
            or renderer_review_projection.get("operative_eligible") is not False):
        raise ValueError("source-bound review projections required")
    renderer_body = {k: v for k, v in renderer_review_projection.items()
                     if k != "projection_sha256"}
    if (not _hex(renderer_review_projection.get("projection_sha256"))
            or _sha(json.dumps(renderer_body, sort_keys=True, ensure_ascii=False,
                               separators=(",", ":")).encode("utf-8"))
            != renderer_review_projection["projection_sha256"]):
        raise ValueError("renderer projection digest mismatch")
    if (candidate.get("document_id") != renderer_review_projection.get("document_id")
            or candidate.get("raw_sha256") != renderer_review_projection.get("original_sha256")
            or candidate.get("projection_sha256") != extraction_review_projection.get("projection_sha256")):
        raise ValueError("candidate and renderer projection identity mismatch")
    text = extraction_review_projection.get("text")
    if (not isinstance(text, str)
            or _sha(text.encode("utf-8")) != extraction_review_projection.get("projection_sha256")):
        raise ValueError("extraction review text missing")

    def derive_position(cell_ref):
        meta = extraction_review_projection.get("table_metadata") or {}
        groups = extraction_review_projection.get("table_groups")
        rows = extraction_review_projection.get("table_rows") or []
        if isinstance(groups, list) and groups:
            if meta.get("table_count") != len(groups):
                raise ValueError("table metadata count does not match grouped source tables")
            found = []
            for table_index, group in enumerate(groups):
                if (not isinstance(group, dict) or type(group.get("nested")) is not bool
                        or type(group.get("spanned")) is not bool):
                    raise ValueError("invalid grouped table metadata")
                # Direct source-order cell indexes remain comparable to DOM
                # rowIndex/cellIndex for a spanned table. Spans still remain
                # explicit uncertainty; nested tables are withheld because
                # malformed nesting can change the browser's table ownership.
                if group["nested"]:
                    continue
                table_rows = group.get("rows")
                if not isinstance(table_rows, list):
                    raise ValueError("invalid grouped table rows")
                for row_index, row in enumerate(table_rows):
                    if not isinstance(row, list):
                        raise ValueError("invalid extraction table row")
                    for column_index, cell in enumerate(row):
                        if not isinstance(cell, dict):
                            raise ValueError("invalid extraction table cell")
                        if (cell.get("start") == cell_ref.get("start")
                                and cell.get("end") == cell_ref.get("end")
                                and cell.get("quote") == cell_ref.get("quote")):
                            found.append({"table_index": table_index,
                                          "row_index": row_index,
                                          "column_index": column_index})
            if len(found) != 1:
                raise ValueError("cell citation does not identify one safe grouped table position")
            return found[0]
        if (meta.get("table_count") != 1 or meta.get("nested") or meta.get("spanned")
                or not isinstance(rows, list)):
            raise ValueError("ambiguous table position cannot be derived")
        found = []
        for row_index, row in enumerate(rows):
            if not isinstance(row, list):
                raise ValueError("invalid extraction table row")
            for column_index, cell in enumerate(row):
                if not isinstance(cell, dict):
                    raise ValueError("invalid extraction table cell")
                if (cell.get("start") == cell_ref.get("start")
                        and cell.get("end") == cell_ref.get("end")
                        and cell.get("quote") == cell_ref.get("quote")):
                    found.append({"table_index": 0, "row_index": row_index,
                                  "column_index": column_index})
        if len(found) != 1:
            raise ValueError("cell citation does not identify one table position")
        return found[0]

    explicit_position = None
    if cell_role == "value":
        refs = candidate.get("evidence")
        explicit_position = candidate.get("table_position")
    elif cell_role == "header":
        refs = candidate.get("header_evidence")
        explicit_position = candidate.get("header_table_position")
    else:
        field = "holder" if cell_role == "holder" else "security_class"
        identity = candidate.get("identity") or {}
        expected_quote = identity.get(field if field == "holder" else "security_class")
        qualifier_refs = (candidate.get("qualifier_evidence") or {}).get(field) or []
        refs = [ref for ref in qualifier_refs if isinstance(ref, dict)
                and ref.get("quote") == expected_quote]
    if not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0], dict):
        raise ValueError("one exact table cell citation required")
    ref = refs[0]
    rows_available = isinstance(extraction_review_projection.get("table_rows"), list)
    derived_position = derive_position(ref) if rows_available else None
    if explicit_position is not None and derived_position is not None and explicit_position != derived_position:
        raise ValueError("producer table position conflicts with exact table cell")
    position = explicit_position or derived_position
    if (not isinstance(position, dict) or set(position) != {
            "table_index", "row_index", "column_index"}
            or any(type(v) is not int or v < 0 for v in position.values())):
        raise ValueError("candidate table position missing")
    if (ref.get("document_id") != candidate["document_id"]
            or ref.get("raw_sha256") != candidate["raw_sha256"]
            or ref.get("projection_sha256") != candidate["projection_sha256"]
            or type(ref.get("start")) is not int or type(ref.get("end")) is not int
            or not 0 <= ref["start"] < ref["end"] <= len(text)
            or text[ref["start"]:ref["end"]] != ref.get("quote")):
        raise ValueError("candidate cell citation does not bind to extraction projection")

    def normalize(value):
        return " ".join(value.split())

    regions = renderer_review_projection.get("regions")
    if not isinstance(regions, list) or any(not isinstance(region, dict) for region in regions):
        raise ValueError("renderer regions missing")
    matching = [region for region in regions if region.get("table_position") == position]
    if any(region.get("renderer_state") not in _ALLOWED_STATES
           or region.get("assurance_eligible") is not False for region in matching):
        raise ValueError("renderer cell region state invalid")
    matching.sort(key=lambda region: min(
        span["start"] for span in region.get("source_spans", [])
    ) if region.get("source_spans") else 2**63)
    if not matching or any(not r.get("source_spans") for r in matching):
        raise ValueError("renderer cell source mapping missing")
    rendered = " ".join(region.get("text", "") for region in matching)
    if normalize(rendered) != normalize(ref["quote"]):
        raise ValueError("renderer cell text conflicts with extraction citation")
    extraction_spans = ref.get("source_intervals")
    rendered_spans = {(span["start"], span["end"])
                      for region in matching for span in region.get("source_spans", [])}
    if extraction_spans is not None:
        if (not isinstance(extraction_spans, list) or not extraction_spans
                or any(not isinstance(span, dict) or type(span.get("start")) is not int
                       or type(span.get("end")) is not int for span in extraction_spans)):
            raise ValueError("invalid extraction original-source intervals")
        expected_spans = {(span["start"], span["end"]) for span in extraction_spans}
        if not expected_spans.issubset(rendered_spans):
            raise ValueError("renderer cell source intervals conflict with extraction evidence")
    else:
        expected_spans = set()
    if not isinstance(candidate.get("candidate_id"), str) or not _hex(
            renderer_review_projection.get("renderer_analysis_sha256")):
        raise ValueError("candidate or renderer analysis identity missing")
    groups = extraction_review_projection.get("table_groups")
    target_spanned = (isinstance(groups, list) and position["table_index"] < len(groups)
                      and groups[position["table_index"]].get("spanned") is True)
    evidence = {
        "schema": "dealspec-renderer-cell-evidence-0.1",
        "candidate_id": candidate.get("candidate_id"),
        "cell_role": cell_role,
        "table_position": copy.deepcopy(position),
        "table_structure": ({"nested": extraction_review_projection["table_groups"][position["table_index"]]["nested"],
                             "spanned": extraction_review_projection["table_groups"][position["table_index"]]["spanned"]}
                            if isinstance(extraction_review_projection.get("table_groups"), list)
                            and position["table_index"] < len(extraction_review_projection["table_groups"])
                            else {"nested": False, "spanned": False}),
        "document_id": candidate["document_id"],
        "raw_sha256": candidate["raw_sha256"],
        "extraction_projection_sha256": candidate["projection_sha256"],
        "renderer_projection_sha256": renderer_review_projection["projection_sha256"],
        "analysis_sha256": renderer_review_projection["renderer_analysis_sha256"],
        "renderer_identity": copy.deepcopy(renderer_review_projection["renderer_identity"]),
        "quote": ref["quote"],
        "region_ids": [region["region_id"] for region in matching],
        "source_spans": [copy.deepcopy(span) for region in matching
                         for span in region["source_spans"]],
        "renderer_uncertainties": sorted(
            {reason for region in matching for reason in region["unsupported_or_ambiguous"]}
            | ({"source_table_spans_present"} if target_spanned else set())
            | ({"extraction_original_source_intervals_unavailable"}
               if not expected_spans else set())),
        "assurance_eligible": False,
    }
    return evidence


def attach_renderer_projection_to_report(report, projection):
    """Attach renderer output and bind exact table candidates as review evidence.

    The candidate's extraction fields and review-only status remain unchanged.
    Renderer cell evidence is an additive sidecar bound to the existing
    candidate, exact document bytes, extraction projection and renderer
    projection. The report snapshot binds the renderer dependency so downstream
    review records cannot be replayed without the same artifact.
    """
    if not isinstance(report, dict) or not isinstance(projection, dict):
        raise ValueError("extraction report and renderer projection required")
    docs = report.get("documents")
    snapshot = report.get("snapshot_id")
    if (not isinstance(docs, list) or any(not isinstance(d, dict) for d in docs)
            or not isinstance(snapshot, str) or not snapshot):
        raise ValueError("extraction report identity required")
    matching = [d for d in docs if isinstance(d, dict) and d.get("id") == projection.get("document_id")]
    if len(matching) != 1:
        raise ValueError("renderer projection must identify exactly one report document")
    attached_document = attach_review_projection(matching[0], projection)
    extraction_projection = matching[0].get("review_projection")
    candidates = copy.deepcopy(report.get("review_only_candidates") or [])
    if not isinstance(candidates, list) or any(not isinstance(c, dict) for c in candidates):
        raise ValueError("invalid review-only candidate list")
    for index, candidate in enumerate(candidates):
        if (candidate.get("document_id") != projection["document_id"]
                or candidate.get("schema") != "dealspec-extraction-review-candidate-0.1"
                or not isinstance(candidate.get("header_evidence"), list)):
            continue
        role_evidence = {}
        for cell_role in ("value", "header", "holder", "security_class"):
            try:
                role_evidence[cell_role] = bind_table_candidate_to_renderer(
                    candidate, extraction_projection, projection, cell_role=cell_role)
            except (ValueError, TypeError, KeyError):
                # An unjoinable cell is an explicit abstention. It must not
                # block other candidates or promote the source projection.
                continue
        candidate["renderer_cell_evidence_by_role"] = role_evidence
        if "value" in role_evidence:
            candidate["renderer_cell_evidence"] = role_evidence["value"]
            candidate["renderer_cell_evidence_state"] = "bound_review_only"
        else:
            candidate["renderer_cell_evidence_state"] = "unavailable_or_ambiguous"
        candidates[index] = candidate
    existing_dependencies = report.get("renderer_projection_dependencies") or []
    if not isinstance(existing_dependencies, list) or any(
            not isinstance(d, dict) for d in existing_dependencies):
        raise ValueError("invalid renderer projection dependency list")
    dependencies = copy.deepcopy(existing_dependencies)
    existing = [d for d in dependencies if d.get("document_id") == projection["document_id"]]
    dependency = {
        "document_id": projection["document_id"],
        "raw_sha256": projection["original_sha256"],
        "projection_sha256": projection["projection_sha256"],
        "analysis_sha256": projection["renderer_analysis_sha256"],
        "renderer_identity": copy.deepcopy(projection["renderer_identity"]),
        "source_authorization": copy.deepcopy(projection.get("source_authorization")),
    }
    if existing:
        if len(existing) != 1 or existing[0] != dependency:
            raise ValueError("conflicting renderer projection already attached")
        return copy.deepcopy(report)
    dependencies.append(dependency)
    dependencies.sort(key=lambda x: x["document_id"])
    result = copy.deepcopy(report)
    result["documents"] = [attached_document if d.get("id") == projection["document_id"] else d for d in docs]
    result["review_only_candidates"] = candidates
    result["renderer_projection_dependencies"] = dependencies
    result["snapshot_id"] = _sha(json.dumps(
        {"base_snapshot_id": snapshot, "renderer_projection_dependencies": dependencies},
        sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    result["renderer_projection_state"] = "review_only_dependency"
    return result


def render_original_html_into_report(report, document_id, raw, renderer_identity):
    """Run the controlled HTML renderer and attach its bound review projection.

    This is the extraction-to-renderer orchestration entrypoint. An unavailable
    renderer result returns the original report unchanged. Successful output is
    still review-only and does not create or promote extraction candidates.
    """
    if not isinstance(report, dict) or not isinstance(raw, bytes):
        raise ValueError("report and exact source bytes required")
    docs = report.get("documents")
    matches = [d for d in docs or [] if isinstance(d, dict) and d.get("id") == document_id]
    if len(matches) != 1:
        raise ValueError("renderer document must identify exactly one extraction document")
    doc = matches[0]
    if doc.get("format") != "html":
        raise ValueError("original renderer integration supports HTML only")
    original_sha = _sha(raw)
    if doc.get("raw_sha256") != original_sha:
        raise ValueError("renderer bytes do not match extraction document")
    from .offline_region import run_original_bytes
    renderer_result = run_original_bytes(raw, source_format="html")
    if not isinstance(renderer_result, dict):
        return {"status": "unavailable", "reason": "renderer response was malformed",
                "report": copy.deepcopy(report), "projection": None}
    if renderer_result.get("state") == "unavailable":
        return {"status": "unavailable", "reason": renderer_result.get("reason", "renderer unavailable"),
                "report": copy.deepcopy(report), "projection": None}
    projection = bind_review_projection(document_id, raw, renderer_result, renderer_identity)
    attached = attach_renderer_projection_to_report(report, projection)
    return {"status": "review_only", "reason": None, "report": attached,
            "projection": projection}
