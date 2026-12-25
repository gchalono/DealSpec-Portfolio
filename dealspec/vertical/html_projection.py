"""Bounded static HTML source projection. No renderer, URL resolver or script engine.

The strict subset preserves source order, not arbitrary browser layout. An
unresolved external script can only yield an isolated review-only projection.
A source map names original decoded Unicode runs, not fabricated byte/page
coordinates; normalization may merge whitespace or decode entities.
"""
from __future__ import annotations

from html import unescape
from html.parser import HTMLParser
import re
import json
import time
from decimal import Decimal
from dataclasses import dataclass

MAX_EVENTS = 120_000
MAX_DEPTH = 64
MAX_HTML_CHARS = 5_000_000
MAX_TEXT = 1_000_000
MAX_SECONDS = 5
MAX_ATTR = 4096
MAX_RUNS = 30_000

VOID = frozenset("br hr col meta link img input source area base embed param track wbr".split())
BLOCK = frozenset("address article aside blockquote br caption dd div dl dt footer h1 h2 h3 h4 h5 h6 header hr li main ol p pre section table td th tr ul thead tbody tfoot colgroup center".split())
INLINE = frozenset("a b em font i small span strong sub sup u".split())
ALLOWED = BLOCK | INLINE | VOID | {"html","head","title","body","script","style"}
TABLE_PARENT = {"table":{"caption","colgroup","thead","tbody","tfoot","tr"}, "thead":{"tr"}, "tbody":{"tr"}, "tfoot":{"tr"}, "tr":{"td","th"}, "colgroup":{"col"}}
TABLE_CHILD = {tag: {parent for parent,children in TABLE_PARENT.items() if tag in children} for tag in set().union(*TABLE_PARENT.values())}
# Explicitly supported CSS values; no custom properties, escapes, CSS comments,
# functions (except validated RGB below), negative or relative displacement.
FONT = r"(?:times new roman|times|serif|sans-serif|arial|arial unicode ms|calibri|helvetica|courier new|monospace)"
FONT_LIST = r"(?:'"+FONT+r"'|\""+FONT+r"\"|"+FONT+r")(?:\s*,\s*(?:'"+FONT+r"'|\""+FONT+r"\"|"+FONT+r")){0,5}"
LENGTH = re.compile(r"(\d{1,3}(?:\.\d{1,6})?)(pt|px|in|em|%)?", re.I)
COLOR = re.compile(r"(?:black|navy|blue|#000|#[0-9a-f]{6})",re.I)
WRAPPER = re.compile(r"\A\s*<DOCUMENT>\s*<TYPE>[^<>\r\n]{1,100}\s*<SEQUENCE>\d{1,9}\s*<FILENAME>[^<>\r\n]{1,300}\s*(?:<DESCRIPTION>[^<>\r\n]{0,500}\s*)?<TEXT>\s*(?P<html>(?:<!DOCTYPE\s+html\s*>\s*)?<html\b[\s\S]*</html\s*>)\s*</TEXT>\s*</DOCUMENT>\s*\Z",re.I)
SEC_TEXT_WRAPPER = re.compile(r"\A\s*<DOCUMENT>\s*<TYPE>[^<>\r\n]{1,100}\s*<SEQUENCE>\d{1,9}\s*<FILENAME>[^<>\r\n]{1,300}\s*(?:<DESCRIPTION>[^<>\r\n]{0,500}\s*)?<TEXT>\s*(?P<body>[\s\S]*?)\s*</TEXT>\s*</DOCUMENT>\s*\Z",re.I)

def fail(reason):
    raise ValueError("hidden_content_detected: "+reason+"; visibility review required")

def unsafe_controls(text):
    # Do not erase invisible control characters that can join a monetary
    # expression or visually reorder it. ZWJ/ZWNJ also require review.
    import unicodedata
    return any((unicodedata.category(c) in {"Cc","Cf","Cs"} and c not in "\t\n\r") for c in text)

