"""Restricted subprocess only: lexical+DOM comparison and optional geometry.

No source or geometry result here constitutes assurance. Never invoke against
real documents outside the launcher isolation boundary.
"""
import sys
import os
if os.environ.get("DEALSPEC_SYNTHETIC_DIAGNOSTICS")=="1":
    sys.stderr.write("DEALSPEC_STAGE=worker_interpreter_ready\n");sys.stderr.flush()
import hashlib
from pathlib import Path
from html.parser import HTMLParser
from html import unescape
import json
import re
import socket
import struct

MAX_INPUT=2_000_000
MAX_NODES=30_000
MAX_CHARS=300_000
# SEC raw envelope metadata is not part of the rendered HTML. Exact slice only;
# doctype, comments, CSS and all body markup are retained. No repair by regex.
ENVELOPE=re.compile(r"\A\s*<DOCUMENT>\s*<TYPE>[^<>\r\n]{1,100}\s*<SEQUENCE>\d{1,9}\s*<FILENAME>[^<>\r\n]{1,300}\s*(?:<DESCRIPTION>[^<>\r\n]{0,500}\s*)?<TEXT>\s*(?P<html>[\s\S]*?)\s*</TEXT>\s*</DOCUMENT>\s*\Z",re.I)
IGNORED={"head","title","script","style","template","noscript"}
def compact(s):return "".join(c for c in s if not c.isspace())

class Lexical(HTMLParser):
    def __init__(self,source,base):
        super().__init__(convert_charrefs=False)
        self.source=source;self.base=base;self.starts=[0]+[m.end() for m in re.finditer("\n",source)]
        self.hidden=[];self.runs=[];self.events=0
    def add(self,value,raw):
        self.events+=1
        if self.events>MAX_NODES*8:raise ValueError("lexical event bound")
        if self.hidden:return
        line,col=self.getpos();pos=self.starts[line-1]+col
        if self.source[pos:pos+len(raw)]!=raw:raise ValueError("source offset mismatch")
        # Whole entity token spans; no invented per-character offsets.
        if compact(value):
            self.runs.append((value,self.base+pos,self.base+pos+len(raw),value==raw))
    def handle_data(self,data):self.add(data,data)
    def handle_entityref(self,n):self.add(unescape("&"+n+";"),"&"+n+";")
    def handle_charref(self,n):self.add(unescape("&#"+n+";"),"&#"+n+";")
    def handle_starttag(self,t,a):
        if t in IGNORED:self.hidden.append(t)
    def handle_endtag(self,t):
        if self.hidden and t==self.hidden[-1]:self.hidden.pop()

def source_runs(source):
    m=ENVELOPE.fullmatch(source)
    html=m["html"] if m else source;base=m.start("html") if m else 0
    parser=Lexical(html,base);parser.feed(html);parser.close()
    if parser.hidden:raise ValueError("unclosed non-body element")
    return html,parser.runs,bool(m)

def candidate_table_grid(table):
    """Bounded tolerant-DOM grid, not rendered alignment or semantic headers.

    Empty cells still consume columns. Reject ambiguous spans, holes, ragged
    rows, row-group crossings and unfamiliar structures rather than guessing.
    """
    groups=[]
    direct=[]
    for child in table:
        if not isinstance(child.tag,str):continue
        tag=child.tag.lower()
        if tag=="tr":
            direct.append(child)
        elif tag in ("thead","tbody","tfoot"):
            if direct:groups.append(direct);direct=[]
            rows=[r for r in child if isinstance(r.tag,str)]
            if any(r.tag.lower()!="tr" for r in rows):return {}
            groups.append(rows)
        elif tag not in ("caption","colgroup","col"):return {}
    if direct:groups.append(direct)
    if sum(map(len,groups))>512:return {}
    grid={};occupied=set();row_index=0;end_columns=[]
    def span(cell,key):
        value=cell.get(key)
        if value is None:return 1
        if not re.fullmatch(r"[1-9][0-9]{0,2}",value):raise ValueError("unsupported span")
        count=int(value)
        if count>128:raise ValueError("span bound")
        return count
    try:
        for group in groups:
            for index,row in enumerate(group):
                col=0
                for cell in row:
                    if not isinstance(cell.tag,str):continue
                    if cell.tag.lower() not in ("td","th"):return {}
                    rs,cs=span(cell,"rowspan"),span(cell,"colspan")
                    if index+rs>len(group):return {}
                    while (row_index,col) in occupied:col+=1
                    if col+cs>128:return {}
                    slots={(r,c) for r in range(row_index,row_index+rs) for c in range(col,col+cs)}
                    if occupied & slots or len(occupied)+len(slots)>32768:return {}
                    occupied.update(slots)
                    grid[cell]={"row":row_index,"row_end":row_index+rs,
                                "column_start":col,"column_end":col+cs}
                    col+=cs
                columns={c for r,c in occupied if r==row_index}
                width=max(columns,default=-1)+1
                if columns!=set(range(width)) or not width:return {}
                end_columns.append(width)
                row_index+=1
        if not end_columns or len(set(end_columns))!=1:return {}
        for position in grid.values():position["width"]=end_columns[0]
        return grid
    except ValueError:return {}

