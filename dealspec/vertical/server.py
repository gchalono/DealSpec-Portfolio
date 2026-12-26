"""Local-only HTTP interface for the existing DealSpec frontend. No network clients."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from threading import RLock
from urllib.parse import urlparse,parse_qs
import argparse,json,hashlib,copy
from datetime import datetime,timezone
from http.cookies import SimpleCookie
import os,secrets,re,time
from threading import local
from .pipeline import snapshot,sample,scenario,ECONOMICS_MODEL
from .storage import Store, canonical, json_packet, document_bytes


class DealSpecHTTPServer(ThreadingHTTPServer):
    """Local listener sized for the application's bursty browser/API clients."""
    request_queue_size = 32

def _fact_reviews(reviews):
    """Fact reviews only: operator corrections stay outside the financial packet."""
    return {k:v for k,v in (reviews or {}).items() if k!="__correction_history__"}


def _issuance_projection_exemptions(head, report, scope, reviewed_terms, dependencies):
    """Permit unrelated unavailable projections without weakening term checks.

    Exemptions are server-derived only for issuance-only requests. A document
    is not exempt if it supplies a selected term role, is cited by a selected
    fact/dependency, names the selected financing event or class, or contains
    amendment/transaction language. Existing normalization still checks
    source support, scope, competing occurrences, and role-specific coverage.
    """
    from .coverage import KEYS_BY_ROLE
    if not isinstance(reviewed_terms,dict) or not isinstance(dependencies,dict):return set()
    selected_ids={v for v in reviewed_terms.values() if isinstance(v,str)}
    selected_docs={m.get("identity",{}).get("document_id") for m in report.get("resolution",{}).get("mentions",[])
                   if isinstance(m,dict) and m.get("id") in selected_ids}
    cited_docs=set()
    for refs in dependencies.values():
        if isinstance(refs,list):cited_docs.update(r.get("document_id") for r in refs if isinstance(r,dict))
    terms=set(reviewed_terms)
    if not terms or not terms<={"price","shares","cash"}:return set()
    indicators=[scope.financing_event.casefold()] if isinstance(scope.financing_event,str) and scope.financing_event.strip() else []
    exemptions=set()
    transaction_words=("amend", "restat", "supplement", "purchase agreement", "purchase price per share",
                       "aggregate purchase price", "aggregate consideration", "price per share",
                       "financing event", "closing statement", "consideration payable", "issued shares",
                       "shares are purchased", "series-")
    for doc in report.get("documents",[]):
        if not isinstance(doc,dict) or doc.get("projection_state")=="available":continue
        doc_id=doc.get("id")
        if not isinstance(doc_id,str) or doc_id in selected_docs or doc_id in cited_docs:continue
        role=doc.get("role")
        if any(k in KEYS_BY_ROLE.get(role,()) for k in terms):continue
        try:raw=document_bytes(head.raw[doc_id]).decode("utf-8-sig",errors="ignore").casefold()
        except (KeyError,TypeError,ValueError):continue
        if any(token in raw for token in indicators) or any(token in raw for token in transaction_words):continue
        exemptions.add(doc_id)
    return exemptions


def _safe_financing_validation_error(error):
    """Return bounded operator guidance without echoing source or internals."""
    reason=str(error)
    if reason=="stale snapshot":
        return "This packet changed after review. Reload the packet and reselect the source evidence before calculating."
    if reason=="packet source or material dependency unresolved":
        return "Required source evidence is missing or unsupported. Inspect the selected terms and their source excerpts; unresolved evidence cannot be calculated."
    if reason=="invalid explicit preference assumptions":
        return "The conditional valuation and waterfall model is incomplete. This release supports issuance-only analysis; the waterfall workflow is unavailable."
    if reason in {"complete financing review request required","explicit scope required","reviewed financing term mapping required"}:
        return "Complete the reviewer, scope, selected term, and review fields before calculating."
    if reason in {"reviewer required","reviewed reviewer name required"}:
        return "Enter the reviewing operator name before calculating."
    if reason in {"explicit operative, condition and exception review required","review_attestation required"}:
        return "Confirm that operative status, conditions, and exceptions were reviewed."
    if "scope" in reason or "financial event" in reason or "security class" in reason:
        return "The selected evidence does not establish the requested financing event and class. Correct the scope from source evidence or leave the conclusion unresolved."
    if "capitalization" in reason or "preference" in reason or "model" in reason:
        return "The requested model inputs could not be validated. Review the supported source evidence and assumptions; this release does not offer self-service waterfall analysis."
    return "The requested analysis could not be completed. Review source warnings and selected evidence, then retry or leave the conclusion unresolved."


def _norm_name(value):
    return " ".join(str(value).split()).casefold() if isinstance(value,str) else None


def _authenticated_identities(value):
    """Validate the transport-supplied identity outcome; never secrets."""
    if value is None:
        return {}
    if not isinstance(value,dict) or not set(value)<={"operative","model"}:
        raise ValueError("authenticated identities must map operative/model roles")
    out={}
    for role,entry in value.items():
        if (not isinstance(entry,dict) or set(entry)!={"actor","credential_id","method"} or
                not all(isinstance(entry[k],str) and entry[k].strip() for k in entry)):
            raise ValueError("authenticated identity requires actor, credential_id and method")
        out[role]={k:entry[k].strip() for k in entry}
    return out


def reviewer_independence(operative_reviewer,model_reviewer,identities):
    """AI-02 policy: verified independence needs two distinct authenticated
    identities bound to the declared reviewers. Distinct names alone, or a
    single reviewer, keep the analysis but withhold independence."""
    op,mo=_norm_name(operative_reviewer),_norm_name(model_reviewer)
    def bound(role,name):
        entry=identities.get(role)
        return entry if entry and _norm_name(entry["actor"])==name else None
    a,b=bound("operative",op),bound("model",mo)
    record={"operative_term_reviewer":operative_reviewer.strip(),"model_reviewer":model_reviewer.strip()}
    if op==mo:
        status,state,basis="withheld","single_reviewer","one reviewer approved both the operative term and the reviewed model"
    elif a and b and a["credential_id"]!=b["credential_id"]:
        status,state,basis="verified","independent_authenticated_reviewers",("two distinct authenticated reviewer identities ("
            +a["method"]+", "+b["method"]+") approved the operative term and the reviewed model")
    elif identities.get("operative") or identities.get("model"):
        status,state,basis="withheld","authentication_incomplete_or_mismatched",(
            "an authenticated identity is missing, shares a credential, or does not match the declared reviewer")
    else:
        status,state,basis="withheld","declared_distinct_unauthenticated",(
            "distinct reviewer names were declared but not authenticated; names alone do not establish independence")
    record.update(status=state,identity_verification=("authenticated" if status=="verified" else
                  "partially_authenticated" if (a or b) else "asserted_unauthenticated"))
    if a:record["operative_identity"]=a
    if b:record["model_identity"]=b
    return {"status":status,"basis":basis,"record":record}



