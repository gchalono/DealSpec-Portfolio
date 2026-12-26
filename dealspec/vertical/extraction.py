"""Conservative, provider-neutral document intake and literal term extraction.

Real mode deliberately cannot reuse the fictional deal's company, investment,
approval, rights, or capitalization assumptions. The output is a preliminary
document fact report, not a legal verification or closing recommendation.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import re
import shutil
import subprocess
import tempfile
import sys
import time
from pathlib import Path
from decimal import Decimal
from typing import Protocol
import xml.etree.ElementTree as ET
import zipfile
import zlib

from .pipeline import digest
from .scope import make_mention
from .coverage import for_key
from .resolution import resolve_packet
from .definition_scope import bindings
from .html_projection import project_html, unsafe_controls

REAL_EXTRACTION_POLICY = "magnitude-visibility-coverage-termgraph-entailment-amendment-operative-terms-v9"

MAX_RAW = 10_000_000
MAX_TEXT = 1_000_000
MAX_DOCS = 64
MAX_PACKET_RAW = 45_000_000
MAX_NUMBER = 30
MAX_DIAGNOSTIC_ITEMS = 200
MAX_PROPOSALS_PER_DOC = 1000
ROLES = frozenset({"spa", "charter", "ira", "side", "voting", "rofr", "consent", "other", "ic", "seriesa", "closing"})
FORMATS = frozenset({"text", "html", "pdf", "docx"})
NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
AMOUNT = r"(?P<value>" + NUMBER + r")(?![\d,]|\.\d)"
SCALE = r"(?:thousand|million|billion)"
MONEY_AMOUNT = r"(?P<value>" + NUMBER + r"(?:[ \t]+"+SCALE+r"\b)?)(?![\d,]|\.\d)"
MONEY_KEYS = frozenset({"price","cash","original_issue_price"})
# Do not let the numeric prefix of an unknown scale become a source fact.
_SCALE_TAIL = re.compile(r"^\s*(?:[-–—.(]\s*)?(?:thousands?|millions?|billions?|trillions?|quadrillions?|lakhs?|crores?|k|m|mm|mn|b|bn|t)\b",re.I)
_EXTRA_AMOUNT = re.compile(r"^\s*(?:and|or|to|plus|minus|[-–—/+])\s*(?:(?:USD|CAD|EUR|GBP|US)\s*)?\$?\s*(?:[0-9]|more\b|less\b|one\b|two\b|three\b|four\b|five\b|six\b|seven\b|eight\b|nine\b|ten\b|hundred\b|thousand\b|million\b|billion\b)",re.I)

# A proposal is a literal source mention. Scope, currency, and operative effect
# remain unresolved unless separately established. No calculation uses these.
RULES = {
    "price": ({"spa"}, [
        r"(?:(?:at\s+)?(?:a\s+)?purchase\s+price|at\s+(?:a\s+)?price)\s+of\s+(?:(?:USD|CAD|EUR|GBP)\s*\$?|US\s*\$|\$)\s*" + MONEY_AMOUNT + r"\s+(?:per|for each)\s+share\b",
        r"(?:purchase\s+price\s+per\s+share|per[-\s]share\s+purchase\s+price)\s*(?:is|shall\s+be|of|:)\s*(?:(?:USD|CAD|EUR|GBP)\s*\$?|US\s*\$|\$)\s*" + MONEY_AMOUNT,
        r"\b(?:the\s+)?(?:purchase\s+)?price\s+for\s+(?:each|every)\s+share\s*(?:is|shall\s+be|:)\s*(?:(?:USD|CAD|EUR|GBP)\s*\$?|US\s*\$|\$)\s*" + MONEY_AMOUNT,
        r"\b(?:each|every)\s+share\s+(?:is|shall\s+be|will\s+be)\s+(?:purchased|sold)\s+for\s+(?:(?:USD|CAD|EUR|GBP)\s*\$?|US\s*\$|\$)\s*" + MONEY_AMOUNT,
    ]),
    "shares": ({"spa", "closing"}, [
        r"(?:an\s+aggregate|a\s+total)\s+of\s+" + AMOUNT + r"\s+shares\s+of\b",
        r"aggregate\s+number\s+of\s+shares\s+(?:to\s+be\s+)?(?:purchased|sold|issued)\s*(?:is|shall\s+be|:)\s*" + AMOUNT,
        # Direct issuance/purchase syntax is common in SPAs and subscription
        # provisions. This locates only the stated quantity; it does not infer
        # a financing event, security class, purchaser, or closing status.
        r"\b(?:the\s+company\s+(?:hereby\s+)?(?:agrees\s+to\s+|shall\s+|will\s+)(?:issue|sell)|purchaser\s+(?:agrees\s+to\s+|shall\s+|will\s+)?purchase|purchase\s+of)\s+" + AMOUNT + r"\s+shares\s+of\b",
        r"\b(?:the\s+)?(?:purchaser|buyer)\s+(?:agrees\s+to\s+|shall\s+|will\s+)?(?:buy|purchase)\s+" + AMOUNT + r"\s+shares\s+of\b",
        r"\b(?:it|the\s+company|the\s+purchaser|the\s+buyer)\s+(?:has\s+)?(?:purchased|acquired)\s+" + AMOUNT + r"\s+shares\b",
        r"\b(?:(?:it|the\s+company|the\s+purchaser|the\s+buyer)\s+)?(?:and\s+)?agreed\s+to\s+(?:acquire|purchase)\s+(?:an\s+additional\s+)?" + AMOUNT + r"\s+shares\b",
    ]),
    "cash": ({"spa", "closing"}, [
        r"aggregate\s+purchase\s+price\s*(?:of|is|shall\s+be|:)\s*(?:(?:USD|CAD|EUR|GBP)\s*\$?|US\s*\$|\$)\s*" + MONEY_AMOUNT,
        r"\b(?:aggregate|total)\s+consideration\s+(?:payable\s+)?(?:is|shall\s+be|of|:)\s*(?:(?:USD|CAD|EUR|GBP)\s*\$?|US\s*\$|\$)\s*" + MONEY_AMOUNT,
        r"\b(?:purchased|acquired)\s+" + NUMBER + r"\s+shares\b[^.;\n]{0,160}?\bfor\s+(?:(?:USD|CAD|EUR|GBP)\s*\$?|US\s*\$|\$)\s*" + MONEY_AMOUNT,
        r"\bagreed\s+to\s+(?:acquire|purchase)\s+(?:an\s+additional\s+)?" + NUMBER + r"\s+shares\b[^.;\n]{0,160}?\bfor\s+(?:(?:USD|CAD|EUR|GBP)\s*\$?|US\s*\$|\$)\s*" + MONEY_AMOUNT,
    ]),
    "original_issue_price": ({"charter"}, [
        r"(?:[“\"])?Original\s+Issue\s+Price(?:[”\"])?\s*(?:shall\s+mean|means|shall\s+be|is)\s*(?:(?:USD|CAD|EUR|GBP)\s*\$?|US\s*\$|\$)\s*" + MONEY_AMOUNT,
        r"(?:(?:USD|CAD|EUR|GBP)\s*\$?|US\s*\$|\$)\s*" + MONEY_AMOUNT + r"\s+per\s+share\s*\(\s*(?:the\s+)?[“\"]Original\s+Issue\s+Price[”\"]\s*\)",
        r"(?:Series\s+[A-Z0-9-]+|Founder\s+Series)\s+Original\s+Issue\s+Price(?:[”\"])?\s*(?:shall\s+mean|means|shall\s+be|is)\s*(?:(?:USD|CAD|EUR|GBP)\s*\$?|US\s*\$|\$)\s*" + MONEY_AMOUNT,
        r"(?:(?:USD|CAD|EUR|GBP)\s*\$?|US\s*\$|\$)\s*" + MONEY_AMOUNT + r"\s+per\s+share\s*\(\s*(?:the\s+)?[“\"](?:Series\s+[A-Z0-9-]+|Founder\s+Series)\s+Original\s+Issue\s+Price[”\"]\s*\)",
    ]),
    "liquidation_multiple": ({"charter"}, [
        r"(?<![0-9,.+−-])(?:an\s+amount\s+equal\s+to\s+)?(?P<value>" + NUMBER + r"|one|two|three|four|five|six|seven|eight|nine|ten)\s*(?:times|[xX×])\s+(?:the\s+)?(?:Series\s+[A-Z0-9-]+\s+)?Original\s+Issue\s+Price\b",
    ]),
    "annual_info_days": ({"ira", "side"}, [
        r"(?:annual\s+(?:audited\s+)?financial\s+statements|financial\s+statements\s+for\s+(?:each|the)\s+fiscal\s+year)\b[^.;\n]{0,200}?within\s+" + AMOUNT + r"\s+(?:calendar\s+)?days\s+(?:after|following)\s+(?:the\s+)?(?:end|close)\s+of\s+(?:each|the|such)\s+fiscal\s+year\b",
        r"within\s+" + AMOUNT + r"\s+(?:calendar\s+)?days\s+(?:after|following)\s+(?:the\s+)?(?:end|close)\s+of\s+(?:each|the|such)\s+fiscal\s+year\b[^.;\n]{0,200}?(?:financial\s+statements|balance\s+sheet)\b",
    ]),
    "quarterly_info_days": ({"ira", "side"}, [
        r"(?:quarterly\s+financial\s+statements|financial\s+statements\s+for\s+(?:each|the)\s+fiscal\s+quarter)\b[^.;\n]{0,200}?within\s+" + AMOUNT + r"\s+(?:calendar\s+)?days\s+(?:after|following)\s+(?:the\s+)?(?:end|close)\s+of\s+(?:each|the|such)\s+fiscal\s+quarter\b",
        r"within\s+" + AMOUNT + r"\s+(?:calendar\s+)?days\s+(?:after|following)\s+(?:the\s+)?(?:end|close)\s+of\s+(?:each|the|such)\s+fiscal\s+quarter\b[^.;\n]{0,200}?(?:financial\s+statements|balance\s+sheet)\b",
    ]),
}
INTEGER_KEYS = {"shares", "annual_info_days", "quarterly_info_days"}

def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def _normalize(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")

def _get_bytes(spec):
    if "content_base64" in spec:
        if "content" in spec or not isinstance(spec["content_base64"], str):
            raise ValueError("invalid original source")
        if len(spec["content_base64"]) > (MAX_RAW * 4 // 3 + 8):
            raise ValueError("original source too large")
        try:
            raw = base64.b64decode(spec["content_base64"], validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("invalid original source encoding") from exc
    else:
        raw = spec.get("content")
        if isinstance(raw, str):
            raw = raw.encode("utf-8")
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_RAW:
        raise ValueError("invalid original source size or type")
    return raw

def _word_xml(xml):
    # Reject declarations even in UTF-16/32 parts; ElementTree permits internal
    # DTD expansion by default. No external references or active content read.
    if re.search(rb"<!\s*(?:DOCTYPE|ENTITY)",xml.replace(b"\x00",b""),re.I):
        raise ValueError("DOCX DTD/entity unsupported")
    try:
        parser=ET.XMLPullParser(events=("start","end"))
        depth=0;nodes=0;root=None;started=time.monotonic()
        for start in range(0,len(xml),16_384):
            parser.feed(xml[start:start+16_384])
            for event,el in parser.read_events():
                if event=="start":
                    if root is None:root=el
                    depth+=1;nodes+=1
                    if depth>64 or nodes>100_000:raise ValueError("DOCX XML structure exceeds limits")
                else:depth-=1
            if time.monotonic()-started>5:raise ValueError("DOCX XML processing limit")
        parser.close()
        if root is None or depth:raise ValueError("invalid DOCX XML structure")
        return root
    except ET.ParseError as exc:
        raise ValueError("invalid DOCX XML") from exc


_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_WORD_REVIEW = frozenset({
    "vanish", "specVanish", "webHidden", "ins", "del", "delText", "delInstrText",
    "moveFrom", "moveTo", "moveFromRangeStart", "moveFromRangeEnd",
    "moveToRangeStart", "moveToRangeEnd", "cellIns", "cellDel", "cellMerge",
    "numberingChange", "commentRangeStart", "commentRangeEnd", "commentReference",
    "txbxContent", "drawing", "pict", "object", "fldChar", "fldSimple", "instrText",
    "comment", "footnote", "endnote", "hdr", "ftr", "sdt", "altChunk", "strike", "dstrike",
    "headerReference", "footerReference", "footnoteReference", "endnoteReference",
    "vertAlign", "rtl", "bidi", "customXml", "smartTag", "subDoc", "numPr",
    "customXmlInsRangeStart", "customXmlInsRangeEnd", "customXmlDelRangeStart",
    "customXmlDelRangeEnd", "customXmlMoveFromRangeStart", "customXmlMoveFromRangeEnd",
    "customXmlMoveToRangeStart", "customXmlMoveToRangeEnd",
})


def _bounded_word_int(value, lower, upper):
    # Reject malformed/unbounded XML property values before conversion.
    return bool(re.fullmatch(r"[+-]?[0-9]{1,8}",value)
                and lower <= int(value) <= upper)


def _unsupported_word_layout(name, prop):
    # No page/line renderer is available. Fixed exact line heights can clip
    # even normal-sized glyphs. Explicit extreme paragraph displacement or
    # glyph spacing is unsupported, not evidence of visible operative text.
    if name == "spacing":
        rule = prop.get("lineRule", "auto")
        if rule not in {"auto", "atleast"}:
            return True
        if "line" in prop and not _bounded_word_int(
                prop["line"], 120 if rule == "auto" else 0, 20_000):
            return True
        if "val" in prop and not _bounded_word_int(prop["val"],0,100):
            return True
        for k,v in prop.items():
            if k in {"before","after"} and not _bounded_word_int(v,0,2880):return True
            if k in {"beforeLines","afterLines"} and not _bounded_word_int(v,0,200):return True
            if k in {"beforeAutospacing","afterAutospacing"} and v not in {"0","1","true","false"}:return True
            if k not in {"line","lineRule","val","before","after","beforeLines","afterLines","beforeAutospacing","afterAutospacing"}:return True
    if name == "trHeight" and (prop.get("hRule","auto") not in {"auto","atleast"} or
                          not _bounded_word_int(prop.get("val","0"),0,20000)):
        return True
    if name in {"pgSz","pgMar","cols","tblpPr","framePr","textDirection","fitText","tcFitText","noWrap","tblOverlap","rPrDefault","docGrid","positionV","positionH"}:
        # Page geometry, floating/stacking or fit-to-width can clip/reorder
        # text. Narrow supported body subset does not implement them.
        return True
    if name == "ind":
        twips = {"left","right","start","end","firstLine","hanging"}
        chars = {k+"Chars" for k in twips}
        # Two inches / twenty character-widths are conservative guardrails,
        # not a guarantee that the remaining values fit a rendered page.
        for k,v in prop.items():
            limit = 2880 if k in twips else 2000 if k in chars else None
            if limit is None or not _bounded_word_int(v,-limit,limit):
                return True
    return False


def _check_word_visibility(root):
    for el in root.iter():
        if el.tag.startswith(_WORD):
            name = el.tag[len(_WORD):]
            prop = {k[len(_WORD):]:v.lower() for k,v in el.attrib.items() if k.startswith(_WORD)}
            value = prop.get("val", "")
            # These rendering-dependent families are accepted only in a
            # narrow default-visible form. Theme resolution, inherited
            # foreground/background matching, overlays and glyph layout are
            # not available to this static text extractor.
            color_unsupported = name == "color" and (
                value not in {"auto", "000000", "000"}
                or set(prop) - {"val"})
            shade_unsupported = name == "shd" and (
                value not in {"nil", "clear"}
                or prop.get("fill", "auto") not in {"auto", "ffffff", "fff"}
                or prop.get("color", "auto") not in {"auto", "000000", "000"}
                or set(prop) - {"val", "fill", "color"})
            size = value.lstrip("0") or "0"
            font_size_unsupported = name in {"sz", "szCs"} and (
                not re.fullmatch(r"[0-9]{1,4}",size) or not 16 <= int(size) <= 200)
            if (name in _WORD_REVIEW or name.endswith("PrChange")
                    or color_unsupported or shade_unsupported or font_size_unsupported
                    or _unsupported_word_layout(name,prop)
                    or (name == "position" and value != "0")
                    or (name == "w" and value != "100")
                    or (name == "highlight" and value != "none")):
                raise ValueError("hidden_content_detected: DOCX visibility/revision or non-body story unsupported; review required")
        elif el.tag == "{http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent":
            raise ValueError("hidden_content_detected: DOCX alternate rendering unsupported; review required")


def _docx(raw):
    """Read bounded body paragraphs; unsupported visibility/revision state abstains."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            entries = z.infolist()
            if len(entries) > 1024 or sum(i.file_size for i in entries) > 20_000_000:
                raise ValueError("DOCX archive exceeds expansion limits")
            names = [i.filename for i in entries]
            if (len({n.casefold() for n in names}) != len(names) or names.count("word/document.xml") != 1
                    or any(n.startswith("/") or "\\" in n or ".." in n.split("/") for n in names)):
                raise ValueError("invalid DOCX main part or duplicate package part")
            # Comments are not operative body text. Their presence warrants
            # explicit review rather than treating remaining text as uncontested.
            if any(re.fullmatch(r"word/(?:comments[^/]*|header[^/]*|footer[^/]*|footnotes|endnotes)\.xml",p,re.I)
                   for p in names):
                raise ValueError("hidden_content_detected: DOCX comments or non-body stories present; review required")
            if any(p.lower().startswith(("word/embeddings/","word/activex/")) or p.lower().endswith("vbaproject.bin") for p in names):
                raise ValueError("hidden_content_detected: DOCX embedded or active content unsupported; review required")
            if "_rels/.rels" in names:
                main_rels = [r for r in _word_xml(z.read("_rels/.rels"))
                             if r.attrib.get("Type", "").rsplit("/", 1)[-1]=="officeDocument"]
                if (len(main_rels)!=1 or main_rels[0].attrib.get("Target") not in
                        {"word/document.xml", "/word/document.xml"}
                        or main_rels[0].attrib.get("TargetMode", "") not in {"", "Internal"}):
                    raise ValueError("hidden_content_detected: unsupported DOCX main part relationship; review required")
            root = _word_xml(z.read("word/document.xml"))
            rels = "word/_rels/document.xml.rels"
            if rels in names:
                for rel in _word_xml(z.read(rels)):
                    kind = rel.attrib.get("Type", "").rsplit("/", 1)[-1]
                    target = rel.attrib.get("Target", "")
                    if kind.startswith("comments") or kind in {"header","footer","footnotes","endnotes","aFChunk","oleObject","control"} or rel.attrib.get("TargetMode","")=="External":
                        raise ValueError("hidden_content_detected: DOCX external or non-body relationship; review required")
                    if kind in {"styles", "stylesWithEffects", "numbering"} and (
                            rel.attrib.get("TargetMode", "") not in {"", "Internal"}
                            or target not in {kind+".xml", "/word/"+kind+".xml"}
                            or "word/"+kind+".xml" not in names):
                        raise ValueError("hidden_content_detected: unsupported DOCX visibility part target; review required")
            for part in ("word/styles.xml", "word/stylesWithEffects.xml", "word/numbering.xml"):
                if part in names:
                    _check_word_visibility(_word_xml(z.read(part)))
    except (zipfile.BadZipFile, KeyError, RuntimeError, OSError, EOFError, zlib.error) as exc:
        raise ValueError("invalid DOCX") from exc
    w = _WORD
    if root.tag != w + "document":
        raise ValueError("invalid DOCX document root")
    _check_word_visibility(root)
    if len(root)!=1 or root[0].tag!=w+"body":
        raise ValueError("hidden_content_detected: DOCX ambiguous root, background or duplicate body; review required")
    body=root[0]
    paragraphs = [];total=0
    # Only the tested simple body property families are admitted. Inherited
    # styles cannot be assumed visible merely because an explicit run is.
    def check_props(el,allowed):
        if el.attrib or any(c.tag not in {w+x for x in allowed} or len(c) for c in el):
            raise ValueError("hidden_content_detected: DOCX unsupported property structure; review required")
        if len({c.tag for c in el})!=len(el):
            raise ValueError("hidden_content_detected: DOCX competing property declarations; review required")
        for c in el:
            n=c.tag[len(w):]
            if n in {"b","i","u","jc","keepNext","keepLines","widowControl"}:
                v=c.attrib.get(w+"val","true")
                if set(c.attrib)-{w+"val"} or v not in ({"true","false","0","1","on","off"} if n not in {"u","jc"} else {"none","single"} if n=="u" else {"left","right","center","both"}):
                    raise ValueError("hidden_content_detected: DOCX unsupported property value; review required")
    # Nontrivial styles/numbering are not currently interpreted; inspection
    # above detects explicit adverse properties, but cannot prove inheritance.
    if any(part in names for part in ("word/styles.xml","word/stylesWithEffects.xml","word/numbering.xml")):
        raise ValueError("hidden_content_detected: DOCX style inheritance requires review")
    # Restrict body structure: tables, unsupported paragraph containers and
    # unknown inline elements are not safe to flatten into legal statements.
    for p in body:
        if p.tag==w+"sectPr" and not list(p):continue
        if p.tag!=w+"p":
            raise ValueError("hidden_content_detected: DOCX unsupported body structure; review required")
        pieces=[]
        for run in p:
            if run.tag==w+"pPr":
                check_props(run,{"spacing","ind","jc","keepNext","keepLines","widowControl"})
                continue
            if run.tag!=w+"r":raise ValueError("hidden_content_detected: DOCX unsupported paragraph child; review required")
            for el in run:
                if el.tag==w+"rPr":
                    check_props(el,{"color","shd","position","w","sz","szCs","highlight","spacing","b","i","u"})
                    continue
                if el.tag==w+"t" and not list(el):pieces.append(el.text or "")
                elif el.tag==w+"tab":pieces.append("\t")
                elif el.tag==w+"br" and not el.attrib:pieces.append("\n")
                else:raise ValueError("hidden_content_detected: DOCX unsupported run element; review required")
        paragraphs.append("".join(pieces))
        total+=len(paragraphs[-1])+1
        if total>MAX_TEXT:raise ValueError("DOCX text exceeds limit")
    return paragraphs