def structure(html):
    from lxml import etree
    parser=etree.HTMLParser(recover=True,no_network=True,huge_tree=False,encoding="utf-8")
    root=etree.fromstring(html.encode("utf-8"),parser)
    if root is None:raise ValueError("no document tree")
    nodes=[]
    def walk(e,path=(),table=None,row=None,cell=None,grid=None):
        if len(path)>128:raise ValueError("DOM depth bound")
        if not isinstance(e.tag,str) or e.tag.lower() in IGNORED:return
        tag=e.tag.lower()
        # These are tolerant-parser DOM paths, *not* rendered coordinates,
        # logical grid indexes, or interpretations of header relationships.
        if tag=="table":
            table=list(path);row=None;cell=None;grid=candidate_table_grid(e)
        elif tag=="tr":
            row=list(path);cell=None
        elif tag in ("td","th"):
            cell={"path":list(path),"tag":tag,"declared_rowspan":e.get("rowspan"),
                  "declared_colspan":e.get("colspan"),
                  "candidate_grid":grid.get(e) if grid is not None else None}
        def add(text,node_path,kind):
            if text and compact(text):
                context=None if table is None else {"table_path":table,"row_path":row,"cell":cell}
                nodes.append({"text":text,"path":list(node_path),"kind":kind,"table_context":context})
        add(e.text,path,"text")
        for i,k in enumerate(e):
            walk(k,path+(i,),table,row,cell,grid)
            # A tail belongs to its parent's context, not the preceding cell.
            add(k.tail,path+(i,),"tail")
            if len(nodes)>MAX_NODES:raise ValueError("DOM node bound")
    walk(root)
    return nodes,{"parser":"libxml2 tolerant HTML (not HTML5)","diagnostics":len(parser.error_log),
                  "tables":len(root.xpath("//table")),"cells":len(root.xpath("//td|//th"))}

