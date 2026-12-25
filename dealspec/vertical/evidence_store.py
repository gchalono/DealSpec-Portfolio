"""Server-side, single-workspace evidence journal.

The database directory and Python process are trusted. Callers receive opaque
credentials, not filesystem access or constructors for trusted review objects.
This is not a public network service or external identity provider.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat

from .domain_bridge import EvidencePacket, SourceRecord, Scope, OperativeReview, ModelReview, preference_impact, issuance_reconciliation
from .pipeline import digest
from .semantic import verify_reference
from .tranche import normalize_mapping, calculate_scheduled

ROLES = {"admin", "source_authenticator", "operative_reviewer", "model_reviewer", "analyst"}
SCHEMA = """
CREATE TABLE credentials (id TEXT PRIMARY KEY, actor TEXT NOT NULL, role TEXT NOT NULL, secret_hash TEXT NOT NULL UNIQUE, created TEXT NOT NULL);
CREATE TABLE revocations (credential_id TEXT PRIMARY KEY REFERENCES credentials(id), actor TEXT NOT NULL, recorded TEXT NOT NULL);
CREATE TABLE packets (id INTEGER PRIMARY KEY, fingerprint TEXT NOT NULL, payload TEXT NOT NULL, actor TEXT NOT NULL, recorded TEXT NOT NULL);
CREATE TABLE operative_reviews (id INTEGER PRIMARY KEY, packet_id INTEGER NOT NULL REFERENCES packets(id), fact_id TEXT NOT NULL, key TEXT NOT NULL, payload TEXT NOT NULL, credential_id TEXT NOT NULL REFERENCES credentials(id), recorded TEXT NOT NULL);
CREATE TABLE model_reviews (id INTEGER PRIMARY KEY, packet_id INTEGER NOT NULL REFERENCES packets(id), payload TEXT NOT NULL, credential_id TEXT NOT NULL REFERENCES credentials(id), recorded TEXT NOT NULL);
CREATE TABLE calculations (id INTEGER PRIMARY KEY, packet_id INTEGER NOT NULL REFERENCES packets(id), review_id INTEGER NOT NULL REFERENCES operative_reviews(id), model_id INTEGER NOT NULL REFERENCES model_reviews(id), result TEXT NOT NULL, credential_id TEXT NOT NULL REFERENCES credentials(id), recorded TEXT NOT NULL);
CREATE TABLE withdrawals (kind TEXT NOT NULL CHECK(kind IN ('operative','model')), review_id INTEGER NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL, recorded TEXT NOT NULL, PRIMARY KEY(kind,review_id));
PRAGMA user_version=1;
"""
TABLES = ("credentials","revocations","packets","operative_reviews","model_reviews","calculations","withdrawals")
MAX_JSON = 24_000_000
ISSUANCE_METHOD = "single-class-price-times-shares/v1"
ISSUANCE_POLICY = "authorized-operative-replay/v1"
ISSUANCE_SCHEMA = """
CREATE TABLE issuance_calculations (
 id INTEGER PRIMARY KEY, packet_id INTEGER NOT NULL REFERENCES packets(id),
 price_review_id INTEGER NOT NULL REFERENCES operative_reviews(id),
 shares_review_id INTEGER NOT NULL REFERENCES operative_reviews(id),
 cash_review_id INTEGER NOT NULL REFERENCES operative_reviews(id),
 result TEXT NOT NULL, methodology TEXT NOT NULL, policy TEXT NOT NULL,
 implementation TEXT NOT NULL, credential_id TEXT NOT NULL REFERENCES credentials(id),
 recorded TEXT NOT NULL
)
"""



TRANCHE_SCHEMA = (
 """CREATE TABLE tranche_reviews (id INTEGER PRIMARY KEY, packet_id INTEGER NOT NULL REFERENCES packets(id),
 payload TEXT NOT NULL, decision TEXT NOT NULL CHECK(decision IN ('approve','unresolved')),
 credential_id TEXT NOT NULL REFERENCES credentials(id), recorded TEXT NOT NULL)""",
 """CREATE TABLE tranche_withdrawals (review_id INTEGER PRIMARY KEY REFERENCES tranche_reviews(id),
 actor TEXT NOT NULL, reason TEXT NOT NULL, recorded TEXT NOT NULL)""",
 """CREATE TABLE tranche_calculations (id INTEGER PRIMARY KEY, packet_id INTEGER NOT NULL REFERENCES packets(id),
 first_review_id INTEGER NOT NULL REFERENCES tranche_reviews(id), second_review_id INTEGER NOT NULL REFERENCES tranche_reviews(id),
 result TEXT NOT NULL, implementation TEXT NOT NULL, credential_id TEXT NOT NULL REFERENCES credentials(id), recorded TEXT NOT NULL)""",
)
TRANCHE_TABLES = ("tranche_reviews","tranche_withdrawals","tranche_calculations")

def _tranche_implementation():
    root=Path(__file__).parent
    return digest({name: hashlib.sha256((root/name).read_bytes()).hexdigest()
                   for name in ("tranche.py","runtime/financing.py","evidence_store.py","domain_bridge.py")})

def _issuance_implementation():
    # Invalidate conservatively on any change to these implementation modules.
    # Actual packet and review replay additionally checks extraction drift.
    root=Path(__file__).parent
    return digest({name: hashlib.sha256((root/name).read_bytes()).hexdigest()
                   for name in ("evidence_store.py","domain_bridge.py")})


def _json(value):
    result = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(result.encode("utf-8")) > MAX_JSON:
        raise ValueError("bounded journal payload exceeded")
    return result


def _now():
    return datetime.now(timezone.utc).isoformat()


def _nonempty(value, limit=500):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("required bounded text")
    return value


def _secret_hash(token):
    if not isinstance(token,str) or len(token)!=64 or any(c not in "0123456789abcdef" for c in token):
        raise PermissionError("invalid credential")
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class EvidenceStore:
    """A separate journal per deal/workspace. Host operator controls provisioning."""
    @staticmethod
    def _check_directory(path):
        parent = path.parent
        info = parent.stat()
        if parent.resolve()!=parent.absolute() or info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)&0o077:
            raise PermissionError("journal requires owned, private, non-symlink directory")

    @classmethod
    def bootstrap(cls, path, admin_actor):
        path = Path(path).absolute()
        cls._check_directory(path)
        _nonempty(admin_actor)
        fd = os.open(path, os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW, 0o600)
        os.close(fd)
        with sqlite3.connect(path) as db:
            db.executescript(SCHEMA)
            for table in TABLES:
                for op in ("UPDATE","DELETE"):
                    db.execute(f"CREATE TRIGGER immutable_{table}_{op.lower()} BEFORE {op} ON {table} BEGIN SELECT RAISE(ABORT,'immutable journal'); END")
            token = secrets.token_hex(32)
            db.execute("INSERT INTO credentials VALUES(?,?,?,?,?)",
                       (secrets.token_hex(16),admin_actor,"admin",_secret_hash(token),_now()))
        return cls(path), token

    def __init__(self,path):
        self.path=Path(path).absolute()
        self._check_directory(self.path)
        info=self.path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)&0o077:
            raise PermissionError("journal requires private regular file")
        with self._tx() as db:
            version=db.execute("PRAGMA user_version").fetchone()[0]
            if version==1:
                db.execute(ISSUANCE_SCHEMA)
                for op in ("UPDATE","DELETE"):
                    db.execute(f"CREATE TRIGGER immutable_issuance_calculations_{op.lower()} BEFORE {op} ON issuance_calculations BEGIN SELECT RAISE(ABORT,'immutable journal'); END")
                db.execute("PRAGMA user_version=2")
                version=2
            if version==2:
                for statement in TRANCHE_SCHEMA:db.execute(statement)
                for table in TRANCHE_TABLES:
                    for op in ("UPDATE","DELETE"):
                        db.execute(f"CREATE TRIGGER immutable_{table}_{op.lower()} BEFORE {op} ON {table} BEGIN SELECT RAISE(ABORT,'immutable journal'); END")
                db.execute("PRAGMA user_version=3")
            elif version!=3:
                raise ValueError("unsupported journal schema")

    @contextmanager
    def _tx(self):
        db=sqlite3.connect(self.path,timeout=15,isolation_level=None)
        db.row_factory=sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _auth(db,token,roles):
        c=db.execute("SELECT c.* FROM credentials c LEFT JOIN revocations r ON c.id=r.credential_id WHERE c.secret_hash=? AND r.credential_id IS NULL",(_secret_hash(token),)).fetchone()
        if not c or c["role"] not in roles:
            raise PermissionError("credential lacks authority")
        return c

    def grant(self,admin_token,actor,role):
        _nonempty(actor)
        if role not in ROLES-{"admin"}:raise ValueError("unsupported grant")
        with self._tx() as db:
            self._auth(db,admin_token,{"admin"})
            key,token=secrets.token_hex(16),secrets.token_hex(32)
            db.execute("INSERT INTO credentials VALUES(?,?,?,?,?)",(key,actor,role,_secret_hash(token),_now()))
            return {"credential_id":key,"token":token}

    def revoke(self,admin_token,credential_id):
        with self._tx() as db:
            a=self._auth(db,admin_token,{"admin"})
            c=db.execute("SELECT * FROM credentials WHERE id=?",(credential_id,)).fetchone()
            if not c or c["role"]=="admin":raise ValueError("invalid revocation")
            db.execute("INSERT INTO revocations VALUES(?,?,?)",(credential_id,a["actor"],_now()))

    @staticmethod
    def _current(db):
        p=db.execute("SELECT * FROM packets ORDER BY id DESC LIMIT 1").fetchone()
        if not p:raise ValueError("no registered packet")
        return p

    @staticmethod
    def _restore(row):
        x=json.loads(row["payload"])
        p=EvidencePacket(x["raw"],{k:SourceRecord(**v) for k,v in x["registry"].items()})
        if p.fingerprint!=row["fingerprint"] or p.documents!=x["documents"] or p.facts!=x["facts"]:
            raise ValueError("projection or extraction drift; register a new packet")
        return p

    def register_packet(self,token,raw,authentication,*,expected_prior):
        """Authenticated source actor attests external provenance; hashes alone
        do not establish it. CAS makes replacement explicit and auditable."""
        with self._tx() as db:
            actor=self._auth(db,token,{"source_authenticator"})
            prior=db.execute("SELECT MAX(id) FROM packets").fetchone()[0]
            if prior!=expected_prior:raise ValueError("stale packet version")
            if not isinstance(raw,dict) or not raw or set(raw)!=set(authentication):
                raise ValueError("authentication for every source required")
            raw=json.loads(_json(raw)); auth=json.loads(_json(authentication))
            registry={}
            for k,v in auth.items():
                if set(v)!={"raw_sha256","authenticity","source_locator"} or v["authenticity"] not in {"synthetic","authenticated"}:
                    raise ValueError("invalid source authentication")
                _nonempty(v["source_locator"],2000)
                registry[k]=SourceRecord(secrets.token_hex(16),v["raw_sha256"],v["authenticity"],actor["actor"],raw[k]["role"],raw[k]["format"])
            p=EvidencePacket(raw,registry)
            if any(p.documents[k]["raw_sha256"]!=v.raw_sha256 for k,v in registry.items()):
                raise ValueError("original hash mismatch")
            payload={"raw":raw,"registry":{k:asdict(v) for k,v in registry.items()},"authentication":auth,
                     "documents":p.documents,"facts":p.facts,"assurance_ready":p.assurance_ready,"credential_id":actor["id"]}
            idx=db.execute("INSERT INTO packets(fingerprint,payload,actor,recorded) VALUES(?,?,?,?)",
                           (p.fingerprint,_json(payload),actor["actor"],_now())).lastrowid
            return {"packet_id":idx,"fingerprint":p.fingerprint,"assurance_ready":p.assurance_ready}

    @staticmethod
    def _source_active(db,row):
        credential=json.loads(row["payload"])["credential_id"]
        return not db.execute("SELECT 1 FROM revocations WHERE credential_id=?",(credential,)).fetchone()

    @staticmethod
    def _check_predecessor(db,table,packet_id,expected,fact_id=None):
        if table=="operative_reviews":
            last=db.execute("SELECT MAX(id) FROM operative_reviews WHERE packet_id=? AND fact_id=?",(packet_id,fact_id)).fetchone()[0]
        else:
            last=db.execute("SELECT MAX(id) FROM model_reviews WHERE packet_id=?",(packet_id,)).fetchone()[0]
        if last!=expected:raise ValueError("stale review predecessor")

    def inspect(self,token,packet_id=None):
        with self._tx() as db:
            self._auth(db,token,ROLES)
            active=self._current(db)
            row=active if packet_id is None else db.execute("SELECT * FROM packets WHERE id=?",(packet_id,)).fetchone()
            if not row:raise ValueError("unknown packet")
            payload=json.loads(row["payload"])
            latest=row["id"]==active["id"]
            source_active=self._source_active(db,row)
            replay_state="not_checked_historical_or_revoked"
            ready=False
            if latest and source_active:
                try:
                    packet=self._restore(row)
                    replay_state="validated"
                    ready=bool(packet.assurance_ready)
                except ValueError:
                    replay_state="invalidated_projection_or_extraction_drift"
            return {"packet_id":row["id"],"current":latest and source_active and replay_state=="validated",
                    "latest_packet":latest,"source_authority_active":source_active,"replay_state":replay_state,
                    "assurance_ready":ready,"fingerprint":row["fingerprint"],
                    "documents":payload["documents"],"facts":payload["facts"],"authentication":payload["authentication"],"registry":payload["registry"],
                    "source_actor":row["actor"],"source_credential_id":payload["credential_id"],"recorded_at":row["recorded"]}

    def review_fact(self,token,packet_id,fact_id,key,*,scope,as_of,known_at,determination,interpretation,dependencies,conditions,exceptions,expected_previous=None):
        with self._tx() as db:
            actor=self._auth(db,token,{"operative_reviewer"})
            row=self._current(db)
            if row["id"]!=packet_id or not self._source_active(db,row):raise ValueError("stale or revoked packet")
            self._check_predecessor(db,"operative_reviews",packet_id,expected_previous,fact_id)
            p=self._restore(row)
            if determination not in {"operative","unresolved"} or type(scope) is not dict or type(dependencies) is not list:
                raise ValueError("invalid determination")
            _nonempty(interpretation,10000)
            if conditions not in {"reviewed_none_or_satisfied","unresolved"} or exceptions not in {"reviewed_none_or_resolved","unresolved"}:
                raise ValueError("invalid review state")
            matches=[x for x in p.facts if x["id"]==fact_id and x["identity"]["key"]==key]
            if len(matches)!=1:raise ValueError("unknown source fact")
            for ref in dependencies:verify_reference(p.documents,ref)
            review=OperativeReview(secrets.token_hex(16),actor["actor"],p.fingerprint,matches[0]["resolved_fingerprint"],
                    Scope(**scope),as_of,known_at,determination,interpretation,tuple(dependencies),conditions,exceptions)
            term=p.normalize(key,fact_id,review.scope,review,as_of=as_of,known_at=known_at)
            if determination=="operative" and term["status"]!="review_bound_term":
                raise ValueError("operative review cannot override assurance gate: "+term["reason"])
            idx=db.execute("INSERT INTO operative_reviews(packet_id,fact_id,key,payload,credential_id,recorded) VALUES(?,?,?,?,?,?)",
                           (packet_id,fact_id,key,_json({"review":asdict(review),"term":term}),actor["id"],_now())).lastrowid
            return {"review_id":idx,"term":term}

    def review_model(self,token,packet_id,*,assumptions,evidence,expected_previous=None):
        required={"approved_model","holdings","approval_scope","approvals","policy","exits","affected_holder"}
        with self._tx() as db:
            actor=self._auth(db,token,{"model_reviewer"})
            row=self._current(db)
            if row["id"]!=packet_id or not self._source_active(db,row):raise ValueError("stale or revoked packet")
            self._check_predecessor(db,"model_reviews",packet_id,expected_previous)
            p=self._restore(row)
            if not p.assurance_ready or type(assumptions) is not dict or set(assumptions)!=required or type(evidence) is not list or not evidence:
                raise ValueError("reviewable model evidence required")
            for ref in evidence:verify_reference(p.documents,ref)
            ass=json.loads(_json(assumptions))
            fingerprint=digest({"model":ass["approved_model"],**{k:ass[k] for k in ("holdings","approval_scope","approvals","policy")}})
            review=ModelReview(secrets.token_hex(16),actor["actor"],p.fingerprint,fingerprint,tuple(evidence))
            idx=db.execute("INSERT INTO model_reviews(packet_id,payload,credential_id,recorded) VALUES(?,?,?,?)",
                           (packet_id,_json({"review":asdict(review),"assumptions":ass}),actor["id"],_now())).lastrowid
            return {"model_review_id":idx}

    @staticmethod
    def _active(db,kind,review_id,packet_id):
        table={"operative":"operative_reviews","model":"model_reviews"}[kind]
        row=db.execute(f"SELECT * FROM {table} WHERE id=? AND packet_id=?",(review_id,packet_id)).fetchone()
        if not row:return None
        if db.execute("SELECT 1 FROM revocations WHERE credential_id=?",(row["credential_id"],)).fetchone():return None
        if db.execute("SELECT 1 FROM withdrawals WHERE kind=? AND review_id=?",(kind,review_id)).fetchone():return None
        # New review supersedes prior one, even if itself withdrawn.
        more=(db.execute(f"SELECT 1 FROM {table} WHERE packet_id=? AND fact_id=? AND id>?",(packet_id,row["fact_id"],review_id)).fetchone()
              if kind=="operative" else db.execute(f"SELECT 1 FROM {table} WHERE packet_id=? AND id>?",(packet_id,review_id)).fetchone())
        return None if more else row

    def withdraw_review(self,token,kind,review_id,reason):
        _nonempty(reason,10000)
        table={"operative":"operative_reviews","model":"model_reviews"}.get(kind)
        if not table:raise ValueError("unknown review kind")
        with self._tx() as db:
            actor=self._auth(db,token,{"admin"})
            if not db.execute(f"SELECT 1 FROM {table} WHERE id=?",(review_id,)).fetchone():raise ValueError("unknown review")
            db.execute("INSERT INTO withdrawals VALUES(?,?,?,?,?)",(kind,review_id,actor["actor"],reason,_now()))

    def _evaluate(self,db,row,review_id,model_review_id):
        if not self._source_active(db,row):raise ValueError("source authority revoked")
        p=self._restore(row)
        op=self._active(db,"operative",review_id,row["id"])
        mr=self._active(db,"model",model_review_id,row["id"])
        if not op or not mr:raise ValueError("superseded, revoked, withdrawn, or missing review")
        # AI-05: four-eyes, as the tranche journal enforces. The operative
        # term and the model it is evaluated in are reviewed by different
        # people (credential actors), not merely different credentials.
        actors={db.execute("SELECT actor FROM credentials WHERE id=?",(x["credential_id"],)).fetchone()["actor"].casefold()
                for x in (op,mr)}
        if len(actors)!=2:raise ValueError("separation of duties: operative and model reviews require distinct actors")
        op_payload=json.loads(op["payload"])
        model_payload=json.loads(mr["payload"])
        if not (self._replay_review(p,"operative",op,op_payload) and
                self._replay_review(p,"model",mr,model_payload)):
            raise ValueError("review interpretation drift; fresh authorized review required")
        o=op_payload["review"];o["scope"]=Scope(**o["scope"]);o["dependencies"]=tuple(o["dependencies"])
        r=OperativeReview(**o)
        m=model_payload;m["review"]["evidence"]=tuple(m["review"]["evidence"])
        return preference_impact(p,op["fact_id"],r.scope,r,as_of=r.as_of,known_at=r.known_at,
                                 model_review=ModelReview(**m["review"]),**m["assumptions"])

    def calculate(self,token,packet_id,review_id,model_review_id):
        with self._tx() as db:
            actor=self._auth(db,token,{"analyst"})
            row=self._current(db)
            if row["id"]!=packet_id:raise ValueError("stale packet")
            result=self._evaluate(db,row,review_id,model_review_id)
            idx=db.execute("INSERT INTO calculations(packet_id,review_id,model_id,result,credential_id,recorded) VALUES(?,?,?,?,?,?)",
                           (packet_id,review_id,model_review_id,_json(result),actor["id"],_now())).lastrowid
            return {"calculation_id":idx,"result":result}

    @staticmethod
    def _validate_issuance_ids(review_ids):
        if (type(review_ids) is not dict or set(review_ids)!={"price","shares","cash"} or
                any(type(v) is not int or v<1 for v in review_ids.values())):
            raise ValueError("exact issuance review IDs required")

    def _evaluate_issuance(self,db,packet_id,review_ids):
        self._validate_issuance_ids(review_ids)
        row=self._current(db)
        if row["id"]!=packet_id or not self._source_active(db,row):
            raise ValueError("stale or revoked packet")
        p=self._restore(row)
        reviews={}
        times=set()
        for key,review_id in review_ids.items():
            op=self._active(db,"operative",review_id,packet_id)
            if not op or op["key"]!=key:raise ValueError("missing, stale or wrong review")
            payload=json.loads(op["payload"])
            if not self._replay_review(p,"operative",op,payload):
                raise ValueError("review interpretation drift; fresh authorized review required")
            record=payload["review"]
            record["scope"]=Scope(**record["scope"]);record["dependencies"]=tuple(record["dependencies"])
            review=OperativeReview(**record)
            reviews[key]=(op["fact_id"],review)
            times.add((review.as_of,review.known_at))
        if len(times)!=1:
            result={"status":"unresolved","reason":"review_time_mismatch"}
        else:
            as_of,known_at=next(iter(times))
            result=issuance_reconciliation(p,reviews,as_of=as_of,known_at=known_at)
        return result

    def reconcile_issuance(self,token,packet_id,review_ids):
        """Authorized, reproducible read-only preview."""
        with self._tx() as db:
            self._auth(db,token,{"analyst"})
            result=self._evaluate_issuance(db,packet_id,review_ids)
            return {"packet_id":packet_id,"review_ids":dict(review_ids),"result":result,
                    "persisted_calculation":False}

    def calculate_issuance(self,token,packet_id,review_ids):
        """Append a conditional arithmetic conclusion only after live review replay."""
        with self._tx() as db:
            actor=self._auth(db,token,{"analyst"})
            result=self._evaluate_issuance(db,packet_id,review_ids)
            if result["status"]!="conditional_issuance_reconciliation":
                raise ValueError("unresolved issuance: "+result.get("reason","unsupported"))
            implementation=_issuance_implementation()
            recorded=_now()
            idx=db.execute("""INSERT INTO issuance_calculations
                (packet_id,price_review_id,shares_review_id,cash_review_id,result,methodology,policy,implementation,credential_id,recorded)
                VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (packet_id,review_ids["price"],review_ids["shares"],review_ids["cash"],_json(result),
                 ISSUANCE_METHOD,ISSUANCE_POLICY,implementation,actor["id"],recorded)).lastrowid
            return {"issuance_calculation_id":idx,"result":result,"recorded_at":recorded}

    def issuance_calculation(self,token,calculation_id):
        """Historical immutable result; re-evaluate all dependencies atomically."""
        with self._tx() as db:
            self._auth(db,token,ROLES)
            c=db.execute("SELECT * FROM issuance_calculations WHERE id=?",(calculation_id,)).fetchone()
            if not c:raise ValueError("unknown issuance calculation")
            ids={key:c[key+"_review_id"] for key in ("price","shares","cash")}
            reason=None
            if (c["methodology"],c["policy"],c["implementation"])!=(ISSUANCE_METHOD,ISSUANCE_POLICY,_issuance_implementation()):
                reason="implementation_or_policy_changed"
            if reason is None:
                try:
                    result=self._evaluate_issuance(db,c["packet_id"],ids)
                    if _json(result)!=c["result"]:reason="calculation_replay_changed"
                except (ValueError,KeyError,TypeError,ArithmeticError):
                    reason="source_or_review_dependency_invalid"
            reviews={}
            for key,rid in ids.items():
                row=db.execute("""SELECT r.recorded,r.payload,r.credential_id,c.actor
                    FROM operative_reviews r JOIN credentials c ON r.credential_id=c.id WHERE r.id=?""",(rid,)).fetchone()
                reviews[key]={"review_id":rid,"recorded_at":row["recorded"],"actor":row["actor"],
                              "credential_id":row["credential_id"],"review":json.loads(row["payload"])["review"]}
            source=db.execute("SELECT fingerprint,payload,actor,recorded FROM packets WHERE id=?",(c["packet_id"],)).fetchone()
            source_payload=json.loads(source["payload"])
            sources={key:{"authentication":auth,"registry":source_payload["registry"][key],
                          "projection_sha256":source_payload["documents"][key]["projection_sha256"]}
                     for key,auth in source_payload["authentication"].items()}
            return {"issuance_calculation_id":calculation_id,"current":reason is None,
                    "sources":sources,"source_packet_recorded_at":source["recorded"],
                    "source_packet_fingerprint":source["fingerprint"],"source_actor":source["actor"],
                    "invalidity_reason":reason,"packet_id":c["packet_id"],"reviews":reviews,
                    "recorded_at":c["recorded"],"credential_id":c["credential_id"],
                    "methodology":c["methodology"],"policy":c["policy"],"implementation":c["implementation"],
                    "historical_result":json.loads(c["result"])}

    def review_tranche(self,token,packet_id,*,mapping,decision,reason,expected_previous):
        """Explicit human adjudication; never a provider or automatic approval."""
        _nonempty(reason,10000)
        if decision not in {"approve","unresolved"}:raise ValueError("unknown review decision")
        with self._tx() as db:
            actor=self._auth(db,token,{"operative_reviewer"})
            row=self._current(db)
            if row["id"]!=packet_id or not self._source_active(db,row):
                raise ValueError("stale or revoked packet")
            last=db.execute("SELECT MAX(id) FROM tranche_reviews WHERE packet_id=?",(packet_id,)).fetchone()[0]
            if expected_previous!=last:raise ValueError("stale review predecessor")
            if decision=="approve":
                mapping=json.loads(_json(mapping))
                normalized=normalize_mapping(self._restore(row),mapping)
            else:
                if mapping is not None:raise ValueError("unresolved decision must not assert mapping")
                normalized=None
            payload={"mapping":mapping,"normalized":normalized,"reason":reason}
            recorded=_now()
            rid=db.execute("INSERT INTO tranche_reviews(packet_id,payload,decision,credential_id,recorded) VALUES(?,?,?,?,?)",
                           (packet_id,_json(payload),decision,actor["id"],recorded)).lastrowid
            return {"review_id":rid,"decision":decision,"recorded_at":recorded}

    def withdraw_tranche_review(self,token,review_id,reason):
        _nonempty(reason,10000)
        with self._tx() as db:
            actor=self._auth(db,token,{"admin"})
            if not db.execute("SELECT 1 FROM tranche_reviews WHERE id=?",(review_id,)).fetchone():
                raise ValueError("unknown tranche review")
            db.execute("INSERT INTO tranche_withdrawals VALUES(?,?,?,?)",(review_id,actor["actor"],reason,_now()))

    @staticmethod
    def _tranche_reviews(db,packet_id):
        return db.execute("""SELECT r.*,c.actor,
            EXISTS(SELECT 1 FROM revocations v WHERE v.credential_id=r.credential_id) AS revoked,
            EXISTS(SELECT 1 FROM tranche_withdrawals w WHERE w.review_id=r.id) AS withdrawn
            FROM tranche_reviews r JOIN credentials c ON r.credential_id=c.id
            WHERE r.packet_id=? ORDER BY r.id DESC""",(packet_id,)).fetchall()

    def tranche_review_history(self,token,packet_id):
        with self._tx() as db:
            self._auth(db,token,ROLES)
            if not db.execute("SELECT 1 FROM packets WHERE id=?",(packet_id,)).fetchone():
                raise ValueError("unknown packet")
            return [{**dict(r),"payload":json.loads(r["payload"])} for r in self._tranche_reviews(db,packet_id)]

    def _evaluate_tranche(self,db,packet_id,review_ids):
        if (type(review_ids) not in (list,tuple) or len(review_ids)!=2 or
                any(type(x) is not int or x<1 for x in review_ids) or review_ids[0]>=review_ids[1]):
            raise ValueError("two chronological distinct review IDs required")
        row=self._current(db)
        if row["id"]!=packet_id or not self._source_active(db,row):
            raise ValueError("stale or revoked packet")
        latest=self._tranche_reviews(db,packet_id)[:2][::-1]
        if [r["id"] for r in latest]!=list(review_ids) or any(r["decision"]!="approve" or r["revoked"] or r["withdrawn"] for r in latest):
            raise ValueError("current, active matching approvals required")
        if len({r["actor"].strip().casefold() for r in latest})!=2:
            raise ValueError("two distinct reviewer identities required")
        first,second=(json.loads(r["payload"]) for r in latest)
        if _json(first["mapping"])!=_json(second["mapping"]):
            raise ValueError("reviewers disagree on mapping")
        normalized=normalize_mapping(self._restore(row),first["mapping"])
        if any(_json(p["normalized"])!=_json(normalized) for p in (first,second)):
            raise ValueError("review interpretation drift")
        return calculate_scheduled(normalized)

    def calculate_tranche(self,token,packet_id,review_ids):
        with self._tx() as db:
            actor=self._auth(db,token,{"analyst"})
            result=self._evaluate_tranche(db,packet_id,review_ids)
            recorded=_now()
            idx=db.execute("""INSERT INTO tranche_calculations
                (packet_id,first_review_id,second_review_id,result,implementation,credential_id,recorded)
                VALUES (?,?,?,?,?,?,?)""",(packet_id,*review_ids,_json(result),_tranche_implementation(),actor["id"],recorded)).lastrowid
            return {"tranche_calculation_id":idx,"result":result,"recorded_at":recorded}

    def tranche_calculation(self,token,calculation_id):
        with self._tx() as db:
            self._auth(db,token,ROLES)
            c=db.execute("SELECT * FROM tranche_calculations WHERE id=?",(calculation_id,)).fetchone()
            if not c:raise ValueError("unknown tranche calculation")
            ids=[c["first_review_id"],c["second_review_id"]]
            reason=None
            if c["implementation"]!=_tranche_implementation():reason="implementation_changed"
            if reason is None:
                try:
                    if _json(self._evaluate_tranche(db,c["packet_id"],ids))!=c["result"]:
                        reason="calculation_replay_changed"
                except (ValueError,KeyError,TypeError,ArithmeticError):
                    reason="source_or_review_dependency_invalid"
            reviews=[{**dict(r),"payload":json.loads(r["payload"])} for r in self._tranche_reviews(db,c["packet_id"]) if r["id"] in ids]
            source=db.execute("SELECT * FROM packets WHERE id=?",(c["packet_id"],)).fetchone()
            payload=json.loads(source["payload"])
            return {"tranche_calculation_id":calculation_id,"current":reason is None,"invalidity_reason":reason,
                    "packet_id":c["packet_id"],"review_ids":ids,"reviews":reviews,"recorded_at":c["recorded"],
                    "analyst_credential_id":c["credential_id"],"implementation":c["implementation"],
                    "source_packet_fingerprint":source["fingerprint"],"sources":payload["authentication"],
                    "source_registry":payload["registry"],"historical_result":json.loads(c["result"])}

    def calculation(self,token,calculation_id):
        """Historical result is always retained; current validity is computed."""
        with self._tx() as db:
            self._auth(db,token,ROLES)
            c=db.execute("SELECT * FROM calculations WHERE id=?",(calculation_id,)).fetchone()
            if not c:raise ValueError("unknown calculation")
            p=self._current(db)
            current=p["id"]==c["packet_id"]
            if current:
                try:current=_json(self._evaluate(db,p,c["review_id"],c["model_id"]))==c["result"]
                except (ValueError,KeyError,TypeError):current=False
            return {"calculation_id":calculation_id,"current":current,"packet_id":c["packet_id"],
                    "review_id":c["review_id"],"model_review_id":c["model_id"],"recorded_at":c["recorded"],
                    "credential_id":c["credential_id"],"historical_result":json.loads(c["result"])}


    @staticmethod
    def _replay_review(packet,kind,row,payload):
        """Revalidate historical review payload without altering the record.
        A current snapshot and active credential are necessary, not sufficient:
        revised assurance/normalization logic may invalidate a stored term.
        """
        if not packet.assurance_ready:return False
        try:
            if kind=="operative":
                record=dict(payload["review"])
                record["scope"]=Scope(**record["scope"])
                record["dependencies"]=tuple(record["dependencies"])
                review=OperativeReview(**record)
                term=packet.normalize(row["key"],row["fact_id"],review.scope,review,
                                      as_of=review.as_of,known_at=review.known_at)
                return (_json(term)==_json(payload["term"]) and
                        (review.determination!="operative" or term["status"]=="review_bound_term"))
            record=dict(payload["review"])
            record["evidence"]=tuple(record["evidence"])
            review=ModelReview(**record)
            ass=payload["assumptions"]
            if not review.evidence or review.packet_fingerprint!=packet.fingerprint:return False
            for ref in review.evidence:verify_reference(packet.documents,ref)
            return review.model_fingerprint==digest({"model":ass["approved_model"],
                **{k:ass[k] for k in ("holdings","approval_scope","approvals","policy")}})
        except (ValueError,KeyError,TypeError,AttributeError,ArithmeticError):
            return False

    def review_history(self,token,packet_id):
        with self._tx() as db:
            self._auth(db,token,ROLES)
            source=db.execute("SELECT * FROM packets WHERE id=?",(packet_id,)).fetchone()
            if not source:raise ValueError("unknown packet")
            current=source["id"]==self._current(db)["id"] and self._source_active(db,source)
            packet=None
            if current:
                try:packet=self._restore(source)
                except ValueError:current=False
            result={}
            for kind,table in (("operative","operative_reviews"),("model","model_reviews")):
                items=[]
                for row in db.execute(f"SELECT r.*,c.actor FROM {table} r JOIN credentials c ON r.credential_id=c.id WHERE packet_id=? ORDER BY r.id",(packet_id,)):
                    w=db.execute("SELECT * FROM withdrawals WHERE kind=? AND review_id=?",(kind,row["id"])).fetchone()
                    payload=json.loads(row["payload"])
                    active=current and self._active(db,kind,row["id"],packet_id) is not None
                    items.append({"id":row["id"],"actor":row["actor"],"credential_id":row["credential_id"],"recorded_at":row["recorded"],
                                  "current":active and self._replay_review(packet,kind,row,payload),
                                  "withdrawal":dict(w) if w else None,"payload":payload})
                result[kind]=items
            return {"packet_id":packet_id,"reviews":result}


    def compare_versions(self,token,prior_id,current_id):
        """Immutable source/projection/fact version delta, not legal redline."""
        with self._tx() as db:
            self._auth(db,token,ROLES)
            a=db.execute("SELECT * FROM packets WHERE id=?",(prior_id,)).fetchone()
            b=db.execute("SELECT * FROM packets WHERE id=?",(current_id,)).fetchone()
            if not a or not b or prior_id>=current_id:raise ValueError("ordered packet versions required")
            older=json.loads(a["payload"]);newer=json.loads(b["payload"])
            changes=[]
            for k in sorted(set(older["documents"])|set(newer["documents"])):
                before=older["documents"].get(k);after=newer["documents"].get(k)
                def version(d):
                    return None if d is None else {key:d[key] for key in ("raw_sha256","projection_sha256","projection_state","role","format")}
                if version(before)!=version(after):
                    changes.append({"document_id":k,"prior":version(before),"current":version(after)})
            old_facts={f["id"]:f["resolved_fingerprint"] for f in older["facts"]}
            new_facts={f["id"]:f["resolved_fingerprint"] for f in newer["facts"]}
            delta=[{"fact_id":k,"prior_fingerprint":old_facts.get(k),"current_fingerprint":new_facts.get(k)}
                   for k in sorted(set(old_facts)|set(new_facts)) if old_facts.get(k)!=new_facts.get(k)]
            return {"prior_packet_id":prior_id,"current_packet_id":current_id,
                    "prior_fingerprint":a["fingerprint"],"current_fingerprint":b["fingerprint"],
                    "document_changes":changes,"fact_changes":delta,
                    "prior_determinations_reusable":False,"legal_equivalence_established":False}
