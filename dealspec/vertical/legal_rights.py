"""Deterministic, evidence-grounded contractual rights analysis (review-only).

This module reads the *existing* ingested document shape produced by
``extraction.ingest_document`` / ``extraction.real_packet`` and emits the
structured rights output contract ``dealspec-legal-rights-0.1`` documented in
``docs/legal-rights-contract.md``.

Design rules (fail closed):

* Only documents whose ``projection_state`` is ``"available"`` are read.
* Every structured value carries an exact source span in the existing
  evidence shape ``{document_id, section_id, start, end, quote, raw_sha256}``
  where ``quote == document.text[start:end]``.
* Recognition is literal and bounded. A clause that is recognised but whose
  required fields cannot be bound is ``ambiguous``; a category with no
  recognised clause is ``missing`` (never "the right does not exist").
* Extraction is not legal verification. ``assurance_eligible`` is always
  ``False``; a reviewer record changes ``review.state`` only and never turns
  evidence into an independently verified conclusion.
* Investor attribution is explicit: a right granted to a named investor is
  never attributed to another holder; class and threshold rights are applied
  only from stated holdings, otherwise ``conditional_unknown``.
"""
import hashlib
import json
import re

SCHEMA = "dealspec-legal-rights-0.1"

CATEGORIES = (
    "liquidation_preference", "anti_dilution", "information_inspection", "pro_rata",
    "board_governance", "protective_provisions", "transfer_rofr_cosale", "drag_along",
    "registration", "side_letter_mfn", "voting_consent", "amendment_waiver_termination",
)
CATEGORY_LABELS = {
    "liquidation_preference": "Liquidation preference, seniority, participation and conversion",
    "anti_dilution": "Anti-dilution protection and exceptions",
    "information_inspection": "Information and inspection rights",
    "pro_rata": "Pro rata participation rights",
    "board_governance": "Board designation and governance rights",
    "protective_provisions": "Protective provisions and approval thresholds",
    "transfer_rofr_cosale": "Transfer restrictions, ROFR and co-sale",
    "drag_along": "Drag-along rights",
    "registration": "Registration rights",
    "side_letter_mfn": "Side-letter rights, exceptions and MFN",
    "voting_consent": "Investor-specific voting and consent (veto) rights",
    "amendment_waiver_termination": "Amendments, waivers and termination",
}
# Where each category is customarily documented. Used only to explain missing
# evidence ("expected document not supplied"), never to infer a right.
EXPECTED_ROLES = {
    "liquidation_preference": ("charter",), "anti_dilution": ("charter",),
    "information_inspection": ("ira", "side"), "pro_rata": ("ira", "side"),
    "board_governance": ("voting", "charter"), "protective_provisions": ("charter",),
    "transfer_rofr_cosale": ("rofr",), "drag_along": ("voting",),
    "registration": ("ira",), "side_letter_mfn": ("side",),
    "voting_consent": ("side", "voting", "charter"), "amendment_waiver_termination": ("ira", "voting", "rofr", "side"),
}
OPERATIVE_ROLES = frozenset({"charter", "spa", "ira", "voting", "rofr", "side", "consent"})
STATUSES = ("supported", "ambiguous", "missing", "conflicting")
LEVELS = ("company_obligation", "class_right", "investor_specific", "threshold_conditioned")
REVIEW_STATES = ("unreviewed", "human_reviewed", "review_stale")
REVIEW_DECISIONS = ("confirmed", "rejected", "needs_changes")
APPLICABILITY = ("applies", "does_not_apply", "conditional_unknown")
INTERACTION_KINDS = ("side_letter_override", "amendment", "supplement", "conflict",
                     "mfn_election_candidate", "cross_reference", "reference_mismatch", "defined_term_inconsistency")

MAX_CLAUSE = 4000
NUMBER = r"[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+"
CLASS = r"(?:Series (?:Seed|[A-Z][A-Z0-9-]{0,6}) Preferred Stock|Preferred Stock|Common Stock|Registrable Securities)"
WORD_NUM = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "one and one-half": "1.5"}

LABEL = re.compile(r"^\s*(?:\[(?P<b>[A-Za-z0-9][A-Za-z0-9.\-]{0,19})\]|(?:Section\s+)?(?P<n>[A-Z]\.\d+(?:\.\d+)*|\d+(?:\.\d+)+)\.?)\s+")
DEFINITION = re.compile(r'[“"](?P<term>[A-Z][^“”"\n]{1,60})[”"]\s+(?:shall\s+mean|means)\s+(?P<body>[^\n]{1,600}?)(?=\.(?:\s|$)|$)')
PAREN_DEFINITION = re.compile(r'\((?:together,\s+|each,\s+|collectively,\s+)?the\s+[“"](?P<term>[A-Z][^“”"\n]{1,60})[”"]\)')
HOLDING = re.compile(rf"(?P<holder>[A-Z][A-Za-z0-9 &'’.,-]{{1,99}}?) holds (?P<shares>{NUMBER}) (?P<cls>Common|Series (?:Seed|[A-Z][A-Z0-9-]{{0,6}}) Preferred) shares\b")
ITEM_LINE = re.compile(r"^\s*\((?P<k>[a-z]|[ivx]{1,4})\)\s+(?P<body>.+?)\s*$")
DRAFT = re.compile(r"\b(?:draft|not (?:yet )?executed|unexecuted|not evidence of (?:execution|closing))\b|^\s*form of\b", re.I | re.M)
SECTION_REF = re.compile(r"\bSections?\s+(?P<labels>(?:[A-Z]\.)?\d+(?:\.\d+)*(?:\s*(?:,|and|or)\s*(?:[A-Z]\.)?\d+(?:\.\d+)*)*)(?:\s+of\s+(?:the|this)\s+(?P<doc>[A-Z][A-Za-z’' -]{2,60}?(?:Agreement|Certificate of Incorporation|Charter)))?")
DOC_ALIASES = {"investors’ rights agreement": "ira", "investors' rights agreement": "ira",
               "investor rights agreement": "ira", "voting agreement": "voting",
               "certificate of incorporation": "charter", "charter": "charter",
               "right of first refusal and co-sale agreement": "rofr", "stock purchase agreement": "spa",
               "purchase agreement": "spa"}

THRESHOLD = re.compile(
    rf"holders of (?:at least )?(?P<value>a majority|two-thirds|\d+(?:\.\d+)?%) of the (?:then[- ])?(?:outstanding )?(?:shares of )?"
    rf"(?P<cls>{CLASS})(?: then outstanding)?(?P<basis>,? voting (?:together as a single class|as a separate class)(?: on an as-converted basis)?)?")
BOARD_APPROVAL = re.compile(r"\b(?:the Board(?: of Directors)?)(?P<incl> including the [A-Z][A-Za-z ]{2,40}? Director)?\b")
CLASS_OUTSTANDING = re.compile(rf"[Ss]o long as (?:(?:at least (?P<n>{NUMBER}))|(?P<any>any)) shares of (?P<cls>{CLASS}) remain outstanding")
HOLDER_THRESHOLD = re.compile(rf"(?:for )?so long as (?P<who>[A-Z][A-Za-z0-9 &'’.,-]{{1,99}}?)(?: and its Affiliates)? (?:holds?|continues? to (?:hold|own beneficially)) at least (?P<n>{NUMBER}) shares of (?P<cls>{CLASS})")
# "holds at least 2,000,000 shares of Capital Stock that are shares of, or are issued or issuable upon conversion of, Series A
# Preferred Stock": the preferred shares themselves count, so holdings of that series are measured directly.
AS_CONVERTED_THRESHOLD = re.compile(rf"holds at least (?P<n>{NUMBER}) shares of Capital Stock that are shares of, or are issued or issuable "
                                    rf"upon conversion of, (?P<cls>Series (?:Seed|[A-Z][A-Z0-9-]{{0,6}}) Preferred Stock)")
DEF_THRESHOLD = re.compile(rf"holds at least (?P<n>{NUMBER}) shares of (?P<cls>{CLASS})")
MULTIPLE = re.compile(rf"(?P<m>\d+(?:\.\d+)?|one and one-half|one|two|three|four|five) times(?: \(\d+(?:\.\d+)?x\))? the (?:(?P<cls>Series (?:Seed|[A-Z][A-Z0-9-]{{0,6}})) |applicable )?Original Issue Price")
TIMING = re.compile(r"within (?P<days>\d+) (?:calendar )?days after the end of each (?P<period>fiscal year|fiscal quarter|quarter|month)")
EFFECTIVE_DATE = re.compile(r"\b(?:dated|effective|entered into) as of (?P<d>(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}(?:st|nd|rd|th)?, \d{4})")
OUTSTANDING_AFTER = re.compile(r"\s*Total outstanding immediately following the (?:Initial )?Closing:")
OUTSTANDING = re.compile(rf"(?P<n>{NUMBER}) shares of (?P<cls>{CLASS}) (?:are|were) issued and outstanding")
MONTHS = {m: i for i, m in enumerate(("January", "February", "March", "April", "May", "June", "July", "August",
                                      "September", "October", "November", "December"), 1)}
ITEM_DEADLINE = re.compile(r"(?:within |in any event )?(?:[a-z]+(?:[ -][a-z]+)* )?\((?P<days>\d+)\) days (?P<rel>after|before) the end of each "
                           r"(?:of the first three \(3\) )?(?P<period>fiscal year|fiscal quarter|quarters?)")
DELIVERABLE = re.compile(r"(?P<item>(?:annual|quarterly|monthly)(?: audited| unaudited)? (?:financial statements|management accounts|budget))\s+within (?P<days>\d+) (?:calendar )?days after the end of each (?P<period>fiscal year|fiscal quarter|quarter|month)")
OPERATIVE_LANGUAGE = re.compile(r"\b(?:shall|means|will|entitled|is non-participating|convertible|receive|may not|must|hereby|agrees?|grants?|may be)\b")
SUBJECT_TO_REF = re.compile(r"subject to the (?P<kind>exclusions|exceptions|conditions|limitations) (?:in|set forth in|of) (?=Sections? )")
REFERENCE_DEFINITION = re.compile(r'[“"](?P<term>[A-Z][^“”"\n]{1,60})[”"] (?:has|shall have) the meaning (?:given|set forth|ascribed to (?:it|such term)) in the (?P<doc>[A-Z][A-Za-z’\' -]{2,80}?(?:Certificate(?: of Incorporation)?|Agreement))\b')
DEFINED_ELSEWHERE = re.compile(r"(?P<term>[A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+){0,4}) as defined in the (?P<doc>Certificate of Incorporation|Investors[’'] Rights Agreement|Voting Agreement|Right of First Refusal and Co-Sale Agreement)")
EXCEPTION = re.compile(r"(?:provided,? however,? that|provided that|except(?:ing)?(?: for| that)?|excluding|other than|shall not apply to|subject to)\s+[^.;]{3,400}", re.I)
ENUMERATED = re.compile(r"\((?P<k>[a-z]|[ivx]{1,4})\)\s+(?P<body>[^;()]*(?:\([^)]{0,80}\)[^;()]*)*?)(?=,?\s*(?:and|or)?\s*\((?:[a-z]|[ivx]{1,4})\)\s|;|\.\s*$|$)")


def _sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


class _Clause:
    __slots__ = ("doc", "section", "label", "text", "base", "body_start", "items", "heading", "lead")

    def __init__(self, doc, section, label, text, base, body_start):
        self.doc, self.section, self.label = doc, section, label
        self.text = text
        self.base = base
        self.body_start = body_start
        self.items = []     # "(a) ..." lines projected after a lead-in ending in ":"; each cited from its own line
        self.heading = ""   # nearest preceding title lines (e.g. "3. Drag-Along Right. 3.2 Actions to be Taken.")
        self.lead = None    # for an item line, the lead-in clause it belongs to

    def span(self, a, b):
        a, b = self.base + a, self.base + b
        return {"document_id": self.doc["id"], "section_id": self.section["id"], "start": a, "end": b,
                "quote": self.doc["text"][a:b], "raw_sha256": self.doc["raw_sha256"]}

    def whole(self):
        return self.span(self.body_start, len(self.text.rstrip()))

    def match_span(self, m, group=0):
        return self.span(m.start(group), m.end(group))

    @property
    def body(self):
        return self.text[self.body_start:]

    @property
    def key(self):
        return f"{self.doc['id']}:{self.label}"


def _capitalization_source(doc):
    """A disclosure schedule is the company's stated capitalization for the purchase agreement; unlike memos or notes
    it may establish stated holdings and outstanding share counts."""
    name = " ".join(str(doc.get(k) or "") for k in ("display_name", "title", "short_title"))
    return doc.get("role") == "other" and re.search(r"\bDisclosure Schedule\b", name) is not None


def _clauses(doc):
    out = []
    """One clause per projected line. Offsets stay in document coordinates.

    A labelled line without operative language (e.g. "3.1 Delivery of
    Financial Statements") is a heading: following unlabelled paragraphs
    inherit its label so "Section 3.1" references resolve in packets that
    project headings and bodies as separate lines.
    """
    heading = None
    titles = []  # [top-level title, sub-title]
    for sec in doc.get("sections") or []:
        stext = sec.get("text") or ""
        if doc["text"][sec["start"]:sec["end"]] != stext:
            continue  # section does not map onto the projection; never cite it
        lines = list(re.finditer(r"[^\n]+", stext))
        for i, lm in enumerate(lines, 1):
            text = lm.group(0)
            if not text.strip() or len(text) > MAX_CLAUSE:
                continue
            m = LABEL.match(text)
            title = not OPERATIVE_LANGUAGE.search(text) and len(text) <= 120 and not ITEM_LINE.match(text)
            if m:
                label = m.group("b") or m.group("n")
                if not OPERATIVE_LANGUAGE.search(text[m.end():]):
                    heading = label
            elif heading is not None:
                label = heading
            else:
                label = sec["id"] if len(lines) == 1 else f"{sec['id']}.L{i}"
            if title:
                # A top-level title ("3. Drag-Along Right.") replaces both; a sub-title ("3.2 Actions") replaces the second.
                titles = [text.strip()] if re.match(r"\s*(?:Article\s+\w+|\d+\.)\s", text) else titles[:1] + [text.strip()]
            clause = _Clause(doc, sec, label, text, sec["start"] + lm.start(),
                             m.end() if m else len(text) - len(text.lstrip()))
            clause.heading = " ".join(titles)
            out.append(clause)
    # Enumerated items projected as their own lines belong to the lead-in that introduces them.
    for i, c in enumerate(out):
        if c.text.rstrip().endswith(":"):
            j = i + 1
            while j < len(out) and ITEM_LINE.match(out[j].text):
                c.items.append(out[j])
                out[j].lead = c
                j += 1
    return out