# Fixed trusted automation script. Document JavaScript disabled in browser
# context; browser and driver run in a separate mount/PID/network namespace.
GEOMETRY=r"""() => {
 const walker=document.createTreeWalker(document.body||document.documentElement,NodeFilter.SHOW_TEXT);
 const nodes=[]; let n, chars=0, rectCount=0;
 const tables=document.getElementsByTagName('table');
 while(n=walker.nextNode()){
   if(!n.data.trim()) continue;
   const e=n.parentElement;
   if(!e||e.closest('head,title,script,style,template,noscript'))continue;
   chars+=n.data.length; if(nodes.length>=30000||chars>300000)throw Error('DOM limit');
   const reasons=new Set(); let a=e;
   while(a){
     const s=getComputedStyle(a);
     if(s.display==='none'||s.visibility!=='visible'||Number(s.opacity)<1||s.contentVisibility==='hidden')reasons.add('hidden_or_translucent_ancestor');
     if(s.clip!=='auto'||s.clipPath!=='none'||s.overflowX!=='visible'||s.overflowY!=='visible')reasons.add('clipping_or_scroll_context');
     if(s.position!=='static'||s.transform!=='none'||s.filter!=='none'||s.mixBlendMode!=='normal'||s.textShadow!=='none'||s.zIndex!=='auto')reasons.add('complex_paint_context');
     if(s.textTransform!=='none'||s.direction!=='ltr'||s.writingMode!=='horizontal-tb'||s.fontSize==='0px'||parseFloat(s.fontSize)<8)reasons.add('glyph_or_direction_uncertainty');
     for(const p of ['::before','::after']){const c=getComputedStyle(a,p).content;if(c!=='none'&&c!=='normal')reasons.add('generated_content');}
     a=a.parentElement;
   }
   const cs=getComputedStyle(e);
   // Color is only a conservative uncertainty signal, not pixel contrast certification.
   if(!['rgb(0, 0, 0)','rgb(0, 0, 128)'].includes(cs.color))reasons.add('color_requires_review');
   a=e; while(a){const s=getComputedStyle(a);if(!['rgba(0, 0, 0, 0)','rgb(255, 255, 255)'].includes(s.backgroundColor)||s.backgroundImage!=='none')reasons.add('background_requires_review');a=a.parentElement;}
   const range=document.createRange();range.selectNodeContents(n);
   const rects=Array.from(range.getClientRects()).map(r=>[r.x+scrollX,r.y+scrollY,r.width,r.height]);
   rectCount+=rects.length;if(rectCount>100000)throw Error('rect limit');
   if(!rects.length||rects.some(r=>r[2]<=0||r[3]<=0))reasons.add('zero_or_missing_geometry');
   // Hit-test sampled visible boxes only; offscreen and unobserved pixels are not certified.
   for(const [x,y,w,h] of rects){const sx=x-scrollX+w/2,sy=y-scrollY+h/2;
     if(sx<0||sy<0||sx>=innerWidth||sy>=innerHeight){reasons.add('offscreen_not_hit_tested');continue;}
     const top=document.elementFromPoint(sx,sy);
     if(!top||!(top===e||e.contains(top)))reasons.add('possible_occlusion');
   }
   const cell=e.closest('td,th'); const row=cell&&cell.closest('tr'); const table=row&&row.closest('table');
   const tableInfo=cell?{table:Array.from(tables).indexOf(table),row:row.rowIndex,cell:cell.cellIndex,rowspan:cell.rowSpan,colspan:cell.colSpan}:null;
   if(cell)reasons.add('table_relationship_review_required');
   nodes.push({text:n.data,rects,reasons:Array.from(reasons).sort(),table:tableInfo});
 }
 return {nodes,viewport:[innerWidth,innerHeight],tables:tables.length};
}"""

def process_cgroup(proc_dir):
    """Return the cgroup v2 path of one /proc entry, or None when unreadable."""
    try:
        for line in (proc_dir/"cgroup").read_text().splitlines():
            if line.startswith("0::"):return line[3:]
    except OSError:
        return None
    return None

def cgroup_within(path,scope):
    return path is not None and (path==scope or path.startswith(scope.rstrip("/")+"/"))