def _pdf(raw):
    # Optional system dependency. No shell, remote retrieval, OCR or password
    # handling; cap pages, execution time, extracted bytes.
    exe = shutil.which("pdftotext")
    if not exe:
        raise ValueError("PDF intake requires the optional pdftotext executable")
    with tempfile.TemporaryDirectory() as temp:
        source, target = Path(temp) / "source.pdf", Path(temp) / "projection.txt"
        source.write_bytes(raw)
        try:
            worker=Path(__file__).with_name("pdf_review_worker.py")
            result = subprocess.run([sys.executable,"-I","-S",str(worker),exe,"-f","1","-l","200","-layout","-enc","UTF-8",str(source),str(target)],
                                    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                    timeout=15,check=False,cwd=temp,env={"PATH":"/usr/bin:/bin","HOME":temp,"LC_ALL":"C.UTF-8"},close_fds=True)
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise ValueError("PDF text projection failed") from exc
        if result.returncode or not target.exists() or target.stat().st_size > MAX_TEXT * 4:
            raise ValueError("PDF review projection failed, exceeds limits, or network-denial worker unavailable")
        text = target.read_text(encoding="utf-8")
    pages = text.split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    if len(pages) >= 200:
        raise ValueError("PDF at or above supported 200-page projection limit")
    return pages