def _norm(name):
    return re.sub(r"\s+", " ", name.strip().strip(",.")).casefold()


def _num(text):
    return int(text.replace(",", ""))


def _class_key(text):
    return re.sub(r"\s+Stock$", "", text.strip())  # "Series B Preferred Stock" -> "Series B Preferred"


def _pct(value):
    if value == "a majority":
        return {"value": "majority", "comparator": "more_than", "fraction": "0.5"}
    if value == "two-thirds":
        return {"value": "two-thirds", "comparator": "at_least", "fraction": "0.6667"}
    return {"value": value, "comparator": "at_least", "fraction": str(float(value.rstrip("%")) / 100)}


# ---------------------------------------------------------------- packet scan

class _Packet:
    def __init__(self, documents):
        self.considered, self.docs, self.clauses = [], [], []
        for d in documents:
            readable = d.get("projection_state") == "available" and bool((d.get("text") or "").strip())
            self.considered.append({"document_id": d.get("id"), "role": d.get("role"),
                                    "raw_sha256": d.get("raw_sha256"), "projection_state": d.get("projection_state"),
                                    "read": readable, "operative_role": d.get("role") in OPERATIVE_ROLES,
                                    "execution_qualifier": None})
            if readable:
                self.docs.append(d)
                self.clauses.extend(_clauses(d))
        self.by_key = {c.key: c for c in self.clauses}
        self.definitions = {}
        self.definition_refs = {}  # (document id, term) -> role of the agreement the term's meaning is taken from
        self.draft_docs = {}
        for c in self.clauses:
            for m in REFERENCE_DEFINITION.finditer(c.text):
                name = m["doc"].replace("’", "'").casefold()
                role = "charter" if "certificate" in name else next((r for k, r in DOC_ALIASES.items() if k in name), None)
                if role:
                    self.definition_refs[(c.doc["id"], m["term"])] = role
            for m in DEFINITION.finditer(c.text):
                self.definitions.setdefault(m["term"], []).append((c, m))
            for m in PAREN_DEFINITION.finditer(c.text):
                self.definitions.setdefault(m["term"], []).append((c, m))
            m = DRAFT.search(c.text)
            if m and c.doc["id"] not in self.draft_docs:
                self.draft_docs[c.doc["id"]] = c.match_span(m)
        for row in self.considered:
            if row["document_id"] in self.draft_docs:
                row["execution_qualifier"] = self.draft_docs[row["document_id"]]
        self.effective_dates = {}
        for c in self.clauses:
            if re.search(r"\b(?:Prior|supersed\w*|amends?,? restates?|replaces)\b", c.text):
                continue  # dates of other (earlier) instruments are not this document's date
            for m in EFFECTIVE_DATE.finditer(c.text):
                mo, rest = m["d"].split(" ", 1)
                day_, year = rest.replace(",", "").split()
                iso = f"{int(year):04d}-{MONTHS[mo]:02d}-{int(re.sub(r'[a-z]+$', '', day_)):02d}"
                self.effective_dates.setdefault(c.doc["id"], []).append({"date": iso, "evidence": c.match_span(m)})
        for row in self.considered:
            dates = self.effective_dates.get(row["document_id"]) or []
            distinct = sorted({d["date"] for d in dates})
            row["effective_date"] = distinct[0] if len(distinct) == 1 else None
            row["effective_date_state"] = ("stated" if len(distinct) == 1 else "conflicting" if distinct else "not_stated")
            row["effective_date_evidence"] = [d["evidence"] for d in dates]
        self.outstanding = {}
        for c in self.clauses:
            if c.doc.get("role") in OPERATIVE_ROLES or _capitalization_source(c.doc):
                timing = "prior" if re.search(r"\b[Ii]mmediately prior to the (?:Initial )?Closing\b", c.text) else None
                for m in OUTSTANDING.finditer(c.text):
                    self.outstanding.setdefault(_class_key(m["cls"]), []).append(
                        {"shares": _num(m["n"]), "evidence": c.match_span(m), "timing": timing})
                tm = OUTSTANDING_AFTER.match(c.text)
                for m in (re.compile(rf"(?P<n>{NUMBER}) shares of (?P<cls>{CLASS})").finditer(c.text, tm.end()) if tm else ()):
                    self.outstanding.setdefault(_class_key(m["cls"]), []).append(
                        {"shares": _num(m["n"]), "evidence": c.match_span(m), "timing": "following"})
        # A count stated as of immediately after the closing describes the current capitalization; a count stated as of
        # immediately before it does not, so it is dropped wherever a post-closing count exists for the same class.
        for k, rows in self.outstanding.items():
            if any(r["timing"] == "following" for r in rows):
                self.outstanding[k] = [r for r in rows if r["timing"] != "prior"]
        for rows in self.outstanding.values():
            for r in rows:
                r.pop("timing", None)  # internal only; the output contract is unchanged
        self.holdings = {}
        for c in self.clauses:
            if c.doc.get("role") not in OPERATIVE_ROLES and not _capitalization_source(c.doc):
                continue  # IC memos and other non-operative notes never establish holdings
            for m in HOLDING.finditer(c.text):
                name = m["holder"].strip()
                self.holdings.setdefault(name, []).append({
                    "security_class": m["cls"] + ("" if m["cls"] == "Common" else ""),
                    "shares": _num(m["shares"]), "evidence": c.match_span(m)})
        # Statements in a later-supplied document (documents are supplied in chronological round order)
        # replace earlier statements for the same holder/class or class total; they are not added together.
        order = {d["id"]: i for i, d in enumerate(documents)}

        def latest(rows, key):
            last = {}
            for r in rows:
                k = key(r)
                last[k] = max(last.get(k, -1), order.get(r["evidence"]["document_id"], -1))
            return [r for r in rows if order.get(r["evidence"]["document_id"], -1) == last[key(r)]]
        self.holdings = {n: latest(rows, lambda r: r["security_class"]) for n, rows in self.holdings.items()}
        self.outstanding = {k: latest(rows, lambda r: k) for k, rows in self.outstanding.items()}
        # Investors are holders of preferred stock; stated common holdings (founders, Key Holders) are kept for
        # approval thresholds but do not make the holder an investor.
        self.investors = {n for n, rows in self.holdings.items() if any(r["security_class"] != "Common" for r in rows)}
        self.side_counterparty = {}  # side letter id -> the investor its text defines as "the Investor"
        for c in self.clauses:
            if c.doc.get("role") == "side":
                for dm in re.finditer(r"\(the [“\"]Investor[”\"]\)", c.text):
                    before = c.text[:dm.start()].rstrip()
                    name = next((n for n in sorted(self.holdings, key=len, reverse=True) if before.endswith(n)), None)
                    if name and c.doc["id"] not in self.side_counterparty:
                        self.side_counterparty[c.doc["id"]] = name
        for c in self.clauses:
            if c.doc.get("role") == "side":
                m = re.search(r"between (?P<co>[A-Z][\w .,&-]{1,80}?) and (?P<inv>[A-Z][\w .,&’'-]{1,99}?)(?= in connection with| dated |\.\s|\.$|$)", c.text)
                if m:
                    self.investors.add(self.entity_at(c.text, m.start("inv"), m.end("inv")))

    def entity_at(self, text, start, end):
        """Longest stated holder name beginning at ``start``; else the captured text.

        Prevents truncating "Cobalt Ridge Ventures III, L.P." at its comma and
        inventing a second investor from a partial name.
        """
        for name in sorted(self.holdings, key=len, reverse=True):
            if text.startswith(name, start):
                return name
        name = text[start:end].strip().rstrip(",")
        tail = re.match(r",? (?:L\.P\.|LP|LLC|L\.L\.C\.|Inc\.|Ltd\.|N\.V\.|GmbH)", text[start + len(name):])
        return name + tail.group(0) if tail else name

    def known_investor_in(self, text):
        names = sorted(self.investors, key=len, reverse=True)
        return [n for n in names if n in text]

    def definition(self, term, doc_id=None):
        """Definitions govern their own agreement: prefer the clause's document.

        Elsewhere-defined terms resolve only when every supplied definition has
        the same text; otherwise all competing definitions are returned so the
        caller reports them as unresolved rather than choosing one.
        """
        rows = self.definitions.get(term) or []
        if doc_id is not None:
            local = [r for r in rows if r[0].doc["id"] == doc_id]
            if local:
                return local
            role = self.definition_refs.get((doc_id, term))  # "“X” has the meaning given in the Restated Certificate"
            if role:
                return [r for r in rows if r[0].doc.get("role") == role]
        texts = {re.sub(r"\s+", " ", m.group(0)) for _, m in rows}
        return rows[:1] if len(texts) == 1 else rows


# ----------------------------------------------------------- field extraction

def _thresholds(c, text_offset=0, text=None, packet=None, approving_role="approval"):
    """Return one row per approving body found in ``text`` (default: clause)."""
    text = c.text if text is None else text
    rows = []
    for m in THRESHOLD.finditer(text):
        a, b = text_offset + m.start(), text_offset + m.end()
        rows.append({"approving_body": f"holders of {m['cls']}", "security_class": _class_key(m["cls"]),
                     "measure": "outstanding shares", **_pct(m["value"]),
                     "basis": (m["basis"] or "").strip(", ") or "not stated",
                     "source": "clause", "evidence": c.span(a, b)})
    if packet is not None:
        for term in ("Requisite Holders", "Requisite Preferred", "Majority Holders", "Selling Investors"):
            idx = text.find(term)
            if idx < 0 or term == "Selling Investors":
                continue
            defs = packet.definition(term, c.doc["id"])
            row = {"approving_body": term, "measure": "defined term", "value": None, "comparator": None,
                   "fraction": None, "basis": None, "source": "definition",
                   "evidence": c.span(text_offset + idx, text_offset + idx + len(term))}
            if len(defs) == 1:
                dc, dm = defs[0]
                inner = THRESHOLD.search(dc.text[dm.start():dm.end()])
                if inner:
                    row.update({"security_class": _class_key(inner["cls"]), **_pct(inner["value"]),
                                "basis": (inner["basis"] or "").strip(", ") or "not stated",
                                "definition_evidence": dc.span(dm.start(), dm.end())})
                else:
                    row["unresolved"] = f"definition of {term} found but its threshold is not in a recognised form"
                    row["definition_evidence"] = dc.span(dm.start(), dm.end())
            elif len(defs) > 1:
                row["unresolved"] = f"{len(defs)} competing definitions of {term}"
            else:
                row["unresolved"] = f"{term} is not defined in the supplied documents"
            rows.append(row)
    return rows


def _exceptions(c):
    out = []
    for m in EXCEPTION.finditer(c.text):
        if m.start() < c.body_start:
            continue
        out.append({"text": m.group(0).strip(), "evidence": c.match_span(m)})
    return out


def _conditions(c, packet):
    out = []
    for m in HOLDER_THRESHOLD.finditer(c.text):
        out.append({"kind": "ownership_threshold", "scope": "holder", "holder": packet.entity_at(c.text, m.start("who"), m.end("who")),
                    "min_shares": _num(m["n"]), "security_class": _class_key(m["cls"]),
                    "text": m.group(0), "evidence": c.match_span(m)})
    for m in CLASS_OUTSTANDING.finditer(c.text):
        out.append({"kind": "ownership_threshold", "scope": "class_outstanding",
                    "min_shares": _num(m["n"]) if m["n"] else 1, "security_class": _class_key(m["cls"]),
                    "text": m.group(0), "evidence": c.match_span(m)})
    for m in re.finditer(r"[Ii]f at any time after (?P<t>[^,]{3,120}?)(?=,| the Company)", c.text):
        out.append({"kind": "timing", "text": m.group(0), "evidence": c.match_span(m)})
    return out


def _beneficiaries(c, packet, text=None):
    text = c.text if text is None else text
    out, seen = [], set()
    for name in packet.known_investor_in(text):
        i = text.find(name)
        if name in seen:
            continue
        seen.add(name)
        out.append({"party": name, "kind": "named_investor", "evidence": c.span(i, i + len(name))})
    for pat, kind in ((r"\b[Ee]ach Major Investor\b|\bMajor Investors\b", "defined_class"),
                      (r"\b[Ee]ach Holder\b|(?<!Requisite )(?<!Majority )\bHolders\b", "defined_class"),
                      (rf"\bholders? of (?P<cls>Series (?:Seed|[A-Z][A-Z0-9-]{{0,6}}) Preferred Stock|Preferred Stock|Common Stock)\b", "security_class"),
                      (r"\beach Stockholder\b", "all_holders"),
                      (r"\bthe Company\b", "company")):
        for m in re.finditer(pat, text):
            party = _class_key(m["cls"]) if kind == "security_class" else (
                "Major Investor" if "Major" in m.group(0) else "Holder" if "Holder" in m.group(0)
                else "Stockholder" if kind == "all_holders" else "Company")
            if (kind, party) in seen:
                continue
            seen.add((kind, party))
            out.append({"party": party, "kind": kind, "evidence": c.match_span(m)})
    return out


# ---------------------------------------------------------------- recognisers

def _rule(c):
    return {"text": c.body.strip(), "evidence": c.whole()}


def _new(c, category, subtype, level, packet):
    return {"category": category, "subtype": subtype, "level": level, "clause": c,
            "beneficiaries": [], "bound_parties": [], "conditions": _conditions(c, packet),
            "thresholds": [], "exceptions": _exceptions(c), "fields": {}, "uncertainty": [],
            "required": [], "cross_refs": []}


def _f(value, evidence):
    return {"value": value, "evidence": evidence}