def chromium_sandbox_observation(proc_root=None,cgroup_scope=None):
    """Conservative kernel evidence, not a complete sandbox penetration test.

    The browser broker and a worker-side negative control can run Chromium at
    the same time on one host. ``cgroup_scope`` (a cgroup v2 path such as
    ``/system.slice/x.service``) restricts the observation to one resource
    boundary so neither is counted as the other's browser.
    """
    from pathlib import Path
    import os
    proc_root=Path(proc_root) if proc_root is not None else Path("/proc")
    browser=[]; renderers=[]; others=[]; unreadable=[]
    for p in proc_root.iterdir():
        if not p.name.isdecimal():continue
        if cgroup_scope is not None and not cgroup_within(process_cgroup(p),cgroup_scope):continue
        stage="cmdline"
        try:
            argv=chromium_process_argv((p/"cmdline").read_bytes())
            if not argv or b"headless_shell" not in argv[0] and b"chrome-headless-shell" not in argv[0]:continue
            stage="status"
            status=dict(line.split(":",1) for line in (p/"status").read_text().splitlines() if ":" in line)
            try:apparmor=(p/"attr/apparmor/current").read_text().strip()
            except OSError:apparmor="unavailable"
            try:executable=os.readlink(p/"exe")
            except OSError:executable="unavailable"
            process_type=next((x for x in argv if x.startswith(b"--type=")),None)
            stage="namespaces"
            # NSpid lists this process's pid in every pid namespace from the
            # observer's down to its own, so its length is the namespace depth.
            # It is in world-readable status, unlike ns links, which need ptrace
            # access that a non-dumpable sandboxed renderer refuses an
            # unprivileged observer.
            nspid=status.get("NSpid","").split()
            if not nspid:raise ValueError("NSpid unavailable")
            def ns_link(kind):
                try:return os.readlink(p/"ns"/kind)
                except PermissionError:return "unavailable"
            cap_eff=status.get("CapEff","").strip()
            kind=(process_type or b"--type=browser")[len(b"--type="):].decode("ascii","replace")
            try:cap_eff_int=int(cap_eff,16)
            except ValueError:cap_eff_int=0
            row={"no_new_privs":status.get("NoNewPrivs","").strip(),
                 "seccomp":status.get("Seccomp","").strip(),
                 "process_type":kind,
                 "cap_eff":cap_eff,"cap_prm":status.get("CapPrm","").strip(),"cap_bnd":status.get("CapBnd","").strip(),
                 "cap_sys_admin_effective":bool(cap_eff_int & (1<<21)),
                 "filters":int(status.get("Seccomp_filters","-1").strip()),
                 "pidns":ns_link("pid"),"userns":ns_link("user"),"pidns_depth":len(nspid),
                 "executable":executable,
                 "unsafe_flag":any(x in {b"--no-sandbox",b"--disable-seccomp-filter-sandbox",b"--disable-namespace-sandbox"} for x in argv),
                 "apparmor_label":apparmor}
            if process_type==b"--type=renderer":renderers.append(row)
            elif process_type is None:browser.append(row)
            else:others.append(row)
        except (OSError,ValueError) as exc:
            # A Chromium process whose state cannot be read is recorded by stage
            # and errno only, so an observer permission gap is distinguishable
            # from an absent renderer. It never counts as sandbox evidence.
            if stage!="cmdline":
                unreadable.append({"stage":stage,"errno":getattr(exc,"errno",None)})
            continue
    supported=len(browser)==1 and bool(renderers) and not browser[0]["unsafe_flag"] and all(
        not r["unsafe_flag"] and r["no_new_privs"]=="1" and r["seccomp"]=="2"
        and browser[0]["filters"]>=0 and r["filters"]>browser[0]["filters"]
        and renderer_namespace_separated(r,browser[0])
        for r in renderers) and not any(o["unsafe_flag"] for o in others)
    # Independent review 8003606881: evidence must cover every Chromium process
    # type present (zygote, utility, GPU, ...), not only browser and renderers.
    inventory={}
    for row in browser+renderers+others:inventory[row["process_type"]]=inventory.get(row["process_type"],0)+1
    return {"supported":supported,"browser_processes":len(browser),"renderer_processes":len(renderers),
            "other_processes":len(others),"process_inventory":inventory,
            "browser":browser,"renderers":renderers,"others":others,"unreadable_processes":unreadable}

def renderer_namespace_separated(renderer,browser):
    """True when kernel evidence shows the renderer outside the browser's namespaces.

    A deeper pid namespace (NSpid) proves nesting without privilege. Readable
    namespace links that differ also count; an unreadable link never does.
    """
    def known_and_differs(kind):
        a,b=renderer.get(kind),browser.get(kind)
        return a not in {None,"unavailable"} and b not in {None,"unavailable"} and a!=b
    return (renderer.get("pidns_depth",0)>browser.get("pidns_depth",0)
            or known_and_differs("pidns") or known_and_differs("userns"))

def chromium_process_argv(raw):
    """Normalize ordinary argv and Chromium's rewritten single-string cmdline."""
    fields=[part for part in raw.split(b"\0") if part]
    if len(fields)==1:return fields[0].split()
    return fields

DOCUMENT_URL="https://renderer.invalid/document"
CSP="sandbox; default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src data:; object-src 'none'; base-uri 'none'; form-action 'none'; frame-src 'none'; font-src 'none'; connect-src 'none'; frame-ancestors 'none'"