def _projection(format, raw):
    if format == "text":
        source=raw.decode("utf-8-sig")
        if unsafe_controls(source):raise ValueError("hidden_content_detected: invisible Unicode control; review required")
        return [_normalize(source)], "canonical-text", [], False
    if format == "html":
        raise ValueError("HTML projection must pass the explicit static trust boundary")
    if format == "docx":
        return _docx(raw), "body-paragraph", ["Supported body paragraphs only; not Word-rendered or complete verification of headers, footnotes, metadata and attachments."], True
    if format == "pdf":
        return _pdf(raw), "pdf-page", ["Page-text projection only; no OCR, visual layout or embedded attachment verification."], True
    raise ValueError("unsupported source format")

def ingest_document(document_id, spec):
    if not isinstance(document_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,70}", document_id):
        raise ValueError("invalid document identifier")
    if not isinstance(spec, dict) or set(spec) - {"role", "format", "content", "content_base64"}:
        raise ValueError("invalid source specification")
    role, format = spec.get("role"), spec.get("format")
    if not isinstance(role, str) or not isinstance(format, str) or role not in ROLES or format not in FORMATS:
        raise ValueError("unsupported source role or format")
    raw = _get_bytes(spec)
    review_projection=None
    source_location=None
    try:
        if format=="html":
            # Preserve bounded text candidates when unsupported attributes or
            # block nesting prevent a strict projection. Such documents are
            # downgraded to review-only and cannot enter facts, provider calls
            # or evidence validation.
            projected=project_html(raw.decode("utf-8-sig"),allow_unverified_attributes=True,
                                   allow_ambiguous_block_nesting=True,
                                   allow_unverified_active_scripts=True,
                                   allow_ambiguous_closing_tags=True,
                                   allow_unverified_declarations=True)
            source_location={"coordinate_system":"original UTF-8-sig decoded Unicode code points before normalization",
                             "container":projected.source_container,
                             "runs":projected.source_runs,
                             "precision":"exact original text-run intervals; normalized offsets may cover entities/whitespace, not exact original substring coordinates"}
            warnings=["Bounded static HTML source projection; not browser-rendered or operative verification."]
            warnings.extend(projected.notes or [])
            if projected.review_reason:
                review_projection={"method":"static-html-review-only","text":projected.text,
                                   "projection_sha256":_sha(projected.text.encode("utf-8")),
                                   "source_location":source_location,"table_rows":projected.table_rows,
                                   "table_metadata":projected.table_metadata,"table_groups":projected.table_groups,
                                   "reason":projected.review_reason,
                                   "notes":projected.notes or [],
                                   "assurance_eligible":False}
                source_location=None
                chunks,kind,separate=[""],"unavailable",False
                warnings.append("Review-only projection: "+projected.review_reason)
            else:
                source_location["isolated_statement_rows"]=projected.isolated_statement_rows
                chunks,kind,separate=projected.text.split("\n"),"canonical-html-visible",True
        else:
            chunks, kind, warnings, separate = _projection(format, raw)
            if any(unsafe_controls(x) for x in chunks):
                raise ValueError("hidden_content_detected: invisible Unicode control; review required")
            if format=="pdf":
                preview_text="\n".join(_normalize(x) for x in chunks)
                if not preview_text.strip() or len(preview_text)>MAX_TEXT:raise ValueError("PDF review text unusable or exceeds limit")
                positions=[];offset=0
                for i,page in enumerate(chunks,1):
                    size=len(_normalize(page))
                    if size:positions.append({"page_ordinal":i,"projection_start":offset,"projection_end":offset+size})
                    offset+=size+1
                reason="PDF text-layer visibility, image-only pages and glyph positions not independently established"
                review_projection={"method":"pdf-text-layer-review-only","text":preview_text,
                                   "projection_sha256":_sha(preview_text.encode("utf-8")),
                                   "source_location":{"coordinate_system":"pdftotext page ordinal and normalized projection offsets only","pages":positions},
                                   "reason":reason,"assurance_eligible":False}
                chunks,kind,separate=[""],"unavailable",False
                warnings.append("Review-only projection: "+reason)
            elif format=="docx":
                source_location={"coordinate_system":"word/document.xml direct body paragraph ordinal; no rendered page coordinates"}
            elif format=="text":
                source_location={"coordinate_system":"UTF-8-sig decoded source; CR/CRLF normalized; no original byte coordinates claimed"}
    except (ValueError, UnicodeDecodeError) as exc:
        # Keep the exact original source identity even when projection fails.
        chunks, kind, warnings, separate = [""], "unavailable", ["Projection unavailable; no facts extracted: " + str(exc)], False
    chunks = [_normalize(x) for x in chunks]
    text = "\n".join(chunks)
    if len(text) > MAX_TEXT or not text.strip():
        text, chunks, kind = "", [""], "unavailable"
        warnings.append("No usable bounded text projection; OCR or manual review may be required.")
    sections, offset = [], 0
    for i, chunk in enumerate(chunks, 1):
        if chunk.strip():
            sections.append({"id": f"{kind}-{i}", "start": offset, "end": offset + len(chunk), "text": chunk})
        offset += len(chunk) + 1
    # Real sections are page/paragraph/visible-text projections rather than
    # fabricated clause numbers. Offset units are Unicode code points.
    return {"id": document_id, "title": document_id, "role": role,
            "format": format, "raw_sha256": _sha(raw),
            "projection_sha256": _sha(text.encode("utf-8")), "text": text,
            "sections": sections, "projection_method": kind, "warnings": warnings,
            "original_bytes": len(raw), "projection_state": "unavailable" if kind == "unavailable" else "available",
            "projection_offset_units":"normalized Unicode code points; not original bytes",
            "source_location":source_location if kind!="unavailable" else None,
            "review_projection":review_projection}

