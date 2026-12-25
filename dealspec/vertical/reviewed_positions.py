"""Operator-reviewed capitalization positions built from review-only table cells.

The producer emits table cells as ``review_only_candidates``
(``assurance_eligible=false``) and leaves the table's document unavailable.
An operator can review those cells and record a
``dealspec-reviewed-capitalization-position-0.1`` record that groups candidate
ids into positions. This module validates that record against the producer
report and returns typed positions.

The record never makes a candidate assurance-eligible. A position is
"reviewed from a review-only projection; operator-attested". A column the
producer did not emit, or the reviewer did not assign, is listed as missing
and never defaulted.

Validation refuses, never repairs:
- a stale document, raw or projection hash;
- an unknown candidate, or a candidate from another document;
- a candidate whose identity disagrees with its row's holder or class;
- a candidate used twice;
- two rows for the same holder and class;
- a missing or false attestation.
"""
import datetime as _dt
import re
from fractions import Fraction

SCHEMA = "dealspec-reviewed-capitalization-position-0.1"
ATTESTATIONS = ("cells_match_source", "headers_match_columns", "row_alignment", "table_rendered_visible",
                "complete_capitalization_of_issuer", "no_operative_terms_outside_table")
NUMERIC_FIELDS = ("shares", "original_issue_price", "conversion_price", "liquidation_multiple", "seniority")
TEXT_FIELDS = ("participation", "election")
FIELDS = NUMERIC_FIELDS + TEXT_FIELDS
PREFERRED_FIELDS = FIELDS
COMMON_FIELDS = ("shares",)
LABEL = "reviewed from review-only projection; operator-attested"
_PARTICIPATION = {"nonparticipating": "none", "non-participating": "none", "participating": "uncapped"}
_ELECTION = {"optional": "optional", "optional conversion": "optional", "convert": "convert",
             "elects to convert": "convert", "stay": "stay", "elects to stay preferred": "stay"}


class PositionReviewError(ValueError):
    pass


def _fail(reason):
    raise PositionReviewError(reason)


def _is_common(cls):
    return cls.casefold() in ("common", "common stock")


def validate_reviewed_positions(report, record):
    """Return ``{"status": "reviewed", "rows": [...], "missing": {...}}`` or a refusal.

    ``report`` is the producer report for the same snapshot; ``record`` is the
    operator's reviewed-position record.
    """
    try:
        return _validate(report, record)
    except PositionReviewError as exc:
        return {"status": "refused", "reason": str(exc)}


def review_timestamp(value):
    """Parse a zone-qualified ISO 8601 review time; None if not one."""
    try:
        parsed = _dt.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})", value):
        return None
    return parsed.astimezone(_dt.timezone.utc)


