"""Read-only, operator-pinned dossier view. No journal packet or original admission."""
import json
from pathlib import Path
import re
from .longitudinal_view import load_view, text
from .longitudinal_reconcile import pinned, load_reconciliation
from .longitudinal_obligations import load_report
from .longitudinal_rights import load_rights

ROLES = {"operative_reviewer", "analyst", "admin"}
PACKETS = ("timeline", "schedule", "supplement", "obligations", "rights")


def load_diligence(config_path, config_sha):
    """Replay the existing loaders on each request; never trust a cached report.

    All paths and identities are operator-selected, pinned in config bytes,
    never supplied by the browser. No original document is returned.
    """
    config = pinned(config_path, config_sha)
    if (set(config) != {"version", "title", "timeline_label", "rights_label",
                        "timeline_source_dir", "rights_source_dir", "packets", "show_reading_aid_quotes"}
            or type(config["version"]) is not int or config["version"] != 1
            or type(config["show_reading_aid_quotes"]) is not bool
            or set(config["packets"]) != set(PACKETS)):
        raise ValueError("invalid dossier configuration")
    title = text(config["title"])
    root = Path(config_path).absolute().parent
    def local(value):
        # Config is trusted operator input, not a general file-serving API.
        if not isinstance(value, str) or not value or Path(value).is_absolute() or ".." in Path(value).parts:
            raise ValueError("relative local dossier path required")
        result = root / value
        if not result.resolve(strict=True).is_relative_to(root.resolve(strict=True)):
            raise ValueError("dossier path escaped local root")
        return result
    args = {}
    for key in PACKETS:
        p = config["packets"][key]
        if set(p) != {"path", "sha256"} or not re.fullmatch(r"[0-9a-f]{64}", p["sha256"]):
            raise ValueError("exact packet digest required")
        args[key] = (local(p["path"]), p["sha256"])
    view = load_view(*args["timeline"], local(config["timeline_source_dir"]))
    reconciliation = load_reconciliation(view, *args["schedule"], *args["supplement"])
    financial = load_report(view, reconciliation, *args["obligations"], args["timeline"][1])
    rights = load_rights(*args["rights"], local(config["rights_source_dir"]))
    if (financial["transaction"] != config["timeline_label"] or rights["transaction"] != config["rights_label"]
            or financial["assurance_eligible"] is not False or rights["assurance_eligible"] is not False):
        raise ValueError("dossier label or review status mismatch")

    # Namespace references by the pinned packet and the full reference, not
    # document labels, accessions or offset values alone. Same accession may
    # have distinct source-byte versions. Do not translate intervals.
    evidence, seen = {}, {}
    def register(ref, lane):
        version = args[{"timeline":"timeline", "schedule":"schedule", "rights":"rights"}[lane]][1]
        ref = dict(ref)
        if lane == "schedule":
            # Historical quarantined coordinates, not rechecked originals.
            # Forward only coordinate/hash metadata, not arbitrary annotations.
            regions = []
            for region in ref.pop("region_refs"):
                intervals = region["source_intervals"]
                hashes = region.get("raw_interval_sha256")
                if (not isinstance(intervals, list) or not intervals
                        or any(not isinstance(i, list) or len(i)!=2 or any(type(n) is not int for n in i)
                               or not 0<=i[0]<i[1] for i in intervals)
                        or (hashes is not None and (not isinstance(hashes,list) or len(hashes)!=len(intervals)
                            or any(not re.fullmatch(r"[0-9a-f]{64}",h) for h in hashes)))):
                    raise ValueError("invalid historical interval metadata")
                regions.append({"source_intervals":intervals,"raw_interval_sha256":hashes})
            ref["regions"] = regions
            status = "Pinned historical annotation; source bytes not rechecked"
        elif lane == "rights":
            status = "Reading-aid bytes checked; original hash manifest claim only"
            if not config["show_reading_aid_quotes"]:
                ref.pop("quote", None)
        else:
            status = "Source bytes and span checked; no original text served or rendered"
        record = {**ref, "lane":lane, "packet_sha256":version, "review_status":status,
                  "assurance_eligible":False}
        if lane == "rights":
            record["corpus_commit"] = rights["corpus_commit"]
        identity = json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False)
        if identity not in seen:
            eid = "e"+str(len(evidence)+1)
            seen[identity] = eid
            evidence[eid] = record
        return seen[identity]
    def replace(row, key, lane):
        row[key] = [register(r,lane) for r in row[key]]
    for group in financial["groups"]:
        for event in group["events"]:
            replace(event,"references","timeline")
            comparison = event.get("reconciliation")
            if comparison:
                replace(comparison,"contract_references","schedule")
                replace(comparison,"disclosure_references","timeline")
        arithmetic = group["conditional_arithmetic"]
        if arithmetic:
            arithmetic["cap_reference"] = register(arithmetic["cap_reference"],"timeline")
            replace(arithmetic,"accrual_references","timeline")
    for event in financial["timeline"]:
        replace(event,"references","timeline")
    for row in rights["rights"]:
        replace(row,"references","rights")
    return {"title":title,"status":"review_only","assurance_eligible":False,
            "real_source_access":"disabled_pending_independent_renderer_acceptance",
            "config_sha256":config_sha,"packet_sha256":{key:args[key][1] for key in PACKETS},
            "financial":financial,"rights":rights,"evidence":evidence,
            "coverage":{"status":"partial","assessment":"Question-relative completeness not established",
                        "permitted_negative_states":["not_retrieved","additional_evidence_required","not_established"],
                        "limitation":"Missing or unretrieved evidence is not evidence of absence."},
            "limitations":["One operator-linked dossier, not an independently verified identity or legal interpretation.",
                           "No original source rendering, assurance eligibility, live rights or legal determinations."]}


class DiligenceConsole:
    def __init__(self, store, config, config_sha, credential_ids):
        if not re.fullmatch(r"[0-9a-f]{64}", config_sha):
            raise ValueError("exact dossier digest required")
        ids = frozenset(credential_ids)
        if not ids or any(not re.fullmatch(r"[0-9a-f]{32}", i) for i in ids):
            raise ValueError("explicit credential IDs required")
        self.store, self.config, self.config_sha, self.credentials = store, config, config_sha, ids

    def _access(self, token):
        with self.store._tx() as db:
            c = self.store._auth(db, token, ROLES)
            if c["id"] not in self.credentials:
                raise PermissionError("dossier access denied")
            return {"actor":c["actor"],"role":c["role"]}

    def state(self, token):
        self._access(token)
        try:
            report = load_diligence(self.config, self.config_sha)
        except (OSError, AttributeError) as exc:
            raise ValueError("local dossier dependency unavailable") from exc
        report["identity"] = self._access(token)
        return report