def _evidence(doc, sec, start, end):
    a, b = sec["start"] + start, sec["start"] + end
    return {"document_id": doc["id"], "section_id": sec["id"], "start": a,
            "end": b, "quote": doc["text"][a:b], "raw_sha256": doc["raw_sha256"]}

def _numeric(quote, key):
    if key=="liquidation_multiple":
        words={"one":"1","two":"2","three":"3","four":"4","five":"5",
               "six":"6","seven":"7","eight":"8","nine":"9","ten":"10"}
        if quote.casefold() in words:return words[quote.casefold()]
    pattern=NUMBER+(r"(?:[ \t]+(?P<scale>"+SCALE+r"))?" if key in MONEY_KEYS else "")
    m=re.fullmatch(pattern,quote,re.I)
    if not m or len(quote)>MAX_NUMBER+10:return None
    scale=m.groupdict().get("scale")
    number=quote[:m.start("scale")].strip() if scale else quote
    if len(number)>MAX_NUMBER:return None
    s=number.replace(",","")
    if key in INTEGER_KEYS and "." in s:return None
    if scale:
        # Decimal multiplication uses context precision; integer coefficient
        # shifting instead gives exact normalization even for long decimals.
        power={"thousand":3,"million":6,"billion":9}[scale.casefold()]
        whole,_,fraction=s.partition(".")
        digits=whole+fraction
        offset=len(whole)+power
        if offset>=len(digits):return (digits+"0"*(offset-len(digits))).lstrip("0") or "0"
        return (digits[:offset].lstrip("0") or "0")+"."+digits[offset:]
    return s

def complete_numeric_span(text,start,end,key):
    """Reject clipped, signed, ambiguous or dimensionally incompatible amounts."""
    before=text[max(0,start-50):start]
    after=text[end:end+100]
    if (end+len(after)<len(text) and not after.strip()) or (
        start>len(before) and re.fullmatch(r"\s*(?:(?:USD|CAD|EUR|GBP|US)\s*)?\$?\s*",before,re.I)):
        return False
    if (re.search(r"[\d,.+−-]$",before) or re.match(r"(?:\d|[,.]\d|[eE][+-]?\d|\s*%)",after)
        or re.search(r"[+−-]\s*(?:USD|CAD|EUR|GBP|US)?\s*\$?\s*$",before,re.I)
        or (re.search(r"\(\s*(?:USD|CAD|EUR|GBP|US)?\s*\$?\s*$",before,re.I) and re.match(r"\s*\)",after))):
        return False
    if _SCALE_TAIL.match(after) or _EXTRA_AMOUNT.match(after):return False
    if key in MONEY_KEYS:
        currency_tail=re.match(r"\s*(?:USD|CAD|EUR|GBP)\b",after,re.I)
        remainder=after[currency_tail.end():] if currency_tail else after
        tail=remainder.lstrip()
        # Unknown/mixed currency, compound numbers, estimates, arithmetic and
        # immediate parentheses are not a certified simple amount.
        if (_SCALE_TAIL.match(remainder) or _EXTRA_AMOUNT.match(remainder)
            or re.match(r"[,;]?\s*(?:/|or|and)\s*(?:USD|CAD|EUR|GBP)\b",tail,re.I)
            or re.match(r"(?:(?:or|and above|and below|less fees|minus|plus|subject to calculation|approximately|estimated|in millions?|in thousands?|in billions?|euros?|pounds?|Canadian dollars?|Australian dollars?)\b|[+−±^*/×]|[0-9])",tail,re.I)
            or re.match(r"(?:one|two|three|four|five|six|seven|eight|nine|ten|hundred|thousand|million|billion)\b",tail,re.I)
            or (tail.startswith("(") and not (key=="original_issue_price" and
                re.match(r"\(\s*(?:as adjusted|the [“\"]Original Issue Price)",tail,re.I)))):
            return False
        if key=="cash" and re.match(r"(?:[-–—]\s*)?(?:shares?|securit(?:y|ies)|units?)\b|(?:per[-\s]+|for each\s+|a\s+)(?:shares?|securit(?:y|ies)|units?)\b",tail,re.I):return False
        if key in ("price","original_issue_price") and re.match(r"(?:in (?:the )?aggregate|in total|for all shares)\b",tail,re.I):return False
    # Currency syntax may have an explicit trailing code. A bare $ is not
    # attributed to USD. Cash is aggregate, not consideration per security.
    if key=="cash" and re.match(r"\s*dollars?\s+(?:per[-\s]+|for each\s+)(?:shares?|securities|units?)\b",after,re.I):return False
    # A digit separated by spaces or a glued suffix (e.g. 10USD, 10e3)
    # cannot be silently read as an isolated numeric token.
    if key in MONEY_KEYS and (re.match(r"\s+[0-9]",after) or re.match(r"[A-Za-z]",after)):return False
    return True

def _candidate_context(key, text, match, *, historical=False):
    # Some contexts cannot safely be asserted even as a current term. Retain
    # unknown state instead of claiming an amendment, option, or hypothetical.
    prefix = text[max(0, match.start() - 100):match.start()]
    tail = text[match.end():match.end() + 80]
    if re.search(r"\b(?:not|never|hypothetical|illustrative|example|warrant|option|exercise)\b[^.;\n]{0,80}$", prefix, re.I):
        return False
    if not historical and re.search(r"\b(?:formerly|previously|former|prior|historical)\b[^.;\n]{0,80}$", prefix, re.I):
        return False
    if re.search(r"^\s*[,;]?\s*(?:or\s+\$|unless\s+otherwise|subject\s+to\s+adjustment)", tail, re.I):
        return False
    if key == "shares":
        # Do not relabel warrant, option, or converting-instrument shares as
        # the direct purchase quantity merely because the clause says "issue".
        nearby=text[max(0,match.start()-100):min(len(text),match.end()+140)]
        if re.search(r"\b(?:warrants?|options?|exercise|upon\s+conversion|conversion\s+shares?)\b",nearby,re.I):
            return False
    if key == "liquidation_multiple":
        if prefix.rstrip().endswith(("-", "−", "+", ",")):
            return False
        # SEC charters commonly put the controlling liquidation trigger at the
        # start of a long numbered preference clause, well before the multiple.
        # Keep the same bounded provision-sized context used for other scope
        # work instead of dropping the literal merely because the clause is
        # longer than one sentence fragment.
        context = text[max(0, match.start() - 1600):match.end() + 1600]
        if not re.search(r"\b(?:liquidation|dissolution|winding\s+up|liquidating\s+distribution)\b", context, re.I):
            return False
        if re.search(r"\b(?:redemption|redeem)\b", context, re.I):
            return False
    return True

class RealProvider(Protocol):
    def proposals(self, docs: dict) -> list[dict]: ...

class LiteralProvider:
    """Offline, deterministic source mention recognizer, not a legal parser."""
    def proposals(self, docs):
        return self.mentions(docs)

    def mentions(self, docs, *, historical=False):
        out, seen = [], set()
        for doc in docs.values():
            if doc["projection_state"]!="available":continue
            count = 0
            for key, (roles, patterns) in RULES.items():
                if doc["role"] not in roles:
                    continue
                for section in doc["sections"]:
                    for pattern in patterns:
                        for m in re.finditer(pattern, section["text"], re.I):
                            if not _candidate_context(key, section["text"], m, historical=historical):
                                continue
                            if not complete_numeric_span(section["text"],m.start("value"),m.end("value"),key):continue
                            value = _numeric(m.group("value"), key)
                            if value is None:
                                continue
                            ev = _evidence(doc, section, m.start("value"), m.end("value"))
                            identity = (key, doc["id"], ev["start"], ev["end"])
                            if identity not in seen:
                                seen.add(identity)
                                count += 1
                                if count > MAX_PROPOSALS_PER_DOC:
                                    raise ValueError("too many candidate mentions; manual scope required")
                                out.append({"key": key, "value": value, "evidence": ev})
                    if key in ("price","annual_info_days","quarterly_info_days") and len(doc["sections"])==1 and section["text"]==doc["text"]:
                        from .entailment import source_frames
                        for a,b,value in source_frames(section["text"],key):
                            if not complete_numeric_span(doc["text"],section["start"]+a,section["start"]+b,key):continue
                            # Existing recognizer uses absolute document offsets.
                            if (key,doc["id"],section["start"]+a,section["start"]+b) in seen:continue
                            seen.add((key,doc["id"],section["start"]+a,section["start"]+b));count+=1
                            if count>MAX_PROPOSALS_PER_DOC:raise ValueError("too many candidate mentions; manual scope required")
                            out.append({"key":key,"value":value,"evidence":_evidence(doc,section,a,b)})
                    if key=="original_issue_price":
                        for match in bindings(section["text"]):
                            a,b=match["amount_start"],match["amount_end"]
                            if not complete_numeric_span(section["text"],a,b,key):continue
                            value=_numeric(section["text"][a:b],key)
                            if value is None:continue
                            ev=_evidence(doc,section,a,b)
                            identity=(key,doc["id"],ev["start"],ev["end"])
                            if identity in seen:continue
                            seen.add(identity);count+=1
                            if count>MAX_PROPOSALS_PER_DOC:raise ValueError("too many candidate mentions; manual scope required")
                            out.append({"key":key,"value":value,"evidence":ev})
        return out