def _validate(report, record):
    if not isinstance(record, dict) or record.get("schema") != SCHEMA:
        _fail("reviewed_position_schema_required")
    if not isinstance(record.get("company"), str) or not record["company"].strip():
        _fail("issuer_required")
    if record.get("snapshot_id") != report.get("snapshot_id"):
        _fail("reviewed_position_snapshot_mismatch")
    doc = next((d for d in report.get("documents") or [] if d.get("id") == record.get("document_id")), None)
    if doc is None:
        _fail("reviewed_position_document_unknown")
    review = doc.get("review_projection") or {}
    if (record.get("raw_sha256") != doc.get("raw_sha256")
            or record.get("projection_sha256") != review.get("projection_sha256")):
        _fail("reviewed_position_stale_hash")
    reviewer = record.get("reviewer")
    if (not isinstance(reviewer, dict) or not isinstance(reviewer.get("id"), str) or not reviewer["id"].strip()
            or not isinstance(record.get("reviewed_at"), str) or not record["reviewed_at"].strip()):
        _fail("reviewer_and_review_time_required")
    # AI-06: the review time is an exact, zone-qualified timestamp that has
    # already happened; free text or a future time is not a review record.
    reviewed_at = review_timestamp(record["reviewed_at"])
    if reviewed_at is None:
        _fail("review_time_must_be_iso8601_with_zone")
    if reviewed_at > _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(minutes=5):
        _fail("review_time_in_the_future")
    attestations = record.get("attestations")
    if not isinstance(attestations, dict) or set(attestations) != set(ATTESTATIONS) or not all(
            attestations[k] is True for k in ATTESTATIONS):
        _fail("every_attestation_must_be_true")
    candidates = {c.get("candidate_id"): c for c in report.get("review_only_candidates") or []}
    rows = record.get("rows")
    if not isinstance(rows, list) or not rows:
        _fail("reviewed_rows_required")
    used, seen, out = set(), set(), []
    missing = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or set(row) != {"holder", "security_class", "fields"} or not isinstance(
                row["fields"], dict) or set(row["fields"]) - set(FIELDS):
            _fail(f"invalid_reviewed_row:{index}")
        holder, cls = row["holder"], row["security_class"]
        if not isinstance(holder, str) or not isinstance(cls, str) or not holder.strip() or not cls.strip():
            _fail(f"invalid_reviewed_row:{index}")
        if (holder, cls.casefold()) in seen:
            _fail(f"duplicate_holder_class_row:{holder}/{cls}")
        seen.add((holder, cls.casefold()))
        position = {"holder": holder, "security_class": cls, "label": LABEL, "values": {}, "evidence": {}}
        for field, candidate_id in row["fields"].items():
            candidate = candidates.get(candidate_id)
            if candidate is None:
                _fail(f"unknown_candidate:{candidate_id}")
            if candidate_id in used:
                _fail(f"candidate_used_twice:{candidate_id}")
            used.add(candidate_id)
            identity = candidate.get("identity") or {}
            if (candidate.get("document_id") != doc["id"] or candidate.get("assurance_eligible") is not False
                    or candidate.get("raw_sha256", doc["raw_sha256"]) != doc["raw_sha256"]
                    or candidate.get("projection_sha256") != record["projection_sha256"]):
                _fail(f"candidate_not_from_reviewed_document:{candidate_id}")
            if candidate.get("key") != field or identity.get("key") != field:
                _fail(f"candidate_field_mismatch:{candidate_id}")
            if identity.get("holder") != holder or (identity.get("security_class") or "").casefold() != cls.casefold():
                _fail(f"candidate_row_identity_mismatch:{candidate_id}")
            if identity.get("company") != record.get("company"):
                _fail(f"candidate_issuer_mismatch:{candidate_id}")
            for group in ("evidence", "header_evidence"):
                refs = candidate.get(group) or []
                if not refs or not all(_on_review_text(doc, record, r) for r in refs):
                    _fail(f"candidate_evidence_not_in_review_projection:{candidate_id}")
            for refs in (candidate.get("qualifier_evidence") or {}).values():
                if not all(_on_review_text(doc, record, r) for r in refs):
                    _fail(f"candidate_evidence_not_in_review_projection:{candidate_id}")
            position["values"][field] = _typed(field, candidate.get("value"), candidate_id)
            position["evidence"][field] = {"value": candidate.get("evidence") or [],
                                           "header": candidate.get("header_evidence") or [],
                                           "holder": (candidate.get("qualifier_evidence") or {}).get("holder") or [],
                                           "security_class": (candidate.get("qualifier_evidence") or {}).get(
                                               "security_class") or [],
                                           "candidate_id": candidate_id}
        if "shares" not in position["values"]:
            _fail(f"shares_required:{holder}/{cls}")
        # Class terms are not positions. A table may omit them; the operative
        # documents state them. Any term a table does state is kept for the
        # contradiction check against the operative value.
        out.append(position)
    scan = review_text_cues(doc)
    if scan:
        _fail("review_projection_contains_amendment_or_definition_cue:" + "; ".join(scan[:3]))
    return {"status": "reviewed", "document_id": doc["id"], "company": record["company"],
            "raw_sha256": doc["raw_sha256"], "projection_sha256": record["projection_sha256"],
            "reviewer": reviewer["id"], "reviewed_at": record["reviewed_at"], "label": LABEL,
            "rows": out, "missing": missing}


def _on_review_text(doc, record, ref):
    text = (doc.get("review_projection") or {}).get("text") or ""
    return (isinstance(ref, dict) and ref.get("document_id") == doc["id"] and ref.get("raw_sha256") == doc["raw_sha256"]
            and ref.get("projection_sha256") == record["projection_sha256"]
            and type(ref.get("start")) is int and type(ref.get("end")) is int
            and 0 <= ref["start"] < ref["end"] <= len(text) and text[ref["start"]:ref["end"]] == ref.get("quote"))


def review_text_cues(doc):
    """Amendment and definition cues anywhere in the document's review projection.

    A reviewed table document is consumed for positions only when its whole
    review text states no amendment and defines no term. Otherwise it could
    carry operative content that no reviewer or resolver examined.
    """
    from .extraction import DEFINITION
    from .resolution import AMENDMENT
    text = (doc.get("review_projection") or {}).get("text") or ""
    return ([m.group(0) for m in AMENDMENT.finditer(text)] + [m.group(0)[:80] for m in DEFINITION.finditer(text)])


def _typed(field, value, candidate_id):
    if field in NUMERIC_FIELDS:
        try:
            number = Fraction(str(value).replace(",", ""))
        except (ValueError, ZeroDivisionError):
            _fail(f"non_numeric_candidate:{candidate_id}")
        if number < 0 or (field in ("shares", "seniority") and number.denominator != 1):
            _fail(f"invalid_numeric_candidate:{candidate_id}")
        return str(number)
    table = _PARTICIPATION if field == "participation" else _ELECTION
    key = " ".join(str(value).casefold().split())
    if key not in table:
        _fail(f"unsupported_{field}_wording:{candidate_id}")
    return table[key]