def length(value, *, maximum=144, percentage=100, allow_auto=False):
    if allow_auto and value=="auto":return True
    m=LENGTH.fullmatch(value)
    if not m:return False
    n=Decimal(m[1]);unit=(m[2] or "").lower()
    if not unit:return n==0
    return n <= (Decimal(percentage) if unit=="%" else Decimal(maximum)/{"pt":Decimal(1),"px":Decimal(".75"),"in":Decimal(72),"em":Decimal(16)}[unit])

def dimensions(value, maximum=144, n=4, *, allow_auto=False):
    parts=value.split()
    return 1<=len(parts)<=n and all(length(p,maximum=maximum,allow_auto=allow_auto) for p in parts)

def font_size(value):
    m=LENGTH.fullmatch(value)
    if not m:return False
    n=Decimal(m[1]);u=(m[2] or "").lower()
    return (u=="pt" and 8<=n<=72) or (u=="px" and 11<=n<=96)

def foreground(value):
    if not COLOR.fullmatch(value):return False
    if not value.startswith("#") or value=="#000":return True
    # Reject low contrast colors. Deliberately conservative dark text on
    # white/transparent or an explicitly supported light background.
    return max(int(value[i:i+2],16) for i in (1,3,5))<=100

def border(value):
    return len(value.split())<=4 and all(p in {"black","#000","#000000","transparent","solid","double","none"} or length(p,maximum=4,percentage=0) for p in value.split())

def safe_style(value, tag, *, review_only=False):
    if len(value)>MAX_ATTR or any(c in value for c in "\\{}@!") or "/*" in value:return False
    seen=set()
    for decl in value.lower().split(";"):
        if not decl.strip():continue
        prop,sep,v=decl.partition(":");p=prop.strip();v=v.strip()
        if not sep or p in seen or not v:return False
        seen.add(p)
        ok=False
        if p=="font-family":ok=bool(re.fullmatch(FONT_LIST,v,re.I))
        elif p=="font-size":ok=font_size(v)
        elif p=="font":
            m=re.fullmatch(r"(?:(?:normal|bold|italic|small-caps)\s+){0,3}(\S+)\s+("+FONT_LIST+r")",v,re.I)
            ok=bool(m and font_size(m[1]))
        elif p=="font-style":ok=v in {"normal","italic","oblique"}
        elif p=="font-weight":ok=v in {"normal","bold",*[str(i) for i in range(100,1000,100)]}
        elif p=="font-variant":ok=v in {"normal","small-caps"}
        elif p=="text-align":ok=v in {"left","right","center","justify"}
        elif p=="text-decoration":ok=v in {"none","underline","underline solid"}
        elif p in {"text-decoration-color","text-underline-color"}:ok=foreground(v)
        elif p=="color":ok=foreground(v)
        elif p=="background-color":ok=v in {"white","transparent","#fff","#ffffff","rgb(204,238,255)"}
        elif p=="white-space":ok=v in {"normal","pre-wrap","nowrap"}
        elif p in {"margin","padding"}:ok=dimensions(v,maximum=216,n=4,allow_auto=p=="margin")
        elif p.startswith(("margin-","padding-")) and p.split("-",1)[1] in {"top","bottom","left","right"}:ok=dimensions(v,maximum=216,n=1,allow_auto=p.startswith("margin"))
        elif p=="text-indent":ok=length(v,maximum=216,percentage=30)
        elif p=="vertical-align":ok=v in {"top","bottom","middle","baseline","text-top","text-bottom","sub","super"}
        elif p in {"width","min-width","max-width"} and tag in {"table","td","th","tr","col","hr","div"}:ok=length(v,maximum=864) and v not in {"0","0pt","0px","0%"} or v=="auto"
        elif p in {"height","min-height"} and tag in {"td","th","tr","hr","table","div"}:ok=length(v,maximum=864)
        elif p in {"border","border-top","border-bottom","border-left","border-right","border-width"}:ok=border(v)
        elif p=="border-collapse":ok=v in {"collapse","separate"}
        elif p=="border-spacing":ok=dimensions(v,maximum=12,n=2)
        elif p in {"page-break-before","page-break-after","page-break-inside","break-before"}:ok=v in {"always","avoid","auto","page"}
        elif p=="line-height":ok=v=="normal" or bool(re.fullmatch(r"1[0123456789][0-9]%",v)) or v=="200%" or bool(re.fullmatch(r"1(?:\.[0-9]{1,2})?|2(?:\.0{1,2})?",v))
        elif p=="text-transform":ok=v=="none" or (review_only and v=="uppercase") # review preserves literal source, not transformed glyphs
        elif p=="word-break":ok=v in {"normal","break-word"}
        elif p=="table-layout":ok=v=="auto"
        if not ok:return False
    return True