def _review_only_candidates(docs):
    """Extract human-review candidates from existing static review projections.

    These candidates stay outside ``facts`` and ``scoped_facts``. The temporary
    available state below is confined to the local literal recognizer call and
    does not change the source document's projection or assurance status.
    """
    out=[]
    for doc in docs.values():
        doc_candidate_start=len(out)
        projection=doc.get("review_projection")
        if not isinstance(projection,dict) or not isinstance(projection.get("text"),str) or not projection["text"].strip():
            continue
        text=projection["text"]
        candidate_doc={**doc,"text":text,"projection_sha256":projection["projection_sha256"],
                       "projection_method":projection.get("method","review-only"),"projection_state":"available",
                       "sections":[{"id":"review-only-static-1","start":0,"end":len(text),"text":text}]}
        proposals=LiteralProvider().mentions({doc["id"]:candidate_doc},historical=True)
        for proposal in proposals:
            mention=make_mention(candidate_doc,proposal["key"],proposal["value"],proposal["evidence"])
            candidate={
                "schema":"dealspec-extraction-review-candidate-0.1",
                "candidate_id":digest({"document_id":doc["id"],"raw_sha256":doc["raw_sha256"],
                    "projection_sha256":projection["projection_sha256"],"key":proposal["key"],
                    "value":proposal["value"],"evidence":mention["evidence"]}),
                "status":"review_only_candidate","assurance_eligible":False,
                "document_id":doc["id"],"raw_sha256":doc["raw_sha256"],
                "projection_sha256":projection["projection_sha256"],
                "projection_method":projection.get("method","review-only-static-html"),
                "visibility_status":"unverified_review_projection",
                "review_reason":projection.get("reason") or "Projection visibility requires review.",
                "extraction_method":"bounded_literal_term_recognizer",
                "key":proposal["key"],"value":proposal["value"],
                "identity":mention["identity"],"evidence":mention["evidence"],
                "provision_evidence":mention["provision_evidence"],
                "qualifier_evidence":mention["qualifier_evidence"],
                "conflicting_qualifiers":mention["conflicting_qualifiers"],
            }
            if proposal["key"] in {"original_issue_price", "liquidation_multiple"}:
                _bind_review_named_charter_term_class(candidate, projection, proposal["key"])
            if doc.get("role") == "closing":
                _bind_review_closing_statement(candidate)
            out.append(candidate)
        out.extend(_review_table_candidates(doc,projection))
        out.extend(_review_financing_schedule_cells(doc,projection))
        if doc.get("role") == "charter":
            out.extend(_review_aggregate_liquidation_preferences(doc,projection))
            out.extend(_review_participation_clauses(doc,projection))
        for candidate in out[doc_candidate_start:]:
            candidate.setdefault("source_mapping_state", "projection_span_mapped_to_original_text_runs")
            candidate.setdefault("uncertainty", {"source_visibility": "unverified",
                "html_layout": "unverified", "financial_scope": "unresolved",
                "semantic_interpretation": "review_required"})
            candidate.setdefault("review_requirements", ["confirm original-document visibility",
                "confirm rendered structure and row/column alignment",
                "confirm financing event, tranche and security-class attachment",
                "authorize reviewer interpretation before relying on calculations"])
            refs=(list(candidate.get("evidence",[]))+list(candidate.get("header_evidence",[]))+
                  list(candidate.get("provision_evidence",[])))
            refs.extend(ref for group in candidate.get("qualifier_evidence",{}).values() for ref in group)
            for ref in refs:
                start,end=ref.get("start"),ref.get("end")
                if type(start) is not int or type(end) is not int or end<=start:continue
                intervals=[]
                for run in projection.get("source_location",{}).get("runs",[]):
                    if run["projection_start"]<end and start<run["projection_end"]:
                        intervals.append({"start":run["source_start"],"end":run["source_end"],
                                          "projection_start":run["projection_start"],
                                          "projection_end":run["projection_end"]})
                ref["source_intervals"]=intervals
                ref["source_offset_unit"]="decoded Unicode code points in original bytes"
                ref["projection_offset_unit"]="normalized Unicode code points"
    return out


def _bind_review_named_charter_term_class(candidate, projection, key):
    """Bind a named charter price/preference to one same-series class.

    The identity stays review-only. The defined term supplies a Series label;
    the document must contain exactly one preferred class with that label.
    """
    evidence = (candidate.get("evidence") or [{}])[0]
    provisions = candidate.get("provision_evidence") or []
    if not provisions:
        return
    anchor = evidence.get("start")
    provision = next((r for r in provisions if r.get("start", 0) <= anchor < r.get("end", 0)), None)
    if not provision:
        return
    local = anchor - provision["start"]
    term_pattern = re.compile(r"(?P<label>Founder\s+Series|Series\s+[A-Z0-9-]+)\s+Original\s+Issue\s+Price", re.I)
    terms = list(term_pattern.finditer(provision["quote"]))
    if key == "original_issue_price":
        preceding = [m for m in terms if m.end() <= local]
        if not preceding:
            return
        term = preceding[-1]
    else:
        following = [m for m in terms if m.start() >= local]
        if not following:
            return
        term = following[0]
    label = " ".join(term.group("label").split())
    class_pattern = (r"\b(?P<class>Founders?\s+Series\s+Preferred\s+Stock)\b" if label.casefold().startswith("founder")
                     else r"\b(?P<class>" + re.escape(label) + r"\s+(?:Convertible\s+)?Preferred\s+Stock)\b")
    text = projection.get("text", "")
    classes = list(re.finditer(class_pattern, text, re.I))
    distinct = {" ".join(m.group("class").split()).casefold(): m for m in classes}
    if len(distinct) != 1:
        return
    selected = next(iter(distinct.values()))
    cls = " ".join(selected.group("class").split())
    class_ref = {"document_id": candidate["document_id"], "section_id": "review-only-static-1",
                 "start": selected.start("class"), "end": selected.end("class"), "quote": selected.group("class"),
                 "raw_sha256": candidate["raw_sha256"], "projection_sha256": candidate["projection_sha256"]}
    term_ref = {"document_id": candidate["document_id"], "section_id": provision["section_id"],
                "start": provision["start"] + term.start("label"),
                "end": provision["start"] + term.end("label"), "quote": term.group("label"),
                "raw_sha256": candidate["raw_sha256"], "projection_sha256": candidate["projection_sha256"]}
    candidate["identity"]["security_class"] = cls
    candidate["qualifier_evidence"]["security_class"] = [term_ref, class_ref]
    candidate["identity_resolution"] = {"state": "provisional_same_series_defined_term_binding",
                                         "assurance_eligible": False,
                                         "reason": "Named charter term series matches one class definition in this document."}


def _bind_review_closing_statement(candidate):
    """Label whether a filing reports a purchase or a conditional agreement."""
    if candidate.get("key") not in {"shares", "cash"}:
        return
    provisions = candidate.get("provision_evidence") or []
    if not provisions:
        return
    number = str(candidate.get("value", "")).replace(",", "")
    patterns = (
        ("source_reports_purchase", re.compile(r"\bpurchased\s+(?P<shares>"+NUMBER+r")\s+shares\b[^.;\n]{0,240}?\bfor\s+\$\s*(?P<cash>"+NUMBER+r")", re.I)),
        ("conditional_additional_purchase_agreement", re.compile(r"\bagreed\s+to\s+acquire\s+an\s+additional\s+(?P<shares>"+NUMBER+r")\s+shares\b[^.;\n]{0,320}?\bfor\s+\$\s*(?P<cash>"+NUMBER+r")[^.;\n]{0,240}?\b(?:in\s+the\s+event|if)\b[^.;\n]{0,200}?\bconditions?\b", re.I)),
    )
    for state, pattern in patterns:
        for match in pattern.finditer(provisions[0].get("quote", "")):
            group = "shares" if candidate["key"] == "shares" else "cash"
            if match.group(group).replace(",", "") == number:
                candidate["reported_statement"] = {"state": state, "assurance_eligible": False,
                    "evidence": provisions[:1],
                    "reason": "Filing text classification only; it does not independently verify payment, issuance, closing, or condition satisfaction."}
                return