class Workspace:
    """One local workspace with immutable persisted observations."""
    def __init__(self, db_path=":memory:"):
        self.lock=RLock()
        self.store=Store(db_path)
        if self.store.current() is None:
            raw=json.loads(canonical(sample()))
            try:self.store.append(None,"synthetic","initial",raw,{},snapshot(raw))
            except ValueError:
                # A second process may have initialized this same file.
                if self.store.current() is None:raise
        self._ensure_current_policy()

    @staticmethod
    def _policy_current(head):
        if head.mode=="synthetic":
            return head.report.get("economics_model")==ECONOMICS_MODEL
        from .extraction import REAL_EXTRACTION_POLICY
        return head.report.get("extraction_policy")==REAL_EXTRACTION_POLICY

    def _ensure_current_policy(self):
        """Append a recalculated head without rewriting historical observations."""
        with self.lock:
            head=self.store.current()
            if not self._policy_current(head):
                try:
                    self.ingest({"documents":head.raw,"mode":head.mode,
                                 "snapshot_id":head.report["snapshot_id"],"reprocess":True})
                except ValueError:
                    # A second process may have upgraded this same workspace.
                    if not self._policy_current(self.store.current()):raise

    def close(self):
        with self.lock:self.store.close()

    @staticmethod
    def _financial_implementation():
        # AI-01 / RC-3: every Python module of the package can decide a
        # financial conclusion (directly or through imports), so the
        # invalidation fingerprint covers all of them rather than an
        # allow-list that silently misses new or forgotten modules.
        package=Path(__file__).resolve().parents[1]
        return hashlib.sha256(json.dumps({str(path.relative_to(package)):hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(package.rglob("*.py")) if "__pycache__" not in path.parts},
            sort_keys=True,separators=(",",":")).encode()).hexdigest()

    def financing_analysis_report(self, analysis_id=None):
        """Latest (or identified) stored analysis with verified current validity.

        D01: a record that claims to be current is replayed from its persisted
        request; if the replay does not reproduce the stored result exactly
        (for example the stored row was edited) it is reported as not current."""
        with self.lock:
            head=self.store.current()
            record=self.store.financial_analysis(head,self._financial_implementation(),analysis_id)
            if record and record["current"]:
                if "request" not in record:
                    record.update(current=False,invalidity_reason="stored_record_not_replayable")
                else:
                    try:
                        replayed=self.financing_analysis(copy.deepcopy(record["request"]),_persist=False,
                                                         authenticated_identities=record.get("authenticated_identities"))
                    except ValueError as exc:
                        replayed={"status":"rejected","reason":str(exc)}
                    if canonical(replayed)!=canonical(record["analysis"]):
                        record.update(current=False,invalidity_reason="stored_record_not_reproduced_by_replay")
            return record

    def financing_analysis_history(self):
        return self.store.financial_analysis_ids()

    def save_provisional_schedule_analysis(self, mapping):
        from .provisional_schedule import analyze_provisional_schedule
        if not isinstance(mapping,dict):raise ValueError("provisional schedule mapping required")
        with self.lock:
            head=self.store.current()
            if head.mode!="real":raise ValueError("literal document ingestion mode required")
            if mapping.get("snapshot_id")!=head.report.get("snapshot_id"):
                raise ValueError("stale document snapshot")
            result=analyze_provisional_schedule(head.report,mapping)
            return self.store.append_provisional_schedule(head.id,head.report["snapshot_id"],mapping,result)

    def provisional_schedule_analysis(self, analysis_id=None):
        with self.lock:return self.store.provisional_schedule_analysis(analysis_id)

    def original_candidate_evidence(self,candidate_id,group="evidence",index=0):
        if group not in {"evidence","header_evidence","provision_evidence","qualifier_evidence"} or type(index) is not int or index<0:
            raise ValueError("candidate evidence reference required")
        with self.lock:
            head=self.store.current();report=head.report
            candidate=next((c for c in report.get("review_only_candidates",[]) if c.get("candidate_id")==candidate_id),None)
            if not candidate:raise ValueError("review candidate not found in current packet")
            refs=candidate.get(group) or []
            if group=="qualifier_evidence" and isinstance(refs,dict):refs=[r for values in refs.values() for r in values]
            if not isinstance(refs,list) or index>=len(refs):raise ValueError("candidate evidence reference unavailable")
            ref=refs[index];doc=next((d for d in report["documents"] if d.get("id")==candidate.get("document_id")),None)
            if not doc or ref.get("raw_sha256")!=doc.get("raw_sha256") or ref.get("projection_sha256")!=doc.get("review_projection",{}).get("projection_sha256"):
                raise ValueError("candidate evidence hashes do not match the current source")
            raw=document_bytes(head.raw[doc["id"]]).decode("utf-8")
            spans=[]
            for interval in ref.get("source_intervals") or []:
                start,end=interval.get("start"),interval.get("end")
                if type(start) is not int or type(end) is not int or not 0<=start<end<=len(raw):
                    raise ValueError("parser-derived original interval unavailable")
                left,right=max(0,start-160),min(len(raw),end+160)
                spans.append({"start":start,"end":end,"quote":raw[start:end],"context_start":left,"context_end":right,"context":raw[left:right]})
            if not spans:raise ValueError("candidate has no mapped original-source interval")
            return {"candidate_id":candidate_id,"document_id":doc["id"],"raw_sha256":doc["raw_sha256"],
                    "projection_sha256":ref.get("projection_sha256"),"projection_quote":ref.get("quote"),
                    "projection_start":ref.get("start"),"projection_end":ref.get("end"),"source_intervals":spans,
                    "label":"Original source excerpt; exact parser-mapped text runs only. Rendered table position is not established."}

    def source_evidence_options(self,body):
        """Find exact operator-entered text in current parser projections.

        Coordinates and source intervals are server-derived from the current
        projection map. The caller supplies only a literal search phrase; no
        source location, quote, or interval from the request is trusted.
        """
        if (not isinstance(body,dict) or set(body)!={"snapshot_id","query"} or
                not isinstance(body.get("snapshot_id"),str) or
                not isinstance(body.get("query"),str) or
                not 2<=len(body["query"])<=200 or not body["query"].strip()):
            raise ValueError("snapshot and bounded exact source text required")
        import re
        with self.lock:
            head=self.store.current();report=head.report
            if body["snapshot_id"]!=report.get("snapshot_id"):
                raise ValueError("stale document snapshot")
            matches=[];truncated=False
            for doc in report.get("documents",[]):
                projection=doc.get("review_projection") or {}
                text=projection.get("text")
                runs=(projection.get("source_location") or {}).get("runs") or []
                if not isinstance(text,str) or not isinstance(runs,list):continue
                for found in re.finditer(re.escape(body["query"]),text,re.I):
                    start,end=found.span()
                    intervals=[{"start":run["source_start"],"end":run["source_end"],
                                "projection_start":run["projection_start"],
                                "projection_end":run["projection_end"]}
                               for run in runs if run.get("projection_start",end)<end and
                               start<run.get("projection_end",start)]
                    if not intervals:continue
                    ref={"document_id":doc["id"],"section_id":"review-only-source-search",
                         "start":start,"end":end,"quote":text[start:end],
                         "raw_sha256":doc["raw_sha256"],
                         "projection_sha256":projection.get("projection_sha256"),
                         "source_intervals":intervals,
                         "source_offset_unit":"decoded Unicode code points in original bytes",
                         "projection_offset_unit":"normalized Unicode code points"}
                    # Reuse the financial adapter's strict round-trip validator.
                    from .provisional_schedule import _ref
                    _ref(doc,projection,ref)
                    context_start=max(0,start-100);context_end=min(len(text),end+100)
                    matches.append({"reference":ref,"context":text[context_start:context_end]})
                    if len(matches)>=50:
                        truncated=found.end()<len(text) or doc is not report["documents"][-1]
                        break
                if len(matches)>=50:break
            return {"snapshot_id":report["snapshot_id"],"query":body["query"],
                    "matches":matches,"truncated":truncated}

    def operative_term_preview(self,body):
        from .domain_bridge import EvidencePacket,SourceRecord
        from .operative_terms import resolve
        if (not isinstance(body,dict) or not {"snapshot_id","term","scope","as_of"}<=set(body)<=
                {"snapshot_id","term","scope","as_of","capitalization_review"}):
            raise ValueError("operative-term preview query required")
        with self.lock:
            head=self.store.current();report=head.report
            if body["snapshot_id"]!=report["snapshot_id"]:raise ValueError("stale snapshot")
            if head.mode!="real":raise ValueError("literal document ingestion mode required")
            registry={}
            for d in report["documents"]:
                registry[d["id"]]=SourceRecord(document_version=report["snapshot_id"],
                    raw_sha256=d["raw_sha256"],authenticity="source_provided_unverified",
                    authority="local operator uploaded source; authenticity not independently established",
                    role=d["role"],format=d["format"])
            if ("capitalization_review" in body and
                    (body["capitalization_review"].get("financial_scope") or {}).get("company", "").casefold() !=
                    str(body["scope"].get("company", (body["capitalization_review"].get("financial_scope") or {}).get("company", ""))).casefold()):
                raise ValueError("capitalization review is not bound to this issuer")
            packet=EvidencePacket(head.raw,registry,reviews=_fact_reviews(head.reviews),snapshot_id=report["snapshot_id"],
                reviewed_positions=[body["capitalization_review"]] if "capitalization_review" in body else None)
            if packet.review_refusals:raise ValueError("capitalization review refused: "+"; ".join(packet.review_refusals))
            result=resolve(packet.term_documents,body["term"],as_of=body["as_of"],scope=body["scope"])
            return {"snapshot_id":report["snapshot_id"],"packet_fingerprint":packet.fingerprint,
                    "source_ready":packet.source_ready,"result":result}

    def transaction_proposal(self,body):
        """Propose the canonical analysis inputs from the current packet's evidence.

        Read-only: nothing is stored and nothing is a determination. The operator
        reviews the proposal, supplies the listed operator inputs and submits it
        to /api/financing-analysis, which re-binds every input to its evidence."""
        from .domain_bridge import EvidencePacket,SourceRecord
        from .transaction_proposal import propose_transaction
        if not isinstance(body,dict) or not {"snapshot_id","as_of","known_at"}<=set(body)<={"snapshot_id","as_of","known_at","scope","capitalization_review"}:
            raise ValueError("transaction proposal query required")
        if "capitalization_review" in body and not isinstance(body["capitalization_review"],dict):
            raise ValueError("capitalization_review must be an object")
        if "scope" in body and not isinstance(body["scope"],dict):raise ValueError("scope must be an object")
        with self.lock:
            head=self.store.current();report=head.report
            if body["snapshot_id"]!=report["snapshot_id"]:raise ValueError("stale snapshot")
            if head.mode!="real":raise ValueError("literal document ingestion mode required")
            if ("capitalization_review" in body and
                    body["capitalization_review"].get("financial_scope") != body.get("scope")):
                raise ValueError("capitalization review is not bound to the proposal scope")
            registry={d["id"]:SourceRecord(document_version=report["snapshot_id"],
                    raw_sha256=d["raw_sha256"],authenticity="source_provided_unverified",
                    authority="local operator uploaded source; authenticity not independently established",
                    role=d["role"],format=d["format"]) for d in report["documents"]}
            packet=EvidencePacket(head.raw,registry,reviews=_fact_reviews(head.reviews),snapshot_id=report["snapshot_id"],
                                  reviewed_positions=[body["capitalization_review"]] if "capitalization_review" in body else None)
            proposal=propose_transaction(packet,as_of=body["as_of"],known_at=body["known_at"],scope=body.get("scope"),report=report)
            return {"snapshot_id":report["snapshot_id"],"packet_fingerprint":packet.fingerprint,
                    "source_ready":packet.source_ready,"proposal":proposal}

    def current(self):
        with self.lock:
            self._ensure_current_policy()
            head=self.store.current()
            return self._annotated(head)

    @staticmethod
    def _raw_text(head):
        raw={}
        for document in head.report.get("documents") or []:
            if document.get("format")!="html":continue
            try:raw[document["id"]]=document_bytes(head.raw[document["id"]]).decode("utf-8-sig")
            except (KeyError,ValueError,TypeError,UnicodeDecodeError):continue
        return raw

    def _annotated(self, head):
        """Read-time document titles, investors and citations.

        The stored report, its snapshot and every evidence object are unchanged;
        a failure here leaves the report exactly as stored.
        """
        if head.mode!="real":return head.report
        from .document_library import annotate_report
        try:return annotate_report(head.report,self._raw_text(head))
        except Exception:return head.report

    def document_library(self):
        from .document_library import library
        with self.lock:
            head=self.store.current()
            if head.mode!="real":raise ValueError("document library requires ingested documents")
            return library(head.report,self._raw_text(head))

    def document_view(self, document_id, raw_sha256=None):
        """Current version, or one stored earlier version selected by raw_sha256.

        A historical request is answered only from this workspace's append-only
        store and is never redirected to the current text.
        """
        from .document_library import document_view
        with self.lock:
            head=self.store.current()
            if head.mode!="real":raise ValueError("document library requires ingested documents")
            current=next((d for d in head.report.get("documents") or [] if d.get("id")==document_id),None)
            if raw_sha256 is None or (current is not None and current.get("raw_sha256")==raw_sha256):
                return document_view(head.report,self._raw_text(head),document_id)
            stored=self.store.document_version(head.mode,document_id,raw_sha256)
            if stored is None:raise ValueError("document version not in this workspace")
            raw_bytes,document=stored
            try:raw=raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:raise ValueError("document version not viewable")
            return document_view(head.report,{},document_id,historical=(document,raw))

    def legal_rights(self, round_id=None):
        """Read-only structured rights analysis of the documents in effect as of a round (default latest; review-only)."""
        from .legal_api import analysis_for
        return analysis_for(self.current(), round_id)

    def legal_consent(self, investor=None, round_id=None):
        from .legal_api import consent_payload
        return consent_payload(self.legal_rights(round_id), investor)

    def legal_compare(self, investors, round_id=None):
        from .legal_compare import compare_investors
        return compare_investors(self.legal_rights(round_id), investors)

    def rights_history(self):
        from .legal_api import history_payload
        return history_payload(self.current())

    def ai_legal_analysis(self):
        """Cached provisional AI analysis, served only if generated from exactly the current documents."""
        from .legal_ai import cached_analysis
        return cached_analysis(self.current())

    def ask_suggestions(self):
        from .legal_ai import suggested_questions
        return suggested_questions(self.current())

    def ask(self, body, public_demo=False):
        """Ask DealSpec: cached/live AI answer from the documents, else the rule-based answer."""
        from . import legal_ai
        from .legal_qa import workspace_answer
        live = legal_ai.live_enabled(public_demo)
        return workspace_answer(self.current(), body, lambda report, q: legal_ai.ask(report, q, live=live))

    def render_original_document(self, body):
        """Explicitly render one exact authorized HTML upload into review evidence."""
        if not isinstance(body, dict) or set(body) != {"snapshot_id", "document_id"}:
            raise ValueError("snapshot and document identity required")
        with self.lock:
            head = self.store.current()
            if body["snapshot_id"] != head.report["snapshot_id"]:
                raise ValueError("stale snapshot")
            if head.mode != "real":
                raise ValueError("literal document ingestion mode required")
            docs = [d for d in head.report.get("documents", [])
                    if d.get("id") == body["document_id"]]
            if len(docs) != 1 or docs[0].get("format") != "html":
                raise ValueError("one uploaded HTML document required")
            if docs[0].get("renderer_review_projection") is not None:
                return head.report
            from .storage import document_bytes
            from .render_deployment import validate_source_authorization
            from .projection_bridge import render_original_html_into_report
            raw = document_bytes(head.raw[body["document_id"]])
            try:
                authorization = validate_source_authorization(docs[0]["raw_sha256"])
            except (OSError, RuntimeError, ValueError):
                return {"status": "unavailable",
                        "reason": "No valid exact-source renderer authorization is configured.",
                        "snapshot_id": head.report["snapshot_id"]}
            identity = {
                "candidate_commit": authorization["renderer_candidate_commit"],
                "qualification_evidence_sha256": authorization["qualification_evidence_sha256"],
                "runtime_manifest_sha256": authorization["runtime_manifest_sha256"],
            }
            try:
                result = render_original_html_into_report(
                    head.report, body["document_id"], raw, identity)
            except (KeyError, OSError, RuntimeError, TypeError, ValueError):
                return {"status": "unavailable",
                        "reason": "Authorized isolated rendering or evidence binding failed.",
                        "snapshot_id": head.report["snapshot_id"]}
            if not isinstance(result, dict) or result.get("status") != "review_only":
                reason = result.get("reason", "Renderer response was malformed") if isinstance(result, dict) else "Renderer response was malformed"
                return {"status": "unavailable", "reason": reason,
                        "snapshot_id": head.report["snapshot_id"]}
            try:
                result_report=self._attach_renderer_candidate_joins(result["report"],body["document_id"])
            except (KeyError, TypeError, ValueError):
                return {"status": "unavailable",
                        "reason": "Renderer candidate evidence binding failed.",
                        "snapshot_id": head.report["snapshot_id"]}
            return self.store.append(head.id, head.mode, "ingest",
                                     head.raw, head.reviews, result_report)

    @staticmethod
    def _attach_renderer_candidate_joins(report, document_id):
        """Add derived, review-only cell joins to the renderer review surface."""
        from .projection_bridge import bind_table_candidate_to_renderer
        documents=[d for d in report.get("documents",[]) if isinstance(d,dict) and d.get("id")==document_id]
        if len(documents)!=1:
            raise ValueError("renderer projection document identity changed")
        document=documents[0]
        extraction=document.get("review_projection")
        renderer=document.get("renderer_review_projection")
        result=copy.deepcopy(report)
        for candidate in result.get("review_only_candidates",[]):
            if not isinstance(candidate,dict) or candidate.get("document_id")!=document_id:
                continue
            try:
                candidate["renderer_cell_evidence"]=bind_table_candidate_to_renderer(
                    candidate,extraction,renderer,cell_role="value")
                candidate["renderer_cell_binding_status"]="review_only_bound"
                candidate.pop("renderer_cell_binding_reason",None)
            except (TypeError,ValueError) as error:
                candidate.pop("renderer_cell_evidence",None)
                candidate["renderer_cell_binding_status"]="review_only_unresolved"
                candidate["renderer_cell_binding_reason"]=str(error)
        return result

    @staticmethod
    def _calculate(mode,raw,reviews=None):
        if mode=="synthetic":
            if not all(isinstance(v,str) for v in raw.values()):
                raise ValueError("synthetic documents require text")
            return snapshot(raw,reviews)
        if mode=="real":
            from .extraction import real_packet
            history=(reviews or {}).get("__correction_history__",[])
            report=real_packet(raw,reviews={k:v for k,v in (reviews or {}).items() if k!="__correction_history__"})
            if history:
                report["corrections"]=copy.deepcopy(history)
                report["snapshot_id"]=hashlib.sha256(canonical({"base":report["snapshot_id"],"corrections":history}).encode()).hexdigest()
            return report
        raise ValueError("unknown workspace mode")

    def ingest(self,body):
        if (not isinstance(body,dict) or "documents" not in body
                or set(body)-{"documents","mode","reprocess","snapshot_id"}
                or not isinstance(body["documents"],dict)):
            raise ValueError("documents object required")
        mode=body.get("mode","synthetic")
        if mode not in ("synthetic","real") or type(body.get("reprocess",False)) is not bool:
            raise ValueError("invalid ingestion mode")
        with self.lock:
            head=self.store.current()
            if "snapshot_id" in body and body["snapshot_id"]!=head.report["snapshot_id"]:
                raise ValueError("stale snapshot; reload")
            raw=json.loads(canonical(json_packet(body["documents"])))
            if mode==head.mode and self._policy_current(head) and canonical(raw)==canonical(head.raw) and not body.get("reprocess"):
                return head.report
            report=self._calculate(mode,raw)
            # Carry review only if exact current evidence fingerprint still
            # matches. Mode switches and changed evidence never inherit review.
            # AI-10: a review is also bound to the other statements of the same
            # term it was made against; a new or changed document stating the
            # term (in any role) resets it so the conflict is reviewed afresh.
            reviews={}
            if mode==head.mode and self._policy_current(head):
                if head.reviews.get("__correction_history__"):
                    reviews["__correction_history__"]=copy.deepcopy(head.reviews["__correction_history__"])
                from .extraction import key_bearing_documents
                for fact in report["facts"]:
                    prior=head.reviews.get(fact["id"])
                    key=fact["id"].rsplit(":",1)[-1]
                    if (prior and prior["fingerprint"]==fact["fingerprint"] and fact["state"]=="extracted" and
                            (mode!="real" or key_bearing_documents(report["documents"],key)==
                             key_bearing_documents(head.report["documents"],key))):
                        reviews[fact["id"]]=prior
            if reviews:report=self._calculate(mode,raw,reviews)
            prior_report={k:v for k,v in head.report.items() if k not in
                          {"content_snapshot_id","storage_mode","revision_recorded_at","revision_id"}}
            prior_report["snapshot_id"]=head.report["content_snapshot_id"]
            if (mode==head.mode and canonical(raw)==canonical(head.raw) and reviews==head.reviews
                    and canonical(report)==canonical(prior_report)):
                return head.report
            return self.store.append(head.id,mode,"ingest",raw,reviews,report)

    def review(self,body):
        if set(body)!={"fact_id","state","snapshot_id"} or body["state"] not in ("verified","disputed","extracted"):
            raise ValueError("invalid review")
        with self.lock:
            self._ensure_current_policy()
            head=self.store.current();current=head.report
            if body["snapshot_id"]!=current["snapshot_id"]:raise ValueError("stale snapshot; reload")
            fact=next((x for x in current["facts"] if x["id"]==body["fact_id"]),None)
            if not fact or not fact["evidence"] or fact["value"] is None:raise ValueError("unresolved fact cannot be verified")
            if fact["state"]==body["state"]:return current
            reviews=head.reviews.copy()
            if body["state"]=="extracted":reviews.pop(fact["id"],None)
            else:reviews[fact["id"]]={"fingerprint":fact["fingerprint"],"state":body["state"]}
            report=self._calculate(head.mode,head.raw,reviews)
            updated=next((x for x in report["facts"] if x["id"]==fact["id"]),None)
            if ({f["id"]:f["fingerprint"] for f in current["facts"]}
                    != {f["id"]:f["fingerprint"] for f in report["facts"]}
                    or canonical({d["id"]:d for d in current["documents"]})!=canonical({d["id"]:d for d in report["documents"]})):
                raise ValueError("extraction changed; reprocess the packet before review")
            if not updated or updated["fingerprint"]!=fact["fingerprint"] or updated["state"]!=body["state"]:
                raise ValueError("fact changed; reprocess the packet before review")
            decision={"fact_id":fact["id"],"fingerprint":fact["fingerprint"],
                      "previous_state":fact["state"],"state":body["state"]}
            return self.store.append(head.id,head.mode,"review",head.raw,reviews,report,decision)

    def correct_fact(self, body):
        """Append a source-backed correction without rewriting extraction."""
        required={"fact_id","corrected_value","candidate_id","rationale","snapshot_id"}
        if not isinstance(body,dict) or set(body)!=required:
            raise ValueError("complete evidence-linked correction required")
        value=body["corrected_value"]
        rationale=body["rationale"].strip() if isinstance(body["rationale"],str) else ""
        if not isinstance(value,str) or not value.strip() or len(value)>200 or not 8<=len(rationale)<=2000:
            raise ValueError("corrected value and rationale are required")
        with self.lock:
            head=self.store.current();current=head.report
            if body["snapshot_id"]!=current["snapshot_id"]:raise ValueError("stale snapshot; reload")
            if head.mode!="real":raise ValueError("literal document mode required")
            fact=next((f for f in current["facts"] if f["id"]==body["fact_id"]),None)
            candidate=next((m for m in current.get("resolution",{}).get("mentions",[]) if m["id"]==body["candidate_id"]),None)
            if not fact or not candidate or candidate["identity"].get("key")!=fact["key"]:
                raise ValueError("supporting source must be an extracted candidate for this fact")
            source_value=str(candidate["identity"].get("amount",candidate.get("value","")))
            if value.strip()!=source_value:
                raise ValueError("corrected value must exactly match the selected source statement")
            evidence=candidate.get("evidence",[])
            if candidate.get("state")!="source_statement" or not evidence:
                raise ValueError("selected candidate is not source-supported")
            record={"fact_id":fact["id"],"original_value":fact["value"],"corrected_value":value.strip(),
                    "candidate_id":candidate["id"],"evidence":copy.deepcopy(evidence),"rationale":rationale,
                    "status":"source_supported_human_correction","recorded_at":datetime.now(timezone.utc).isoformat()}
            reviews=copy.deepcopy(head.reviews)
            history=reviews.setdefault("__correction_history__",[]);history.append(record)
            report=self._calculate(head.mode,head.raw,reviews)
            return self.store.append(head.id,head.mode,"review",head.raw,reviews,report)

    def replay_financing_analysis(self):
        """AI-12: re-run the latest stored analysis from its persisted request.

        Returns whether the current implementation and workspace reproduce the
        stored result exactly. Nothing is persisted by a replay."""
        with self.lock:
            head=self.store.current()
            stored=self.store.financial_analysis(head,self._financial_implementation())
        if not stored or "request" not in stored:
            raise ValueError("no replayable stored analysis")
        try:
            replayed=self.financing_analysis(copy.deepcopy(stored["request"]),_persist=False,
                                             authenticated_identities=stored.get("authenticated_identities"))
        except ValueError as exc:
            replayed={"status":"rejected","reason":str(exc)}
        same=canonical(replayed)==canonical(stored["analysis"])
        return {"financial_analysis_id":stored["id"],"current":stored["current"],
                "request_sha256":stored.get("request_sha256"),"reproduced":same,
                **({} if same else {"stored_status":stored["analysis"].get("status"),"replayed_status":replayed.get("status")})}

    def financing_analysis(self, body, *, _persist=True, authenticated_identities=None):
        """Analyze only the current uploaded packet after explicit operator review.

        ``authenticated_identities`` is the seam for the deployment's
        authentication layer (AI-02). It is supplied by the transport, never
        by the request body, as ``{"operative": {...}, "model": {...}}`` where
        each entry names the authenticated ``actor``, a non-secret
        ``credential_id`` and the ``method``. This module does not
        authenticate anyone; without the seam every reviewer identity is an
        unauthenticated assertion and reviewer independence is withheld.
        """
        from .domain_bridge import (EvidencePacket, SourceRecord, Scope, OperativeReview,
                                    ModelReview, analyze_financing_packet, reviewed_operative_term)
        from .pipeline import digest
        required={"snapshot_id","reviewer","scope","as_of","known_at","reviewed_terms",
                  "dependencies","review_attestation","valuation_request","preference_request"}
        optional={"operative_term_reviews","capitalization_review","analysis_mode"}
        if not isinstance(body,dict) or not required<=set(body)<=required|optional:
            raise ValueError("complete financing review request required")
        mode=body.get("analysis_mode","full")
        if mode not in {"full","issuance_only"}:
            raise ValueError("supported analysis mode required")
        if mode=="issuance_only" and (body["valuation_request"] is not None or
                body["preference_request"] is not None or body.get("operative_term_reviews",[])):
            raise ValueError("issuance-only review cannot include valuation, waterfall, or operative-term inputs")
        if "capitalization_review" in body and not isinstance(body["capitalization_review"],dict):
            raise ValueError("capitalization_review must be an object")
        with self.lock:
            head=self.store.current();report=head.report
            if body["snapshot_id"]!=report["snapshot_id"]:raise ValueError("stale snapshot")
            if head.mode!="real":raise ValueError("literal document ingestion mode required")
            if not isinstance(body["reviewer"],str) or not body["reviewer"].strip():raise ValueError("reviewer required")
            # AI-07: knowledge cannot postdate the workspace revision it reviews.
            recorded=str(report.get("revision_recorded_at") or "")[:10]
            if not isinstance(body["known_at"],str) or not recorded or body["known_at"]>recorded:
                raise ValueError("known_at must not be later than the reviewed workspace revision date "+recorded)
            attestation=body["review_attestation"]
            if not isinstance(attestation,dict) or set(attestation)!={"operative_terms_confirmed","conditions_reviewed","exceptions_reviewed"} or any(v is not True for v in attestation.values()):
                raise ValueError("explicit operative, condition and exception review required")
            if not isinstance(body["scope"],dict) or set(body["scope"])!={"company","financing_event","security_class","effective_date","recorded_date"}:raise ValueError("explicit scope required")
            scope=Scope(**body["scope"])
            if ("capitalization_review" in body and
                    body["capitalization_review"].get("financial_scope") != vars(scope)):
                raise ValueError("capitalization review is not bound to this financing event scope")
            registry={}
            for d in report["documents"]:
                spec=head.raw[d["id"]]
                registry[d["id"]]=SourceRecord(
                    document_version=report["snapshot_id"],raw_sha256=d["raw_sha256"],
                    authenticity="source_provided_unverified",authority="local operator uploaded source; authenticity not independently established",
                    role=d["role"],format=d["format"])
            projection_exemptions=(_issuance_projection_exemptions(head,report,scope,
                body.get("reviewed_terms"),body.get("dependencies")) if mode=="issuance_only" else set())
            packet=EvidencePacket(head.raw,registry,reviews=_fact_reviews(head.reviews),snapshot_id=report["snapshot_id"],
                                  reviewed_positions=[body["capitalization_review"]] if "capitalization_review" in body else None,
                                  issuance_projection_exemptions=projection_exemptions)
            if packet.review_refusals:raise ValueError("capitalization review refused: "+"; ".join(packet.review_refusals))
            if not packet.source_ready:raise ValueError("packet source or material dependency unresolved")
            renderer_input_provenance=[]
            if "capitalization_review" in body:
                renderer_input_provenance=self._bind_reviewed_position_renderer_evidence(
                    report, packet.documents, packet.reviewed_positions,
                    body["capitalization_review"], vars(scope))
            if not isinstance(body["reviewed_terms"],dict) or set(body["reviewed_terms"])-{"price","shares","cash","liquidation_multiple"}:
                raise ValueError("reviewed financing term mapping required")
            reviewed={}
            operative_reviews=body.get("operative_term_reviews",[])
            if not isinstance(operative_reviews,list) or len(operative_reviews)>50:
                raise ValueError("bounded operative-term review list required")
            term_by_key={};term_by_scope={};review_records=[];review_ids=set()
            term_fields={"id","key","term","resolver_scope","financial_scope","decision",
                         "interpretation","conditions_reviewed","exceptions_reviewed","scope_evidence"}
            for item in operative_reviews:
                if not isinstance(item,dict) or set(item)!=term_fields:
                    raise ValueError("complete operative-term review required")
                if (not isinstance(item["id"],str) or not item["id"] or item["id"] in review_ids or
                    item["key"] not in {"price","shares","cash","liquidation_multiple","conversion_price"} or
                    item["decision"] not in {"operative","unresolved"}):
                    raise ValueError("unique supported operative-term review identity required")
                review_ids.add(item["id"])
                if not isinstance(item["financial_scope"],dict):raise ValueError("operative financial scope required")
                scoped_class=item["financial_scope"].get("security_class")
                if not isinstance(scoped_class,str) or not scoped_class.strip():raise ValueError("operative review security class required")
                scoped_identity=(item["key"],scoped_class.casefold())
                if scoped_identity in term_by_scope:raise ValueError("duplicate operative-term review for financial input and class")
                normalized=reviewed_operative_term(packet,term=item["term"],as_of=body["as_of"],
                    known_at=body["known_at"],resolver_scope=item["resolver_scope"],
                    financial_scope=item["financial_scope"],reviewer=body["reviewer"].strip(),
                    review_id=item["id"],interpretation=item["interpretation"],
                    decision=item["decision"],conditions_reviewed=item["conditions_reviewed"],
                    exceptions_reviewed=item["exceptions_reviewed"],scope_evidence=item["scope_evidence"])
                record={"id":item["id"],"key":item["key"],"term":item["term"],
                        "resolver_scope":item["resolver_scope"],"financial_scope":item["financial_scope"],
                        "review_status":normalized.get("review_status","unresolved"),
                        "reviewer":body["reviewer"].strip(),"interpretation":item["interpretation"],
                        "conditions_reviewed":item["conditions_reviewed"],
                        "exceptions_reviewed":item["exceptions_reviewed"],"result":normalized}
                review_records.append(record)
                term_by_scope[scoped_identity]=normalized
                # Legacy issuance terms remain one per key; class-scoped
                # operative terms are retained independently below.
                if (item["key"] in {"price","shares","cash"} and
                        scoped_class.casefold()==scope.security_class.casefold()):
                    if item["key"] in term_by_key:raise ValueError("duplicate issuance term review")
                    term_by_key[item["key"]]=normalized
            for key,fact_id in body["reviewed_terms"].items():
                if key in term_by_key:raise ValueError("duplicate fact and operative-term input")
                fact=next((x for x in packet.facts if x["id"]==fact_id),None)
                if not fact:raise ValueError("selected source fact missing")
                identity=fact["identity"]
                if any(identity.get(k)!=v for k,v in (("company",scope.company),("financing_event",scope.financing_event),("security_class",scope.security_class))):
                    raise ValueError("selected fact does not match reviewed event and security class")
                deps=body["dependencies"].get(key) if isinstance(body["dependencies"],dict) else None
                if not isinstance(deps,list) or not deps:raise ValueError("dependency evidence required for each review")
                review=OperativeReview(
                    review_id="local-review-"+key,reviewer=body["reviewer"].strip(),
                    packet_fingerprint=packet.fingerprint,fact_fingerprint=fact["resolved_fingerprint"],
                    scope=scope,as_of=body["as_of"],known_at=body["known_at"],determination="operative",
                    interpretation="Operator reviewed source evidence, event, class, and operative status in this local session.",
                    dependencies=tuple(deps),conditions="reviewed_none_or_satisfied",exceptions="reviewed_none_or_resolved")
                reviewed[key]=(fact_id,review)
            for (key,_class),term in term_by_scope.items():
                if key in {"price","shares","cash"} and _class==scope.security_class.casefold():
                    if key in reviewed:raise ValueError("duplicate fact and operative-term input")
                    reviewed[key]=term
            reviewed_class_terms={}
            for (key,class_key),term in term_by_scope.items():
                field={"liquidation_multiple":"preference_multiple","price":"original_price",
                       "conversion_price":"conversion_price"}.get(key)
                if field:
                    reviewed_class_terms.setdefault(class_key,{})[field]=term
            if set(reviewed)-{"liquidation_multiple"}!={"price","shares","cash"}:
                raise ValueError("reviewed price, shares and cash terms required")
            has_legacy_preference="liquidation_multiple" in reviewed
            has_resolved_preference=("liquidation_multiple",scope.security_class.casefold()) in term_by_scope
            if has_legacy_preference and has_resolved_preference:
                raise ValueError("duplicate reviewed preference inputs")
            if (body["preference_request"] is None) != (not (has_legacy_preference or has_resolved_preference)):
                raise ValueError("preference term and model request must be supplied together")
            preference_request=None
            if body["preference_request"] is not None:
                pref=dict(body["preference_request"])
                model_review_input=pref.pop("model_review",None)
                if not isinstance(model_review_input,dict):raise ValueError("reviewed preference model evidence required")
                model=pref.get("approved_model");holdings=pref.get("holdings")
                approval_scope=pref.get("approval_scope");approvals=pref.get("approvals");policy=pref.get("policy")
                if not all(isinstance(v,dict) for v in (model,holdings,approval_scope,policy)) or not isinstance(approvals,list):raise ValueError("invalid explicit preference assumptions")
                # AI-02: a declared model reviewer must be a different person
                # from the operative-term reviewer. Identities are asserted,
                # not authenticated, and are labelled so in the record.
                model_reviewer=model_review_input.get("reviewer")
                if model_reviewer is not None:
                    if not isinstance(model_reviewer,str) or not model_reviewer.strip():
                        raise ValueError("model reviewer must be a non-empty name")
                    if " ".join(model_reviewer.split()).casefold()==" ".join(body["reviewer"].split()).casefold():
                        raise ValueError("separation of duties: model reviewer must differ from the operative-term reviewer")
                mr=ModelReview(model_review_input.get("review_id",""),(model_reviewer or body["reviewer"]).strip(),packet.fingerprint,
                    digest({"model":model,"holdings":holdings,"approval_scope":approval_scope,"approvals":approvals,"policy":policy}),
                    tuple(model_review_input.get("evidence",[])))
                preference_request={k:v for k,v in pref.items() if k!="review"}
                preference_request.update(approval_scope=approval_scope,approvals=approvals,
                    policy=policy,approved_model=model,holdings=holdings,model_review=mr)
                selected_class=scope.security_class.casefold()
                if selected_class in reviewed_class_terms and "preference_multiple" in reviewed_class_terms[selected_class]:
                    preference_request["resolved_term"]=reviewed_class_terms[selected_class]["preference_multiple"]
                else:
                    preference_request.update(fact_id=body["reviewed_terms"]["liquidation_multiple"],scope=scope,
                        review=reviewed["liquidation_multiple"][1])
                preference_request["reviewed_class_terms"]=reviewed_class_terms
            issuance_reviews={k:v for k,v in reviewed.items() if k in {"price","shares","cash"}}
            result=analyze_financing_packet(packet,issuance_reviews,body["valuation_request"],preference_request,
                                            as_of=body["as_of"],known_at=body["known_at"])
            if mode=="issuance_only":
                required_issuance={"price","shares","cash"}
                bound_terms=result.get("issuance",{}).get("terms",{})
                if (result.get("issuance",{}).get("state")=="matches" and
                        required_issuance<=set(bound_terms) and
                        all(bound_terms[k].get("status")=="review_bound_term" for k in required_issuance)):
                    result["status"]="conditional_issuance_only"
                    result["reason"]="Issuance and aggregate-consideration evidence reconciled. Valuation, waterfall and other conclusions are not included in this issuance-only result."
                    for item in result.get("conclusions",[]):
                        if item.get("conclusion") in {"Valuation and price per share","Liquidation waterfall distributions"}:
                            item["basis"]="valuation_and_waterfall_not_requested"
            if projection_exemptions:
                result["source_scope_note"]=("Issuance-only analysis used the selected, source-supported price, share and consideration evidence. "
                    "Unsupported documents outside those selected term roles were not used; this is not a packet-completeness determination.")
                result["source_scope_exclusions"]=[{"document_id":doc_id,
                    "reason":"unavailable projection outside the selected issuance-term roles; not cited by a selected term"}
                    for doc_id in sorted(projection_exemptions)]
            identities=_authenticated_identities(authenticated_identities)
            if preference_request is not None:
                independence=reviewer_independence(body["reviewer"],preference_request["model_review"].reviewer,identities)
                result["separation_of_duties"]=independence["record"]
                result["independent_review_assurance"]=independence["status"]
                result.setdefault("conclusions",[]).append({
                    "conclusion":"Reviewer independence (term vs model review)",
                    "status":independence["status"],"basis":independence["basis"]})
            record={"snapshot_id":report["snapshot_id"],"reviewer":body["reviewer"].strip(),
                    "scope":vars(scope),
                    "operative_term_reviews":review_records,
                    "reviewed_assumptions":{"scope":vars(scope),"as_of":body["as_of"],"known_at":body["known_at"],
                        "valuation_request":body["valuation_request"],"preference_request":body["preference_request"],
                        **({"capitalization_review":body["capitalization_review"]} if "capitalization_review" in body else {})},
                    "input_provenance":renderer_input_provenance,
                    # AI-12: the complete canonical request, so the analysis can be replayed.
                    "request":json.loads(canonical(body)),
                    "request_sha256":hashlib.sha256(canonical(body).encode()).hexdigest(),
                    # Non-secret outcome of transport authentication, replayed with the request.
                    "authenticated_identities":identities,
                    "analysis":result}
            if _persist:
                self.store.append_financial_analysis(head.id,report["snapshot_id"],packet.fingerprint,
                    self._financial_implementation(),record)
            return result

    @staticmethod
    def _bind_reviewed_position_renderer_evidence(report, reingested_documents,
                                                   reviewed_positions, review_record,
                                                   financial_scope):
        """Recompute renderer joins for each reviewed capitalization input.

        Renderer output remains review-only. A present renderer projection is a
        required dependency for every selected candidate in that document; a
        failed join rejects the financial input instead of silently omitting it.
        """
        from .projection_bridge import bind_table_candidate_to_renderer
        docs={d["id"]:d for d in report.get("documents",[]) if isinstance(d,dict)}
        extracted={d["id"]:d for d in reingested_documents if isinstance(d,dict)}
        candidates={c.get("candidate_id"):c for c in report.get("review_only_candidates",[])
                    if isinstance(c,dict)}
        checked=(reviewed_positions if isinstance(reviewed_positions,dict) else
                 {x.get("document_id"):x for x in reviewed_positions if isinstance(x,dict)})
        document_id=review_record.get("document_id")
        document=docs.get(document_id);fresh=extracted.get(document_id)
        if document is None:
            return []
        renderer=document.get("renderer_review_projection")
        if renderer is None:
            return []
        if fresh is None or document_id not in checked:
            raise ValueError("reviewed capitalization document is no longer current")
        extraction=fresh.get("review_projection")
        if not isinstance(extraction,dict):
            raise ValueError("renderer join has no current extraction review projection")
        rows=[]
        for row_index,row in enumerate(review_record.get("rows",[])):
            values=row.get("fields",{})
            for field,candidate_id in sorted(values.items()):
                candidate=candidates.get(candidate_id)
                if candidate is None:
                    raise ValueError("renderer join candidate is missing from current report")
                evidence=bind_table_candidate_to_renderer(
                    candidate,extraction,renderer,cell_role="value")
                related={}
                for role,refs in (("header",candidate.get("header_evidence")),
                                  ("holder",(candidate.get("qualifier_evidence") or {}).get("holder")),
                                  ("security_class",(candidate.get("qualifier_evidence") or {}).get("security_class"))):
                    if refs:
                        related[role]=bind_table_candidate_to_renderer(
                            candidate,extraction,renderer,cell_role=role)
                rows.append({"candidate_id":candidate_id,"input":field,
                    "holder":row.get("holder"),"security_class":row.get("security_class"),
                    "issuer":financial_scope.get("company"),
                    "financing_event":financial_scope.get("financing_event"),
                    "financial_scope":copy.deepcopy(financial_scope),
                    "review_row_index":row_index,"reviewer":review_record["reviewer"]["id"],
                    "reviewed_at":review_record["reviewed_at"],"evidence":evidence,
                    "related_cell_evidence":related,
                    "state":"review_only_operator_attested","assurance_eligible":False})
        if not rows:
            raise ValueError("renderer-bound reviewed capitalization inputs required")
        return rows