def attrs_ok(tag, attrs, *, review_only=False):
    for k,v in attrs.items():
        v=v or ""
        if len(v)>MAX_ATTR or unsafe_controls(v):return False
        low=v.lower().strip()
        if k=="style":
            if not safe_style(v,tag,review_only=review_only):return False
        elif k in {"id","class"}:
            if not re.fullmatch(r"[A-Za-z0-9_ .:-]{1,256}",v):return False
        elif k=="align":
            if low not in {"left","right","center","justify"}:return False
        elif k=="valign" and tag in {"td","th","tr"}:
            if low not in {"top","bottom","middle","baseline"}:return False
        elif k in {"colspan","rowspan"} and tag in {"td","th"}:
            if not re.fullmatch(r"[1-9]\d{0,2}",v):return False
        elif k in {"cellpadding","cellspacing","border"} and tag=="table":
            if not re.fullmatch(r"[0-9]{1,2}",v):return False
        elif k in {"width","height"} and tag in {"td","th","tr","table","hr","col"}:
            if not (length(low,maximum=864) or re.fullmatch(r"[1-9]\d{0,2}",low)):return False
        elif k=="face" and tag=="font":
            if not re.fullmatch(FONT_LIST,low,re.I):return False
        elif k=="size" and tag=="font":
            if low not in {"2","3","4","5","6","7"}:return False
        elif k=="size" and tag=="hr":
            if not re.fullmatch(r"[1-9]\d?",low):return False
        elif k=="noshade" and tag=="hr":
            if low not in {"","noshade"}:return False
        elif k=="nowrap" and tag in {"td","th"}:
            if low not in {"","nowrap"}:return False
        elif k in {"color","text"}:
            if not foreground(low):return False
        elif k=="bgcolor":
            if low not in {"white","#fff","#ffffff","rgb(204,238,255)"}:return False
        elif tag=="a" and k=="name":
            if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,256}",v):return False
        elif tag=="meta" and k=="charset":
            if low!="utf-8":return False
        elif tag=="html" and k=="lang":
            if not re.fullmatch(r"[a-zA-Z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,3}",v):return False
        else:return False
    return True

@dataclass
class Projection:
    text: str
    source_runs: list
    review_reason: str | None
    source_container: str
    isolated_statement_rows: bool = False
    table_rows: list | None = None
    table_metadata: dict | None = None
    notes: list | None = None
    table_groups: list | None = None