def _review_financing_schedule_cells(doc,projection):
    """Expose source-order cells from financing schedules as review-only.

    This path makes table cell and header spans inspectable when an SEC filing
    contains many nested presentation tables. It never promotes values into
    facts: layout, operative event scope and rendered visibility still require
    reviewer judgment.
    """
    out=[]
    for table_index,table in enumerate(projection.get("table_groups",[]) or []):
        rows=table.get("rows",[])
        if table.get("nested") or len(rows)<2:continue
        header=None;share_header=None;cash_header=None
        for row_index,row in enumerate(rows[:3]):
            share_hits=[c for c in row if re.search(r"\b(?:number of|aggregate)?\s*(?:second\s+tranche\s+)?shares\b",c.get("quote", ""),re.I)]
            cash_hits=[c for c in row if re.search(r"aggregate\s+(?:cash\s+)?purchase\s+price",c.get("quote", ""),re.I)]
            if share_hits and cash_hits and share_hits[0]["start"]<cash_hits[0]["start"]:
                header,share_header,cash_header=row_index,share_hits[0],cash_hits[0];break
        if header is None:continue
        # The holder column is the header cell naming the purchaser; each data row's
        # cell at that position is its holder. A name-suffix pattern remains as a
        # fallback for rows whose cells do not align with the header.
        holder_column=next((i for i,c in enumerate(rows[header]) if re.search(r"\b(?:purchaser|investor|holder|stockholder|name)s?\b",c.get("quote", ""),re.I)),None)
        for row in rows[header+1:]:
            values=[];holder=None
            if holder_column is not None and len(row)==len(rows[header]):
                cell=row[holder_column];quote=cell.get("quote","").strip()
                if quote and not re.fullmatch(r"(?:\$\s*)?[\d,]+(?:\.\d+)?",quote):holder=cell
            if holder is None:
                holder=next((c for c in row if re.search(r"\b(?:purchaser|investor|holder)\b|\binc\.?$|\bcorp\.?$|\bl\.?\s?p\.?$|\bllc$|\bltd\.?$",c.get("quote", "").strip(),re.I)),None)
            if holder is not None and re.match(r"\s*(?:total|aggregate)\b",holder.get("quote",""),re.I):continue
            for cell in row:
                value=cell.get("quote","").strip().replace(",","")
                if re.fullmatch(r"(?:\$\s*)?\d+(?:\.\d+)?",value):
                    if value.replace("$","").strip():values.append(cell)
            if not holder or len(values)!=2:continue
            class_match=re.search(r"Series\s+[A-Z0-9]+(?:-[A-Z0-9]+)?\s+Preferred\s+Stock",share_header.get("quote", ""),re.I)
            for key,cell,header_cell,units in (("shares",values[0],share_header,"shares"),("cash",values[1],cash_header,"currency")):
                evidence={"document_id":doc["id"],"section_id":"review-only-static-table",
                          "start":cell["start"],"end":cell["end"],"quote":cell["quote"],
                          "raw_sha256":doc["raw_sha256"],"projection_sha256":projection["projection_sha256"]}
                header_ref={"document_id":doc["id"],"section_id":"review-only-static-table",
                            "start":header_cell["start"],"end":header_cell["end"],"quote":header_cell["quote"],
                            "raw_sha256":doc["raw_sha256"],"projection_sha256":projection["projection_sha256"]}
                holder_ref={"document_id":doc["id"],"section_id":"review-only-static-table",
                            "start":holder["start"],"end":holder["end"],"quote":holder["quote"],
                            "raw_sha256":doc["raw_sha256"],"projection_sha256":projection["projection_sha256"]}
                value=cell["quote"].replace("$","").replace(",","").strip()
                identity={"document_id":doc["id"],"section_id":"review-only-static-table","key":key,
                          "amount":value,"units":units,"holder":holder["quote"],
                          "security_class":" ".join(class_match.group(0).split()) if class_match else None,
                          "financing_event":None,"status":None}
                reason="Table values are paired by source order only; spans, rendered alignment, event scope and visibility require human review."
                candidate={"schema":"dealspec-extraction-review-candidate-0.1",
                    "candidate_id":digest({"document_id":doc["id"],"raw_sha256":doc["raw_sha256"],
                        "projection_sha256":projection["projection_sha256"],"table_index":table_index,
                        "row":row_index,"key":key,"value":value,"evidence":evidence}),
                    "status":"review_only_candidate","assurance_eligible":False,
                    "document_id":doc["id"],"raw_sha256":doc["raw_sha256"],
                    "projection_sha256":projection["projection_sha256"],
                    "projection_method":projection.get("method","static-html-review-only"),
                    "visibility_status":"unverified_review_projection","review_reason":reason,
                    "extraction_method":"bounded_review_only_financing_schedule_cell",
                    "key":key,"value":value,"identity":identity,"evidence":[evidence],
                    "header_evidence":[header_ref],"qualifier_evidence":{"holder":[holder_ref],
                        "security_class":[header_ref] if class_match else []},
                    "conflicting_qualifiers":[]}
                out.append(candidate)
    return out


def _review_participation_clauses(doc, projection):
    """Expose bounded remaining-assets participation language as quoted text."""
    text = projection.get("text", "")
    pattern = re.compile(r"\b(?P<clause>(?:\d+(?:\.\d+)*\s+)?Distribution of Remaining Assets\b.{0,5000}?\bpro rata\b.{0,3000}?\buntil such time as\b.{0,3000}?)(?=\n\d+(?:\.\d+)*\s|$)", re.I | re.S)
    out = []
    for match in pattern.finditer(text):
        quote = match.group("clause").strip()
        if len(quote) > 8000 or len(re.findall(r"\b(?:Series\s+[A-Z0-9-]+|Founder\s+Series)\b", quote, re.I)) < 2:
            continue
        start = match.start("clause") + (len(match.group("clause")) - len(match.group("clause").lstrip()))
        end = start + len(quote)
        evidence = {"document_id": doc["id"], "section_id": "review-only-static-1",
                    "start": start, "end": end, "quote": quote,
                    "raw_sha256": doc["raw_sha256"],
                    "projection_sha256": projection["projection_sha256"]}
        out.append({"schema": "dealspec-extraction-review-candidate-0.1",
                    "candidate_id": digest({"document_id": doc["id"], "raw_sha256": doc["raw_sha256"],
                        "projection_sha256": projection["projection_sha256"], "key": "participation_clause",
                        "evidence": evidence}),
                    "status": "review_only_candidate", "assurance_eligible": False,
                    "document_id": doc["id"], "raw_sha256": doc["raw_sha256"],
                    "projection_sha256": projection["projection_sha256"],
                    "projection_method": projection.get("method", "static-html-review-only"),
                    "visibility_status": "unverified_review_projection",
                    "review_reason": "Quoted clause names multiple classes; participation interpretation and rendered visibility require human review.",
                    "extraction_method": "bounded_review_only_remaining_assets_clause",
                    "key": "participation_clause", "value": quote,
                    "identity": {"document_id": doc["id"], "section_id": "review-only-static-1",
                                 "security_class": None, "financing_event": None,
                                 "key": "participation_clause", "units": "quoted_clause"},
                    "evidence": [evidence], "header_evidence": [],
                    "qualifier_evidence": {"security_class": [], "financing_event": []},
                    "conflicting_qualifiers": []})
    return out


def _review_aggregate_liquidation_preferences(doc, projection):
    """Expose a named aggregate dollar preference without modeling priority."""
    text = projection.get("text", "")
    pattern = re.compile(r"(?:USD\s*\$?|\$)\s*(?P<value>"+NUMBER+r")\s*\(\s*(?:the\s+)?[“\"](?P<label>(?:Series\s+[A-Z0-9-]+|Founders?\s+Series)\s+Liquidation\s+Preference)[”\"]\s*\)", re.I)
    out = []
    for match in pattern.finditer(text):
        value = match.group("value").replace(",", "")
        label = " ".join(match.group("label").split())
        class_label = re.sub(r"\s+Liquidation\s+Preference$", "", label, flags=re.I)
        class_pattern = (r"\b(?P<class>Founders?\s+Series\s+Preferred\s+Stock)\b" if class_label.casefold().startswith("founder")
                         else r"\b(?P<class>" + re.escape(class_label) + r"\s+Preferred\s+Stock)\b")
        class_hits = list(re.finditer(class_pattern, text, re.I))
        distinct = {" ".join(m.group("class").split()).casefold(): m for m in class_hits}
        security_class = next(iter(distinct.values())).group("class") if len(distinct) == 1 else None
        start, end = match.start("value"), match.end("value")
        evidence = {"document_id": doc["id"], "section_id": "review-only-static-1", "start": start,
                    "end": end, "quote": match.group("value"), "raw_sha256": doc["raw_sha256"],
                    "projection_sha256": projection["projection_sha256"]}
        term_ref = {"document_id": doc["id"], "section_id": "review-only-static-1",
                    "start": match.start("label"), "end": match.end("label"), "quote": match.group("label"),
                    "raw_sha256": doc["raw_sha256"], "projection_sha256": projection["projection_sha256"]}
        qualifiers = {"security_class": [term_ref], "liquidation_preference_term": [term_ref]}
        if security_class:
            chosen = next(iter(distinct.values()))
            qualifiers["security_class"].append({"document_id": doc["id"], "section_id": "review-only-static-1",
                "start": chosen.start("class"), "end": chosen.end("class"), "quote": chosen.group("class"),
                "raw_sha256": doc["raw_sha256"], "projection_sha256": projection["projection_sha256"]})
        out.append({"schema": "dealspec-extraction-review-candidate-0.1",
            "candidate_id": digest({"document_id": doc["id"], "raw_sha256": doc["raw_sha256"],
                "projection_sha256": projection["projection_sha256"], "key": "liquidation_preference_amount",
                "evidence": evidence}),
            "status": "review_only_candidate", "assurance_eligible": False,
            "document_id": doc["id"], "raw_sha256": doc["raw_sha256"],
            "projection_sha256": projection["projection_sha256"],
            "projection_method": projection.get("method", "static-html-review-only"),
            "visibility_status": "unverified_review_projection",
            "review_reason": "Named aggregate preference amount; priority, class identity and rendered visibility require review.",
            "extraction_method": "bounded_review_only_named_aggregate_preference",
            "key": "liquidation_preference_amount", "value": value,
            "identity": {"document_id": doc["id"], "section_id": "review-only-static-1",
                         "security_class": security_class, "financing_event": None,
                         "key": "liquidation_preference_amount", "units": "currency"},
            "evidence": [evidence], "header_evidence": [], "provision_evidence": [term_ref],
            "qualifier_evidence": qualifiers, "conflicting_qualifiers": []})
    return out


_TABLE_HEADERS={
    "holder":r"^(?:holder|shareholder|purchaser|investor|name)$",
    "security_class":r"^(?:class|security class|series|security)$",
    "shares":r"^(?:shares|number of shares|share quantity|quantity)$",
    "price":r"^(?:price per share|purchase price per share|issue price per share)$",
    "original_issue_price":r"^(?:original issue price|original price(?: \(usd\))?)$",
    "conversion_price":r"^(?:conversion price|conversion price \(usd\))$",
    "liquidation_multiple":r"^(?:preference|liquidation preference|liquidation multiple|preference multiple)$",
    "seniority":r"^(?:seniority|seniority rank|priority rank)$",
    "participation":r"^(?:participation|participating)$",
    "election":r"^(?:conversion|conversion election|election)$",
}