def _recognise_liquidation(c, packet):
    t = c.text
    out = []
    if re.search(r"Liquidation Event|liquidation preference|prior and in preference", t, re.I) and (MULTIPLE.search(t) or re.search(r"prior and in preference", t)):
        f = _new(c, "liquidation_preference", "preference", "class_right", packet)
        m = MULTIPLE.search(t)
        hm = re.search(r"holders of (?:shares of )?(?P<who>(?:Series (?:Seed|[A-Z][A-Z0-9-]{0,6}) Preferred Stock(?:,? and |, )?)+)", t)
        if m:
            f["fields"]["preference_multiple"] = _f(WORD_NUM.get(m["m"], m["m"]), c.match_span(m))
        if m and m["cls"]:
            f["fields"]["security_class"] = _f(m["cls"] + " Preferred", c.match_span(m, "cls"))
            f["beneficiaries"].append({"party": m["cls"] + " Preferred", "kind": "security_class", "evidence": c.match_span(m, "cls")})
        elif m and hm:  # "the applicable Original Issue Price" of each series named as holders
            classes = [_class_key(x) for x in re.findall(r"Series (?:Seed|[A-Z][A-Z0-9-]{0,6}) Preferred Stock", hm["who"])]
            f["fields"]["security_class"] = _f(", ".join(classes), c.match_span(hm, "who"))
            for cls in classes:
                f["beneficiaries"].append({"party": cls, "kind": "security_class", "evidence": c.match_span(hm, "who")})
        else:
            hm = re.search(r"holders of (?P<cls>Series (?:Seed|[A-Z][A-Z0-9-]{0,6}) Preferred Stock)", t)
            if hm:
                f["beneficiaries"].append({"party": _class_key(hm["cls"]), "kind": "security_class", "evidence": c.match_span(hm, "cls")})
                f["fields"]["security_class"] = _f(_class_key(hm["cls"]), c.match_span(hm, "cls"))
        f["required"] += ["preference_multiple", "security_class"]
        m = re.search(r"prior and in preference to any distribution to the holders of (?P<junior>[^,]{3,160}?)(?:,|$| an amount)", t)
        if m:
            juniors = [_class_key(x) for x in re.findall(CLASS, m["junior"])]
            f["fields"]["senior_to"] = _f(juniors, c.match_span(m))
        m = re.search(r"[Aa]fter payment in full of the (?P<cls>Series (?:Seed|[A-Z][A-Z0-9-]{0,6})) preference", t)
        if m:
            f["fields"]["junior_to"] = _f([m["cls"] + " Preferred"], c.match_span(m))
        m = re.search(r"before any payment shall be made to the holders of (?P<junior>Common Stock)", t)
        if m and "senior_to" not in f["fields"]:
            f["fields"]["senior_to"] = _f([_class_key(m["junior"])], c.match_span(m))
        m = re.search(r"pari passu with (?:the )?(?P<cls>Series (?:Seed|[A-Z][A-Z0-9-]{0,6}) Preferred Stock)", t)
        if m:
            f["fields"]["pari_passu_with"] = _f([_class_key(m["cls"])], c.match_span(m))
        m = re.search(r"on a pari passu basis among the series of Preferred Stock", t)
        if m and hm and "pari_passu_with" not in f["fields"]:
            f["fields"]["pari_passu_with"] = _f([_class_key(x) for x in re.findall(r"Series (?:Seed|[A-Z][A-Z0-9-]{0,6}) Preferred Stock", hm["who"])],
                                                c.match_span(m))
        if not any(k in f["fields"] for k in ("senior_to", "junior_to", "pari_passu_with")):
            f["uncertainty"].append("Seniority relative to other classes is not stated in this clause.")
        m = re.search(r"plus (?:any )?(?P<d>declared but unpaid|accrued but unpaid|accruing) dividends", t) or \
            re.search(r"plus (?:any )?dividends (?P<d>declared but unpaid|accrued but unpaid)", t)
        if m:
            f["fields"]["dividends_included"] = _f(m["d"], c.match_span(m))
        out.append(f)
    if re.search(r"distributed ratably among|non-participating|participat(?:e|ing) (?:with|on an as-converted)", t, re.I):
        f = _new(c, "liquidation_preference", "participation", "class_right", packet)
        m = re.search(rf"ratably among the holders of (?P<who>[^.]+?) on an as-converted basis", t)
        if m:
            classes = [_class_key(x) for x in re.findall(r"Series (?:Seed|[A-Z][A-Z0-9-]{0,6}) Preferred Stock", m["who"])]
            f["fields"]["participating_classes"] = _f(classes, c.match_span(m))
            cap = re.search(r"shall not exceed (?P<m>\d+(?:\.\d+)?|one|two|three|four|five) times the (?P<cls>Series (?:Seed|[A-Z][A-Z0-9-]{0,6})) Original Issue Price", t)
            if cap:
                f["fields"]["participation_cap_multiple"] = _f(WORD_NUM.get(cap["m"], cap["m"]), c.match_span(cap))
                f["fields"]["participation"] = _f("capped_participating", c.match_span(cap))
            else:
                f["fields"]["participation"] = _f("full_participating", c.match_span(m))
            for cls in classes:
                f["beneficiaries"].append({"party": cls, "kind": "security_class", "evidence": c.match_span(m)})
        for m in re.finditer(r"(?P<cls>Series (?:Seed|[A-Z][A-Z0-9-]{0,6}) Preferred Stock) is non-participating", t):
            f["fields"].setdefault("non_participating_classes", _f([], c.match_span(m)))
            f["fields"]["non_participating_classes"]["value"].append(_class_key(m["cls"]))
        f["required"] += ["participation"] if "non_participating_classes" not in f["fields"] else []
        out.append(f)
    if re.search(r"greater of .{0,160}?(?:preference|amount).{0,160}converted", t, re.I):
        f = _new(c, "liquidation_preference", "deemed_conversion", "class_right", packet)
        m = re.search(r"greater of[^.]+", t)
        f["fields"]["deemed_conversion"] = _f("greater_of_preference_or_as_converted", c.match_span(m))
        hm = re.search(r"holders of (?:shares of )?(?P<who>(?:Series (?:Seed|[A-Z][A-Z0-9-]{0,6}) Preferred Stock(?:,? and |, )?)+)", t)
        f["beneficiaries"] = [{"party": _class_key(x), "kind": "security_class", "evidence": c.match_span(hm, "who")}
                              for x in re.findall(r"Series (?:Seed|[A-Z][A-Z0-9-]{0,6}) Preferred Stock", hm["who"])] if hm else []
        f["beneficiaries"] = f["beneficiaries"] or [b for b in _beneficiaries(c, packet) if b["kind"] == "security_class" and b["party"] != "Common"] or \
            [{"party": "Preferred", "kind": "security_class", "evidence": c.match_span(m)}]
        out.append(f)
    if re.search(r"convertible at the option of the holder|converts? into", t, re.I) and "Liquidation" not in t:
        f = _new(c, "liquidation_preference", "conversion", "class_right", packet)
        m = re.search(r"(?:convertible at the option of the holder|converts? into)[^.]+", t)
        f["fields"]["conversion"] = _f("holder_optional" if "option of the holder" in m.group(0) else "stated", c.match_span(m))
        r = re.search(r"dividing the (?:applicable )?Original Issue Price by the (?:applicable )?Conversion Price|one common share", t)
        if r:
            f["fields"]["conversion_ratio_rule"] = _f(r.group(0), c.match_span(r))
        else:
            f["uncertainty"].append("Conversion ratio rule not stated in this clause.")
        f["beneficiaries"] = [b for b in _beneficiaries(c, packet) if b["kind"] == "security_class"] or \
            [{"party": "Preferred", "kind": "security_class", "evidence": c.match_span(m)}]
        out.append(f)
    return out


def _recognise_anti_dilution(c, packet):
    t = c.text
    out = []
    if re.search(r"weighted average|full ratchet|[Aa]nti-dilution|Conversion Price shall be (?:reduced|adjusted)", t):
        f = _new(c, "anti_dilution", "price_adjustment", "class_right", packet)
        m = re.search(r"broad-based weighted average|narrow-based weighted average|weighted average|full ratchet", t, re.I)
        if m:
            f["fields"]["formula"] = _f(m.group(0).lower().replace(" ", "_").replace("-", "_"), c.match_span(m))
        f["required"].append("formula")
        m = re.search(r"(?P<cls>Series (?:Seed|[A-Z][A-Z0-9-]{0,6})) Conversion Price", t)
        if m:
            f["beneficiaries"].append({"party": m["cls"] + " Preferred", "kind": "security_class", "evidence": c.match_span(m)})
            f["fields"]["security_class"] = _f(m["cls"] + " Preferred", c.match_span(m))
        f["required"].append("security_class")
        m = re.search(r"consideration per share less than[^,.]+", t)
        if m:
            f["fields"]["trigger"] = _f(m.group(0), c.match_span(m))
        out.append(f)
    if re.search(r'Exempted Securities[”"]?,? (?:which )?means|excludes Exempted Securities', t):
        f = _new(c, "anti_dilution", "exempted_securities", "class_right", packet)
        items = [{"key": m["k"], "text": m["body"].strip(" ,"), "evidence": c.match_span(m)} for m in ENUMERATED.finditer(t)]
        f["exceptions"] = items or f["exceptions"]
        if not items:
            f["uncertainty"].append("Exempted Securities definition found but its items were not enumerated in a recognised form.")
        f["fields"]["exempted_items"] = _f(len(items), c.whole())
        f["beneficiaries"] = [{"party": "Company", "kind": "company", "evidence": c.whole()}]
        f["no_beneficiary_expected"] = True
        out.append(f)
    return out


def _recognise_information(c, packet):
    t = c.text
    out = []
    listed = re.search(r"shall (?:provide|deliver) to each (?:Major )?Investor:\s*$", t) and c.items
    if (re.search(r"financial statements|management accounts|budget", t) and re.search(r"\bdeliver\b|\bprovide\b", t)) or listed:
        f = _new(c, "information_inspection", "information_rights", "company_obligation", packet)
        f["bound_parties"].append({"party": "Company", "kind": "company", "evidence": c.match_span(re.search(r"Company", t))})
        items = []
        for m in DELIVERABLE.finditer(t):
            items.append({"item": m["item"].strip(), "days": int(m["days"]), "period": m["period"], "evidence": c.match_span(m)})
        for item in (c.items if listed else []):  # "(a) ... within one hundred twenty (120) days after the end of each fiscal year ..."
            m = ITEM_DEADLINE.search(item.text)
            if not m:
                continue
            quarterly = "quarter" in m["period"]
            what = ("budget and business plan" if re.search(r"\bbudget\b", item.text) else
                    ("quarterly" if quarterly else "annual") + (" unaudited" if "unaudited" in item.text else
                                                                " audited" if re.search(r"\baudited\b", item.text) else "")
                    + " financial statements")
            items.append({"item": what, "days": int(m["days"]), "period": "fiscal quarter" if quarterly else "fiscal year",
                          "relation": m["rel"], "evidence": item.match_span(m)})
        if items:
            f["fields"]["deliverables"] = _f(items, c.whole())
        f["required"].append("deliverables")
        out.append(f)
    if re.search(r"\binspect\b|\bvisit\b", t):
        f = _new(c, "information_inspection", "inspection_rights", "company_obligation", packet)
        f["bound_parties"].append({"party": "Company", "kind": "company", "evidence": c.match_span(re.search(r"Company", t))})
        m = re.search(r"visit and inspect[^,.]+", t) or re.search(r"inspect[^,.]+", t)
        f["fields"]["scope"] = _f(m.group(0), c.match_span(m))
        out.append(f)
    return out


def _recognise_pro_rata(c, packet):
    t = c.text
    if not re.search(r"pro rata share of (?:any )?New Securities|[Rr]ight of [Pp]articipation|preemptive right|pro rata share of New Securities"
                     r"|shall first offer (?:such |any )?New Securities to each (?:Major )?Investor", t):
        if re.search(r"(?:right of participation|Right of Participation|right of first offer|Right of First Offer)(?: in this Section [\d.]+)?"
                     r" shall not (?:apply|be applicable)", t):
            f = _new(c, "pro_rata", "participation_exclusions", "company_obligation", packet)
            f["no_beneficiary_expected"] = True
            return [f]
        return []
    if re.search(r"shall not apply", t) and not re.search(r"shall have a right", t):
        f = _new(c, "pro_rata", "participation_exclusions", "company_obligation", packet)
        f["no_beneficiary_expected"] = True
        return [f]
    f = _new(c, "pro_rata", "participation_right", "company_obligation", packet)
    m = re.search(r"(?:up to )?(?P<pct>\d+%) of its pro rata share", t)
    if m:
        f["fields"]["allocation"] = _f(m["pct"] + " of pro rata share", c.match_span(m))
    else:
        # The allocation may be stated in a following "(b) ... up to that portion ... which equals the proportion ..." line.
        share = next(((x, pm) for x in packet.clauses if x.doc is c.doc and x.label == c.label and x.base > c.base
                      for pm in [re.search(r"up to that portion of such New Securities which equals the proportion[^.;]+", x.text)] if pm), None)
        if share:
            f["fields"]["allocation"] = _f("proportionate share (as stated)", share[0].match_span(share[1]))
        elif re.search(r"pro rata share", t):
            f["fields"]["allocation"] = _f("pro rata share", c.whole())
        else:
            f["uncertainty"].append("The allocation each holder may purchase is not stated in this clause.")
    m = re.search(r"New Securities[^.,;]*", t)
    if m:
        f["fields"]["covered_securities"] = _f(m.group(0).strip(), c.match_span(m))
    return [f]


BOARD_LEAD = re.compile(r"shall be elected to the Board(?: of Directors)?:\s*$")
SEAT_ITEM = re.compile(r"(?:[Oo]ne|[Tt]wo|[Tt]hree|\d+)(?: \(\d+\))? (?:person|individual)s? designated (?:from time to time )?by "
                       r"(?P<who>(?:the )?[A-Z][A-Za-z0-9 &'’.,-]{1,99}?)(?=,| \(| for |;| who |$)")


