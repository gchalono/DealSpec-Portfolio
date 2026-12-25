"""Document-local, typed definition graph.

Grammar recognizes standalone quoted declarations. Graph traversal, independent
of alias vocabulary, carries every edge's original evidence. It does not
establish legal priority, incorporation, or execution.
"""
from collections import defaultdict
from dataclasses import dataclass
import re
from .scope import bounds, evidence

CLASS = re.compile(r"Series\s+[A-Z][A-Z0-9-]{0,10}\s+(?:Convertible\s+)?Preferred(?:\s+Stock)?|Common Stock", re.I)
ENTITY = re.compile(r"[A-Za-z][A-Za-z0-9 &'’.,()-]{1,100}\s+(?:LP|L\.P\.|LLC|Inc\.|Inc|Corp\.|Corp|Ltd\.|Ltd|Limited)", re.I)
# A leaf is one literal typed identity, not an assignment, list or formula.
NON_ATOMIC = re.compile(r"\b(?:or|and|except|excluding|including|unless|if|provided|subject|formerly|previously|successors?|assigns?|as defined|not|rather|means)\b", re.I)
QUOTED = r'[“"]([^“”"\n]{2,80})[”"]'
TOKEN = re.compile(QUOTED)
ENTITY_SUFFIX = re.compile(r"(?<!\w)(?:L\.P\.|LP|LLC|Inc\.?|Corp\.?|Ltd\.?|Limited)(?!\w)",re.I)
RELATIONAL = re.compile(r"\b(?:any|each|every|all|some|either|neither|an|a|the|one|affiliate|nominee|assignee|representative|agent|designee|beneficiary|successor|trustee|acting|controlled|behalf|of)\b",re.I)
DECLARATION = re.compile(QUOTED+r"\s+(?:means|shall\s+mean)\s+(.+)", re.I)
MAX_DEPTH = 16
# Alternate declaration forms are ambiguity evidence, not new positive grammar.
# Recognize a declaration predicate after a known term regardless of quote style.
DECLARATION_PREDICATE = r"(?:means|shall\s+mean|is\s+defined\s+as|shall\s+be\s+defined\s+as|refers\s+to|denotes|includes|has\s+the\s+meaning)\b"
CLAUSE_BREAK = re.compile(r"\n+|(?<=[.!?])\s+(?=[A-Z\[“\"])")



@dataclass(frozen=True)
class Edge:
    rhs: str | None
    ref: dict


class TermGraph:
    def __init__(self, doc, diagnostics):
        self.nodes = defaultdict(list)
        self.truncated = diagnostics.get("truncated", False)
        self.sections = {s["id"]: s for s in doc["sections"]}
        for definition in diagnostics.get("definitions", []):
            de = definition["evidence"]
            sec = self.sections[de["section_id"]]
            a,b = bounds(sec["text"], de["start"]-sec["start"], de["end"]-sec["start"])
            whole = sec["text"][a:b].strip()
            # Require entirety of an independent clause. A clipped diagnostic,
            # preamble or nested exception is not an unconditional definition.
            clause = DECLARATION.fullmatch(whole)
            rhs = None
            ref = evidence(doc, sec, a,b) if 0 < b-a <= 1600 else {**de,"projection_sha256":doc["projection_sha256"]}
            if clause and len(whole)<=1600 and clause[1].casefold()==definition["term"].casefold():
                candidate = clause[2].strip()
                # Dotted legal suffixes are valid. Drop only a terminal period
                # if needed later when checking the leaf.
                if candidate.rstrip(".").strip().casefold()==definition["candidate_definition"].strip().rstrip(".").strip().casefold():
                    rhs=candidate
            self.nodes[definition["term"].casefold()].append(Edge(rhs, ref))
        if self.nodes:
            names="|".join(re.escape(x) for x in sorted(self.nodes,key=len,reverse=True))
            scout=re.compile(r'^\s*(?:The\s+term\s+)?[“"]?('+names+r')[”"]?(?:\s+'+DECLARATION_PREDICATE+r'|\s*[:=])',re.I)
            for sec in doc["sections"]:
                before=0
                ranges=[]
                for br in CLAUSE_BREAK.finditer(sec["text"]):
                    ranges.append((before,br.start()));before=br.end()
                ranges.append((before,len(sec["text"])))
                for a,b in ranges:
                    match=scout.match(sec["text"][a:b])
                    if not match:continue
                    term=match[1].casefold()
                    if term not in self.nodes:continue
                    if any(e.ref["section_id"]==sec["id"] and e.ref["start"]==sec["start"]+a and e.ref["end"]==sec["start"]+b for e in self.nodes[term]):
                        continue
                    # Unsupported alternative declaration vetoes a positive path.
                    self.nodes[term].append(Edge(None,evidence(doc,sec,a,min(b,a+1600))))

    def resolve(self, term, field):
        """Return a terminal, all traversed edges, and a bounded reason code."""
        if self.truncated:
            return None, [], "truncated"
        path, seen = [], set()
        while len(path)<MAX_DEPTH:
            key=term.casefold()
            if key in seen:
                return None,path,"cycle"
            seen.add(key)
            edges=self.nodes.get(key,[])
            if len(edges)!=1:
                return None,path+[e.ref for e in edges],"ambiguous" if edges else "missing_definition"
            edge=edges[0]
            path.append(edge.ref)
            if edge.rhs is None:
                return None,path,"unsupported_definition"
            rhs=edge.rhs
            alias=TOKEN.fullmatch(rhs.removesuffix(".").strip())
            if alias:
                term=alias[1]
                continue
            matcher=CLASS if field=="security_class" else ENTITY
            leaf=rhs if matcher.fullmatch(rhs) else rhs.removesuffix(".").strip()
            if (matcher.fullmatch(leaf) and not NON_ATOMIC.search(leaf)
                    and (field=="security_class" or (len(ENTITY_SUFFIX.findall(leaf))==1 and not RELATIONAL.search(leaf)))):
                # Existing identity conventions strip the sentence terminal.
                return (leaf if leaf.casefold().endswith("l.p.") else leaf.rstrip(".")),path,"resolved"
            return None,path,"untyped_or_qualified_target"
        return None,path,"depth_limit"
