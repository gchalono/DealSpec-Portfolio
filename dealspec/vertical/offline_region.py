"""Fail-closed Linux offline region analysis launcher.

No browser installation, host profile, network fallback, or unjailed fallback.
Only trusted runtime paths are mounted; raw document is passed over stdin.
"""
import json
import hashlib
import fcntl
import os
from pathlib import Path
import resource
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import re

WORKER=Path(__file__).with_name("offline_region_worker.py").resolve()
MAX_OUTPUT=24_000_000
BWRAP_DEFAULT="/usr/bin/bwrap"
if __package__:
    from .render_deployment import (SYNTHETIC, BROWSER, validate_inventory, validate_source_authorization,
                                    validate_qualification_ownership)

def _limits(mode, cgroup=None):
    resource.setrlimit(resource.RLIMIT_CPU,(35,35))
    resource.setrlimit(resource.RLIMIT_FSIZE,(MAX_OUTPUT,MAX_OUTPUT))
    resource.setrlimit(resource.RLIMIT_NOFILE,(512,512))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    if mode=="structure":
        resource.setrlimit(resource.RLIMIT_AS,(768*1024*1024,768*1024*1024))
    elif cgroup:
        (cgroup/"cgroup.procs").write_text(str(os.getpid()))

def jail_command(mode,browser_dir=None,authorization_path=None):
    # Production qualification sets this to the root-owned, service-group
    # launcher whose exact AppArmor path has the narrowly scoped userns rule.
    # Do not fall back to /usr/bin/bwrap when it is configured but unavailable.
    configured_bwrap=os.environ.get("DEALSPEC_BWRAP")
    bwrap=configured_bwrap or shutil.which("bwrap")
    if not bwrap or not Path(bwrap).is_absolute() or (configured_bwrap and
        (not os.path.isfile(bwrap) or not os.access(bwrap,os.X_OK))):
        raise RuntimeError("required namespace isolation unavailable")
    if configured_bwrap:
        st=Path(bwrap).lstat()
        if (not st.st_mode & 0o111 or st.st_uid!=0 or st.st_gid!=os.getgid()
            or st.st_mode & 0o022 or (st.st_mode & 0o777)!=0o750):
            raise RuntimeError("dedicated Bubblewrap launcher ownership or mode mismatch")
    if os.geteuid()==0:raise RuntimeError("renderer must not run as root")
    prefix=Path(sys.prefix).resolve();exe=Path(sys.executable).resolve()
    if not exe.is_relative_to(prefix) or prefix==Path("/") or prefix==Path("/home") or prefix==Path("/workspace"):
        raise RuntimeError("dedicated runtime prefix required")
    cmd=[bwrap,"--unshare-user","--uid",str(os.getuid()),"--gid",str(os.getgid()),
         "--unshare-net","--unshare-pid","--unshare-ipc","--unshare-uts",
         "--die-with-parent","--new-session","--cap-drop","ALL","--clearenv",
         "--ro-bind","/usr","/usr","--ro-bind","/bin","/bin","--ro-bind","/lib","/lib","--ro-bind","/lib64","/lib64",
         "--proc","/proc","--dev","/dev","--size","268435456","--tmpfs","/tmp","--dir","/run",
         "--ro-bind-try","/etc/fonts","/etc/fonts","--ro-bind-try","/etc/ld.so.cache","/etc/ld.so.cache",
         "--setenv","HOME","/tmp","--setenv","PATH","/usr/bin:/bin","--setenv","LANG","C.UTF-8",
         "--chdir","/tmp","--ro-bind",str(WORKER),"/worker.py"]
    if not prefix.is_relative_to(Path("/usr")):cmd+=["--ro-bind",str(prefix),str(prefix)]
    if mode=="geometry":
        if browser_dir is None:raise RuntimeError("dedicated browser bundle required")
        configured=os.environ.get("DEALSPEC_BROWSER_BUNDLE")
        if not configured or Path(browser_dir).absolute()!=Path(configured).absolute():
            raise RuntimeError("browser path must match trusted deployment configuration")
        bundle=Path(configured).resolve(strict=True)
        if bundle!=Path(configured).absolute():raise RuntimeError("symlink browser bundle prohibited")
        if bundle in {Path("/"),Path("/usr"),Path("/home"),Path("/workspace"),Path("/tmp")} or not bundle.is_dir() or not any(p.name.startswith(("chromium-","chromium_headless_shell-")) for p in bundle.iterdir()):
            raise RuntimeError("pinned browser bundle not installed")
        if configured_bwrap:
            validate_qualification_ownership(bundle,bwrap)
        socket_path=os.environ.get("DEALSPEC_BROWSER_SOCKET")
        if not socket_path:raise RuntimeError("isolated browser sidecar socket required")
        socket_file=Path(socket_path)
        if not socket_file.is_absolute() or socket_file.name!="browser.sock":
            raise RuntimeError("isolated browser sidecar socket path invalid")
        try:
            directory_stat=socket_file.parent.lstat()
        except OSError as error:
            raise RuntimeError("isolated browser sidecar socket unavailable") from error
        if (not stat.S_ISDIR(directory_stat.st_mode) or directory_stat.st_uid!=os.getuid()
            or stat.S_IMODE(directory_stat.st_mode)!=0o700):
            raise RuntimeError("isolated browser sidecar socket ownership mismatch")
        try:
            socket_stat=socket_file.lstat()
        except FileNotFoundError:
            socket_stat=None  # the broker's next one-document instance is starting
        except OSError as error:
            raise RuntimeError("isolated browser sidecar socket unavailable") from error
        if socket_stat is not None and (not stat.S_ISSOCK(socket_stat.st_mode) or socket_stat.st_uid!=os.getuid()):
            raise RuntimeError("isolated browser sidecar socket ownership mismatch")
        # The private 0700 directory, not the socket inode, is bound so that each
        # fresh broker instance's new socket is visible inside an existing jail.
        cmd += ["--ro-bind",str(socket_file.parent),"/run/dealspec",
                "--setenv","DEALSPEC_BROWSER_SOCKET","/run/dealspec/browser.sock",
                "--setenv","DEALSPEC_SYNTHETIC_DIAGNOSTICS","1"]
        if authorization_path is not None:
            auth=Path(authorization_path).resolve(strict=True)
            configured=os.environ.get("DEALSPEC_RENDER_AUTHORIZATION")
            if not configured or auth!=Path(configured).resolve(strict=True):
                raise RuntimeError("source authorization must match trusted deployment configuration")
            cmd += ["--ro-bind",str(auth),"/render-authorization.json"]
    return cmd+[str(exe),"-I","/worker.py"]