def geometry_failure_code(exc, *, refresh_attempted=False):
    """Classify a trusted browser operation without retaining exception text."""
    message=str(exc)
    if "DOM limit" in message:return "geometry_dom_limit"
    if "rect limit" in message:return "geometry_rect_limit"
    name=type(exc).__name__
    if name=="TimeoutError":return "geometry_timeout"
    if name=="TargetClosedError":return "geometry_browser_closed"
    if name=="Error":
        lowered=message.casefold()
        if "execution context was destroyed" in lowered and refresh_attempted:return "geometry_refresh_context_destroyed"
        if "execution context was destroyed" in lowered:return "geometry_context_destroyed"
        if "target page, context or browser has been closed" in lowered:return "geometry_browser_closed"
        if "page crashed" in lowered:return "geometry_browser_crashed"
        if "maximum call stack size exceeded" in lowered:return "geometry_js_stack_limit"
        if "out of memory" in lowered:return "geometry_memory_error"
        if "evaluation failed: typeerror:" in lowered:return "geometry_js_type_error"
        if "evaluation failed: rangeerror:" in lowered:return "geometry_js_range_error"
        if "evaluation failed: referenceerror:" in lowered:return "geometry_js_reference_error"
        if "evaluation failed: syntaxerror:" in lowered:return "geometry_js_syntax_error"
        if "evaluation failed:" in lowered:return "geometry_js_error"
        return "geometry_playwright_error"
    return "geometry_unclassified_error"

def connect_broker(client,socket_path,*,deadline_seconds=45,sleep=None,clock=None):
    """Connect to the broker, waiting while systemd starts its next instance.

    Each broker instance serves one document and exits; between instances the
    socket is briefly absent or refusing. Only those two conditions are retried,
    within a fixed deadline. Every other error fails closed immediately.
    """
    import time
    sleep=sleep or time.sleep; clock=clock or time.monotonic
    deadline=clock()+deadline_seconds
    while True:
        try:
            client.connect(socket_path)
            return
        except (FileNotFoundError,ConnectionRefusedError):
            if clock()>=deadline:raise
            sleep(0.1)

def geometry(html):
    socket_path=os.environ.get("DEALSPEC_BROWSER_SOCKET")
    if not socket_path:raise RuntimeError("renderer_stage:browser_runtime")
    payload=json.dumps({"html":html},ensure_ascii=False,separators=(",",":")).encode("utf-8")
    if len(payload)>2_100_000:raise RuntimeError("renderer_stage:geometry_dom_limit")
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(35)
            connect_broker(client,socket_path)
            client.sendall(struct.pack(">I",len(payload))+payload)
            header=bytearray()
            while len(header)<4:
                part=client.recv(4-len(header))
                if not part:raise OSError("short browser response header")
                header.extend(part)
            size=struct.unpack(">I",header)[0]
            if not 1<=size<=24_000_000:raise OSError("browser response exceeded bound")
            raw=bytearray()
            while len(raw)<size:
                part=client.recv(min(65536,size-len(raw)))
                if not part:raise OSError("short browser response")
                raw.extend(part)
        result=json.loads(raw)
    except Exception:
        raise RuntimeError("renderer_stage:browser_runtime") from None
    if not isinstance(result,dict) or type(result.get("ok")) is not bool:
        raise RuntimeError("renderer_stage:browser_runtime")
    if result["ok"] is False:
        stage=result.get("stage")
        if not isinstance(stage,str) or not re.fullmatch(r"[a-z_]{1,64}",stage):
            stage="geometry_unclassified_error"
        raise RuntimeError("renderer_stage:"+stage)
    observations=result.get("observations")
    version=result.get("browser_version")
    sandbox=result.get("sandbox_observation")
    if not isinstance(observations,list) or len(observations)!=2 or not isinstance(version,str) or not isinstance(sandbox,dict):
        raise RuntimeError("renderer_stage:browser_runtime")
    try:worker_apparmor=Path("/proc/self/attr/apparmor/current").read_text().strip()
    except OSError:worker_apparmor="unavailable"
    return observations,version,{**sandbox,"worker_apparmor_label":worker_apparmor}

