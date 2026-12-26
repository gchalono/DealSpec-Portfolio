"""Append-only local SQLite storage for the integrated DealSpec workspace.

A revision is an observation of a packet, not proof of execution or termination.
The latest revision is the current projection; older revisions remain queryable.
Document versions and obligation identities are deduplicated across revisions.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock


SCHEMA = """
CREATE TABLE revisions (
    id INTEGER PRIMARY KEY,
    prior_revision INTEGER REFERENCES revisions(id),
    token TEXT NOT NULL UNIQUE,
    content_snapshot_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK(mode IN ('synthetic','real')),
    reason TEXT NOT NULL CHECK(reason IN ('initial','ingest','review')),
    recorded_at TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    reviews_json TEXT NOT NULL,
    report_json TEXT NOT NULL
);
CREATE TABLE document_versions (
    id INTEGER PRIMARY KEY,
    mode TEXT NOT NULL,
    document_id TEXT NOT NULL,
    raw_sha256 TEXT NOT NULL,
    projection_sha256 TEXT NOT NULL,
    metadata_sha256 TEXT NOT NULL,
    raw_bytes BLOB NOT NULL,
    projected_text TEXT NOT NULL,
    document_json TEXT NOT NULL,
    UNIQUE(mode, document_id, raw_sha256, projection_sha256, metadata_sha256)
);
CREATE TABLE revision_documents (
    revision_id INTEGER NOT NULL REFERENCES revisions(id),
    document_id TEXT NOT NULL,
    version_id INTEGER NOT NULL REFERENCES document_versions(id),
    PRIMARY KEY(revision_id, document_id),
    UNIQUE(revision_id, document_id, version_id)
);
CREATE TABLE extracted_facts (
    revision_id INTEGER NOT NULL REFERENCES revisions(id),
    fact_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    state TEXT NOT NULL,
    value_json TEXT NOT NULL,
    fact_json TEXT NOT NULL,
    PRIMARY KEY(revision_id, fact_id)
);
CREATE TABLE evidence_spans (
    revision_id INTEGER NOT NULL,
    fact_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    document_id TEXT NOT NULL,
    document_version_id INTEGER NOT NULL,
    section_id TEXT NOT NULL,
    start_offset INTEGER NOT NULL CHECK(start_offset >= 0),
    end_offset INTEGER NOT NULL CHECK(end_offset > start_offset),
    quote TEXT NOT NULL,
    PRIMARY KEY(revision_id, fact_id, ordinal),
    FOREIGN KEY(revision_id, fact_id) REFERENCES extracted_facts(revision_id, fact_id),
    FOREIGN KEY(revision_id, document_id, document_version_id)
        REFERENCES revision_documents(revision_id, document_id, version_id)
);
CREATE TABLE reviewer_decisions (
    revision_id INTEGER PRIMARY KEY REFERENCES revisions(id),
    fact_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    previous_state TEXT NOT NULL,
    decision_state TEXT NOT NULL,
    actor TEXT NOT NULL,
    FOREIGN KEY(revision_id, fact_id) REFERENCES extracted_facts(revision_id, fact_id)
);
CREATE TABLE findings (
    revision_id INTEGER NOT NULL REFERENCES revisions(id),
    surface TEXT NOT NULL,
    finding_id TEXT NOT NULL,
    finding_json TEXT NOT NULL,
    PRIMARY KEY(revision_id, surface, finding_id)
);
CREATE TABLE rights (
    revision_id INTEGER NOT NULL REFERENCES revisions(id),
    investment_id TEXT NOT NULL,
    right_id TEXT NOT NULL,
    right_json TEXT NOT NULL,
    PRIMARY KEY(revision_id, investment_id, right_id)
);
CREATE TABLE right_events (
    revision_id INTEGER NOT NULL REFERENCES revisions(id),
    investment_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    effective_on TEXT NOT NULL,
    source_recorded_on TEXT NOT NULL,
    event_json TEXT NOT NULL,
    PRIMARY KEY(revision_id, investment_id, event_id)
);
CREATE TABLE obligation_keys (
    mode TEXT NOT NULL,
    investment_id TEXT NOT NULL,
    obligation_id TEXT NOT NULL,
    PRIMARY KEY(mode, investment_id, obligation_id)
);
CREATE TABLE obligation_versions (
    revision_id INTEGER NOT NULL REFERENCES revisions(id),
    mode TEXT NOT NULL,
    investment_id TEXT NOT NULL,
    obligation_id TEXT NOT NULL,
    obligation_json TEXT NOT NULL,
    PRIMARY KEY(revision_id, investment_id, obligation_id),
    FOREIGN KEY(mode, investment_id, obligation_id)
        REFERENCES obligation_keys(mode, investment_id, obligation_id)
);
CREATE INDEX right_events_effective ON right_events(investment_id, effective_on, source_recorded_on);
CREATE INDEX revisions_recorded ON revisions(recorded_at, id);
PRAGMA user_version=1;
"""
FINANCIAL_SCHEMA = """
CREATE TABLE financial_analyses (
    id INTEGER PRIMARY KEY,
    source_revision INTEGER NOT NULL REFERENCES revisions(id),
    source_snapshot_id TEXT NOT NULL,
    packet_fingerprint TEXT NOT NULL,
    implementation_fingerprint TEXT NOT NULL,
    record_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL
)
"""
PROVISIONAL_SCHEDULE_SCHEMA = """
CREATE TABLE provisional_schedule_analyses (
    id INTEGER PRIMARY KEY,
    source_revision INTEGER NOT NULL REFERENCES revisions(id),
    source_snapshot_id TEXT NOT NULL,
    mapping_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL
)
"""


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def document_bytes(source):
    """Recover the original input bytes; never hash a normalized projection."""
    if isinstance(source, str):
        return source.encode("utf-8")
    if not isinstance(source, dict):
        raise ValueError("invalid document envelope")
    if "content" in source and "content_base64" not in source:
        if isinstance(source["content"], str):
            return source["content"].encode("utf-8")
    if "content_base64" in source and "content" not in source:
        if isinstance(source["content_base64"], str):
            return base64.b64decode(source["content_base64"], validate=True)
    raise ValueError("invalid document content")


def json_packet(raw):
    """Use JSON for replay while accommodating direct programmatic binary callers."""
    result = {}
    for document_id, source in raw.items():
        if isinstance(source, dict) and isinstance(source.get("content"), bytes):
            if "content_base64" in source:
                raise ValueError("ambiguous document content")
            source = dict(source)
            binary = source.pop("content")
            source["content_base64"] = base64.b64encode(binary).decode("ascii")
        result[document_id] = source
    return result


@dataclass
class Revision:
    id: int
    mode: str
    raw: dict
    reviews: dict
    report: dict
    recorded_at: str


class Store:
    def __init__(self, path=":memory:"):
        path = str(path)
        if path != ":memory:":
            # New local databases may contain sensitive agreements. Restrict
            # new file permissions but do not silently chmod existing files.
            try:
                fd = os.open(Path(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
        self.conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = RLock()
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA busy_timeout=5000")
        try:
            # Begin before checking the schema, so two process starts cannot
            # race each other to create the tables.
            self.conn.execute("BEGIN IMMEDIATE")
            version = self.conn.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        self.conn.execute(statement)
                for table in ("revisions","document_versions","revision_documents",
                              "extracted_facts","evidence_spans","reviewer_decisions",
                              "findings","rights","right_events","obligation_keys",
                              "obligation_versions"):
                    for action in ("UPDATE","DELETE"):
                        self.conn.execute(f"CREATE TRIGGER {table}_no_{action.lower()} "
                                          f"BEFORE {action} ON {table} "
                                          "BEGIN SELECT RAISE(ABORT,'append-only history'); END")
                version=1
            if version == 1:
                self.conn.execute(FINANCIAL_SCHEMA)
                for action in ("UPDATE","DELETE"):
                    self.conn.execute(f"CREATE TRIGGER financial_analyses_no_{action.lower()} "
                                      f"BEFORE {action} ON financial_analyses "
                                      "BEGIN SELECT RAISE(ABORT,'append-only history'); END")
                self.conn.execute("PRAGMA user_version=2")
                version=2
            if version == 2:
                self.conn.execute(PROVISIONAL_SCHEDULE_SCHEMA)
                for action in ("UPDATE","DELETE"):
                    self.conn.execute(f"CREATE TRIGGER provisional_schedule_analyses_no_{action.lower()} "
                                      f"BEFORE {action} ON provisional_schedule_analyses "
                                      "BEGIN SELECT RAISE(ABORT,'append-only history'); END")
                self.conn.execute("PRAGMA user_version=3")
                version=3
            elif version != 3:
                raise ValueError("unsupported DealSpec storage schema")
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            self.conn.close()
            raise

    def close(self):
        with self.lock:
            self.conn.close()

    @staticmethod
    def _revision(row):
        if row is None:
            return None
        return Revision(row["id"], row["mode"], json.loads(row["raw_json"]),
                        json.loads(row["reviews_json"]), json.loads(row["report_json"]),
                        row["recorded_at"])

    def current(self):
        with self.lock:
            return self._revision(self.conn.execute(
                "SELECT * FROM revisions ORDER BY id DESC LIMIT 1").fetchone())

    def at(self, revision_id):
        with self.lock:
            return self._revision(self.conn.execute(
                "SELECT * FROM revisions WHERE id=?", (revision_id,)).fetchone())

    def known_at(self, recorded_at):
        """System-time view; effective time remains on each source event."""
        if not isinstance(recorded_at,str):
            raise ValueError("known_at requires timezone-aware ISO timestamp")
        date=datetime.fromisoformat(recorded_at)
        if date.utcoffset() is None:
            raise ValueError("known_at requires timezone-aware ISO timestamp")
        recorded_at=date.astimezone(timezone.utc).isoformat(timespec="microseconds")
        with self.lock:
            return self._revision(self.conn.execute(
                "SELECT * FROM revisions WHERE recorded_at<=? "
                "ORDER BY recorded_at DESC,id DESC LIMIT 1", (recorded_at,)).fetchone())

    def history(self):
        with self.lock:
            return [dict(row) for row in self.conn.execute(
                "SELECT id,prior_revision,token,mode,reason,recorded_at "
                "FROM revisions ORDER BY id")]

    def document_version(self, mode, document_id, raw_sha256):
        """(raw_bytes, document) for a stored version, or None. Read-only."""
        with self.lock:
            row = self.conn.execute(
                "SELECT raw_bytes,document_json FROM document_versions WHERE mode=? AND document_id=? "
                "AND raw_sha256=? ORDER BY id DESC LIMIT 1", (mode, document_id, raw_sha256)).fetchone()
        return None if row is None else (bytes(row[0]), json.loads(row[1]))

    def append(self, prior, mode, reason, raw, reviews, report, decision=None):
        """Atomically append an observation; stale concurrent writers fail."""
        raw = json_packet(raw)
        report = json.loads(canonical(report))  # isolate mutable caller values
        recorded_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        content_id = report["snapshot_id"]
        token = uuid.uuid4().hex
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                head = self.conn.execute("SELECT max(id) FROM revisions").fetchone()[0]
                if head != prior:
                    raise ValueError("stale persisted revision; reload")
                # Avoid a backwards system timestamp if the host clock changes.
                if head is not None:
                    last = self.conn.execute(
                        "SELECT recorded_at FROM revisions WHERE id=?", (head,)
                    ).fetchone()[0]
                    recorded_at = max(recorded_at, last)
                revision_id = (head or 0) + 1
                report.update(snapshot_id=token, content_snapshot_id=content_id,
                              storage_mode=mode, revision_recorded_at=recorded_at,
                              revision_id=revision_id)
                self.conn.execute(
                    "INSERT INTO revisions(id,prior_revision,token,content_snapshot_id,mode,"
                    "reason,recorded_at,raw_json,reviews_json,report_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (revision_id, prior, token, content_id, mode, reason, recorded_at, canonical(raw),
                     canonical(reviews), canonical(report)))
                docs = self._documents(revision_id, mode, raw, report)
                self._facts(revision_id, docs, report)
                self._findings(revision_id, report)
                self._portfolio(revision_id, mode, report)
                if decision:
                    self.conn.execute(
                        "INSERT INTO reviewer_decisions VALUES(?,?,?,?,?,?)",
                        (revision_id, decision["fact_id"], decision["fingerprint"],
                         decision["previous_state"], decision["state"], "local_operator_unverified"))
                self.conn.commit()
            except sqlite3.IntegrityError as exc:
                self.conn.rollback()
                raise ValueError("inconsistent persisted report") from exc
            except BaseException:
                self.conn.rollback()
                raise
        return report

    def append_financial_analysis(self, source_revision, source_snapshot_id,
                                  packet_fingerprint, implementation_fingerprint, record):
        """Persist a reviewed finance record against one exact workspace revision."""
        if type(source_revision) is not int or source_revision<1:
            raise ValueError("source revision required")
        if not all(isinstance(x,str) and x for x in
                   (source_snapshot_id,packet_fingerprint,implementation_fingerprint)):
            raise ValueError("source and implementation identities required")
        payload=canonical(record)
        recorded_at=datetime.now(timezone.utc).isoformat(timespec="microseconds")
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                head=self.conn.execute("SELECT id,token FROM revisions ORDER BY id DESC LIMIT 1").fetchone()
                if not head or head["id"]!=source_revision or head["token"]!=source_snapshot_id:
                    raise ValueError("stale persisted source revision; reload")
                prior=self.conn.execute("SELECT recorded_at FROM financial_analyses ORDER BY id DESC LIMIT 1").fetchone()
                if prior:recorded_at=max(recorded_at,prior["recorded_at"])
                cursor=self.conn.execute("INSERT INTO financial_analyses(source_revision,source_snapshot_id,packet_fingerprint,implementation_fingerprint,record_json,recorded_at) VALUES(?,?,?,?,?,?)",
                    (source_revision,source_snapshot_id,packet_fingerprint,implementation_fingerprint,payload,recorded_at))
                self.conn.commit()
                return {"financial_analysis_id":cursor.lastrowid,"recorded_at":recorded_at}
            except BaseException:
                self.conn.rollback()
                raise

    def financial_analysis_ids(self):
        """D02: every stored analysis, oldest first, with its source revision."""
        with self.lock:
            return [{"id":r["id"],"source_revision":r["source_revision"],"recorded_at":r["recorded_at"]}
                    for r in self.conn.execute("SELECT id,source_revision,recorded_at FROM financial_analyses ORDER BY id")]

    def financial_analysis(self, current_revision, implementation_fingerprint, analysis_id=None):
        """Return the latest (or the identified) immutable analysis and explicit current validity."""
        with self.lock:
            row=(self.conn.execute("SELECT * FROM financial_analyses ORDER BY id DESC LIMIT 1").fetchone()
                 if analysis_id is None else
                 self.conn.execute("SELECT * FROM financial_analyses WHERE id=?",(analysis_id,)).fetchone())
            if not row:return None
            record=json.loads(row["record_json"])
            current=bool(current_revision and row["source_revision"]==current_revision.id and
                         row["source_snapshot_id"]==current_revision.report["snapshot_id"] and
                         row["implementation_fingerprint"]==implementation_fingerprint)
            reason=(None if current else
                    "implementation_changed" if row["implementation_fingerprint"]!=implementation_fingerprint else
                    "source_or_review_revision_changed")
            return {"id":row["id"],"source_revision":row["source_revision"],
                    "snapshot_id":row["source_snapshot_id"],"packet_fingerprint":row["packet_fingerprint"],
                    "implementation_fingerprint":row["implementation_fingerprint"],
                    "recorded_at":row["recorded_at"],"current":current,
                    "invalidity_reason":reason,**record}

    def append_provisional_schedule(self, source_revision, source_snapshot_id, mapping, result):
        recorded_at=datetime.now(timezone.utc).isoformat(timespec="microseconds")
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                head=self.conn.execute("SELECT id,token FROM revisions ORDER BY id DESC LIMIT 1").fetchone()
                if not head or head["id"]!=source_revision or head["token"]!=source_snapshot_id:
                    raise ValueError("stale workspace revision; reload before saving this calculation")
                cursor=self.conn.execute("INSERT INTO provisional_schedule_analyses(source_revision,source_snapshot_id,mapping_json,result_json,recorded_at) VALUES(?,?,?,?,?)",
                    (source_revision,source_snapshot_id,canonical(mapping),canonical(result),recorded_at))
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise
        return {"id":cursor.lastrowid,"source_revision":source_revision,
                "source_snapshot_id":source_snapshot_id,"mapping":json.loads(canonical(mapping)),
                "result":json.loads(canonical(result)),"recorded_at":recorded_at,"current":True}

    def provisional_schedule_analysis(self, analysis_id=None):
        with self.lock:
            row=(self.conn.execute("SELECT * FROM provisional_schedule_analyses ORDER BY id DESC LIMIT 1").fetchone()
                 if analysis_id is None else
                 self.conn.execute("SELECT * FROM provisional_schedule_analyses WHERE id=?",(analysis_id,)).fetchone())
            latest=self.conn.execute("SELECT id FROM provisional_schedule_analyses ORDER BY id DESC LIMIT 1").fetchone()
            head=self.conn.execute("SELECT id,token FROM revisions ORDER BY id DESC LIMIT 1").fetchone()
            if not row:return None
            source_current=bool(head and head["id"]==row["source_revision"] and head["token"]==row["source_snapshot_id"])
            analysis_current=bool(latest and latest["id"]==row["id"])
            current=source_current and analysis_current
            reason=(None if current else
                    "source revision changed" if not source_current else
                    "superseded by a newer provisional schedule analysis")
            return {"id":row["id"],"source_revision":row["source_revision"],
                    "source_snapshot_id":row["source_snapshot_id"],"mapping":json.loads(row["mapping_json"]),
                    "result":json.loads(row["result_json"]),"recorded_at":row["recorded_at"],
                    "current":current,"invalidity_reason":reason}

    def _documents(self, revision, mode, raw, report):
        docs = {}
        for document in report.get("documents", []):
            doc_id = document["id"]
            if doc_id in docs or doc_id not in raw:
                raise ValueError("invalid or duplicate document ID")
            original = document_bytes(raw[doc_id])
            text = document["text"]
            if (sha(original) != document["raw_sha256"]
                    or sha(text.encode("utf-8")) != document["projection_sha256"]):
                raise ValueError("document version hash mismatch")
            section_ids=set()
            for section in document["sections"]:
                start,end=section["start"],section["end"]
                if (section["id"] in section_ids or type(start) is not int or type(end) is not int
                        or not 0<=start<=end<=len(text) or text[start:end]!=section["text"]):
                    raise ValueError("invalid projected document section")
                section_ids.add(section["id"])
            serialized = canonical(document)
            metadata_sha = sha(serialized.encode("utf-8"))
            identity = (mode, doc_id, document["raw_sha256"],
                        document["projection_sha256"], metadata_sha)
            self.conn.execute(
                "INSERT INTO document_versions(mode,document_id,raw_sha256,projection_sha256,"
                "metadata_sha256,raw_bytes,projected_text,document_json) VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(mode,document_id,raw_sha256,projection_sha256,metadata_sha256) "
                "DO NOTHING", (*identity, original, text, serialized))
            version = self.conn.execute(
                "SELECT id FROM document_versions WHERE mode=? AND document_id=? "
                "AND raw_sha256=? AND projection_sha256=? AND metadata_sha256=?", identity
            ).fetchone()[0]
            self.conn.execute("INSERT INTO revision_documents VALUES(?,?,?)",
                              (revision, doc_id, version))
            docs[doc_id] = (document, version)
        if docs.keys() != raw.keys():
            raise ValueError("packet documents missing from report")
        return docs

    def _facts(self, revision, docs, report):
        from .resolution import all_evidence
        scoped=[]
        for mention in report.get("scoped_facts",[]):
            all_spans=all_evidence(mention)
            scoped.append({**mention,"fingerprint":mention["id"],"value":mention["identity"]["amount"],"evidence":all_spans})
        for mention in report.get("resolution",{}).get("mentions",[]):
            all_spans=all_evidence(mention)
            scoped.append({**mention,"id":"resolved:"+mention["resolved_fingerprint"],"fingerprint":mention["resolved_fingerprint"],"value":mention["identity"]["amount"],"evidence":all_spans})
        for fact in report.get("facts", [])+scoped:
            self.conn.execute("INSERT INTO extracted_facts VALUES(?,?,?,?,?,?)",
                              (revision, fact["id"], fact["fingerprint"], fact["state"],
                               canonical(fact.get("value")), canonical(fact)))
            for ordinal, span in enumerate(fact.get("evidence", [])):
                doc_id = span["document_id"]
                if doc_id not in docs:
                    raise ValueError("unbound document evidence")
                document, version = docs[doc_id]
                start, end = span["start"], span["end"]
                section = next((s for s in document["sections"]
                                if s["id"] == span["section_id"]), None)
                if (type(start) is not int or type(end) is not int or not section
                        or not 0 <= section["start"] <= start < end <= section["end"]
                        or end > len(document["text"])
                        or document["text"][start:end] != span["quote"]
                        or span["raw_sha256"] != document["raw_sha256"]
                        or ("projection_sha256" in span and span["projection_sha256"] != document["projection_sha256"])):
                    raise ValueError("invalid evidence span for document version")
                self.conn.execute("INSERT INTO evidence_spans VALUES(?,?,?,?,?,?,?,?,?)",
                                  (revision, fact["id"], ordinal, doc_id, version,
                                   span["section_id"], start, end, span["quote"]))

    def _findings(self, revision, report):
        risk = report.get("risk") or {}
        portfolio = report.get("portfolio") or {}
        for surface, rows, key in (
                ("check", report.get("checks", []), "id"),
                ("risk", risk.get("checks", []), "check_id"),
                ("portfolio", portfolio.get("exceptions", []), "exception_id")):
            for finding in rows:
                finding_id = finding[key]
                if surface == "portfolio":
                    finding_id = canonical([finding["investment_id"], finding_id])
                self.conn.execute("INSERT INTO findings VALUES(?,?,?,?)",
                                  (revision, surface, finding_id, canonical(finding)))

    def _portfolio(self, revision, mode, report):
        portfolio = report.get("portfolio") or {}
        for right in portfolio.get("rights", []):
            self.conn.execute("INSERT INTO rights VALUES(?,?,?,?)",
                              (revision, right["investment_id"], right["right_id"], canonical(right)))
        for event in portfolio.get("source_events", []):
            self.conn.execute("INSERT INTO right_events VALUES(?,?,?,?,?,?)",
                              (revision, event["investment_id"], event["id"], event["effective_on"],
                               event["recorded_on"], canonical(event)))
        for obligation in portfolio.get("obligations", []):
            key = (mode, obligation["investment_id"], obligation["obligation_id"])
            self.conn.execute("INSERT INTO obligation_keys VALUES(?,?,?) "
                              "ON CONFLICT(mode,investment_id,obligation_id) DO NOTHING", key)
            self.conn.execute("INSERT INTO obligation_versions VALUES(?,?,?,?,?)",
                              (revision, *key, canonical(obligation)))