def _board_from_items(c, packet):
    """Seats listed as "(a) ...", "(b) ..." lines after "... the following persons shall be elected to the Board:"."""
    f = _new(c, "board_governance", "board_designation", "class_right", packet)
    seats = []
    for item in c.items:
        im = ITEM_LINE.match(item.text)
        m = SEAT_ITEM.search(item.text)
        if m:
            who = packet.entity_at(item.text, m.start("who"), m.end("who"))
            named = who in packet.investors
            seat = {"designating_party": who if named else m["who"].strip(), "seats": 1,
                    "kind": "named_investor" if named else "defined_class", "item": im["k"], "evidence": item.match_span(m)}
            conds = _conditions(item, packet)
            if conds:
                seat["condition"] = conds[0]
                if named:
                    f["conditions"] += [x for x in conds if x.get("holder") == who]
            seats.append(seat)
        elif re.match(r"\s*\([a-z]\)\s+The Company[’']s Chief Executive Officer", item.text):
            seats.append({"designating_party": "Chief Executive Officer (ex officio)", "seats": 1, "kind": "officer", "item": im["k"],
                          "evidence": item.span(im.start("body"), im.start("body") + len("The Company’s Chief Executive Officer"))})
        elif re.search(r"mutually acceptable to", item.text):
            n = re.match(r"\s*\([a-z]\)\s+(?P<n>[A-Z][a-z]+)(?: \((?P<d>\d+)\))? individuals?", item.text)
            seats.append({"designating_party": "mutually acceptable (see clause)", "seats": int(n["d"]) if n and n["d"] else 1,
                          "kind": "mutual", "item": im["k"], "evidence": item.whole()})
    if not seats:
        return []
    f["fields"]["designations"] = _f(seats, c.whole())
    for st in seats:
        if st["kind"] in ("named_investor", "defined_class"):
            f["beneficiaries"].append({"party": st["designating_party"], "kind": st["kind"], "evidence": st["evidence"]})
    if any(st["kind"] == "named_investor" for st in seats):
        f["level"] = "investor_specific"
    m = re.search(r"[Ee]ach Stockholder agrees to vote[^,(]*", c.text)
    if m:
        f["bound_parties"].append({"party": "Stockholder", "kind": "all_holders", "evidence": c.match_span(m)})
    f["required"].append("designations")
    return [f]


def _recognise_board(c, packet):
    t = c.text
    out = []
    if c.items and BOARD_LEAD.search(t):
        return _board_from_items(c, packet)
    if c.lead is not None and BOARD_LEAD.search(c.lead.text):
        return []  # a seat line: recognised as part of its lead-in
    if re.match(r"\s*In the absence of any designation\b", c.body) or \
            re.search(r"comprised of the persons designated in accordance with Section", t):
        return []  # vacancy mechanics, or a pointer to the designation provision: neither grants a seat
    if re.search(r"\belect\b.{0,80}\bdirectors?\b|\bobserver\b", t) or \
            (re.search(r"\bdesignated by\b", t) and re.search(r"\b(?:[Dd]irectors?|Board|elect)\b", t)):
        sub = "observer" if re.search(r"\bobserver\b", t) else "board_designation"
        f = _new(c, "board_governance", sub, "class_right", packet)
        seats = []
        for m in re.finditer(r"\(?(?P<k>[a-z])?\)?\s*(?:one|two|three|\d+) individual designated by (?P<who>[A-Z][A-Za-z0-9 &'’.,-]{1,99}?)(?=,| for | \(|$)", t):
            seats.append({"designating_party": packet.entity_at(t, m.start("who"), m.end("who")), "seats": 1,
                          "kind": "named_investor", "evidence": c.match_span(m)})
        for m in re.finditer(rf"[Tt]he holders of (?:record of )?(?:the )?(?:shares of )?(?P<cls>{CLASS}),?(?: (?:voting as a separate class|exclusively and as a separate class),)? shall be entitled to elect (?P<n>one|two|three|\d+)(?: \(\d+\))? directors?", t):
            seats.append({"designating_party": _class_key(m["cls"]), "seats": int(WORD_NUM.get(m["n"], m["n"])),
                          "kind": "security_class", "evidence": c.match_span(m)})
        for m in re.finditer(r"permit (?P<who>[A-Z][A-Za-z0-9 &'’.,-]{1,99}?) to designate (?:one|a) non-voting observer", t):
            seats.append({"designating_party": packet.entity_at(t, m.start("who"), m.end("who")), "seats": 0, "kind": "named_investor",
                          "observer": True, "evidence": c.match_span(m)})
        if seats:
            f["fields"]["designations"] = _f(seats, c.whole())
            for s in seats:
                f["beneficiaries"].append({"party": s["designating_party"], "kind": s["kind"], "evidence": s["evidence"]})
            if any(s["kind"] == "named_investor" for s in seats):
                f["level"] = "investor_specific"
        f["required"].append("designations")
        if re.search(r"[Ee]ach Stockholder shall vote", t):
            m = re.search(r"[Ee]ach Stockholder shall vote[^,(]*", t)
            f["bound_parties"].append({"party": "Stockholder", "kind": "all_holders", "evidence": c.match_span(m)})
            f["fields"]["voting_obligation"] = _f(m.group(0), c.match_span(m))
        out.append(f)
    return out


def _recognise_protective(c, packet):
    t = c.text
    m = re.search(r"shall not,? (?:either directly or indirectly[^,]*,? )?without the (?:prior )?(?:written consent or affirmative vote|affirmative vote or written consent|written consent|affirmative vote) of (?P<who>.+?),(?P<rest>.*)$", t) or \
        re.search(r"shall not,? (?:either directly or indirectly.{0,200}?,? )?do any of the following without,? (?:in addition to [^,]{1,200},? )?the (?:prior )?(?:written consent or affirmative vote|affirmative vote or written consent|written consent|affirmative vote) of (?P<who>.+?),(?P<rest>.*)$", t)
    if not m:
        return []
    named = [n for n in packet.known_investor_in(m["who"])]
    if named:
        f = _new(c, "voting_consent", "side_letter_consent" if c.doc.get("role") == "side" else "investor_consent",
                 "investor_specific", packet)
        i = t.find(named[0], m.start("who"))
        f["beneficiaries"].append({"party": named[0], "kind": "named_investor", "evidence": c.span(i, i + len(named[0]))})
        f["thresholds"] = [{"approving_body": named[0], "security_class": None, "measure": "individual consent", "value": "consent",
                            "comparator": None, "fraction": None, "basis": "individual written consent", "source": "clause",
                            "evidence": c.span(i, i + len(named[0]))}]
    else:
        f = _new(c, "protective_provisions", "consent_right", "class_right", packet)
        f["thresholds"] = _thresholds(c, packet=packet)
    cm = re.search(r"\b(?:Company|Corporation)\b", t)
    if cm:
        f["bound_parties"].append({"party": "Company", "kind": "company", "evidence": c.match_span(cm)})
    for th in f["thresholds"]:
        if f["category"] == "protective_provisions":
            f["beneficiaries"].append({"party": th["approving_body"], "kind": "approval_holders", "evidence": th["evidence"]})
    actions = [{"key": a["k"], "text": a["body"].strip(" ,."), "evidence": c.match_span(a)} for a in ENUMERATED.finditer(t, m.start("rest"))]
    if not actions and c.items:  # "(a) ...", "(b) ..." projected on the lines after the lead-in
        for item in c.items:
            im = ITEM_LINE.match(item.text)
            body = re.sub(r"(?:;\s*(?:or|and)?|\.)$", "", im["body"]).strip()
            actions.append({"key": im["k"], "text": body, "evidence": item.span(im.start("body"), im.start("body") + len(body))})
    if not actions:
        r = re.search(r"[a-z][^.]{5,300}", m["rest"])
        if r:
            actions = [{"key": None, "text": r.group(0).strip(), "evidence": c.span(m.start("rest") + r.start(), m.start("rest") + r.end())}]
    f["fields"]["restricted_actions"] = _f(actions, c.whole())
    f["required"] += ["restricted_actions", "thresholds"]
    return [f]


def _recognise_transfer(c, packet):
    t = c.text
    out = []
    grant = re.search(r"each (?P<who>Key Holder|Stockholder|Holder) hereby (?:unconditionally and irrevocably )?grants to the "
                      r"(?P<to>Company|Major Investors|Investors) an? (?P<what>Right of First Refusal|Secondary Refusal Right)", t)
    granted = (grant or re.search(r"If an? (?:Key Holder|Stockholder|Holder|[A-Z][A-Za-z ]{2,40}?) proposes to (?:transfer|sell)", t)
               or re.search(r"the Company shall have a right of first refusal|secondary right of (?:first )?refusal", t))
    if grant:
        # "each Key Holder hereby ... grants to the Company a Right of First Refusal" / "... to the Major Investors a Secondary Refusal Right"
        f = _new(c, "transfer_rofr_cosale", "rofr", "company_obligation", packet)
        f["bound_parties"].append({"party": grant["who"], "kind": "defined_class", "evidence": c.match_span(grant, "who")})
        to = "Major Investor" if grant["to"] == "Major Investors" else "Investor" if grant["to"] == "Investors" else "Company"
        f["fields"]["refusal_holders"] = _f([{"party": to, "priority": 2 if grant["what"] == "Secondary Refusal Right" else 1,
                                              "evidence": c.match_span(grant, "to")}], c.match_span(grant))
        f["beneficiaries"].append({"party": to, "kind": "company" if to == "Company" else "defined_class", "evidence": c.match_span(grant, "to")})
        f["required"].append("refusal_holders")
        out.append(f)
    elif granted and re.search(r"right of first refusal", t, re.I):
        f = _new(c, "transfer_rofr_cosale", "rofr", "company_obligation", packet)
        m = re.search(r"If an? (?P<who>Key Holder|Stockholder|Holder|[A-Z][A-Za-z ]{2,40}?) proposes to (?:transfer|sell)", t)
        if m:
            f["bound_parties"].append({"party": m["who"], "kind": "defined_class", "evidence": c.match_span(m)})
        holders = []
        m2 = re.search(r"the Company shall have a right of first refusal", t)
        if m2:
            holders.append({"party": "Company", "priority": 1, "evidence": c.match_span(m2)})
        m3 = re.search(r"each Major Investor shall have a secondary right of (?:first )?refusal[^.]*", t)
        if m3:
            holders.append({"party": "Major Investor", "priority": 2, "evidence": c.match_span(m3)})
            f["beneficiaries"].append({"party": "Major Investor", "kind": "defined_class", "evidence": c.match_span(m3)})
        if m2:
            f["beneficiaries"].append({"party": "Company", "kind": "company", "evidence": c.match_span(m2)})
        f["fields"]["refusal_holders"] = _f(holders, c.whole())
        f["required"].append("refusal_holders")
        out.append(f)
    if re.search(r"co-sale|participate in the proposed transfer|tag-along", t, re.I):
        f = _new(c, "transfer_rofr_cosale", "co_sale", "company_obligation", packet)
        f["beneficiaries"] = [b for b in _beneficiaries(c, packet) if b["kind"] in ("defined_class", "named_investor")]
        m = re.search(r"on a pro rata basis|pro rata", t)
        if m:
            f["fields"]["allocation"] = _f("pro rata", c.match_span(m))
        m = re.search(r"[Tt]o the extent the Company and the Major Investors do not exercise[^,]*", t)
        if m:
            f["conditions"].append({"kind": "other", "text": m.group(0), "evidence": c.match_span(m)})
        out.append(f)
    if re.search(r"shall not apply to transfers|Exempt Transfers|[Pp]ermitted [Tt]ransfers", t):
        f = _new(c, "transfer_rofr_cosale", "exempt_transfers", "company_obligation", packet)
        f["no_beneficiary_expected"] = True
        out.append(f)
    return out


def _recognise_registration(c, packet):
    t = c.text
    subtype = ("demand_registration" if re.search(r"Demand Registration|request from Holders", t)
               else "piggyback_registration" if re.search(r"Piggyback|proposes to register", t)
               else "registration_expenses" if re.search(r"registration expenses", t, re.I)
               else "form_s3_registration" if re.search(r"Form S-3", t) else None)
    if not subtype:
        return []
    f = _new(c, "registration", subtype, "company_obligation", packet)
    f["bound_parties"].append({"party": "Company", "kind": "company", "evidence": c.match_span(re.search(r"Company", t))})
    m = re.search(r"Holders of at least (?P<v>\d+%|a majority) of the Registrable Securities(?: then outstanding)?", t)
    if m:
        f["thresholds"].append({"approving_body": "Holders of Registrable Securities", "security_class": "Registrable Securities",
                                "measure": "requesting holders", **_pct(m["v"]), "basis": "not stated",
                                "source": "clause", "evidence": c.match_span(m)})
        f["beneficiaries"].append({"party": "Holder", "kind": "defined_class", "evidence": c.match_span(m)})
    elif re.search(r"\beach Holder\b", t):
        m = re.search(r"\beach Holder\b", t)
        f["beneficiaries"].append({"party": "Holder", "kind": "defined_class", "evidence": c.match_span(m)})
    if subtype == "demand_registration":
        f["required"].append("thresholds")
    m = re.search(r"subject to underwriter cutback|underwriter cutback", t)
    if m:
        f["exceptions"].append({"text": m.group(0), "evidence": c.match_span(m)})
    return [f]


def _approval_rows(c, segment, seg_offset, packet):
    """Split a multi-party approval trigger into one row per approving body."""
    rows = []
    items = list(ENUMERATED.finditer(segment))
    pieces = [(m.start("body"), m.end("body"), m["k"]) for m in items]
    if not pieces:
        # Unenumerated list ("the Board, the Requisite Holders and the holders of ..."): split only
        # before "the" so that commas inside an approving body are kept.
        cuts = [0] + [m.end() for m in re.finditer(r",\s*(?:and\s+)?(?=the\b)|\s+and\s+(?=the\b)", segment)]
        bounds = cuts + [len(segment)]
        pieces = []
        for i in range(len(cuts)):
            end = bounds[i + 1]
            sep = re.search(r"(?:,\s*(?:and\s+)?|\s+and\s+)$", segment[:end]) if i + 1 < len(cuts) else None
            pieces.append((cuts[i], sep.start() if sep else end, None))
    for a, b, k in pieces:
        piece = segment[a:b]
        found = _thresholds(c, seg_offset + a, piece, packet)
        hm = re.search(r"(?:then )?held by (?:the )?(?P<who>Key Holders|Founders|Investors|Major Investors)", piece)
        if hm:
            for r in found:
                r["held_by"] = hm["who"]
                r["approving_body"] = f"{r['approving_body']} held by the {hm['who']}"
                r["evidence"] = c.span(seg_offset + a, seg_offset + a + hm.end())
        bm = BOARD_APPROVAL.search(piece)
        if bm and not found:
            row = {"approving_body": "Board", "measure": "board approval", "value": None, "comparator": None,
                   "fraction": None, "basis": "board vote standard not stated in this clause", "source": "clause",
                   "evidence": c.span(seg_offset + a + bm.start(), seg_offset + a + bm.end())}
            if bm["incl"]:
                row["includes"] = bm["incl"].replace(" including the ", "").strip()
            found = [row]
        if not found:
            rows.append({"approving_body": piece.strip(" ,"), "measure": "unrecognised", "value": None,
                         "comparator": None, "fraction": None, "basis": None, "source": "clause",
                         "unresolved": "approving body not in a recognised form",
                         "evidence": c.span(seg_offset + a, seg_offset + b)})
        for r in found:
            r["item"] = k
        rows.extend(found)
    return rows