def align(runs,nodes):
    # Compare the complete nonspace source and DOM sequences first: no
    # substring search, first-hit guessing or duplicate-quote remapping.
    a="".join(compact(x[0]) for x in runs); b="".join(compact(x["text"]) for x in nodes)
    if len(a)>MAX_CHARS or len(b)>MAX_CHARS:raise ValueError("text bound")
    if a!=b:return None
    intervals=[];offset=0
    for value,start,end,literal in runs:
        k=len(compact(value));intervals.append((offset,offset+k,start,end,value,literal));offset+=k
    out=[];offset=0;index=0
    for node in nodes:
        length=len(compact(node["text"]));end=offset+length;spans=[]
        while index<len(intervals) and intervals[index][1]<=offset:index+=1
        j=index
        while j<len(intervals) and intervals[j][0]<end:
            lo,hi,s,t,value,literal=intervals[j]
            # exact raw run span if fully covered; a split run may only be
            # mapped by exact literal nonspace characters.
            left=max(lo,offset)-lo;right=min(hi,end)-lo
            if left==0 and right==hi-lo:spans.append([s,t])
            elif literal:
                positions=[k for k,c in enumerate(value) if not c.isspace()]
                spans.append([s+positions[left],s+positions[right-1]+1])
            else:return None
            j+=1
        out.append(spans);offset=end
    return out

def _diagnostic_stage(name,operation,*args):
    try:
        return operation(*args)
    except RuntimeError as error:
        if re.fullmatch(r"(?:renderer_stage:(?:playwright_import|browser_runtime|browser_launch|context_creation|document_navigation|geometry_evaluation|geometry_dom_limit|geometry_rect_limit|geometry_timeout|geometry_browser_closed|geometry_browser_crashed|geometry_context_destroyed|geometry_refresh_context_destroyed|geometry_js_stack_limit|geometry_memory_error|geometry_js_type_error|geometry_js_range_error|geometry_js_reference_error|geometry_js_syntax_error|geometry_js_error|geometry_playwright_error|geometry_unclassified_error|sandbox_observation)|analysis_stage:(?:source_projection|dom_structure|source_alignment|fixture_validation|browser_geometry|browser_alignment))",str(error)):
            raise
        raise RuntimeError("analysis_stage:"+name) from None
    except Exception:
        raise RuntimeError("analysis_stage:"+name) from None

def authorized_worker_source(raw_authorization, source_sha256):
    """Check the read-only authorization record mounted by the launcher."""
    if not isinstance(raw_authorization,bytes) or len(raw_authorization)>256_000:
        raise ValueError("authorization bound")
    auth=json.loads(raw_authorization)
    if (not isinstance(auth,dict)
            or auth.get("schema")!="dealspec-render-source-authorization-0.1"
            or not isinstance(auth.get("scope"),str)
            or auth.get("scope") not in {"synthetic","authentic_pilot"}
            or not isinstance(auth.get("source_sha256"),list)
            or source_sha256 not in auth["source_sha256"]):
        raise ValueError("source hash not in trusted authorization")
    return source_sha256