class Parser(HTMLParser):
    def __init__(self, source, base=0, *, allow_trailing_script=False, allow_unverified_attributes=False,
                 allow_ambiguous_block_nesting=False, allow_unverified_active_scripts=False,
                 allow_ambiguous_closing_tags=False, allow_unverified_declarations=False):
        super().__init__(convert_charrefs=False)
        self.source=source;self.base=base;self.start=time.monotonic();self.events=0
        self.stack=[];self.hidden_elements=[];self.runs=[];self.parts=[];self.size=0;self.script=False;self.trailing=False
        self.allow_trailing_script=allow_trailing_script;self.allow_unverified_attributes=allow_unverified_attributes;self.allow_ambiguous_block_nesting=allow_ambiguous_block_nesting;self.allow_unverified_active_scripts=allow_unverified_active_scripts;self.allow_ambiguous_closing_tags=allow_ambiguous_closing_tags;self.allow_unverified_declarations=allow_unverified_declarations;self.attribute_review=False;self.stylesheet_review=False;self.structure_review=False;self.closing_tag_review=False;self.active_script_review=False;self.declaration_review=False;self.element_review=False;self.line_starts=[0];self.tables=False;self.head_seen=False;self.body_seen=False;self.html_seen=False;self.doctype_seen=False;self.geometry_stack=[];self.whitespace_stack=[];self.ambiguous_geometry=False;self.glyph_semantics=False;self.json_script=None;self.table_count=0;self.complex_table=False;self.table_nested=False;self.table_spanned=False;self.table_groups=[];self.table_context=[];self.current_table_index=None;self.row_context=[];self.row_count=0;self.row_cells=0;self.cell_start=None;self.cell_attrs={};self.cell_parts=[];self.table_rows=[];self.current_table_row=None;self.outside_table_text=False;self.processing_instructions=0
        self.line_starts.extend(m.end() for m in re.finditer("\n",source))
    def check(self):
        self.events+=1
        if self.events>MAX_EVENTS or time.monotonic()-self.start>MAX_SECONDS:fail("HTML processing limit")
    def pos(self):
        l,c=self.getpos();return self.line_starts[l-1]+c
    def hidden(self):
        return any(t in {"head","title","script","style","template","noscript","ix:hidden","ix:header","ix:resources","ix:references"} for t in self.stack) or any(self.hidden_elements)
    def add(self,text,start=None,end=None):
        self.size+=len(text)
        if self.size>MAX_TEXT*3:fail("HTML text expansion limit")
        self.parts.append((text,start,end))
    def handle_starttag(self,tag,attrs):
        self.check();d=dict(attrs)
        if len(attrs)!=len(d):fail("duplicate HTML attributes")
        if tag not in ALLOWED:
            if not re.fullmatch(r"[a-z][a-z0-9]*(?::[a-z][a-z0-9.-]*)?",tag):fail("unsupported HTML element name")
            self.element_review=True
        if self.trailing:fail("content follows unresolved script")
        parent=self.stack[-1] if self.stack else None
        if tag in TABLE_CHILD and parent not in TABLE_CHILD[tag] :fail("unsupported table nesting")
        if parent in TABLE_PARENT and tag not in TABLE_PARENT[parent]:fail("unsupported table nesting")
        if tag in BLOCK and any(t in INLINE or t=="p" for t in self.stack) and tag not in {"br"}:
            if not self.allow_ambiguous_block_nesting:fail("ambiguous block nesting")
            # Preserve static source order as review text only. Browser repair
            # may change DOM boundaries, so this cannot become verified text.
            self.structure_review=True
        if tag in {"html","head","body"} and (tag in self.stack or (tag=="html" and parent) or (tag in {"head","body"} and parent not in {None,"html"})):fail("ambiguous document structure")
        if tag=="table":
            parent_table=self.current_table_index
            if parent_table is not None:
                self.table_nested=True
                self.table_groups[parent_table]["nested"]=True
            self.table_context.append(self.current_table_index)
            self.row_context.append((self.current_table_row,self.row_cells,self.cell_start,self.cell_attrs))
            self.current_table_row=None;self.row_cells=0;self.cell_start=None
            self.current_table_index=len(self.table_groups)
            self.table_groups.append({"rows":[],"spanned":False,"nested":parent_table is not None})
        if tag=="html":
            if self.html_seen or self.head_seen or self.body_seen or any(x[0].strip() for x in self.parts):fail("duplicate or misplaced html element")
            self.html_seen=True
        if tag=="head":
            if self.head_seen or self.body_seen or any(x[0].strip() for x in self.parts):fail("misplaced head")
            self.head_seen=True
        if tag=="body":
            if self.body_seen:fail("duplicate body")
            self.body_seen=True
        if tag=="title" and parent!="head":fail("title outside head")
        if tag=="style":self.stylesheet_review=True
        if parent=="title":fail("ambiguous title markup")
        if tag in {"small","sub","sup"} and any(t in {"small","sub","sup"} for t in self.stack):fail("nested glyph sizing")
        if parent=="head" and tag not in {"title","script","style","meta","link"}:fail("unsupported head element")
        if parent=="html" and tag not in {"head","body"}:fail("ambiguous document structure")
        if tag=="table":
            self.tables=True;self.table_count+=1
            if self.table_count!=1 or "table" in self.stack:self.complex_table=True
            if "table" in self.stack:self.table_nested=True
        if tag in {"caption","col","colgroup","th"}:self.complex_table=True
        if tag=="tr":self.row_count+=1;self.row_cells=0;self.current_table_row=[]
        if tag in {"td","th"}:
            self.row_cells+=1
            if self.row_cells>1 or set(d)&{"colspan","rowspan"}:self.complex_table=True
            if set(d)&{"colspan","rowspan"}:
                self.table_spanned=True
                if self.current_table_index is not None:self.table_groups[self.current_table_index]["spanned"]=True
        if tag in BLOCK and any(t in {"td","th"} for t in self.stack):self.complex_table=True
        if tag in {"sub","sup"} or re.search(r"(?i)(?:^|;)\s*vertical-align\s*:\s*(?:sub|super)\s*(?:;|$)",d.get("style") or ""):self.glyph_semantics=True
        if tag=="script":
            typ=(d.get("type") or "").lower().strip()
            if typ in {"application/json","application/ld+json"} and set(d)=={"type"} and parent in {None,"head","body"}:
                self.json_script=[]
            elif (self.allow_trailing_script and parent=="body" and set(d)=={"type","src"} and typ=="text/javascript"
                  and re.fullmatch(r"/[A-Za-z0-9_/.-]{1,500}",d.get("src") or "") and not (d.get("src") or "").startswith("//")):
                self.script=True;self.trailing=True
            elif self.allow_unverified_active_scripts:
                # Never execute script. HTMLParser treats its body as raw text,
                # and hidden() excludes that body from the static preview.
                self.active_script_review=True
            else:fail("active HTML script unsupported")
        elif not attrs_ok(tag,d,review_only=self.allow_trailing_script):
            if not self.allow_unverified_attributes:fail("unsupported HTML attribute or CSS declaration")
            # Text order can still be projected statically, but unknown
            # attributes may affect visibility or layout. The caller must
            # keep this projection review-only and out of validated facts.
            self.attribute_review=True
        if not self.hidden() and tag in BLOCK:self.add("\n")
        if tag in {"td","th"}:self.cell_start=len(self.parts);self.cell_attrs={k:d[k] for k in ("colspan","rowspan") if k in d}
        if tag not in VOID:
            geometry=bool(re.search(r"(?i)(?:^|;)\s*(?:margin(?:-[a-z]+)?|padding(?:-[a-z]+)?|text-indent|width|height|min-height|max-width)\s*:",d.get("style") or "") or set(d)&{"width","height"})
            if geometry and any(self.geometry_stack):self.ambiguous_geometry=True
            self.geometry_stack.append(geometry)
            preserve = self.whitespace_stack[-1] if self.whitespace_stack else False
            if tag == "pre":
                preserve = True
            style = d.get("style") or ""
            ws = re.search(r"(?i)(?:^|;)\s*white-space\s*:\s*(normal|pre-wrap|nowrap)\s*(?:;|$)", style)
            if ws:
                preserve = ws.group(1).lower() == "pre-wrap"
            self.whitespace_stack.append(preserve)
            self.stack.append(tag)
            style_hidden=bool(re.search(r"(?i)(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\s*(?:;|$)",d.get("style") or ""))
            self.hidden_elements.append(style_hidden or "hidden" in d)
            if len(self.stack)>MAX_DEPTH:fail("HTML nesting limit")
    def handle_endtag(self,tag):
        self.check()
        if not self.stack or self.stack[-1]!=tag:
            if not self.allow_ambiguous_closing_tags or tag not in self.stack:fail("ambiguous HTML closing tag")
            # Recover source order only. Pop intervening open tags as a
            # browser might repair them; the resulting projection is always
            # review-only and cannot support validated facts.
            self.closing_tag_review=True
            while self.stack and self.stack[-1]!=tag:
                self.stack.pop();self.geometry_stack.pop();self.whitespace_stack.pop();self.hidden_elements.pop()
        if tag=="script" and self.json_script is not None:
            try:json.loads("".join(self.json_script))
            except (ValueError,RecursionError):fail("malformed inert JSON script")
            self.json_script=None
        if tag in {"td","th"}:
            if self.cell_start is None:self.complex_table=True
            else:
                cell=(self.cell_start,len(self.parts),self.cell_attrs.copy());self.cell_parts.append((cell[0],cell[1]))
                if self.current_table_row is not None:self.current_table_row.append(cell)
            self.cell_start=None
            self.cell_attrs={}
        if tag=="tr":
            if self.row_cells!=1:self.complex_table=True
            row=self.current_table_row or []
            self.table_rows.append(row)
            if self.current_table_index is not None:self.table_groups[self.current_table_index]["rows"].append(row)
            self.current_table_row=None
        if tag=="table":
            self.current_table_index=self.table_context.pop()
            self.current_table_row,self.row_cells,self.cell_start,self.cell_attrs=self.row_context.pop()
        hidden=self.hidden();self.stack.pop();self.geometry_stack.pop();self.whitespace_stack.pop();self.hidden_elements.pop()
        if not hidden and tag in BLOCK:self.add("\n")
    def handle_startendtag(self,tag,attrs):
        if tag in VOID:return self.handle_starttag(tag,attrs)
        if tag not in ALLOWED:
            self.check();self.element_review=True
            if not re.fullmatch(r"[a-z][a-z0-9]*(?::[a-z][a-z0-9.-]*)?",tag):fail("unsupported HTML element name")
            if attrs:self.attribute_review=True
            return
        fail("non-void self-closing HTML element")
    def handle_data(self,data):
        self.check()
        if self.trailing and data.strip():fail("unresolved script has body or following content")
        if self.json_script is not None and self.stack and self.stack[-1]=="script":
            if "<" in data or sum(map(len,self.json_script))+len(data)>65_536:fail("ambiguous or oversized inert script payload")
            self.json_script.append(data)
        if self.stack and self.stack[-1]=="head" and data.strip():fail("text in head may be reparented")
        if self.hidden():return
        if self.body_seen and "body" not in self.stack and data.strip():fail("text outside closed body")
        if self.stack and self.stack[-1]=="html" and data.strip():fail("text outside html body")
        if self.hidden():return
        if "<" in data or unsafe_controls(data):fail("malformed HTML or invisible Unicode controls")
        if self.stack and self.stack[-1] in TABLE_PARENT and data.strip():fail("ambiguous table text")
        p=self.pos()
        if self.source[p:p+len(data)]!=data:fail("HTML source coordinate mismatch")
        if data.strip() and not any(t in {"td","th"} for t in self.stack):self.outside_table_text=True
        # HTML normal/nowrap collapses ASCII source line breaks, unlike
        # explicit block separators or preserved whitespace. Keep raw source
        # interval; do not invent per-character original offsets.
        source_end=p+len(data)
        if not (self.whitespace_stack and self.whitespace_stack[-1]):
            # Numeric fragments separated by a physical line break remain
            # conservative: inspect the complete projected text later.
            data=re.sub(r"[\r\n]+", " ", data)
        self.add(data,p,source_end)
    def _entity(self,prefix,n):
        self.check()
        if self.stack and self.stack[-1] in {"head","html"}:
            fail("entity outside body text")
        if self.hidden():return
        p=self.pos();raw=prefix+n+";"
        if self.source[p:p+len(raw)]!=raw:fail("ambiguous HTML character reference")
        value=unescape(raw)
        if value==raw or unsafe_controls(value) or "\ufffd" in value:fail("unsupported HTML character reference")
        if self.trailing:fail("content follows unresolved script")
        if self.stack and self.stack[-1] in ({"head","html"}|set(TABLE_PARENT)) and value.strip():fail("entity outside body text")
        if self.body_seen and "body" not in self.stack and value.strip():fail("entity outside closed body")
        if not self.hidden():
            if value.strip() and not any(t in {"td","th"} for t in self.stack):self.outside_table_text=True
            # Character references for ASCII line breaks obey the same
            # whitespace mode as literal source text. Retain the full entity
            # span, not an invented single-character source coordinate.
            if not (self.whitespace_stack and self.whitespace_stack[-1]):
                value=re.sub(r"[\r\n]+", " ", value)
            self.add(value,p,p+len(raw))
    def handle_entityref(self,n):self._entity("&",n)
    def handle_charref(self,n):self._entity("&#",n)
    def handle_comment(self,data):
        self.check()
        p=self.pos()
        if (self.trailing or data.startswith((">","->")) or data.lstrip().lower().startswith(("[if","<!","[endif"))
            or "--" in data or self.source[p:p+len(data)+7]!="<!--"+data+"-->"):fail("ambiguous HTML comment")
    def handle_decl(self,decl):
        self.check()
        valid=(decl.lower().strip()=="doctype html" and not self.doctype_seen and not self.stack
               and not self.html_seen and not self.head_seen and not self.body_seen
               and not any(x[0].strip() for x in self.parts))
        if not valid:
            if not self.allow_unverified_declarations:fail("unsupported or misplaced HTML declaration")
            self.declaration_review=True
            return
        self.doctype_seen=True
    def unknown_decl(self,decl):fail("unsupported HTML declaration")
    def handle_pi(self,data):
        # In HTML, processing instructions are non-rendering bogus comments.
        # Preserve that fact as a diagnostic; never execute their contents.
        self.check();self.processing_instructions+=1
    def isolated_rows(self):
        # Single table with exactly one unmerged data cell and row; no outside
        # body text or nested blocks. Multirow punctuation alone cannot prove
        # that adjacent rows do not qualify a statement.
        # We do not infer any column/header/amount/holder relationship.
        if not self.tables or self.complex_table or self.outside_table_text or self.row_count!=len(self.cell_parts) or self.row_count!=1:
            return False
        for start,end in self.cell_parts:
            text="".join(x[0] for x in self.parts[start:end])
            lines=[" ".join(x.split()) for x in text.splitlines() if x.strip()]
            if len(lines)!=1 or not lines[0].endswith("."):return False
        return True
    def finish(self):
        self.close()
        if self.stack or self.rawdata:fail("incomplete HTML structure")
        # Track normalized output spans at original text-run granularity.
        # Added separators are synthetic, not assigned original coordinates.
        output=[];mapping=[];pending=None;part_ranges=[]
        for value,a,b in self.parts:
            begin=None;end=None
            for c in value:
                if c in "\n\r\v\f\x85\u2028\u2029":
                    if output:pending="\n"
                elif c.isspace():
                    if output and pending!="\n":pending=" "
                else:
                    if pending:output.append(pending);pending=None
                    if begin is None:begin=len(output)
                    output.append(c);end=len(output)
            if begin is not None and a is not None:
                mapping.append({"projection_start":begin,"projection_end":end,"source_start":self.base+a,"source_end":self.base+b})
                if len(mapping)>MAX_RUNS:fail("HTML source map limit")
            if len(output)>MAX_TEXT:fail("HTML normalized text limit")
            part_ranges.append((begin if begin is not None else len(output),len(output)))
        text="".join(output)
        def normalize_rows(rows):
            table_rows=[]
            for row in rows:
                cells=[]
                for a,b,attrs in row:
                    start=part_ranges[a][0] if a<len(part_ranges) else len(text)
                    end=part_ranges[b-1][1] if b>a else start
                    quote=text[start:end]
                    left=len(quote)-len(quote.lstrip());right=len(quote.rstrip())
                    cells.append({"start":start+left,"end":start+right,"quote":quote.strip(),**attrs})
                table_rows.append(cells)
            return table_rows
        table_rows=normalize_rows(self.table_rows)
        table_groups=[]
        for group in self.table_groups:
            table_groups.append({**group,"rows":normalize_rows(group["rows"])})
        return text,mapping,table_rows,table_groups