def _recognise_drag(c, packet):
    t = c.text
    under_drag_heading = re.search(r"[Dd]rag-[Aa]long", c.heading) and re.search(r"approve (?:a |the )?Sale of the Company", t)
    if not (re.search(r"[Dd]rag-[Aa]long", t) or re.search(r"Sale of the Company.{0,200}shall vote|shall vote.{0,200}Sale of the Company", t)
            or under_drag_heading):
        return []
    if re.search(r'[“"]Sale of the Company[”"]\s+means', t):
        return []
    f = _new(c, "drag_along", "drag_along", "class_right", packet)
    drag = {"triggering_approvals": [], "approval_combination": "unclear", "covered_transactions": [],
            "bound_stockholders": [], "obligations": [], "conditions": [], "limitations": [], "exceptions": []}
    m = re.search(r"(?:If|In the event that) (?P<seg>.+?) approve(?:s)? (?:a |the )?(?P<txn>Sale of the Company|Deemed Liquidation Event|sale of the Company)(?: in writing)?", t)
    if m:
        seg = m["seg"]
        drag["triggering_approvals"] = _approval_rows(c, seg, m.start("seg"), packet)
        tail = seg[seg.rfind(")") + 1:] if ")" in seg else ""
        if re.search(r"\(\s*(?:[a-z]|[ivx]{1,4})\s*\)[^()]*\band\s*\(\s*(?:[a-z]|[ivx]{1,4})\s*\)", seg):
            drag["approval_combination"] = "all_required"
        elif re.search(r"\(\s*(?:[a-z]|[ivx]{1,4})\s*\)[^()]*\bor\s*\(\s*(?:[a-z]|[ivx]{1,4})\s*\)", seg):
            drag["approval_combination"] = "any_sufficient"
        elif len(drag["triggering_approvals"]) == 1:
            drag["approval_combination"] = "single"
        elif len(drag["triggering_approvals"]) > 1 and not re.search(r"\bor\b", seg) and re.search(r"\band\b", seg):
            drag["approval_combination"] = "all_required"
        pm = PAREN_DEFINITION.search(seg)
        if pm:
            drag["triggering_party_label"] = _f(pm["term"], c.span(m.start("seg") + pm.start(), m.start("seg") + pm.end()))
        drag["covered_transactions"].append({"term": m["txn"], "evidence": c.match_span(m, "txn")})
        f["thresholds"] = drag["triggering_approvals"]
        del tail
    else:
        f["uncertainty"].append("Drag-along trigger and approving parties were not recognised; no approval threshold is inferred.")
    for bm in re.finditer(r"\b(?:then )?each (?P<who>Stockholder|Key Holder|Investor|Holder)\b", t):
        drag["bound_stockholders"].append({"party": bm["who"], "kind": "all_holders" if bm["who"] == "Stockholder" else "defined_class",
                                           "evidence": c.match_span(bm)})
        f["bound_parties"].append({"party": bm["who"], "kind": "all_holders" if bm["who"] == "Stockholder" else "defined_class",
                                   "evidence": c.match_span(bm)})
        break
    shall = re.search(r"\bshall\b", t)
    for pat, key in ((r"(?:shall )?vote (?:all of )?(?:its|their) shares in favor of [^,;]+|(?:shall )?vote in favor of [^,;]+", "vote_in_favor"),
                     (r"shall vote (?:all of )?its shares[^,;]*(?:against|opposing)[^,;]+", "vote_against_competing"),
                     (r"(?:shall )?execute and deliver[^,;]+?(?=,| and refrain|;|\.|$)", "execute_documents"),
                     (r"(?:shall )?(?:refrain from exercising|waive) any (?:dissenters[’'] (?:or|and) )?appraisal rights", "waive_appraisal"),
                     (r"shall (?:not )?(?:deposit|transfer) [^,]+", "transfer_or_deposit")):
        for om in (re.compile(pat).finditer(t, shall.start()) if shall else ()):
            drag["obligations"].append({"kind": key, "text": om.group(0), "evidence": c.match_span(om)})
    if not drag["obligations"] and re.search(r"hereby agrees?:\s*$", t):
        # "each Stockholder ... hereby agree:" followed by "(a) ... to vote ...", "(b) ... to sell ..." lines
        for item in c.items:
            for pat, key in ((r"to vote\b.{0,200}?in favor of[^;]*?(?:Sale of the Company|transaction)", "vote_in_favor"),
                             (r"to vote in opposition to [^;]+", "vote_against_competing"),
                             (r"to sell the same proportion of [^;]+?(?= to the Person|,|;|$)", "sell_same_proportion"),
                             (r"to refrain from exercising any dissenters[’'] rights or rights of appraisal", "waive_appraisal"),
                             (r"to execute and deliver all related documentation[^;]*?(?= in order|;|$)", "execute_documents")):
                for om in re.finditer(pat, item.text):
                    drag["obligations"].append({"kind": key, "text": om.group(0), "evidence": item.match_span(om)})
    for e in f["exceptions"]:
        drag["exceptions"].append(e)
    # Definition of the covered transaction (exact definitional text, never paraphrased)
    for cov in drag["covered_transactions"]:
        defs = packet.definition(cov["term"], c.doc["id"])
        if len(defs) == 1:
            dc, dm = defs[0]
            items = [{"key": x["k"], "text": x["body"].strip(" ,."), "evidence": dc.match_span(x)}
                     for x in ENUMERATED.finditer(dc.text, dm.start("body"))]
            cov["definition"] = {"text": dm.group(0), "items": items, "evidence": dc.span(dm.start(), dm.end())}
        elif len(defs) > 1:
            cov["unresolved"] = f"{len(defs)} competing definitions of {cov['term']}"
        else:
            cov["unresolved"] = f"{cov['term']} is not defined in the supplied documents"
    f["fields"]["drag_along"] = drag
    f["required"] += ["drag_approvals", "drag_obligations"]
    return [f]


def _recognise_side_letter(c, packet):
    if c.doc.get("role") != "side":
        return []
    t = c.text
    if re.search(r"shall not,? .{0,80}without the (?:prior )?(?:written consent|affirmative vote)", t):
        return _recognise_protective(c, packet)
    if re.search(r"Most Favou?red Nation|\bMFN\b|more favou?rable than those granted", t):
        f = _new(c, "side_letter_mfn", "mfn", "investor_specific", packet)
        f["beneficiaries"] = [b for b in _beneficiaries(c, packet) if b["kind"] == "named_investor"][:1]
        who = packet.side_counterparty.get(c.doc["id"])
        im = re.search(r"\bthe Investor\b", t) if who and not f["beneficiaries"] else None
        if im:  # "the Investor" is the letter's defined counterparty
            f["beneficiaries"] = [{"party": who, "kind": "named_investor", "evidence": c.match_span(im)}]
        m = re.search(r"any other (?P<scope>Series (?:Seed|[A-Z][A-Z0-9-]{0,6}) investor|investor|Investor|purchaser)", t)
        f["fields"]["mfn_scope"] = _f(m["scope"], c.match_span(m)) if m else _f(None, c.whole())
        m = re.search(r"(?:offer|grant|provide) (?:to [A-Z][\w ]+ )?the same rights|offer the same rights", t)
        if m:
            f["fields"]["remedy"] = _f("offer_same_rights", c.match_span(m))
        else:
            f["uncertainty"].append("MFN remedy (automatic grant vs. offer/election) not stated in a recognised form.")
        f["required"] += ["mfn_scope"]
        return [f]
    if re.search(r"\bbetween\b.+\bin connection with\b", t) or re.search(r"\bis entered into in connection with\b", t):
        return []  # recital naming the parties; used for counterparty identification only
    named = [b for b in _beneficiaries(c, packet) if b["kind"] == "named_investor"]
    who = packet.side_counterparty.get(c.doc["id"])
    im = re.search(r"\bthe Investor\b", t) if who else None
    if not named and im:  # "the Investor" is the letter's defined counterparty
        named = [{"party": who, "kind": "named_investor", "evidence": c.match_span(im)}]
    affects = ("information_inspection" if re.search(r"financial statements|management accounts|inspect|[Ii]nformation [Rr]ights|information described in", t)
               else "board_governance" if re.search(r"observer|director|Board", t)
               else "pro_rata" if re.search(r"pro rata|New Securities|right to purchase.{0,120}(?:Financing|securities)", t)
               else "registration" if re.search(r"registration", t, re.I)
               else "other")
    f = _new(c, "side_letter_mfn", "side_letter_right", "investor_specific", packet)
    f["beneficiaries"] = named[:1]
    f["fields"]["affects_category"] = _f(affects, c.whole())
    am = re.search(r"as (?:if|though) (?P<who>[A-Z][A-Za-z0-9 &'’.,-]{1,99}?) (?:were|was) an? (?P<status>Major Investor|Holder|Investor)\b", t)
    if am:
        f["fields"]["as_if_status"] = _f(am["status"], c.match_span(am))
    for m in TIMING.finditer(t):
        f["fields"]["timing"] = _f({"days": int(m["days"]), "period": m["period"]}, c.match_span(m))
    m = re.search(r"up to (?P<pct>\d+%) of its pro rata share", t)
    if m:
        f["fields"]["allocation"] = _f(m["pct"] + " of pro rata share", c.match_span(m))
    f["required"].append("named_beneficiary")
    return [f]


def _recognise_amend_terminate(c, packet):
    t = c.text
    out = []
    if c.doc.get("role") == "side" and re.search(r"\bshall (?:offer|grant|provide|deliver|permit)\b", t):
        return []  # a side-letter grant that says who may waive it is a right, not an amendment clause
    m = re.search(r"may be amended(?:,? modified)?(?: or (?:terminated|waived))?(?:,? and the observance of any term [^,]+ may be waived[^,]*,?)? only (?:by|with) (?:a written instrument signed by |the written consent of )(?P<who>.+?)(?:\.|$)", t)
    if m or re.search(r"may be (?:amended|waived) only", t):
        f = _new(c, "amendment_waiver_termination", "amendment_waiver", "class_right", packet)
        f["thresholds"] = _thresholds(c, packet=packet)
        bm = BOARD_APPROVAL.search(t) or re.search(r"\bthe Company\b", t)
        if bm and not any(x["approving_body"] == "Company" for x in f["thresholds"]):
            f["thresholds"].insert(0, {"approving_body": "Company", "measure": "party signature", "value": None, "comparator": None,
                                       "fraction": None, "basis": "signature of the Company", "source": "clause", "evidence": c.match_span(bm)})
        for n in packet.known_investor_in(t):
            i = t.find(n)
            f["thresholds"].append({"approving_body": n, "security_class": None, "measure": "individual consent", "value": "consent",
                                    "comparator": None, "fraction": None, "basis": "named party signature", "source": "clause",
                                    "evidence": c.span(i, i + len(n))})
        f["required"].append("thresholds")
        f["no_beneficiary_expected"] = True
        out.append(f)
        return out
    m = re.search(r"(?:shall|will) (?:automatically )?terminate(?: and be of no further force (?:or|and) effect)?(?P<when> (?:upon|on|at|when|if)[^.]+)", t) or \
        re.search(r"(?:shall|will) (?:cease to apply|expire)(?P<when> (?:upon|on|at|when|if)[^.]+)", t)
    if m:
        f = _new(c, "amendment_waiver_termination", "termination", "company_obligation", packet)
        f["fields"]["termination_trigger"] = _f(m["when"].strip(), c.match_span(m, "when"))
        for tm in re.finditer(rf"holds? (?:fewer|less) than (?P<n>{NUMBER}) shares(?: of (?P<cls>{CLASS}))?", t):
            f["conditions"].append({"kind": "ownership_threshold", "scope": "holder_below", "min_shares": _num(tm["n"]),
                                    "security_class": _class_key(tm["cls"]) if tm["cls"] else None, "text": tm.group(0),
                                    "evidence": c.match_span(tm)})
        f["no_beneficiary_expected"] = True
        out.append(f)
        return out
    m = re.search(r"hereby (?:irrevocably )?waives?(?P<what>[^.]+)", t)
    if m:
        f = _new(c, "amendment_waiver_termination", "waiver", "investor_specific", packet)
        f["fields"]["waived"] = _f(m["what"].strip(), c.match_span(m, "what"))
        named = [b for b in _beneficiaries(c, packet) if b["kind"] == "named_investor"]
        f["beneficiaries"] = named[:1]
        f["fields"]["waiving_party"] = _f(named[0]["party"] if named else None, named[0]["evidence"] if named else c.whole())
        f["required"].append("waiving_party")
        f["no_beneficiary_expected"] = True
        out.append(f)
    return out


RECOGNISERS = (_recognise_amend_terminate, _recognise_side_letter, _recognise_drag, _recognise_liquidation, _recognise_anti_dilution,
               _recognise_protective, _recognise_registration, _recognise_information, _recognise_pro_rata,
               _recognise_transfer, _recognise_board)


# ----------------------------------------------------------- attachments

LIMIT_WORDS = re.compile(r"(?:shall|will) not be required to comply with|unless|only if|conditioned (?:up)?on")


