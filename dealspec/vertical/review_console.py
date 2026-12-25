"""Operator-hosted loopback review console for one explicitly granted packet.

Real sources are intentionally locked until independent renderer acceptance and
a verified visible-projection contract exist. No upload, raw HTML, public
network binding, or caller-supplied source authentication.
"""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from .evidence_store import EvidenceStore
from .scope import evidence
from .semantic import verify_reference

MAX_BODY=1_000_000
MAX_RESPONSE=12_000_000
ROLES={"operative_reviewer","analyst","admin"}
STATIC=Path(__file__).with_name("review_static")

class ReviewConsole:
    def __init__(self,store,packet_id,fingerprint,credential_ids):
        if type(packet_id) is not int or packet_id<1 or not re.fullmatch(r"[0-9a-f]{64}",fingerprint):
            raise ValueError("exact packet ID and fingerprint required")
        ids=frozenset(credential_ids)
        if not ids or any(not re.fullmatch(r"[0-9a-f]{32}",i) for i in ids):
            raise ValueError("explicit credential IDs required")
        self.store,self.packet_id,self.fingerprint,self.credentials=store,packet_id,fingerprint,ids

    def _access(self,token,roles=ROLES,*,current=False):
        # Trusted operator creates the grant; request cannot expand it. Journal
        # credential authority and exact packet identity are checked every time.
        with self.store._tx() as db:
            c=self.store._auth(db,token,roles)
            if c["id"] not in self.credentials:raise PermissionError("packet access denied")
            row=db.execute("SELECT * FROM packets WHERE id=?",(self.packet_id,)).fetchone()
            if not row or row["fingerprint"]!=self.fingerprint:
                raise PermissionError("packet access denied")
            p=json.loads(row["payload"])
            if (not p["authentication"] or set(p["authentication"])!=set(p["raw"]) or
                    any(a["authenticity"]!="synthetic" for a in p["authentication"].values())):
                raise PermissionError("real sources locked pending renderer acceptance")
            # Only plain text synthetic originals in this console. Never serve
            # raw HTML, rich documents or uncertain projections to the browser.
            for key,raw in p["raw"].items():
                content=raw.get("content")
                if (raw.get("format")!="text" or not isinstance(content,str) or
                    hashlib.sha256(content.encode("utf-8")).hexdigest()!=p["authentication"][key]["raw_sha256"]):
                    raise PermissionError("unsupported synthetic original")
            live=self.store._current(db)["id"]==self.packet_id and self.store._source_active(db,row)
            if current and not live:raise PermissionError("source not current")
            return {"actor":c["actor"],"role":c["role"]},p,live

    def state(self,token):
        actor,_,live=self._access(token)
        state=self.store.inspect(token,self.packet_id)
        actor,p,now_live=self._access(token)
        view=live and now_live and state["current"] and state["assurance_ready"]
        # Historical calculations remain retrievable by authorized synthetic
        # reviewers, but source viewing is withdrawn when the source is stale.
        docs=[]
        if view:
            for key,d in state["documents"].items():
                docs.append({"id":key,"role":d["role"],"raw_sha256":d["raw_sha256"],
                    "projection_sha256":d["projection_sha256"],"original":p["raw"][key]["content"],
                    "sections":[{k:s[k] for k in ("id","start","end","text")} for s in d["sections"]]})
        history=self.store.tranche_review_history(token,self.packet_id)
        self._access(token)
        with self.store._tx() as db:
            results=[r["id"] for r in db.execute("SELECT id FROM tranche_calculations WHERE packet_id=? ORDER BY id DESC LIMIT 100",(self.packet_id,))]
            # Exact packet-scoped immutable withdrawal and revocation records.
            withdrawals=[dict(r) for r in db.execute("""SELECT w.review_id,w.actor,w.reason,w.recorded
                FROM tranche_withdrawals w JOIN tranche_reviews r ON w.review_id=r.id WHERE r.packet_id=? ORDER BY w.review_id""",(self.packet_id,))]
        _,_,final_live=self._access(token)
        view=view and final_live
        if not view:docs=[]
        latest=history[:2]
        if not view:review_status="source_unavailable"
        elif len(latest)<2:review_status="two_reviews_required"
        elif any(r["revoked"] or r["withdrawn"] or r["decision"]!="approve" for r in latest):review_status="unresolved_or_inactive"
        elif latest[0]["actor"].strip().casefold()==latest[1]["actor"].strip().casefold():review_status="distinct_reviewers_required"
        elif latest[0]["payload"]["mapping"]!=latest[1]["payload"]["mapping"]:review_status="mapping_disagreement"
        else:review_status="matching_recorded_approvals_pending_replay"
        return {"identity":actor,"packet_id":self.packet_id,"fingerprint":self.fingerprint,
            "mode":"synthetic_only","source_view_eligible":bool(view),"documents":docs,
            "reviews":history,"withdrawals":withdrawals,"review_status":review_status,"result_ids":results,
            "real_source_access":"disabled_pending_independent_renderer_acceptance"}

    def reference(self,token,body):
        actor,_,_=self._access(token,{"operative_reviewer"},current=True)
        if set(body)!={"document_id","section_id","start","end"}:raise ValueError("exact selection fields required")
        s=self.store.inspect(token,self.packet_id)
        if not s["current"] or not s["assurance_ready"]:raise ValueError("source unavailable")
        d=s["documents"].get(body["document_id"])
        if not d:raise ValueError("unknown document")
        sec=next((x for x in d["sections"] if x["id"]==body["section_id"]),None)
        a,b=body["start"],body["end"]
        if not sec or type(a) is not int or type(b) is not int or not 0<=a<b<=len(sec["text"]) or b-a>1600:
            raise ValueError("invalid section-relative Unicode selection")
        ref=verify_reference(s["documents"],evidence(d,sec,a,b))
        self._access(token,{"operative_reviewer"},current=True)
        return ref

    def review(self,token,body):
        self._access(token,{"operative_reviewer"},current=True)
        if set(body)!={"mapping","decision","reason","expected_previous","confirm"} or body["confirm"] is not True:
            raise ValueError("explicit reviewer confirmation required")
        if body["expected_previous"] is not None and (type(body["expected_previous"]) is not int or body["expected_previous"]<1):
            raise ValueError("invalid predecessor")
        return self.store.review_tranche(token,self.packet_id,mapping=body["mapping"],decision=body["decision"],
            reason=body["reason"],expected_previous=body["expected_previous"])

    def calculate(self,token,body):
        self._access(token,{"analyst"},current=True)
        if set(body)!={"review_ids"}:raise ValueError("exact review IDs required")
        return self.store.calculate_tranche(token,self.packet_id,body["review_ids"])

    def result(self,token,idx):
        self._access(token)
        with self.store._tx() as db:
            self.store._auth(db,token,ROLES)
            if not db.execute("SELECT 1 FROM tranche_calculations WHERE id=? AND packet_id=?",(idx,self.packet_id)).fetchone():
                raise PermissionError("record unavailable")
        result=self.store.tranche_calculation(token,idx)
        self._access(token)
        return result

    def withdraw(self,token,body):
        self._access(token,{"admin"})
        if set(body)!={"review_id","reason","confirm"} or body["confirm"] is not True or type(body["review_id"]) is not int:
            raise ValueError("explicit withdrawal required")
        with self.store._tx() as db:
            self.store._auth(db,token,{"admin"})
            if not db.execute("SELECT 1 FROM tranche_reviews WHERE id=? AND packet_id=?",(body["review_id"],self.packet_id)).fetchone():
                raise PermissionError("record unavailable")
        self.store.withdraw_tranche_review(token,body["review_id"],body["reason"])
        return {"withdrawn_review_id":body["review_id"]}