def _empty_cgroup(p):
    return ("populated 0" in (p/"cgroup.events").read_text().splitlines()
            and not any(x.is_dir() for x in p.iterdir()))

def _browser_cgroup():
    # A dedicated, operator-provisioned cgroup is required for an entire
    # multiprocess browser, not just a per-process address-space limit.
    root=os.environ.get("DEALSPEC_RENDER_CGROUP")
    if not root:raise RuntimeError("bounded browser cgroup required")
    p=Path(root).resolve(strict=True)
    if not p.is_relative_to(Path("/sys/fs/cgroup")) or p==Path("/sys/fs/cgroup"):
        raise RuntimeError("invalid delegated cgroup")
    for key,maxval in (("memory.max",2*1024**3),("pids.max",256)):
        v=(p/key).read_text().strip()
        if not v.isdecimal() or not 0<int(v)<=maxval:raise RuntimeError("browser cgroup exceeds resource budget")
    if (p/"memory.swap.max").read_text().strip()!="0":raise RuntimeError("browser swap must be disabled")
    quota,period=(p/"cpu.max").read_text().split()
    if not quota.isdecimal() or not period.isdecimal() or not 0<int(quota)<=2*int(period):raise RuntimeError("browser cgroup CPU budget required")
    if not os.access(p/"cgroup.kill",os.W_OK) or not os.access(p/"cgroup.procs",os.W_OK):raise RuntimeError("browser cgroup requires writable cleanup/membership")
    if not _empty_cgroup(p):raise RuntimeError("browser cgroup already occupied")
    return p

def unavailable(reason):
    return {"state":"unavailable","reason":reason,"assurance_eligible":False,"operative_eligible":False,"regions":[]}