def _attach(raw, unrecognised, packet):
    """Bind unrecognised clauses that expressly qualify a recognised provision.

    e.g. "A Stockholder shall not be required to comply with Section 3.1
    unless ..." becomes a limitation on the Section 3.1 drag-along finding;
    "Section 3.1 shall not apply to ..." becomes an exception. The source
    span is the qualifying clause itself; nothing is paraphrased into it.
    """
    by_key = {}
    for f in raw:
        by_key.setdefault(f["clause"].key, []).append(f)
    seen = set()
    for c in unrecognised:
        for m in SECTION_REF.finditer(c.text):
            for t in _resolve_ref(packet, c, m["labels"], m["doc"]):
                if t.key == c.key:
                    continue
                for f in by_key.get(t.key, []):
                    if (id(f), c.key, c.base) in seen:
                        continue  # "set forth in Section 3.2 ... comply with Section 3.2": one qualifying clause, attached once
                    seen.add((id(f), c.key, c.base))
                    kind = ("exception" if re.search(r"shall not apply", c.text)
                            else "limitation" if LIMIT_WORDS.search(c.text) else "related")
                    items = [{"key": x["k"], "text": x["body"].strip(" ,."), "evidence": c.match_span(x)}
                             for x in ENUMERATED.finditer(c.text, m.end())]
                    for item in ([] if items else c.items):  # conditions projected as "(a) ..." lines
                        im = ITEM_LINE.match(item.text)
                        body = re.sub(r"(?:;\s*(?:or|and)?|\.)$", "", im["body"]).strip()
                        items.append({"key": im["k"], "text": body,
                                      "evidence": item.span(im.start("body"), im.start("body") + len(body))})
                    entry = {"text": c.body.strip(), "kind": kind, "items": items, "via": c.key,
                             "evidence": c.whole(), "reference": c.match_span(m)}
                    f.setdefault("attached", []).append(entry)
                    if kind == "exception":
                        f["exceptions"].append({"text": c.body.strip(), "evidence": c.whole(), "via": c.key})
                    elif kind == "limitation":
                        f["conditions"].append({"kind": "limitation", "text": c.body.strip(), "items": items,
                                                "evidence": c.whole(), "via": c.key})
                    if f["category"] == "drag_along":
                        d = f["fields"]["drag_along"]
                        if kind == "exception":
                            d["exceptions"].append({"text": c.body.strip(), "evidence": c.whole(), "via": c.key})
                            for th in _thresholds(c, packet=packet):
                                d.setdefault("exception_overrides", []).append(th)
                        elif kind == "limitation":
                            d["limitations"].append({"text": c.body.strip(), "items": items, "evidence": c.whole(), "via": c.key})
    # "subject to the exclusions in Section 4.4": the referenced provision qualifies this one.
    for f in raw:
        c = f["clause"]
        for sm in SUBJECT_TO_REF.finditer(c.text):
            m = SECTION_REF.match(c.text, sm.end())
            if not m:
                continue
            for t in _resolve_ref(packet, c, m["labels"], m["doc"]):
                kind = "exception" if sm["kind"] in ("exclusions", "exceptions") else "limitation"
                entry = {"text": t.body.strip(), "kind": kind, "items": [], "via": t.key, "evidence": t.whole(),
                         "reference": c.match_span(m)}
                f.setdefault("attached", []).append(entry)
                (f["exceptions"] if kind == "exception" else f["conditions"]).append(
                    {"text": t.body.strip(), "evidence": t.whole(), "via": t.key, **({} if kind == "exception" else {"kind": "limitation"})})
    # Termination provisions end the provisions they name (or, in a side letter
    # that names none, the letter's own rights): a condition, not an inference.
    for term in [f for f in raw if f["subtype"] == "termination"]:
        tc = term["clause"]
        targets = []
        for m in SECTION_REF.finditer(tc.text):
            targets += [t.key for t in _resolve_ref(packet, tc, m["labels"], m["doc"]) if t.key != tc.key]
        if not targets and tc.doc.get("role") == "side" and re.search(r"\b(?:this|the) (?:letter|side letter|agreement)\b", tc.text, re.I):
            targets = [f["clause"].key for f in raw if f["clause"].doc["id"] == tc.doc["id"] and f is not term]
        for f in raw:
            if f["clause"].key in targets and f is not term:
                f["conditions"].append({"kind": "termination", "text": tc.body.strip(), "evidence": tc.whole(), "via": tc.key,
                                        "trigger": term["fields"]["termination_trigger"]["value"],
                                        **({"min_shares": term["conditions"][0]["min_shares"], "holder_below": True}
                                           if term["conditions"] and term["conditions"][0].get("scope") == "holder_below" else {})})
                f.setdefault("attached", []).append({"text": tc.body.strip(), "kind": "termination", "items": [], "via": tc.key,
                                                     "evidence": tc.whole(), "reference": None})
    # Anti-dilution exemptions defined separately qualify the price adjustment.
    adj = [f for f in raw if f["subtype"] == "price_adjustment"]
    for e in [f for f in raw if f["subtype"] == "exempted_securities"]:
        for a in adj:
            if a["clause"].doc["id"] == e["clause"].doc["id"] and re.search(r"Additional Shares|Exempted Securities", a["clause"].text):
                a["exceptions"].append({"text": "Exempted Securities (defined in " + e["clause"].label + ")",
                                        "items": e["exceptions"], "evidence": e["clause"].whole(), "via": e["clause"].key})
                a.setdefault("attached", []).append({"text": e["clause"].body.strip(), "kind": "exception", "items": e["exceptions"],
                                                     "via": e["clause"].key, "evidence": e["clause"].whole(), "reference": None})


# ----------------------------------------------------------- finalisation

def _complete(f, packet):
    """Fill beneficiaries/levels, determine status and uncertainty."""
    c = f["clause"]
    if f.get("no_beneficiary_expected"):
        f["beneficiaries"] = []
    elif not f["beneficiaries"]:
        f["beneficiaries"] = [b for b in _beneficiaries(c, packet) if b["kind"] != "company"]
    if f["category"] in ("information_inspection", "pro_rata", "transfer_rofr_cosale") and any(
            b["kind"] == "defined_class" and b["party"] == "Major Investor" for b in f["beneficiaries"]):
        f["level"] = "threshold_conditioned"
    if any(b["kind"] == "named_investor" for b in f["beneficiaries"]) and f["category"] != "drag_along":
        f["level"] = "investor_specific"
    missing = []
    flds = f["fields"]
    for b in f["beneficiaries"]:
        if b["kind"] == "named_investor" and b["party"] not in packet.investors:
            f["uncertainty"].append(f"Named party '{b['party']}' is not matched to a stated holder or side-letter counterparty; attribution needs review.")
            missing.append(f"identity of named party {b['party']}")
    for r in f["required"]:
        if r == "thresholds":
            if not f["thresholds"]:
                missing.append("approval threshold")
            for th in f["thresholds"]:
                if th.get("unresolved"):
                    missing.append(th["unresolved"])
        elif r == "drag_approvals":
            d = flds["drag_along"]
            if not d["triggering_approvals"]:
                missing.append("drag-along triggering approvals")
            for th in d["triggering_approvals"]:
                if th.get("unresolved"):
                    missing.append(th["unresolved"])
            if d["approval_combination"] == "unclear":
                missing.append("whether all listed approvals are required or any one suffices")
            for cov in d["covered_transactions"]:
                if cov.get("unresolved"):
                    missing.append(cov["unresolved"])
        elif r == "drag_obligations":
            if not flds["drag_along"]["obligations"]:
                missing.append("drag-along voting or execution obligations")
        elif r == "named_beneficiary":
            if not f["beneficiaries"]:
                missing.append("side-letter counterparty is not identified in this clause")
        elif r not in flds or flds[r]["value"] in (None, [], ""):
            missing.append(r.replace("_", " "))
    if f["category"] in ("information_inspection", "pro_rata") and not f["beneficiaries"] and f["subtype"] not in ("participation_exclusions",):
        missing.append("beneficiary")
    for b in f["beneficiaries"]:
        if b["kind"] == "defined_class" and b["party"] == "Major Investor":
            d = _major_investor_definition(packet, c.doc["id"])
            if d.get("unresolved"):
                f["uncertainty"].append(d["unresolved"])
    for m in missing:
        f["uncertainty"].append(f"Not established from the clause text: {m}.")
    role = c.doc.get("role")
    if role not in OPERATIVE_ROLES:
        f["uncertainty"].append(f"Source role '{role}' is not an operative agreement; it cannot establish a contractual right.")
    if c.doc["id"] in packet.draft_docs:
        f["uncertainty"].append("Source document states it is a draft or unexecuted; execution is not evidenced.")
    f["status"] = "ambiguous" if (missing or role not in OPERATIVE_ROLES or c.doc["id"] in packet.draft_docs) else "supported"
    f["missing_fields"] = missing


def _fdoc(f):
    c = f.get("clause")
    return c.doc["id"] if c is not None else (f.get("governing_document") or {}).get("document_id")


def _major_investor_definition(packet, doc_id=None):
    """The Major Investor test of the agreement that grants the right (each agreement defines its own)."""
    defs = packet.definition("Major Investor", doc_id)
    if not defs:
        return {"unresolved": "Major Investor is not defined in the supplied documents; eligibility cannot be determined."}
    if len(defs) > 1:
        return {"unresolved": f"{len(defs)} competing definitions of Major Investor."}
    dc, dm = defs[0]
    m = DEF_THRESHOLD.search(dc.text, dm.start(), dm.end()) or AS_CONVERTED_THRESHOLD.search(dc.text, dm.start(), dm.end())
    if not m:
        return {"unresolved": "Major Investor definition found but its ownership threshold is not in a recognised form.",
                "evidence": dc.span(dm.start(), dm.end())}
    return {"min_shares": _num(m["n"]), "security_class": _class_key(m["cls"]), "evidence": dc.span(dm.start(), dm.end()),
            "aggregates_affiliates": "Affiliates" in dm.group(0)}


def _registrable_basis(packet, doc_id=None):
    """Registrable Securities counted as-converted only on the packet's own words.

    Requires (1) a single definition tying Registrable Securities to Common
    Stock issued or issuable on conversion of the Preferred Stock and (2) a
    statement that the initial Conversion Price equals the Original Issue Price
    (one-for-one). Returns the supporting spans, or None (unmeasurable).
    """
    defs = packet.definition("Registrable Securities", doc_id)
    if len(defs) != 1:
        return None
    dc, dm = defs[0]
    if not re.search(r"issu(?:ed|able) (?:or issu(?:ed|able) )?upon (?:the )?conversion of (?:the |any )?(?:shares of )?(?:Series (?:Seed|[A-Z][A-Z0-9-]{0,6}) )?Preferred Stock", dm.group(0)):
        return None
    for c in packet.clauses:
        m = re.search(r"(?:initial )?(?:Series (?:Seed|[A-Z][A-Z0-9-]{0,6}) )?Conversion Price[^.]{0,80}?(?:shall (?:initially )?be|is|equals?) (?:equal to )?(?:the )?(?:applicable )?(?:Series (?:Seed|[A-Z][A-Z0-9-]{0,6}) )?Original Issue Price", c.text)
        if m and c.doc.get("role") == "charter":
            return [dc.span(dm.start(), dm.end()), c.match_span(m)]
    # Stated as prices: "“Series A Conversion Price” shall initially be equal to $1.25" and "“Series A Original Issue
    # Price” shall mean $1.25 per share" for every series whose initial Conversion Price the charter states.
    conv, oip = {}, {}
    for c in packet.clauses:
        if c.doc.get("role") != "charter":
            continue
        for m in re.finditer(r"[“\"](?P<s>Series (?:Seed|[A-Z][A-Z0-9-]{0,6})) Conversion Price[”\"] shall initially be equal to \$(?P<p>\d[\d,]*(?:\.\d+)?)", c.text):
            conv.setdefault(m["s"], []).append((m["p"], c.match_span(m)))
        for m in re.finditer(r"[“\"](?P<s>Series (?:Seed|[A-Z][A-Z0-9-]{0,6})) Original Issue Price[”\"] shall mean \$(?P<p>[\d,.]+?) per share", c.text):
            oip.setdefault(m["s"], []).append((m["p"], c.match_span(m)))
    if conv and all(len(conv[k]) == 1 and len(oip.get(k, [])) == 1 and conv[k][0][0] == oip[k][0][0] for k in conv):
        return [dc.span(dm.start(), dm.end())] + [v[0][1] for k in sorted(conv) for v in (conv[k], oip[k])]
    return None


def _complete_capitalization(packet):
    """Evidence that the stated holdings are the whole capitalization, or None.

    True only when every class with stated holdings has exactly one stated outstanding count and the holdings of that
    class sum to it exactly, so there is no unlisted holder (an affiliate, for instance) whose shares could count.
    """
    totals = {}
    for rows in packet.holdings.values():
        for r in rows:
            totals[r["security_class"]] = totals.get(r["security_class"], 0) + r["shares"]
    if not totals:
        return None
    ev = []
    for cls, held in totals.items():
        out = packet.outstanding.get(cls) or []
        if len(out) != 1 or out[0]["shares"] != held:
            return None
        ev.append(out[0]["evidence"])
    return ev


def _held(packet, investor, security_class, doc_id=None):
    rows = packet.holdings.get(investor)
    if not rows:
        return None, []
    if security_class == "Preferred":
        sel = [r for r in rows if r["security_class"].endswith("Preferred")]
    elif security_class in ("Registrable Securities",):
        basis = _registrable_basis(packet, doc_id)
        if basis is None:
            return "unmeasurable", rows
        sel = [r for r in rows if r["security_class"].endswith("Preferred")]
        return sum(r["shares"] for r in sel), [r["evidence"] for r in sel] + basis
    else:
        sel = [r for r in rows if r["security_class"] == security_class]
    return sum(r["shares"] for r in sel), [r["evidence"] for r in sel]