def project_html(source, *, allow_unverified_attributes=False, allow_ambiguous_block_nesting=False,
                 allow_unverified_active_scripts=False, allow_ambiguous_closing_tags=False,
                 allow_unverified_declarations=False):
    if len(source)>MAX_HTML_CHARS:fail("HTML input limit")
    if unsafe_controls(source):fail("invisible Unicode controls")
    m=WRAPPER.fullmatch(source);base=0;kind="html"
    if not m:m=SEC_TEXT_WRAPPER.fullmatch(source)
    if m:
        field="html" if "html" in m.groupdict() else "body"
        base=m.start(field);source=m[field];kind="sec-sgml-single-document"
    parser=Parser(source,base,allow_trailing_script=bool(m),allow_unverified_attributes=allow_unverified_attributes,
                  allow_ambiguous_block_nesting=allow_ambiguous_block_nesting,
                  allow_unverified_active_scripts=allow_unverified_active_scripts,
                  allow_ambiguous_closing_tags=allow_ambiguous_closing_tags,
                  allow_unverified_declarations=allow_unverified_declarations)
    parser.feed(source);text,runs,table_rows,table_groups=parser.finish()
    # The SGML wrapper is a transport envelope, not a rendered agreement.
    # The trailing script cannot be proven inert. Retain only review context.
    reasons=[]
    if parser.attribute_review:reasons.append("unsupported HTML attributes or CSS declarations; visibility and layout require review")
    if parser.stylesheet_review:reasons.append("CSS stylesheet omitted; visibility and layout require review")
    if parser.element_review:reasons.append("custom HTML/iXBRL elements retained as inert source-order containers; rendered visibility requires review")
    if parser.structure_review:reasons.append("ambiguous block nesting; browser repair may alter structure and clause boundaries")
    if parser.closing_tag_review:reasons.append("ambiguous HTML closing tag; source-order recovery requires review")
    if parser.active_script_review:reasons.append("active script omitted without execution; script-driven visibility and content are unverified")
    if parser.declaration_review:reasons.append("misplaced or unsupported HTML declaration; document boundaries require review")
    if m:reasons.append("SEC SGML static source envelope; original rendered visibility not established")
    if parser.script:reasons.append("unresolved trailing external script; static offline source only, not verified visibility")
    if parser.ambiguous_geometry:reasons.append("nested layout dimensions require independent rendering review")
    if parser.glyph_semantics:reasons.append("superscript or subscript may encode footnote or numerical meaning")
    isolated_rows=parser.isolated_rows()
    if parser.tables and not isolated_rows:reasons.append("table structure requires independent semantic review before assurance")
    numeric_breaks=list(re.finditer(r"(?:USD|CAD|EUR|GBP|\$)\s*\d[\d,.]*\s+\d|(?<![\w])\d[\d,.]*\s+\d",text,re.I))
    if numeric_breaks:
        # A table boundary is explicit structural evidence that adjacent cell
        # values are separate fields. It does not make their semantics trusted;
        # the table remains review-only and row/header links are surfaced below.
        separated=bool(parser.table_count==1 and not parser.table_nested and not parser.table_spanned)
        for match in numeric_breaks:
            crossing=False
            for row in table_rows:
                for left,right in zip(row,row[1:]):
                    if left["start"]<=match.start()<left["end"] and right["start"]<match.end()<=right["end"]:
                        crossing=True;break
                if crossing:break
            if not crossing:separated=False;break
        if not separated:reasons.append("ambiguous numerical expression across whitespace boundary")
    reason="; ".join(reasons) or None
    notes=[]
    if parser.processing_instructions:
        notes.append(f"Ignored {parser.processing_instructions} non-rendering HTML processing instruction(s); scripts were not executed.")
    return Projection(text,runs,reason,kind,isolated_rows and reason is None,table_rows,
                      {"table_count":parser.table_count,"nested":parser.table_nested,"spanned":parser.table_spanned},notes,table_groups)