def handler(console, *, diligence=False):
    class Handler(BaseHTTPRequestHandler):
        # Do not log credentials, identifiers, or document requests.
        def log_message(self,*args):pass
        def setup(self):
            super().setup();self.connection.settimeout(10)
        def bytes_response(self,code,content,mime):
            self.send_response(code)
            for k,v in {"Content-Type":mime,"Content-Length":str(len(content)),"Cache-Control":"no-store",
                "Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
                "X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY","Referrer-Policy":"no-referrer",
                "Cross-Origin-Resource-Policy":"same-origin","Connection":"close"}.items():self.send_header(k,v)
            self.end_headers();self.wfile.write(content);self.close_connection=True
        def json_response(self,code,value):
            raw=json.dumps(value,ensure_ascii=False,allow_nan=False).encode()
            if len(raw)>MAX_RESPONSE:code=413;raw=b'{"error":"response exceeds bound"}'
            self.bytes_response(code,raw,"application/json; charset=utf-8")
        def origin_ok(self,post=False):
            host="127.0.0.1:"+str(self.server.server_port)
            if self.headers.get_all("Host")!=[host]:return False
            origins=self.headers.get_all("Origin") or []
            if post:return origins==["http://"+host]
            return not origins or origins==["http://"+host]
        def credential(self):
            values=self.headers.get_all("Authorization") or []
            if len(values)!=1 or not re.fullmatch(r"Bearer [0-9a-f]{64}",values[0]):
                raise PermissionError("credential required")
            return values[0][7:]
        def dispatch(self,post=False):
            if not self.origin_ok(post):return self.json_response(403,{"error":"access denied"})
            path=urlsplit(self.path)
            if path.query or path.fragment:return self.json_response(404,{"error":"not found"})
            if not post and path.path in {"/","/app.js","/style.css"}:
                name,mime={"/":("diligence.html" if diligence else "index.html","text/html"),"/app.js":("diligence.js" if diligence else "app.js","text/javascript"),"/style.css":("style.css","text/css")}[path.path]
                return self.bytes_response(200,(STATIC/name).read_bytes(),mime+"; charset=utf-8")
            try:
                token=self.credential()
                if diligence and (post or path.path!="/api/state"):
                    return self.json_response(404,{"error":"not found"})
                if post:
                    if self.headers.get("Transfer-Encoding") is not None or self.headers.get_all("Content-Type")!=["application/json"]:
                        raise ValueError("JSON required")
                    lengths=self.headers.get_all("Content-Length") or []
                    if len(lengths)!=1 or not lengths[0].isdecimal() or len(lengths[0])>8 or not 0<int(lengths[0])<=MAX_BODY:
                        return self.json_response(413,{"error":"request exceeds bound"})
                    body=json.loads(self.rfile.read(int(lengths[0])))
                    if type(body) is not dict:raise ValueError("object required")
                    fn={"/api/reference":console.reference,"/api/review":console.review,
                        "/api/calculate":console.calculate,"/api/withdraw":console.withdraw}.get(path.path)
                    if fn is None:return self.json_response(404,{"error":"not found"})
                    data=fn(token,body)
                elif path.path=="/api/state":data=console.state(token)
                elif re.fullmatch(r"/api/result/[1-9][0-9]{0,17}",path.path):
                    data=console.result(token,int(path.path.rsplit("/",1)[-1]))
                else:return self.json_response(404,{"error":"not found"})
                self.json_response(200,data)
            except PermissionError:self.json_response(403,{"error":"access denied or source locked"})
            except (ValueError,KeyError,TypeError,ArithmeticError,RecursionError):
                self.json_response(400,{"error":"invalid, stale or unresolved request"})
        def do_GET(self):self.dispatch()
        def do_POST(self):self.dispatch(True)
    return Handler

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("journal");p.add_argument("--packet",type=int)
    p.add_argument("--fingerprint");p.add_argument("--diligence-config");p.add_argument("--diligence-sha256");p.add_argument("--allow-credential",action="append",required=True)
    p.add_argument("--port",type=int,default=8766);a=p.parse_args()
    diligence=a.diligence_config is not None or a.diligence_sha256 is not None
    if diligence:
        if not a.diligence_config or not a.diligence_sha256 or a.packet is not None or a.fingerprint is not None:
            p.error("diligence requires config and digest, not packet or fingerprint")
        from .diligence_view import DiligenceConsole
        console=DiligenceConsole(EvidenceStore(a.journal),a.diligence_config,a.diligence_sha256,a.allow_credential)
    else:
        if a.packet is None or a.fingerprint is None:p.error("packet and fingerprint required")
        console=ReviewConsole(EvidenceStore(a.journal),a.packet,a.fingerprint,a.allow_credential)
    # Local operator development console; no public listener or real source
    # flag. Real deployment requires TLS/identity and renderer security acceptance.
    with HTTPServer(("127.0.0.1",a.port),handler(console,diligence=diligence)) as server:
        print(("Local private diligence console" if diligence else "Local synthetic review console")+": http://127.0.0.1:"+str(server.server_port),flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass

if __name__=="__main__":main()