def process(source,mode,authorized_source_sha256=None):
    if len(source)>MAX_INPUT:raise ValueError("source size bound")
    source_sha=hashlib.sha256(source.encode("utf-8")).hexdigest()
    fixed_synthetic={
        "f43dc7ef81fc11107adf714a06c5403bc7dd12500f6b6e5c4d12dc356c4c259d",
        "33b4643e28a515eefbb3818ce8a3c6c0ed124815b2fc632bb4987ddce63a8dfe",
        "dc2fb2eb2f79b7bc7ccebc54bd12e0984c03679ce252bed2aa98d13331aaf5c6",
    }
    if mode=="geometry" and source_sha not in fixed_synthetic and authorized_source_sha256!=source_sha:
        raise ValueError("geometry requires isolated source authorization")
    html,runs,envelope=_diagnostic_stage("source_projection",source_runs,source)
    nodes,meta=_diagnostic_stage("dom_structure",structure,html)
    spans=_diagnostic_stage("source_alignment",align,runs,nodes)
    result={"source_sha256":hashlib.sha256(source.encode("utf-8")).hexdigest(),"envelope":envelope,
            "source_dom_nonspace_equal":spans is not None,"structural":meta,"source_text_runs":len(runs),
            "structural_nodes":len(nodes),"mapped_structural_nodes":len(spans or []),
            "assurance_eligible":False,"operative_eligible":False,"regions":[]}
    if mode=="structure":
        if spans is not None:
            # Region inspection is useful even before rendering, but every
            # region remains explicitly quarantined for unmeasured visibility.
            for node,ss in zip(nodes,spans):
                result["regions"].append({"source_intervals":ss,"raw_interval_sha256":[hashlib.sha256(source[a:b].encode()).hexdigest() for a,b in ss],"dom_text_sha256":hashlib.sha256(node["text"].encode()).hexdigest(),
                    "text":node["text"],"structural_dom_path":node["path"],"node_kind":node["kind"],
                    "structural_table_context":node["table_context"],
                    "reasons":["visibility_unmeasured","structural_parser_not_html5"]+
                        (["table_relationship_review_required"] if node["table_context"] else []),"state":"quarantined","assurance_eligible":False})
        return result
    def validate_fixture():
      if hashlib.sha256(source.encode()).hexdigest() not in (
        'f43dc7ef81fc11107adf714a06c5403bc7dd12500f6b6e5c4d12dc356c4c259d',
        '33b4643e28a515eefbb3818ce8a3c6c0ed124815b2fc632bb4987ddce63a8dfe',
        'dc2fb2eb2f79b7bc7ccebc54bd12e0984c03679ce252bed2aa98d13331aaf5c6',
      ) and authorized_source_sha256!=hashlib.sha256(source.encode()).hexdigest():
          raise ValueError("geometry requires isolated source authorization")
    validate_fixture()
    observations,version,sandbox=geometry(html)
    both=_diagnostic_stage("browser_alignment",lambda:[align(runs,o["nodes"]) for o in observations])
    result["sandbox_observation"]=sandbox;result["browser_version"]=version;result["browser_source_equal"]=all(x is not None for x in both)
    if result["browser_source_equal"] and both[0]==both[1] and len(observations[0]["nodes"])==len(observations[1]["nodes"]):
        for i,ss in enumerate(both[0]):
            x=observations[0]["nodes"][i];y=observations[1]["nodes"][i]
            uncertainty=sorted(set(x["reasons"]+y["reasons"]))
            if x["text"]!=y["text"] or x["table"]!=y["table"]:uncertainty.append("viewport_dependent_structure")
            result["regions"].append({"source_intervals":ss,"raw_interval_sha256":[hashlib.sha256(source[a:b].encode()).hexdigest() for a,b in ss],"dom_text_sha256":hashlib.sha256(x["text"].encode()).hexdigest(),
               "text":x["text"],"rects_by_viewport":[x["rects"],y["rects"]],"table":x["table"],"reasons":uncertainty,
               "state":"quarantined" if uncertainty else "mapped_geometry_review_candidate","assurance_eligible":False})
    return result

if __name__=="__main__":
    data=sys.stdin.buffer.read(MAX_INPUT*4+1)
    if len(data)>MAX_INPUT*4:raise SystemExit("input bound")
    try:request=json.loads(data)
    except Exception:raise RuntimeError("worker_main_stage:request_decode") from None
    if request["mode"] not in {"structure","geometry"}:raise SystemExit("invalid mode")
    authorized=None
    source=request["source"]
    if request["mode"]=="geometry":
        source_sha=hashlib.sha256(source.encode("utf-8")).hexdigest()
        fixed={'f43dc7ef81fc11107adf714a06c5403bc7dd12500f6b6e5c4d12dc356c4c259d',
               '33b4643e28a515eefbb3818ce8a3c6c0ed124815b2fc632bb4987ddce63a8dfe',
               'dc2fb2eb2f79b7bc7ccebc54bd12e0984c03679ce252bed2aa98d13331aaf5c6'}
        if source_sha not in fixed:
            try:
                with open("/render-authorization.json","rb") as f:raw_auth=f.read(256_001)
                authorized=authorized_worker_source(raw_auth,source_sha)
            except (OSError,ValueError,TypeError,AttributeError):
                raise SystemExit("original render authorization unavailable") from None
    print(json.dumps(process(source,request["mode"],authorized),ensure_ascii=False,allow_nan=False))