def _safe_child_diagnostic(stderr, returncode):
    """Return bounded, non-content diagnostics for an isolated child failure.

    Never return stderr: it may contain document text or runtime paths. The
    hash covers at most the first 4096 bytes and is only for grouping failures.
    """
    sample=stderr[:4096]
    text=sample.decode("utf-8","ignore").casefold()
    if re.search(r"permission denied|operation not permitted|namespace.*denied",text):
        category="namespace_or_permission_denied"
    elif re.search(r"shared librar(?:y|ies).*not found|cannot open shared object",text):
        category="missing_runtime_library"
    elif re.search(r"no usable sandbox|running as root without --no-sandbox",text):
        category="chromium_sandbox_unavailable"
    elif re.search(r"module not found|no module named",text):
        category="runtime_dependency_missing"
    else:
        category="child_process_failed"
    stage_match=re.search(r"renderer_stage:(playwright_import|browser_runtime|browser_launch|context_creation|document_navigation|geometry_evaluation|geometry_dom_limit|geometry_rect_limit|geometry_timeout|geometry_browser_closed|geometry_browser_crashed|geometry_context_destroyed|geometry_refresh_context_destroyed|geometry_js_stack_limit|geometry_memory_error|geometry_js_type_error|geometry_js_range_error|geometry_js_reference_error|geometry_js_syntax_error|geometry_js_error|geometry_playwright_error|geometry_unclassified_error|sandbox_observation)",text)
    analysis_match=re.search(r"analysis_stage:(source_projection|dom_structure|source_alignment|fixture_validation|browser_geometry|browser_alignment)",text)
    main_match=re.search(r"worker_main_stage:(request_decode)",text)
    result={"category":category,"returncode":int(returncode),
            "stderr_prefix_bytes":len(sample),"stderr_prefix_truncated":len(stderr)>4096,
            "stderr_prefix_sha256":hashlib.sha256(sample).hexdigest()}
    if stage_match:
        result["stage"]=stage_match.group(1)
    elif analysis_match:
        result["stage"]=analysis_match.group(1)
    elif main_match:
        result["stage"]=main_match.group(1)
    elif "dealspec_stage=worker_interpreter_ready" in text:
        result["stage"]="worker_startup"
    elif "dealspec_stage=outer_exec_ready" in text:
        result["stage"]="bubblewrap_bootstrap"
    exec_error=re.search(r"dealspec_exec_errno=(\d{1,3})",text)
    if exec_error:
        result["stage"]="launcher_exec"
        result["exec_errno"]=int(exec_error.group(1))
    return result

def run(source,*,mode="structure",browser_dir=None):
    if mode=="geometry":
        return unavailable("original rendering locked pending independent browser security acceptance")
    return _run(source,mode=mode,browser_dir=browser_dir)

def run_synthetic(case):
    if case not in SYNTHETIC:raise ValueError("unknown fixed synthetic fixture")
    return _run(SYNTHETIC[case],mode="geometry",browser_dir=os.environ.get("DEALSPEC_BROWSER_BUNDLE"))