def _review_table_candidates(doc,projection):
    """Expose conservative cell-bound candidates for explicit one-table grids.

    These remain review-only because HTML visibility and legal row meaning are
    not established by the static projection. Header and value citations are
    retained separately so the reviewer can verify each column relationship.
    """
    meta=projection.get("table_metadata") or {};rows=projection.get("table_rows") or []
    reason=projection.get("reason") or ""
    unsafe_reasons=("ambiguous HTML closing tag","active script omitted","misplaced or unsupported HTML declaration",
                    "nested layout dimensions","superscript or subscript","ambiguous numerical expression",
                    "unsupported HTML character reference")
    if (meta.get("table_count")!=1 or meta.get("nested") or meta.get("spanned") or len(rows)<2
            or "table structure requires independent semantic review before assurance" not in reason
            or any(token in reason for token in unsafe_reasons)):
        return []
    text=projection["text"]
    headers=rows[0]
    if not headers or any(not isinstance(c.get("quote"),str) for c in headers):return []
    indexes={}
    for field,pattern in _TABLE_HEADERS.items():
        found=[i for i,c in enumerate(headers) if re.fullmatch(pattern," ".join(c["quote"].casefold().split()))]
        if len(found)==1:indexes[field]=found[0]
    required={"holder","security_class","shares"}
    if not required<=indexes.keys():return []
    company_hits=list(re.finditer(r"\bCapitalization table for\s+([A-Za-z][A-Za-z0-9 &'’(),.-]{0,100}?)(?=[.;\n]|$)",text,re.I))
    company=company_hits[0].group(1).strip() if len(company_hits)==1 else None
    def ref(cell):
        return {"document_id":doc["id"],"section_id":"review-only-static-table",
                "start":cell["start"],"end":cell["end"],"quote":cell["quote"],
                "raw_sha256":doc["raw_sha256"],"projection_sha256":projection["projection_sha256"]}
    out=[]
    for row_number,cells in enumerate(rows[1:],1):
        if len(cells)!=len(headers):continue
        values={field:cells[index]["quote"].strip() for field,index in indexes.items()}
        holder,security_class=values.get("holder"),values.get("security_class")
        if not holder or not security_class:continue
        for field,key in (("shares","shares"),("price","price"),
                          ("original_issue_price","original_issue_price"),
                          ("liquidation_multiple","liquidation_multiple")):
            if field not in indexes:continue
            cell=cells[indexes[field]];raw_value=cell["quote"].strip()
            if not raw_value:continue
            value_match=re.fullmatch(r"([0-9][0-9,]*(?:\.[0-9]+)?)(?:\s*[x×])?",raw_value,re.I) if key=="liquidation_multiple" else None
            value=_numeric(value_match.group(1),key) if value_match else _numeric(raw_value,key)
            if value is None:continue
            anchor=ref(cell);class_ref=ref(cells[indexes["security_class"]])
            class_header_ref=ref(headers[indexes["security_class"]])
            holder_header_ref=ref(headers[indexes["holder"]])
            header_ref=ref(headers[indexes[field]])
            identity={"document_id":doc["id"],"section_id":"review-only-static-table",
                      "company":company,"financing_event":None,"provision":None,
                      "security_class":security_class,"instrument":("Preferred Stock" if "preferred" in security_class.casefold() else None),
                      "holder":holder,"currency":None,"status":None,"effective_date":None,"recorded_date":None,
                      "key":key,"amount":value,"units":{"shares":"shares","price":"currency_per_share",
                          "original_issue_price":"currency_per_share","liquidation_multiple":"multiple"}[key]}
            out.append({"schema":"dealspec-extraction-review-candidate-0.1",
                "candidate_id":digest({"document_id":doc["id"],"raw_sha256":doc["raw_sha256"],
                    "projection_sha256":projection["projection_sha256"],"table_row":row_number,"key":key,"evidence":anchor}),
                "status":"review_only_candidate","assurance_eligible":False,
                "document_id":doc["id"],"raw_sha256":doc["raw_sha256"],
                "projection_sha256":projection["projection_sha256"],
                "projection_method":projection.get("method","static-html-review-only"),
                "visibility_status":"unverified_review_projection",
                "review_reason":"Table row/column semantics and rendered visibility require human review.",
                "extraction_method":"bounded_static_html_table_cell_candidate",
                "key":key,"value":value,"identity":identity,"evidence":[anchor],
                "qualifier_evidence":{"company":[ref({"start":company_hits[0].start(1),"end":company_hits[0].end(1),"quote":company})] if company else [],
                                      "security_class":[class_ref,class_header_ref],
                                      "holder":[ref(cells[indexes["holder"]]),holder_header_ref]},
                "header_evidence":[header_ref],"conflicting_qualifiers":[]})
    return out

def _extract(docs, provider=None, reviews=None):
    from .semantic import verify_reference
    grounded = LiteralProvider().proposals(docs)
    for p in grounded:
        verify_reference(docs, p["evidence"], require_projection=False)
    proposals = grounded if provider is None else provider.proposals({k:v for k,v in docs.items() if v["projection_state"]=="available"})
    # A replacement provider may abstain or select supported spans, but may not
    # manufacture a fact label merely because its quote happens to occur.
    candidates = {(p["key"], p["value"], digest(p["evidence"])): p for p in grounded}
    selected = set()
    for p in proposals:
        if not isinstance(p, dict) or set(p) != {"key", "value", "evidence"} or not isinstance(p["key"], str) or not isinstance(p["value"], str):
            raise ValueError("invalid real-mode proposal")
        ident = (p["key"], p["value"], digest(p["evidence"]))
        if ident not in candidates:
            raise ValueError("unsupported or ungrounded real-mode proposal")
        selected.add(ident)
    # Do not permit an alternative provider to silently conceal conflicting
    # literal mentions; if it accepts a field, all grounded values surface.
    accepted = {(candidates[i]["evidence"]["document_id"], i[0]) for i in selected}
    grouped = {}
    for p in grounded:
        k = (p["evidence"]["document_id"], p["key"])
        if k in accepted:
            grouped.setdefault(k, []).append(p)
    facts = []
    for doc in docs.values():
        for key, (roles, _) in RULES.items():
            if doc["role"] not in roles:
                continue
            ps = grouped.get((doc["id"], key), [])
            # Compare numerically equal decimals without collapsing citation
            # precision or losing an alternate source span.
            values = {Decimal(p["value"]) for p in ps}
            state = "unknown" if not ps else "extracted" if len(values) == 1 else "disputed"
            value = ps[0]["value"] if state == "extracted" else None
            id = f"{doc['id']}:{key}"
            fp = digest({"document": doc["raw_sha256"], "key": key, "proposals": ps})
            review = (reviews or {}).get(id)
            if review and review.get("fingerprint") == fp and state == "extracted" and review.get("state") in {"verified", "disputed"}:
                state = review["state"]
            facts.append({"id": id, "key": key, "document_id": doc["id"], "slot": doc["id"], "state": state, "value": value,
                          "evidence": [p["evidence"] for p in ps], "fingerprint": fp,
                          "scope": "literal document mention; class, holder, currency and operative effect not resolved"})
    return facts

HEADING = re.compile(r"(?mi)^\s*(?:Section\s+)?(\d+(?:\.\d+){1,4})\.?\s+(?=[A-Z])")
HTML_SINGLE_LEVEL_HEADING = re.compile(r"(?mi)^\s*(?:Section\s+)?(\d+)\.?\s+(?=[A-Z])")
SINGLE_LEVEL_SECTION_HEADING = re.compile(r"(?mi)^\s*Section\s+(\d+)\.?\s+(?=[A-Z])")
ARTICLE_HEADING = re.compile(r"(?mi)^\s*Article\s+([IVXLCDM]{1,8})\s*\.?\s*(?=\s|$)[^\n]*$")
EXHIBIT_HEADING = re.compile(r"(?mi)^\s*(Exhibit|Schedule|Annex)\s+([A-Z0-9][A-Z0-9.-]{0,15})\s*$")
REFERENCE = re.compile(r"(?:(?<!\w)(Section|Exhibit|Schedule|Annex|Article|Clause)\s+|(§)\s*)(\d+(?:\.\d+)*|[A-Z][A-Z0-9.-]{0,15})\b", re.I)
SCHEDULE_TITLE = re.compile(r"^\s*Schedule\s+of\s+(?:Purchasers|Investors|Shareholders|Securities|Holdings)\s*$",re.I)
DEFINITION = re.compile(r'[“"]([^“”"\n]{2,80})[”"]\s+(?:shall\s+mean|means)\s+([^\n;]{1,320})', re.I)