def _applicability(f, investor, packet):
    """Return (role, applicability, reason, evidence[]) for one investor."""
    if f["category"] == "drag_along":
        bound = f["fields"]["drag_along"]["bound_stockholders"]
        if any(b["kind"] == "all_holders" for b in bound):
            return "bound", "applies", "Every Stockholder is bound by the drag-along obligations.", [b["evidence"] for b in bound]
        return "bound", "conditional_unknown", "Bound class is not 'each Stockholder'; membership not established.", []
    named = [b for b in f["beneficiaries"] if b["kind"] == "named_investor"]
    if named:
        if any(_norm(b["party"]) == _norm(investor) for b in named):
            for cond in f["conditions"]:
                if cond["kind"] == "ownership_threshold" and cond.get("scope") == "holder" and _norm(cond["holder"]) == _norm(investor):
                    held, ev = _held(packet, investor, cond["security_class"])
                    if held is None:
                        return "beneficiary", "conditional_unknown", f"Right requires {investor} to hold at least {cond['min_shares']:,} {cond['security_class']} shares; holdings not stated.", [cond["evidence"]]
                    if held >= cond["min_shares"]:
                        return "beneficiary", "applies", f"Named right; stated holding {held:,} meets the {cond['min_shares']:,}-share condition.", [cond["evidence"], *ev]
                    return "beneficiary", "does_not_apply", f"Named right; stated holding {held:,} is below the {cond['min_shares']:,}-share condition.", [cond["evidence"], *ev]
            return "beneficiary", "applies", f"Right is granted to {investor} by name.", [b["evidence"] for b in named]
        if f["category"] in ("board_governance",) and any(b["kind"] == "security_class" for b in f["beneficiaries"]):
            pass  # mixed class/named designations fall through to class analysis
        else:
            return "beneficiary", "does_not_apply", "Right is granted only to " + ", ".join(b["party"] for b in named) + " by name.", [b["evidence"] for b in named]
    if any(b["kind"] == "defined_class" and b["party"] == "Major Investor" for b in f["beneficiaries"]):
        d = _major_investor_definition(packet, _fdoc(f))
        if d.get("unresolved"):
            return "beneficiary", "conditional_unknown", d["unresolved"], [d["evidence"]] if d.get("evidence") else []
        held, ev = _held(packet, investor, d["security_class"], _fdoc(f))
        if held is None:
            return "beneficiary", "conditional_unknown", f"Major Investor requires at least {d['min_shares']:,} {d['security_class']} shares; holdings for {investor} not stated.", [d["evidence"]]
        if held == "unmeasurable":
            return "beneficiary", "conditional_unknown", f"Major Investor threshold is measured in {d['security_class']}; conversion into that measure is not established.", [d["evidence"]]
        note = " Affiliate holdings are aggregated by the definition but no affiliate holdings are stated." if d["aggregates_affiliates"] else ""
        if d["security_class"] == "Registrable Securities":
            note += (" Measured as-converted one-for-one under the packet's Registrable Securities definition and initial Conversion Price;"
                     " assumes no conversion-price adjustment has occurred.")
        if held >= d["min_shares"]:
            return "beneficiary", "applies", f"Stated holding {held:,} {d['security_class']} meets the Major Investor threshold of {d['min_shares']:,}.{note}", [d["evidence"], *ev]
        complete = _complete_capitalization(packet) if d["aggregates_affiliates"] else None
        if complete:
            note = note.replace(" Affiliate holdings are aggregated by the definition but no affiliate holdings are stated.",
                                " Affiliate holdings are aggregated by the definition; the stated holdings account for every stated outstanding "
                                "share and no holder is identified as an affiliate, so no affiliate holding can add to it.")
        return "beneficiary", "does_not_apply" if not d["aggregates_affiliates"] or complete else "conditional_unknown", \
            f"Stated holding {held:,} {d['security_class']} is below the Major Investor threshold of {d['min_shares']:,}.{note}", \
            [d["evidence"], *ev, *(complete or [])]
    classes = [b for b in f["beneficiaries"] if b["kind"] in ("security_class",)]
    approvals = [b for b in f["beneficiaries"] if b["kind"] == "approval_holders"]
    if approvals:
        rows = []
        for th in f["thresholds"]:
            cls = th.get("security_class")
            if not cls:
                continue
            held, ev = _held(packet, investor, cls)
            if held is None:
                return "approver", "conditional_unknown", "Holdings not stated; participation in this approval cannot be determined.", []
            if held:
                rows.append((th, ev))
        if rows:
            return "approver", "applies", "Holds shares of the approving class; participates in the vote (does not alone establish blocking or approval power).", [e for _, ev in rows for e in ev]
        return "approver", "does_not_apply", "No stated holding in the approving class.", []
    if classes:
        hits = []
        unknown = False
        for b in classes:
            held, ev = _held(packet, investor, b["party"])
            if held is None:
                unknown = True
            elif held == "unmeasurable":
                unknown = True
            elif held:
                hits.append((b, ev))
        if hits:
            return "beneficiary", "applies", "Holds " + ", ".join(b["party"] for b, _ in hits) + " shares to which this class right attaches.", [e for _, ev in hits for e in ev]
        if unknown:
            return "beneficiary", "conditional_unknown", "Holdings not stated.", []
        return "beneficiary", "does_not_apply", "No stated holding in " + ", ".join(b["party"] for b in classes) + ".", []
    if any(b["kind"] == "defined_class" and b["party"] == "Holder" for b in f["beneficiaries"]):
        return "beneficiary", "conditional_unknown", "Holder status depends on the Registrable Securities definition, which is not resolved here.", []
    if any(b["kind"] == "all_holders" for b in f["beneficiaries"]):
        return "beneficiary", "applies", "Applies to each Stockholder.", []
    return "beneficiary", "conditional_unknown", "Beneficiary not established.", []


def _public(f):
    c = f["clause"]
    out = {k: f[k] for k in ("category", "subtype", "level", "beneficiaries", "bound_parties", "conditions",
                             "thresholds", "exceptions", "fields", "status", "uncertainty", "missing_fields")}
    out["category_label"] = CATEGORY_LABELS[f["category"]]
    out["operative_rule"] = _rule(c)
    out["governing_document"] = {"document_id": c.doc["id"], "role": c.doc.get("role"), "section_id": c.section["id"],
                                 "label": c.label, "operative_role": c.doc.get("role") in OPERATIVE_ROLES}
    spans = [out["operative_rule"]["evidence"]] + [a["evidence"] for a in f.get("attached", [])]
    out["source_spans"] = spans
    out["qualifying_provisions"] = [{k: a[k] for k in ("kind", "text", "items", "via", "evidence")} for a in f.get("attached", [])]
    out["threshold_conditioned"] = any(x["kind"] == "ownership_threshold" for x in f["conditions"]) or f["level"] == "threshold_conditioned"
    out["id"] = f"{c.doc['id']}:{c.label}:{f['subtype']}"
    out["fingerprint"] = _sha({"schema": SCHEMA, "category": f["category"], "subtype": f["subtype"],
                               "raw_sha256": c.doc["raw_sha256"],
                               "spans": [[x["document_id"], x["raw_sha256"], x["start"], x["end"], x["quote"]] for x in spans]})
    out["summary"] = _summary(out)
    out["summary_source"] = "dealspec_template_not_source_text"
    out["modified_by"], out["conflicts_with"], out["interactions"] = [], [], []
    out["assurance_eligible"] = False
    return out


def _summary(f):
    flds, cat, sub = f["fields"], f["category"], f["subtype"]
    who = ", ".join(b["party"] for b in f["beneficiaries"] if b["kind"] != "approval_holders") or "beneficiary not established"
    if cat == "liquidation_preference" and sub == "preference":
        mult = flds.get("preference_multiple", {}).get("value") or "unstated"
        sen = flds.get("senior_to", {}).get("value")
        return f"{who}: {mult}x liquidation preference" + (f", senior to {', '.join(sen)}" if sen else "") + "."
    if cat == "liquidation_preference" and sub == "participation":
        p = flds.get("participation", {}).get("value")
        cap = flds.get("participation_cap_multiple", {}).get("value")
        np_ = flds.get("non_participating_classes", {}).get("value")
        s = f"{who}: {p.replace('_', ' ') if p else 'participation not stated'}" + (f" (cap {cap}x)" if cap else "")
        return s + (f"; {', '.join(np_)} non-participating." if np_ else ".")
    if sub in ("participation_exclusions", "exempt_transfers", "exempted_securities"):
        return f"{CATEGORY_LABELS[cat]}: exclusions ({len(f['exceptions'])} stated exception(s)); qualifies related provisions."
    if cat == "drag_along":
        d = flds["drag_along"]
        bodies = " AND ".join(f"{t['approving_body']}" + (f" ({t['value']})" if t.get("value") else "") for t in d["triggering_approvals"]) or "unrecognised approvals"
        return f"Drag-along: when {bodies} approve, each bound Stockholder must " + (", ".join(o["kind"].replace("_", " ") for o in d["obligations"]) or "obligations not recognised") + "."
    if f["thresholds"]:
        return f"{CATEGORY_LABELS[cat]} ({sub.replace('_', ' ')}): approval by " + " AND ".join(
            t["approving_body"] + (f" ({t['value']})" if t.get("value") else " (threshold unresolved)") for t in f["thresholds"]) + "."
    return f"{CATEGORY_LABELS[cat]} ({sub.replace('_', ' ')}) for {who}."


# --------------------------------------------------------------- interactions

def _resolve_ref(packet, c, labels, doc_name):
    role = DOC_ALIASES.get((doc_name or "").casefold().strip()) if doc_name else None
    targets = []
    for label in re.split(r"\s*(?:,|and|or)\s*", labels):
        label = label.strip()
        if not label:
            continue
        for k, other in packet.by_key.items():
            if role is None and other.doc["id"] != c.doc["id"]:
                continue
            if role is not None and other.doc.get("role") != role:
                continue
            if other.label == label or (other.label.startswith(label + ".") and "." not in label):
                targets.append(other)
    return targets


def _interactions(findings, raw, packet):
    by_clause = {}
    raw_by_id = {pf["id"]: f for pf, f in zip(findings, raw)}
    for pf, f in zip(findings, raw):
        by_clause.setdefault(f["clause"].key, []).append(pf)
    out = []

    def add(kind, src, dst, intentional, explanation, evidence, status):
        iid = f"IX-{len(out) + 1:03d}"
        out.append({"id": iid, "kind": kind, "intentional": intentional, "from_finding": src["id"],
                    "to_finding": dst["id"] if dst else None, "explanation": explanation,
                    "evidence": evidence, "status": status})
        src["interactions"].append(iid)
        if dst:
            dst["interactions"].append(iid)
        return iid

    for pf, f in zip(findings, raw):
        c = f["clause"]
        for m in SECTION_REF.finditer(c.text):
            targets = _resolve_ref(packet, c, m["labels"], m["doc"])
            ev = c.match_span(m)
            pre = c.text[max(0, m.start() - 20):m.start()]
            post = c.text[m.end():m.end() + 60]
            kind, intentional = "cross_reference", None
            if re.search(r"[Nn]otwithstanding\s*$", pre):
                kind, intentional = ("side_letter_override" if c.doc.get("role") == "side" else "amendment"), True
            elif re.search(r"^\s*(?:is|are) hereby amended", post):
                kind, intentional = "amendment", True
            if not targets:
                if kind != "cross_reference" or m["doc"]:
                    pf["uncertainty"].append(f"Referenced provision '{m.group(0)}' is not located in the supplied documents.")
                    if pf["status"] == "supported":
                        pf["status"] = "ambiguous"
                continue
            for t in targets:
                if t.key == c.key:
                    continue
                dsts = by_clause.get(t.key, [])
                src_cat = (pf["fields"].get("affects_category") or {}).get("value") or pf["category"]
                side_ref = (kind == "cross_reference" and pf["category"] == "side_letter_mfn"
                            and src_cat not in (None, "other", "side_letter_mfn"))  # a side letter granting a right by reference
                if (kind in ("side_letter_override", "amendment") or side_ref) and dsts and not any(
                        d["category"] in (src_cat, pf["category"]) for d in dsts):
                    for dst in dsts:
                        add("reference_mismatch", pf, dst, False,
                            f"{pf['id']} expressly refers to {dst['id']} ({dst['category_label']}), but its own subject matter is "
                            f"{CATEGORY_LABELS.get(src_cat, src_cat)}. The referenced provision does not match; possible drafting error. "
                            "No override is applied.", [ev, dst["operative_rule"]["evidence"]], "ambiguous")
                        for x in (pf, dst):
                            x["uncertainty"].append(f"Cross-reference mismatch between {pf['id']} and {dst['id']}; human review required.")
                            if x["status"] == "supported":
                                x["status"] = "ambiguous"
                    continue
                for dst in dsts:
                    if kind in ("side_letter_override", "amendment"):
                        scope = ("solely as to " + ", ".join(b["party"] for b in pf["beneficiaries"] if b["kind"] == "named_investor")
                                 if any(b["kind"] == "named_investor" for b in pf["beneficiaries"]) else "for all holders")
                        add(kind, pf, dst, True, f"{pf['id']} expressly modifies {dst['id']} ({scope}); intentional modification, not a conflict.", [ev, dst["operative_rule"]["evidence"]], "supported")
                        dst["modified_by"].append({"finding_id": pf["id"], "relation": kind, "scope": scope})
                    else:
                        add("cross_reference", pf, dst, None, f"{pf['id']} refers to {dst['id']}.", [ev], "supported")
    # The same defined term with different text in different agreements: each
    # may govern only its own agreement, so this is flagged, never resolved.
    for term, rows in sorted(packet.definitions.items()):
        by_doc = {}
        for dc, dm in rows:
            by_doc.setdefault(dc.doc["id"], (dc, dm))
        texts = {re.sub(r"\s+", " ", dm.group(0)) for dc, dm in by_doc.values()}
        if len(by_doc) < 2 or len(texts) < 2:
            continue
        users = [pf for pf in findings if term in (pf["operative_rule"] or {}).get("text", "")]
        iid = f"IX-{len(out) + 1:03d}"
        out.append({"id": iid, "kind": "defined_term_inconsistency", "intentional": None, "term": term,
                    "from_finding": None, "to_finding": None, "affected_findings": [u["id"] for u in users],
                    "explanation": f"'{term}' is defined differently in " + ", ".join(sorted(by_doc)) + ". Each definition may govern "
                                   "only its own agreement; DealSpec does not choose between them.",
                    "evidence": [dc.span(dm.start(), dm.end()) for dc, dm in by_doc.values()], "status": "ambiguous"})
        for u in users:
            u["interactions"].append(iid)
            u["uncertainty"].append(f"'{term}' has inconsistent definitions across agreements; see {iid}.")
    # Terms "as defined in" another agreement must resolve to a supplied definition.
    for pf, f in zip(findings, raw):
        c = f["clause"]
        for m in DEFINED_ELSEWHERE.finditer(c.text):
            role = DOC_ALIASES.get(m["doc"].replace("’", "'").casefold())
            role = role or DOC_ALIASES.get(m["doc"].casefold())
            hits = [d for d in findings for x in [d["governing_document"]] if x and x["role"] == role
                    and re.search(r'[“"]' + re.escape(m["term"]) + r'[”"]\s+(?:shall\s+mean|means)', d["operative_rule"]["text"])]
            if not hits:
                defs = [(dc, dm) for dc, dm in packet.definition(m["term"]) if dc.doc.get("role") == role]
                if not defs:
                    pf["uncertainty"].append(f"'{m.group(0)}' cannot be resolved: no such definition in a supplied {m['doc']}.")
                    if pf["status"] == "supported":
                        pf["status"] = "ambiguous"
                continue
            for dst in hits:
                add("cross_reference", pf, dst, None, f"{pf['id']} uses '{m['term']}' as defined in {dst['id']}.", [c.match_span(m)], "supported")
    # MFN election candidates: compare other side letters' rights, never auto-grant.
    mfns = [pf for pf in findings if pf["subtype"] == "mfn"]
    for mfn in mfns:
        holder = next((b["party"] for b in mfn["beneficiaries"] if b["kind"] == "named_investor"), None)
        scope = (mfn["fields"].get("mfn_scope") or {}).get("value") or ""
        cm = re.match(r"(Series (?:Seed|[A-Z][A-Z0-9-]{0,6})) investor", scope)
        for other in findings:
            if other["subtype"] != "side_letter_right":
                continue
            ob = next((b["party"] for b in other["beneficiaries"] if b["kind"] == "named_investor"), None)
            if not ob or (holder and _norm(ob) == _norm(holder)):
                continue
            elig = "scope not established"
            if cm:
                held, _ = _held(packet, ob, cm.group(1) + " Preferred")
                if held is None:
                    elig = f"whether {ob} is a {cm.group(1)} investor is not established"
                elif not held:
                    continue  # counterparty is outside the MFN scope on stated holdings
                else:
                    elig = f"{ob} holds {held:,} {cm.group(1)} Preferred shares (inside stated MFN scope)"
            add("mfn_election_candidate", mfn, other, None,
                f"{holder or 'MFN holder'} may be entitled to be offered {other['id']} under {mfn['id']}; {elig}. "
                "Whether the right is 'more favorable' and whether any MFN exclusion applies requires human review.",
                [mfn["operative_rule"]["evidence"], other["operative_rule"]["evidence"]], "ambiguous")
    # Supplements: side-letter right on a category with a general right and no express reference
    for pf in findings:
        if pf["subtype"] != "side_letter_right" or pf["modified_by"] or any(
                x["kind"] in ("side_letter_override", "amendment", "reference_mismatch") and x["from_finding"] == pf["id"] for x in out):
            continue
        cat = pf["fields"].get("affects_category", {}).get("value")
        holder = next((b["party"] for b in pf["beneficiaries"] if b["kind"] == "named_investor"), None)
        general = [(dst, raw_by_id[dst["id"]]) for dst in findings
                   if dst["category"] == cat and dst["governing_document"]["role"] != "side"]
        if not general or not holder:
            continue
        applying = [d for d, rf in general if _applicability(rf, holder, packet)[1] == "applies"]
        dst = (applying or [general[0][0]])[0]
        add("supplement", pf, dst, None,
            f"{pf['id']} grants {holder} an investor-specific right in the same area as {dst['id']} without stating "
            "whether it supplements or replaces it; treated as additive pending review, not as a conflict.",
            [pf["operative_rule"]["evidence"], dst["operative_rule"]["evidence"]], "ambiguous")
    _conflicts(findings, out, add)
    return out