def run_original_bytes(raw, *, source_format="html"):
    """Render exact UTF-8 source bytes only under operator-pinned authorization."""
    if source_format != "html":
        return unavailable("isolated browser rendering currently supports HTML only")
    if not isinstance(raw,bytes) or not 1<=len(raw)<=8_000_000:
        raise ValueError("invalid original bytes")
    try:source=raw.decode("utf-8",errors="strict")
    except UnicodeDecodeError:return unavailable("unsupported original encoding")
    source_hash=hashlib.sha256(raw).hexdigest()
    try:authorization=validate_source_authorization(source_hash)
    except (RuntimeError,OSError,ValueError) as exc:return unavailable(str(exc))
    result=_run(source,mode="geometry",browser_dir=os.environ.get("DEALSPEC_BROWSER_BUNDLE"),
                authorization=authorization)
    if result.get("state") != "unavailable" and result.get("deployment_manifest_sha256") != authorization["runtime_manifest_sha256"]:
        return unavailable("renderer runtime does not match authorized qualification manifest")
    result.update(original_sha256=source_hash,source_encoding="utf-8",
                  source_offset_unit="unicode_codepoint",
                  source_authorization_id=authorization["authorization_id"],
                  source_authorization_scope=authorization["scope"],
                  source_authorization_sha256=authorization["sha256"],
                  source_authorization_renderer_candidate_commit=authorization["renderer_candidate_commit"],
                  source_authorization_qualification_evidence_sha256=authorization["qualification_evidence_sha256"],
                  source_authorization_runtime_manifest_sha256=authorization["runtime_manifest_sha256"])
    result["analysis_sha256"]=hashlib.sha256(json.dumps(
        {k:v for k,v in result.items() if k!="analysis_sha256"},sort_keys=True,
        ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
    return result

def run_utf8(raw):
    # Explicit original-byte identity; offsets from worker are Unicode codepoints.
    if not isinstance(raw,bytes) or len(raw)>8_000_000:raise ValueError("invalid original bytes")
    try:source=raw.decode("utf-8",errors="strict")
    except UnicodeDecodeError:return unavailable("unsupported original encoding")
    result=run(source)
    result.update(original_sha256=hashlib.sha256(raw).hexdigest(),source_encoding="utf-8",
                  source_offset_unit="unicode_codepoint")
    return result

def _run(source,*,mode="structure",browser_dir=None,authorization=None):
    if mode not in {"structure","geometry"} or not isinstance(source,str) or len(source)>2_000_000:
        raise ValueError("invalid bounded region request")
    source_hash=hashlib.sha256(source.encode("utf-8")).hexdigest()
    authorization_path=None
    if mode=="geometry" and source not in SYNTHETIC.values():
        if not isinstance(authorization,dict):return unavailable("original rendering requires pinned source authorization")
        try:
            checked=validate_source_authorization(source_hash)
            if authorization.get("sha256")!=checked["sha256"] or Path(authorization["path"]).resolve(strict=True)!=checked["path"]:
                return unavailable("source authorization changed before rendering")
            authorization_path=checked["path"]
        except (RuntimeError,OSError,ValueError,KeyError,TypeError):
            return unavailable("source authorization unavailable")
    payload=json.dumps({"source":source,"mode":mode},ensure_ascii=False).encode()
    if len(payload)>8_000_000:raise ValueError("encoded document exceeds bound")
    cg=None;lock=None
    try:
        # The resource budget gates geometry before the jail or broker socket is touched.
        cg=_browser_cgroup() if mode=="geometry" else None
        cmd=jail_command(mode,browser_dir,authorization_path)
        deployment_sha=validate_inventory(browser_dir) if cg is not None else None
        if cg is not None:
            lock=os.open(cg,os.O_RDONLY|os.O_DIRECTORY)
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if not _empty_cgroup(cg):raise RuntimeError("browser cgroup already occupied")
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            # Dedicated helper sets limits and attaches cgroup before exec;
            # do not use preexec_fn in a multithreaded server process.
            helper=[sys.executable,"-I",str(Path(__file__).resolve()),"--limited-exec",mode,str(cg) if cg else "-",*cmd]
            p=subprocess.Popen(helper,stdin=subprocess.PIPE,stdout=output,stderr=errors,env={"PATH":"/usr/bin:/bin"},start_new_session=True)
            try:p.communicate(payload,timeout=45)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid,signal.SIGKILL);p.wait()
                if cg is not None:
                    (cg/"cgroup.kill").write_text("1")
                raise RuntimeError("isolated worker timeout")
            if cg is not None and not _empty_cgroup(cg):
                (cg/"cgroup.kill").write_text("1")
                raise RuntimeError("browser child process remained after worker termination")
            if p.returncode:
                errors.seek(0);diagnostic=_safe_child_diagnostic(errors.read(4097),p.returncode)
                return {**unavailable("isolated worker failed (no fallback)"),"child_diagnostic":diagnostic}
            output.seek(0);raw=output.read(MAX_OUTPUT+1)
            if len(raw)>MAX_OUTPUT:raise RuntimeError("output bound")
        result=json.loads(raw)
        if (not isinstance(result,dict) or result.get("assurance_eligible") is not False or result.get("operative_eligible") is not False
            or not isinstance(result.get("regions"),list) or any(
                not isinstance(x,dict) or x.get("assurance_eligible") is not False or
                x.get("state") not in {"quarantined","mapped_geometry_review_candidate"} for x in result["regions"])):
            raise RuntimeError("worker attempted to promote region")
        if result.get("source_sha256")!=hashlib.sha256(source.encode("utf-8")).hexdigest():
            raise RuntimeError("worker source digest mismatch")
        for region in result["regions"]:
            spans=region.get("source_intervals");hashes=region.get("raw_interval_sha256")
            if not isinstance(spans,list) or not spans or not isinstance(hashes,list) or len(spans)!=len(hashes):
                raise RuntimeError("invalid region source map")
            for span,h in zip(spans,hashes):
                if (not isinstance(span,list) or len(span)!=2 or any(type(v) is not int for v in span)
                    or not 0<=span[0]<span[1]<=len(source) or hashlib.sha256(source[span[0]:span[1]].encode()).hexdigest()!=h):
                    raise RuntimeError("invalid region raw interval")
        if mode=="geometry":
            if result.get("sandbox_observation",{}).get("supported") is not True:raise RuntimeError("Chromium sandbox not independently observable")
            if result.get("browser_version")!=BROWSER:raise RuntimeError("actual browser version mismatch")
            result["deployment_manifest_sha256"]=deployment_sha
            if authorization_path is not None:result["source_authorization_sha256"]=authorization["sha256"]
        result["analysis_sha256"]=hashlib.sha256(json.dumps(result,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
        return result
    except (OSError,RuntimeError,ValueError,subprocess.SubprocessError) as e:
        return {"state":"unavailable","reason":str(e),"assurance_eligible":False,"operative_eligible":False,"regions":[]}
    finally:
        if lock is not None:
            # Operator guarantees exclusive delegation. Avoid cleanup of
            # another worker if lock acquisition failed.
            os.close(lock)


if __name__=="__main__":
    if len(sys.argv)<5 or sys.argv[1]!="--limited-exec" or sys.argv[2] not in {"structure","geometry"}:
        raise SystemExit("private limited-exec helper")
    _limits(sys.argv[2],None if sys.argv[3]=="-" else Path(sys.argv[3]))
    if sys.argv[2]=="geometry":os.write(2,b"DEALSPEC_STAGE=outer_exec_ready\n")
    try:
        os.execvp(sys.argv[4],sys.argv[4:])
    except OSError as error:
        os.write(2,f"DEALSPEC_EXEC_ERRNO={error.errno or 0}\n".encode("ascii"))
        raise SystemExit(126) from None