def _diagnostics(doc):
    definitions, refs = [], []
    targets, truncated_defs, truncated_targets = {}, False, False
    target_count = 0
    for sec in doc["sections"]:
        heading_matchers=[HEADING]
        if doc.get("projection_method")=="canonical-html-visible":
            heading_matchers.append(HTML_SINGLE_LEVEL_HEADING)
        elif doc.get("format")=="docx":
            heading_matchers.append(SINGLE_LEVEL_SECTION_HEADING)
        for matcher in (*heading_matchers,ARTICLE_HEADING,EXHIBIT_HEADING):
            for m in matcher.finditer(sec["text"]):
                if target_count >= MAX_DIAGNOSTIC_ITEMS:
                    truncated_targets = True
                    break
                if matcher is ARTICLE_HEADING:
                    key = ("article", m.group(1).upper())
                    ev = _evidence(doc, sec, m.start(1), m.end(1))
                elif matcher in heading_matchers:
                    key = ("section", m.group(1))
                    ev = _evidence(doc, sec, m.start(1), m.end(1))
                else:
                    key = (m.group(1).lower(), m.group(2).upper())
                    ev = _evidence(doc, sec, m.start(1), m.end(2))
                targets.setdefault(key, []).append(ev)
                target_count += 1
        for m in DEFINITION.finditer(sec["text"]):
            if len(definitions) >= MAX_DIAGNOSTIC_ITEMS:
                truncated_defs = True
                break
            definitions.append({"term": m.group(1), "candidate_definition": m.group(2), "evidence": _evidence(doc, sec, m.start(), m.end()), "state": "candidate_only"})
    term_index = {}
    for i, d in enumerate(definitions):
        term_index.setdefault(d["term"].casefold(), []).append(i)
    term_links, truncated_links = [], False
    if not truncated_defs:
        unique = {definitions[ids[0]]["term"]: definitions[ids[0]]["evidence"]
                  for ids in term_index.values() if len(ids) == 1}
        if unique:
            # One bounded regex scan instead of definitions × text scans.
            matcher = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(x) for x in sorted(unique, key=len, reverse=True)) + r")(?!\w)")
            for sec in doc["sections"]:
                for m in matcher.finditer(sec["text"]):
                    if len(term_links) >= MAX_DIAGNOSTIC_ITEMS:
                        truncated_links = True
                        break
                    ev, de = _evidence(doc, sec, m.start(), m.end()), unique[m.group()]
                    if de["start"] <= ev["start"] < de["end"]:
                        continue
                    term_links.append({"term": m.group(), "state": "single_textual_definition_candidate", "reference": ev, "target": de})
    truncated_refs = False
    for sec in doc["sections"]:
        for m in REFERENCE.finditer(sec["text"]):
            if m.group(1) and m.group(1).casefold()=="schedule" and SCHEDULE_TITLE.fullmatch(sec["text"]):
                continue
            if len(refs) >= MAX_DIAGNOSTIC_ITEMS:
                truncated_refs = True
                break
            k = ((m.group(1) or "section").lower(), m.group(3).upper())
            evidence = _evidence(doc, sec, m.start(), m.end())
            matches = targets.get(k, [])
            if any(evidence["start"] <= t["start"] < evidence["end"] for t in matches):
                continue
            state = "diagnostics_truncated" if truncated_targets else "single_textual_target_candidate" if len(matches) == 1 else "ambiguous_target" if matches else "not_located_in_this_document"
            refs.append({"kind": k[0], "label": k[1], "state": state,
                         "reference": evidence, "targets": matches,
                         "interpretation": "Textual reference only; absence does not establish a missing legal requirement or violation."})
    return {"document_id": doc["id"], "definitions": definitions,
            "definition_links": term_links, "references": refs,
            "truncated": truncated_defs or truncated_targets or truncated_links or truncated_refs}

def key_bearing_documents(documents, key):
    """(id, raw hash) of every document, in any role, stating ``key`` by a recognizer.

    A review attests a fact against the statements of the same term that were
    in the packet when it was made. Extraction is role-gated; this is not.
    """
    patterns = RULES.get(key, ((), ()))[1]
    out = set()
    for d in documents:
        text = d.get("text") or ""
        if any(re.search(p, text, re.I) for p in patterns):
            out.add((d["id"], d.get("raw_sha256")))
    return frozenset(out)


def real_packet(raw, reviews=None, provider=None, *, semantic_provider=None):
    if not isinstance(raw, dict) or not raw or len(raw) > MAX_DOCS:
        raise ValueError("invalid real document packet")
    if any(not isinstance(k, str) for k in raw):
        raise ValueError("invalid document identifier")
    if any(not isinstance(v, dict) for v in raw.values()):
        raise ValueError("invalid source specification")
    if sum(len(_get_bytes(v)) for v in raw.values()) > MAX_PACKET_RAW:
        raise ValueError("packet exceeds size limits")
    docs = {k: ingest_document(k, raw[k]) for k in sorted(raw)}
    facts = _extract(docs, provider, reviews)
    # Source-level scope is separate from the legacy literal register. A provider
    # cannot promote a historical or conditional statement into an operative fact.
    mentions = [make_mention(docs[p["evidence"]["document_id"]], p["key"], p["value"], p["evidence"])
                for p in LiteralProvider().mentions(docs, historical=True)]
    review_candidates = _review_only_candidates(docs)
    disputed_reviews={f["id"] for f in facts if (reviews or {}).get(f["id"],{}).get("state")=="disputed" and (reviews or {}).get(f["id"],{}).get("fingerprint")==f["fingerprint"]}
    for m in mentions:
        i=m["identity"]
        if i["document_id"]+":"+i["key"] in disputed_reviews:m["state"]="disputed"
    # Experimental provider candidates are additive, not a way to hide a
    # conflicting literal mention. Never promote them into the legacy register.
    diagnostics = [_diagnostics(d) for d in docs.values()]
    resolution=resolve_packet(list(docs.values()),mentions,diagnostics)
    semantic = None
    if semantic_provider is not None:
        from collections import Counter
        from .entailment import EntailmentVerifier
        from .semantic import collect_candidates
        candidates, semantic = collect_candidates(docs, semantic_provider)
        verifier=EntailmentVerifier(docs,resolution)
        assessments=[];novel=[]
        for m in candidates:
            assessment=verifier.assess(m)
            assessments.append({"candidate_id":m["id"],**assessment})
            m["semantic_provenance"]["entailment"]=assessment["outcome"]
            # Corroborated candidate adds no authority: the independent source
            # occurrence already exists. Contradicted candidates are withheld.
            # Unsupported/ambiguous candidates remain visible, never promoted.
            if assessment["outcome"] in ("supported","contradicted"):continue
            i=m["identity"]
            if i["document_id"]+":"+i["key"] in disputed_reviews:m["state"]="disputed"
            novel.append(m)
        semantic["literal_mentions"]=len(mentions)
        semantic["novel_candidates"]=len(novel)
        semantic["entailment_outcomes"]=dict(sorted(Counter(x["outcome"] for x in assessments).items()))
        semantic["entailment_assessments"]=assessments
        mentions.extend(novel)
        resolution=resolve_packet(list(docs.values()),mentions,diagnostics)
    # Legacy operator review is not permission to bless an unresolved fact.
    # Retain source spans for review and omit the asserted value when the
    # independent scan detects a gap, or an explicit non-current status.
    for f in facts:
        covered=for_key(resolution,f["document_id"],f["key"])
        source=[m for m in resolution["mentions"] if m["identity"]["document_id"]==f["document_id"] and m["identity"]["key"]==f["key"] and not m.get("semantic_provenance")]
        qualified=any(m["identity"]["status"] in ("conditional","historical","amended","superseded") or m["conflicting_qualifiers"] for m in source)
        if f["value"] is not None and (covered["state"]!="no_detected_gap" or qualified):
            f["value"]=None;f["state"]="unknown"
            f["scope"]+="; unresolved competing candidate or contractual qualification, manual review required"
            f["coverage_issues"]=covered["issues"]
    roles_present = sorted({d["role"] for d in docs.values()})
    refs_not_located = sum(1 for di in diagnostics for r in di["references"] if r["state"] == "not_located_in_this_document" and r["kind"] in {"exhibit", "schedule", "annex"})
    context = {"transaction_id": "unassigned-real-packet", "company": "Unassigned", "fund": "Unassigned",
               "investment_id": "unassigned", "as_of": None, "known_at": None, "round": "Unassigned", "currency": None}
    portfolio = {"status": "unknown", "provisional": True, "reason": "No established identity, dated grant/amendment history or holder rights.",
                 "rights": [], "exceptions": [], "source_events": [], "action_queue": [], "obligations": [],
                 "counts": {"rights": 0, "open_exceptions": 0, "obligation_status": {}}, "as_of": None, "known_at": None}
    from .operative_terms import SCHEMA as OPERATIVE_TERMS_SCHEMA
    report = {"mode": "real", "schema": "vertical-real-0.1", "extraction_policy": REAL_EXTRACTION_POLICY, "context": context,
            "documents": list(docs.values()), "transaction": {"id": context["transaction_id"], "stage": "unknown", "terms": {}},
            "facts": facts, "scoped_facts": mentions, "checks": [], "risk": None, "arithmetic": "unknown",
            "review_only_candidates": review_candidates,
            "waterfall": {"status": "unknown", "reason": "No reconciled capitalization, ownership or operative economic terms."},
            "portfolio": portfolio, "transaction_verification": "unknown", "provisional": True,
            "packet_completeness": {"state": "unknown", "roles_supplied": roles_present, "attachment_references_not_located_in_source_document": refs_not_located},
            "reference_diagnostics": diagnostics, "resolution": resolution,
            "operative_terms": {"schema": OPERATIVE_TERMS_SCHEMA, "status": "query_required", "interface": "dealspec.vertical.operative_terms.resolve_from_report(report, term, as_of, scope)"},
            "snapshot_id": digest({"mode": "real", "extraction_policy": REAL_EXTRACTION_POLICY, "operative_terms_schema": OPERATIVE_TERMS_SCHEMA, "documents": [(d["id"], d["role"], d["format"], d["raw_sha256"], d["projection_sha256"]) for d in docs.values()], "facts": facts, "scoped_facts": mentions,"review_only_candidates":review_candidates,"resolution": resolution}),
            "limitations": "Literal source mentions only, not legal conclusions. Provider cannot expand supported semantics. No assumed investor, approved baseline, class scope, currency or rights history. Textual links are candidate references; a missing document is not a contractual violation."}

    if semantic is not None:
        report["semantic_extraction"] = semantic
        report["snapshot_id"] = digest({"base":report["snapshot_id"],"semantic_extraction":semantic})
        report["limitations"] += " Semantic experiment: independent entailment assessments are separate from candidate-only unsupported or ambiguous proposals; none receives operative authority."
    return report