def synthetic_issuance_reader(store,token,calculation_id):
    """Operator-selected synthetic journal only; never a general private API."""
    def read():
        record=store.issuance_calculation(token,calculation_id)
        if not record["sources"] or any(
                item["authentication"]["authenticity"]!="synthetic" for item in record["sources"].values()):
            raise PermissionError("only synthetic demonstrations may use the local unauthenticated UI")
        return {"record":record,"checked_at":datetime.now(timezone.utc).isoformat(),
                "scope":"separate_synthetic_journal_not_current_workspace"}
    return read

def synthetic_tranche_reader(store,token,calculation_id):
    """Opt-in fictional journal only; no real evidence on the browser surface."""
    def read():
        record=store.tranche_calculation(token,calculation_id)
        if not record["sources"] or any(s["authenticity"]!="synthetic" for s in record["sources"].values()):
            raise PermissionError("only synthetic demonstrations are allowed")
        return {"record":record,"checked_at":datetime.now(timezone.utc).isoformat(),
                "scope":"separate_synthetic_journal_not_current_workspace"}
    return read

class PublicDemoWorkspaceRouter:
    """Bounded in-memory workspaces keyed by an opaque browser cookie."""
    # The simulated revision touches the Schedule of Purchasers, the source of
    # the purchase candidates, so a saved schedule becomes historical.
    REVISED_DOCUMENT="spa-exhibit-a-purchasers"
    def __init__(self, *, max_sessions=12, idle_seconds=1800):
        self.max_sessions=max_sessions
        self.idle_seconds=idle_seconds
        self._guard=RLock()
        self._thread=local()
        self._sessions={}
        self._request_windows={}
        self._revision_counts={}
        from .document_library import load_packet
        _,self._documents=load_packet()

    def _new_workspace(self):
        workspace=Workspace(":memory:")
        workspace.ingest({"mode":"real","documents":{k:dict(v) for k,v in self._documents.items()}})
        return workspace

    def bind(self, request, *, create=False):
        cookie=SimpleCookie()
        try:cookie.load(request.headers.get("Cookie",""))
        except Exception:cookie=SimpleCookie()
        morsel=cookie.get("dealspec_demo")
        token=morsel.value if morsel and re.fullmatch(r"[a-f0-9]{64}",morsel.value) else None
        now=time.monotonic()
        with self._guard:
            for expired,(ws,touched) in list(self._sessions.items()):
                if now-touched>self.idle_seconds:
                    self._sessions.pop(expired,None)
                    self._request_windows.pop(expired,None)
                    self._revision_counts.pop(expired,None)
                    ws.close()
            if token not in self._sessions:
                if not create:raise PermissionError("A public demo browser session is required.")
                if len(self._sessions)>=self.max_sessions:
                    raise RuntimeError("Public demo is at capacity. Please try again later.")
                token=secrets.token_hex(32)
                self._sessions[token]=(self._new_workspace(),now)
                request.new_demo_cookie=token
            else:
                ws,_=self._sessions[token]
                self._sessions[token]=(ws,now)
                request.new_demo_cookie=token
            started,count=self._request_windows.get(token,(now,0))
            if now-started>=60:started,count=now,0
            if count>=120:raise PublicDemoRateLimited("Too many requests for this demo session.")
            self._request_windows[token]=(started,count+1)
            self._thread.workspace=self._sessions[token][0]
            self._thread.token=token

    def __getattr__(self,name):
        workspace=getattr(self._thread,"workspace",None)
        if workspace is None:raise RuntimeError("request workspace was not bound")
        return getattr(workspace,name)

    def close(self):
        with self._guard:
            for workspace,_ in self._sessions.values():workspace.close()
            self._sessions.clear()
            self._request_windows.clear()
            self._revision_counts.clear()

    def revise_source(self, snapshot_id):
        workspace=self._thread.workspace
        token=self._thread.token
        revisions=self._revision_counts.get(token,0)
        if revisions>=5:raise ValueError("This demo session has reached its five source revision limit.")
        head=workspace.store.current()
        if snapshot_id!=head.report.get("snapshot_id"):
            raise ValueError("stale document snapshot")
        docs={}
        for document in head.report.get("documents",[]):
            source=head.raw[document["id"]]
            content=document_bytes(source).decode("utf-8-sig")
            if document["id"]==self.REVISED_DOCUMENT:content+="\n<!-- public demo source revision -->\n"
            docs[document["id"]]={"role":document["role"],"format":document["format"],"content":content}
        report=workspace.ingest({"mode":"real","documents":docs,"snapshot_id":snapshot_id})
        self._revision_counts[token]=revisions+1
        return report