def _signatures(pf):
    """Comparable structured values for conflict detection: [(group key, values)]."""
    flds = pf["fields"]
    if pf["category"] == "liquidation_preference" and pf["subtype"] == "preference":
        cls = (flds.get("security_class") or {}).get("value")
        return [(cls, {"preference_multiple": (flds.get("preference_multiple") or {}).get("value")})]
    if pf["category"] == "liquidation_preference" and pf["subtype"] == "participation":
        out = []
        for cls in (flds.get("participating_classes") or {}).get("value") or []:
            out.append((cls, {"participation": (flds.get("participation") or {}).get("value")}))
        for cls in (flds.get("non_participating_classes") or {}).get("value") or []:
            out.append((cls, {"participation": "non_participating"}))
        return out
    if pf["category"] == "drag_along":
        rows = pf["fields"]["drag_along"]["triggering_approvals"]
        return [("drag", {"approvals": sorted((r.get("security_class") or r["approving_body"], r.get("fraction") or "") for r in rows)})]
    if pf["category"] == "anti_dilution" and pf["subtype"] == "price_adjustment":
        return [((flds.get("security_class") or {}).get("value"), {"formula": (flds.get("formula") or {}).get("value")})]
    if pf["category"] == "protective_provisions":
        return [(th["security_class"], {"approval_fraction": th.get("fraction")})
                for th in pf["thresholds"] if th.get("security_class") and th.get("fraction")]
    return []


_STOP = frozenset("the a an of or and to in any by on for with as be than other its such this that shall company stock".split())


def _same_subject(a, b):
    """Protective provisions: compare only provisions about the same actions."""
    def words(pf):
        acts = (pf["fields"].get("restricted_actions") or {}).get("value") or []
        return {w for x in acts for w in re.findall(r"[a-z]{3,}", x["text"].lower())} - _STOP
    wa, wb = words(a), words(b)
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= 0.3


def _conflicts(findings, out, add):
    groups = {}
    for pf in findings:
        for key, sig in _signatures(pf):
            if key is None or not sig:
                continue
            groups.setdefault((pf["category"], pf["subtype"], key), []).append((pf, sig))
    for (cat, sub, key), rows in groups.items():
        for i in range(len(rows)):
            for j in range(i + 1, len(rows)):
                a, sa = rows[i]
                b, sb = rows[j]
                if a["governing_document"]["document_id"] == b["governing_document"]["document_id"]:
                    continue
                linked = any(x["kind"] in ("amendment", "side_letter_override") and {x["from_finding"], x["to_finding"]} == {a["id"], b["id"]} for x in out)
                if linked or b["id"] in {x["finding_id"] for x in a["conflicts_with"]}:
                    continue
                if cat == "protective_provisions" and not _same_subject(a, b):
                    continue
                diffs = []
                for k in set(sa) & set(sb):
                    if sa[k] is not None and sb[k] is not None and sa[k] != sb[k]:
                        diffs.append(f"{k}: {sa[k]} ({a['governing_document']['document_id']}) vs {sb[k]} ({b['governing_document']['document_id']})")
                if not diffs:
                    continue
                note = ""
                non_op = [x for x in (a, b) if not x["governing_document"]["operative_role"]]
                if non_op:
                    note = " " + ", ".join(x["governing_document"]["document_id"] for x in non_op) + " is not an operative agreement; DealSpec does not decide which document governs."
                iid = add("conflict", a, b, False, f"Inconsistent {CATEGORY_LABELS[cat]} terms for {key}: " + "; ".join(diffs) +
                          ". No amendment or override language links these provisions." + note,
                          [a["operative_rule"]["evidence"], b["operative_rule"]["evidence"]], "conflicting")
                for x, y in ((a, b), (b, a)):
                    x["conflicts_with"].append({"finding_id": y["id"], "interaction_id": iid})
                    x["status"] = "conflicting"
                    x["uncertainty"].append(f"Conflicts with {y['id']}; see {iid}.")


# --------------------------------------------------------------------- review

def _apply_reviews(findings, reviews):
    reviews = reviews or {}
    for pf in findings:
        r = reviews.get(pf["id"])
        if not r:
            pf["review"] = {"state": "unreviewed"}
            continue
        if not isinstance(r, dict) or r.get("decision") not in REVIEW_DECISIONS or not str(r.get("reviewer") or "").strip() \
                or not str(r.get("rationale") or "").strip():
            pf["review"] = {"state": "unreviewed", "rejected_review_record": "review record incomplete (reviewer, decision and rationale required)"}
            continue
        base = {"reviewer": str(r["reviewer"])[:200], "reviewer_authenticated": False, "reviewed_at": r.get("reviewed_at"),
                "decision": r["decision"], "rationale": str(r["rationale"])[:2000],
                "conclusion": str(r.get("conclusion") or "")[:2000] or None}
        if r.get("fingerprint") != pf["fingerprint"]:
            pf["review"] = {"state": "review_stale", **base,
                            "detail": "Review was recorded against different source text or analysis; re-review required."}
        else:
            pf["review"] = {"state": "human_reviewed", **base,
                            "detail": "Human review of the extracted finding; not independent legal verification."}


# ------------------------------------------------------------------- matrix

def _matrix(findings, raw, packet):
    rows = []
    investors = sorted(packet.investors)
    for pf, f in zip(findings, raw):
        if pf["status"] == "missing" or f.get("no_beneficiary_expected"):
            continue  # exclusion clauses qualify other findings; they confer nothing themselves
        for inv in investors:
            role, app, reason, ev = _applicability(f, inv, packet)
            if not pf["governing_document"]["operative_role"]:
                app, reason = "conditional_unknown", "Source is not an operative agreement; it cannot confer or impose rights. " + reason
            if pf["status"] in ("ambiguous", "conflicting") and app == "applies":
                reason += f" Finding is {pf['status']}; applicability is provisional."
            rows.append({"investor": inv, "finding_id": pf["id"], "category": pf["category"], "role": role,
                         "applicability": app, "reason": reason, "evidence": ev})
    return rows


def _apply_as_if_status(findings, matrix, interactions):
    """A side letter that provides a referenced right "as if <investor> were a Major Investor" makes
    that referenced right apply to the investor, citing the side letter. Only express, linked grants count."""
    by_id = {f["id"]: f for f in findings}
    for f in findings:
        st = f["fields"].get("as_if_status")
        if not st or f["status"] == "missing" or not f["beneficiaries"]:
            continue
        inv = f["beneficiaries"][0]["party"]
        targets = {i["to_finding"] for i in interactions
                   if i["from_finding"] == f["id"] and i["kind"] in ("side_letter_override", "cross_reference", "amendment") and i["to_finding"]}
        for row in matrix:
            if row["investor"] == inv and row["finding_id"] in targets and row["applicability"] != "applies" \
                    and any(b["party"] == st["value"] for b in by_id[row["finding_id"]]["beneficiaries"]):
                row["applicability"] = "applies"
                row["reason"] = (f"Provided by side letter {f['governing_document']['label']} as if {inv} were a {st['value']}"
                                 f" (otherwise: {row['reason']})")
                row["evidence"] = [st["evidence"], *row["evidence"]]
                row["via"] = f["id"]


# --------------------------------------------------------------------- entry

def analyze_documents(documents, reviews=None, snapshot_id=None):
    packet = _Packet(documents or [])
    raw = []
    unrecognised = []
    for c in packet.clauses:
        if not OPERATIVE_LANGUAGE.search(c.body):
            continue  # titles, headings and labels are never treated as rights
        for rec in RECOGNISERS:
            got = rec(c, packet)
            if got:
                raw.extend(got)
                break
        else:
            unrecognised.append(c)
    _attach(raw, unrecognised + [f["clause"] for f in raw if f.get("no_beneficiary_expected")], packet)
    for f in raw:
        _complete(f, packet)
    findings = [_public(f) for f in raw]
    ids = {}
    for pf in findings:  # stable, unique ids
        n = ids.get(pf["id"], 0)
        ids[pf["id"]] = n + 1
        if n:
            pf["id"] += f"#{n + 1}"
    interactions = _interactions(findings, raw, packet)
    coverage, missing = [], []
    roles = {d.get("role") for d in packet.docs}
    for cat in CATEGORIES:
        hits = [pf for pf in findings if pf["category"] == cat]
        if hits:
            coverage.append({"category": cat, "label": CATEGORY_LABELS[cat], "state": "found",
                             "finding_ids": [h["id"] for h in hits],
                             "statuses": sorted({h["status"] for h in hits})})
            continue
        expected = [r for r in EXPECTED_ROLES[cat] if r not in roles]
        state = "expected_document_not_supplied" if len(expected) == len(EXPECTED_ROLES[cat]) else "not_found_in_supplied_documents"
        detail = ("No clause recognised. " + ("Customary source document(s) not supplied: " + ", ".join(expected) + ". " if expected else "")
                  + "Absence of a recognised clause is not evidence that the right does not exist.")
        coverage.append({"category": cat, "label": CATEGORY_LABELS[cat], "state": state,
                         "documents_searched": [d["id"] for d in packet.docs], "finding_ids": [f"missing:{cat}"]})
        missing.append({"id": f"missing:{cat}", "fingerprint": _sha({"missing": cat, "docs": sorted(d["raw_sha256"] for d in packet.docs)}),
                        "category": cat, "category_label": CATEGORY_LABELS[cat], "subtype": None, "level": None,
                        "beneficiaries": [], "bound_parties": [], "operative_rule": None, "summary": None,
                        "summary_source": None, "conditions": [], "thresholds": [], "exceptions": [], "fields": {},
                        "governing_document": None, "source_spans": [], "modified_by": [], "conflicts_with": [],
                        "interactions": [], "status": "missing", "uncertainty": [detail], "missing_fields": [],
                        "threshold_conditioned": False, "assurance_eligible": False})
    findings.extend(missing)
    _apply_reviews(findings, reviews)
    investors = []
    for name in sorted(packet.investors):
        h = packet.holdings.get(name) or []
        investors.append({"name": name, "holdings": h, "holdings_state": "stated" if h else "missing"})
    matrix = _matrix(findings[:len(raw)], raw, packet)
    _apply_as_if_status(findings, matrix, interactions)
    counts = {s: sum(1 for f in findings if f["status"] == s) for s in STATUSES}
    counts["human_reviewed"] = sum(1 for f in findings if f["review"]["state"] == "human_reviewed")
    counts["review_stale"] = sum(1 for f in findings if f["review"]["state"] == "review_stale")
    return {
        "schema": SCHEMA, "status": "analysis_review_only", "assurance_eligible": False,
        "snapshot_id": snapshot_id,
        "packet_fingerprint": _sha(sorted((d.get("id"), d.get("raw_sha256")) for d in documents or [])),
        "documents_considered": packet.considered, "investors": investors, "categories": list(CATEGORIES),
        "outstanding": {cls: rows for cls, rows in sorted(packet.outstanding.items())},
        "findings": findings, "investor_matrix": matrix, "interactions": interactions,
        "coverage": coverage, "counts": counts,
        "limitations": [
            "Deterministic literal clause recognition over supplied text; not legal advice and not independent legal verification.",
            "Recognisers bind only recognised drafting forms. Unrecognised drafting is reported as ambiguous or missing, never inferred.",
            "Absence of a recognised clause means 'not established', never that the right does not exist.",
            "Investor applicability uses only holdings stated in operative documents; affiliate aggregation, transfers and later issuances are not established.",
            "Approval thresholds are listed per approving body. Blocking positions are computed only by the consent analysis, from stated holdings and stated outstanding shares; DealSpec never determines whether a vote was obtained.",
            "Reviewer names are not authenticated; human review changes review state only and is not independent assurance.",
        ],
    }


def analyze_report(report, reviews=None):
    """Analyze an ingested ``real_packet`` report (or workspace snapshot)."""
    return analyze_documents((report or {}).get("documents") or [], reviews=reviews,
                             snapshot_id=(report or {}).get("snapshot_id"))