class PublicDemoRateLimited(Exception):
    pass


def handler(workspace,*,issuance_reader=None,tranche_reader=None,public_demo=False):
    root=Path(__file__).with_name("static")
    class Handler(BaseHTTPRequestHandler):
        def send_response(self,code,message=None):
            super().send_response(code,message)
            token=getattr(self,"new_demo_cookie",None)
            if token:
                secure="; Secure" if (os.environ.get("DEALSPEC_PUBLIC_HOSTNAME") or os.environ.get("RENDER_EXTERNAL_HOSTNAME")) else ""
                self.send_header("Set-Cookie",f"dealspec_demo={token}; Path=/; HttpOnly{secure}; SameSite=Lax; Max-Age={workspace.idle_seconds}")
        def send_json(self,result,code=200):
            raw=json.dumps(result,ensure_ascii=False,allow_nan=False).encode()
            self.send_response(code);self.send_header("Content-Type","application/json; charset=utf-8");self.send_header("Content-Length",str(len(raw)));self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff");self.end_headers();self.wfile.write(raw)
        def allowed(self):
            host=self.headers.get("Host","")
            if public_demo:
                configured=os.environ.get("DEALSPEC_PUBLIC_HOSTNAME","")
                expected=configured or os.environ.get("RENDER_EXTERNAL_HOSTNAME","")
                expected_hosts={value.strip().lower() for value in expected.split(",") if value.strip()}
                if expected_hosts:
                    if host.lower() not in expected_hosts:return False
                    proto=self.headers.get("X-Forwarded-Proto","https").split(",",1)[0].strip()
                else:
                    if not (host=="127.0.0.1" or host.startswith("127.0.0.1:") or host=="localhost" or host.startswith("localhost:")):return False
                    proto="http"
            else:
                if not (host=="127.0.0.1" or host.startswith("127.0.0.1:") or host=="localhost" or host.startswith("localhost:")):return False
                proto="http"
            origin=self.headers.get("Origin")
            return origin is None or origin==(proto+"://"+host)
        def do_GET(self):
            if not self.allowed():self.send_json({"error":"local origin required"},403);return
            path=urlparse(self.path).path
            if path=="/health":
                self.send_json({"status":"ok","mode":"public-synthetic-demo" if public_demo else "local"});return
            if public_demo:
                if path not in {"/","/app.js","/style.css","/documents.js","/documents.css","/api/documents","/api/document","/api/snapshot","/api/report","/api/original-candidate-evidence","/api/provisional-schedule-analysis","/api/provisional-schedule-report","/api/legal-rights","/api/rights-analysis","/api/consent-analysis","/api/legal-compare","/api/rights-history","/api/ai-legal-analysis","/api/ask-suggestions","/purchase_review.js","/purchase_review.css","/shell.js","/shell.css","/rights.js","/rights.css"}:
                    self.send_json({"error":"not found"},404);return
                # Static page, script and stylesheet requests must not allocate scarce
                # workspaces. Create the session when the application first asks for
                # its snapshot, which requires JavaScript to have run in a browser.
                if path.startswith("/api/"):
                    try:workspace.bind(self,create=path=="/api/snapshot")
                    except PermissionError:
                        self.send_json({"error":"Open the demo page to create a browser session."},403);return
                    except PublicDemoRateLimited:
                        self.send_json({"error":"This demo session reached its request limit. Wait one minute or refresh the demo."},429);return
                    except RuntimeError:
                        self.send_json({"error":"Public demo is busy. Please try again later."},503);return
            if path=="/api/financing-analysis-report":
                with workspace.lock:record=workspace.financing_analysis_report()
                if not record:self.send_json({"error":"No reviewed uploaded-packet analysis is available"},404);return
                from .transaction_report import render_financing_analysis
                raw=render_financing_analysis(record).encode("utf-8")
                self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8")
                self.send_header("Content-Length",str(len(raw)));self.send_header("Content-Disposition","inline; filename=dealspec-uploaded-financing-analysis.html")
                self.send_header("Cache-Control","no-store");self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'")
                self.send_header("X-Content-Type-Options","nosniff");self.end_headers();self.wfile.write(raw);return
            if path=="/api/provisional-schedule-analysis":
                with workspace.lock:record=workspace.provisional_schedule_analysis()
                if not record:self.send_json({"error":"No saved provisional schedule analysis"},404);return
                self.send_json(record);return
            if path=="/api/original-candidate-evidence":
                query=parse_qs(urlparse(self.path).query,strict_parsing=True)
                if set(query)-{"candidate_id","group","index"} or "candidate_id" not in query:
                    self.send_json({"error":"candidate evidence request required"},400);return
                try:result=workspace.original_candidate_evidence(query["candidate_id"][0],query.get("group",["evidence"])[0],int(query.get("index",["0"])[0]))
                except (ValueError,TypeError,KeyError):self.send_json({"error":"Original source evidence unavailable"},404);return
                self.send_json(result);return
            if path=="/api/provisional-schedule-report":
                with workspace.lock:record=workspace.provisional_schedule_analysis()
                if not record:self.send_json({"error":"No saved provisional schedule analysis"},404);return
                from .transaction_report import render_provisional_schedule
                raw=render_provisional_schedule(record).encode("utf-8")
                self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8")
                self.send_header("Content-Length",str(len(raw)));self.send_header("Content-Disposition","inline; filename=dealspec-provisional-schedule-report.html")
                self.send_header("Cache-Control","no-store");self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'")
                self.send_header("X-Content-Type-Options","nosniff");self.end_headers();self.wfile.write(raw);return
            if path=="/api/tranche-calculation":
                if tranche_reader is None:self.send_json({"error":"No synthetic tranche journal configured"},404);return
                try:self.send_json(tranche_reader())
                except (ValueError,PermissionError,KeyError,TypeError,OSError):
                    self.send_json({"error":"Tranche record unavailable or access denied"},403)
                return
            if path=="/api/issuance-calculation":
                if issuance_reader is None:self.send_json({"error":"No synthetic issuance journal configured"},404);return
                try:self.send_json(issuance_reader())
                except (ValueError,PermissionError,KeyError,TypeError,OSError):
                    self.send_json({"error":"Issuance record unavailable or access denied"},403)
                return
            if path=="/api/snapshot":
                with workspace.lock:self.send_json(workspace.current())
                return
            if path=="/api/documents":
                try:self.send_json(workspace.document_library())
                except ValueError as error:self.send_json({"error":str(error)},404)
                return
            if path=="/api/document":
                try:
                    query=parse_qs(urlparse(self.path).query,strict_parsing=True)
                    if not {"id"}<=set(query)<={"id","raw_sha256"} or any(len(v)!=1 for v in query.values()):raise ValueError("document id required")
                    version=query.get("raw_sha256",[None])[0]
                    if version is not None and not re.fullmatch(r"[0-9a-f]{64}",version):raise ValueError("invalid version")
                    self.send_json(workspace.document_view(query["id"][0],version))
                except ValueError:self.send_json({"error":"Document unavailable in the current packet"},404)
                return
            if path in ("/api/legal-rights","/api/consent-analysis","/api/legal-compare"):
                try:
                    query=parse_qs(urlparse(self.path).query,strict_parsing=False)
                    if set(query)-{"investor","round_id"} or len(query.get("round_id",[]))>1:raise ValueError("unsupported query")
                    names=query.get("investor",[])
                    rid=query.get("round_id",[None])[0]
                    if len(names)>4 or any(len(n)>200 for n in names) or (rid is not None and len(rid)>100):raise ValueError("invalid query")
                    with workspace.lock:
                        if path=="/api/legal-rights":
                            if names:raise ValueError("unsupported query")
                            result=workspace.legal_rights(rid)
                        elif path=="/api/consent-analysis":
                            if len(names)>1:raise ValueError("one investor at most")
                            result=workspace.legal_consent(names[0] if names else None,rid)
                        else:
                            if len(names)<2:raise ValueError("select two to four investors")
                            result=workspace.legal_compare(names,rid)
                except ValueError as exc:
                    self.send_json({"error":str(exc)},400);return
                self.send_json(result);return
            if path=="/api/ai-legal-analysis":
                with workspace.lock:self.send_json(workspace.ai_legal_analysis())
                return
            if path=="/api/ask-suggestions":
                with workspace.lock:self.send_json(workspace.ask_suggestions())
                return
            if path=="/api/rights-history":
                with workspace.lock:self.send_json(workspace.rights_history())
                return
            if path=="/api/rights-analysis":
                from .legal_rights_view import presentation_view
                with workspace.lock:analysis=workspace.legal_rights()
                self.send_json(presentation_view(analysis,synthetic=True if public_demo else None))
                return
            if path=="/api/report":
                from .transaction_report import render_html
                with workspace.lock:raw=render_html(workspace.current()).encode("utf-8")
                self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8");self.send_header("Content-Length",str(len(raw)));self.send_header("Content-Disposition","inline; filename=dealspec-transaction-review.html");self.send_header("Cache-Control","no-store");self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'");self.send_header("X-Content-Type-Options","nosniff");self.end_headers();self.wfile.write(raw)
                return
            files={"/":("index.html","text/html"),"/app.js":("app.js","text/javascript"),"/style.css":("style.css","text/css"),
                   "/documents.js":("documents.js","text/javascript"),"/documents.css":("documents.css","text/css"),
                   "/purchase_review.js":("purchase_review.js","text/javascript"),"/purchase_review.css":("purchase_review.css","text/css"),
                   "/shell.js":("shell.js","text/javascript"),"/shell.css":("shell.css","text/css"),
                   "/rights.js":("rights.js","text/javascript"),"/rights.css":("rights.css","text/css")}
            if path not in files:self.send_json({"error":"not found"},404);return
            file,mime=files[path];raw=(root/file).read_bytes()
            if public_demo and path=="/":raw=raw.replace(b"<meta name=\"color-scheme\" content=\"light\">",b"<meta name=\"color-scheme\" content=\"light\"><meta name=\"dealspec-public-demo\" content=\"true\">")
            self.send_response(200);self.send_header("Content-Type",mime+"; charset=utf-8");self.send_header("Content-Length",str(len(raw)));self.send_header("Cache-Control","no-store");self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'");self.send_header("X-Content-Type-Options","nosniff");self.end_headers();self.wfile.write(raw)
        def do_POST(self):
            if not self.allowed():self.send_json({"error":"local origin required"},403);return
            if public_demo:
                if self.path in {"/api/ingest","/api/render-original","/api/demo"}:
                    self.send_json({"error":"This public sandbox uses its preloaded fictional packet; document upload and reset are disabled."},403);return
                if self.path not in {"/api/review","/api/correct-fact","/api/provisional-schedule-analysis","/api/source-evidence-options","/api/demo-revise-source","/api/ask"}:
                    self.send_json({"error":"not found"},404);return
                try:workspace.bind(self,create=False)
                except PermissionError:
                    self.send_json({"error":"Open the demo page to create a browser session."},403);return
                except PublicDemoRateLimited:
                    self.send_json({"error":"This demo session reached its request limit. Wait one minute or refresh the demo."},429);return
                except RuntimeError:
                    self.send_json({"error":"Public demo is busy. Please try again later."},503);return
            if self.headers.get_content_type()!="application/json":self.send_json({"error":"JSON required"},415);return
            try:
                n=int(self.headers.get("Content-Length","0"))
                limit=65536 if public_demo else 65000000
                if not 0<n<=limit:raise ValueError("request size exceeds the configured request bound")
                def pairs(items):
                    d={}
                    for k,v in items:
                        if k in d:raise ValueError("duplicate JSON key")
                        d[k]=v
                    return d
                body=json.loads(self.rfile.read(n),object_pairs_hook=pairs,parse_constant=lambda x: (_ for _ in ()).throw(ValueError("invalid number")))
                if not isinstance(body,dict):raise ValueError("JSON object required")
                with workspace.lock:
                    if public_demo and self.path=="/api/demo-revise-source":
                        if set(body)!={"snapshot_id"} or not isinstance(body["snapshot_id"],str):raise ValueError("current source snapshot required")
                        result=workspace.revise_source(body["snapshot_id"])
                    elif self.path=="/api/ingest":
                        if "snapshot_id" not in body:raise ValueError("snapshot_id required")
                        result=workspace.ingest(body)
                    elif self.path=="/api/render-original":
                        result=workspace.render_original_document(body)
                    elif self.path=="/api/review":result=workspace.review(body)
                    elif self.path=="/api/correct-fact":result=workspace.correct_fact(body)
                    elif self.path=="/api/financing-analysis":result=workspace.financing_analysis(body)
                    elif self.path=="/api/provisional-schedule-analysis":result=workspace.save_provisional_schedule_analysis(body)
                    elif self.path=="/api/source-evidence-options":result=workspace.source_evidence_options(body)
                    elif self.path=="/api/operative-term-preview":result=workspace.operative_term_preview(body)
                    elif self.path=="/api/transaction-proposal":result=workspace.transaction_proposal(body)
                    elif self.path=="/api/demo":
                        if set(body)!={"snapshot_id"}:raise ValueError("snapshot_id required")
                        result=workspace.ingest({"documents":sample(),"snapshot_id":body["snapshot_id"]})
                    elif self.path=="/api/ask":
                        result=workspace.ask(body,public_demo=public_demo)
                    elif self.path=="/api/question":
                        if set(body)!={"snapshot_id","question"}:raise ValueError("question and snapshot required")
                        s=workspace.current()
                        if body["snapshot_id"]!=s["snapshot_id"]:raise ValueError("stale snapshot")
                        from .questions import answer
                        result=answer(s,body["question"])
                    elif self.path=="/api/waterfall":
                        if set(body)!={"net_proceeds","snapshot_id"} or not isinstance(body["net_proceeds"],str) or not body["net_proceeds"].isdigit() or len(body["net_proceeds"])>12:raise ValueError("invalid net proceeds")
                        s=workspace.current()
                        if body["snapshot_id"]!=s["snapshot_id"]:raise ValueError("stale snapshot")
                        if s["storage_mode"]=="real":result=s["waterfall"]
                        else:result=scenario({x["id"]:x for x in s["facts"]},body["net_proceeds"])
                    else:self.send_json({"error":"not found"},404);return
                    if self.path in {"/api/demo-revise-source","/api/ingest","/api/render-original","/api/review","/api/correct-fact"} and isinstance(result,dict) and result.get("snapshot_id")==workspace.store.current().report.get("snapshot_id"):
                        result=workspace.current()
                self.send_json(result)
            except (ValueError,TypeError,KeyError,ArithmeticError) as exc:
                if self.path=="/api/financing-analysis":
                    self.send_json({"error":_safe_financing_validation_error(exc),"code":"financing_validation"},400)
                else:self.send_json({"error":"Invalid request. Check the supplied fields and current workspace revision."},400)
    return Handler
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--port",type=int,default=int(os.environ.get("PORT","8765")));p.add_argument("--db",default=".dealspec.sqlite3",help="local SQLite file (use :memory: for ephemeral demo)");p.add_argument("--public-demo",action="store_true",help="serve the fixed fictional packet in isolated, ephemeral browser sessions");p.add_argument("--synthetic-issuance-journal",help="operator-selected fictional journal only")
    p.add_argument("--issuance-id",type=int)
    p.add_argument("--synthetic-tranche-journal",help="operator-selected fictional tranche journal only")
    p.add_argument("--tranche-id",type=int)
    a=p.parse_args()
    reader=None
    tranche_reader=None
    if bool(a.synthetic_tranche_journal)!=(a.tranche_id is not None):
        p.error("synthetic tranche journal and ID must be supplied together")
    if a.synthetic_tranche_journal:
        from getpass import getpass
        from .evidence_store import EvidenceStore
        tranche_reader=synthetic_tranche_reader(EvidenceStore(a.synthetic_tranche_journal),
                        getpass("Tranche journal read credential (not sent to browser): "),a.tranche_id)
        tranche_reader()
    if bool(a.synthetic_issuance_journal)!=(a.issuance_id is not None):
        p.error("synthetic journal and issuance ID must be supplied together")
    if a.synthetic_issuance_journal:
        from getpass import getpass
        from .evidence_store import EvidenceStore
        reader=synthetic_issuance_reader(EvidenceStore(a.synthetic_issuance_journal),
                                         getpass("Journal read credential (not sent to browser): "),a.issuance_id)
        reader()  # Fail before starting server if real or unauthorized.
    if a.public_demo:
        if reader is not None or tranche_reader is not None:p.error("public demo cannot load external journal data")
        try:max_sessions=max(1,min(12,int(os.environ.get("DEALSPEC_MAX_SESSIONS","12"))))
        except ValueError:p.error("DEALSPEC_MAX_SESSIONS must be an integer from 1 to 12")
        try:idle_seconds=max(300,min(1800,int(os.environ.get("DEALSPEC_SESSION_IDLE_SECONDS","1800"))))
        except ValueError:p.error("DEALSPEC_SESSION_IDLE_SECONDS must be an integer from 300 to 1800")
        workspace=PublicDemoWorkspaceRouter(max_sessions=max_sessions,idle_seconds=idle_seconds)
        bind_host="0.0.0.0"
    else:
        workspace=Workspace(a.db)
        bind_host="127.0.0.1"
    server=DealSpecHTTPServer((bind_host,a.port),handler(workspace,issuance_reader=reader,tranche_reader=tranche_reader,public_demo=a.public_demo))
    print(f"DealSpec {'public synthetic sandbox' if a.public_demo else 'local workspace'} listening on {bind_host}:{server.server_port}",flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close();workspace.close()
if __name__=="__main__":main()
