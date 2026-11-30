"""Layer 1 of the knowledge plan: structured facts in the graph answer a question.

Facts (graph.build add_wiki_facts, add_article_facts):
  holder -HAS_FACT {pid, prop}-> value   Wikidata statements of a place, or of the person a place
                                         is for ("Lăng Minh Mạng" -COMMEMORATES-> Minh Mạng
                                         -HAS_FACT dòng họ-> nhà Nguyễn)
  entity -BUILT_BY-> org                 from source articles ("do Vingroup đầu tư")
  entity.year_built, entity.height_m     Wikidata P571 / P1619, P2048; else the year the articles give

Two generic question shapes, no per-question rules:
  value    any value label or Vietnamese alias written in the query ("nhà Trần", "Tân cổ điển",
           "Vingroup", "Giải thưởng Hồ Chí Minh") -> the entities holding it, directly or through
           the person they are for. Several values in one query: entities holding all of them.
  order    "<what> cổ nhất / lâu đời nhất / xưa nhất / sớm nhất" (smallest year_built),
           "mới nhất" (largest), "cao nhất" (largest height_m), among entities whose own name
           starts with <what>'s first words ("nhà thờ", "chùa", "cầu").

Results only rank (the search puts them first, never filters): Wikidata covers few of the
approved places, so "nhà thờ Công giáo" restricted to the five churches it knows would lose the rest.
A value phrase is not used when it is common in the data itself (in the own name or captions of
more than COMMON_MAX entities, e.g. "Công giáo", "Phật giáo"): the ordinary branches already see it.
"""
from __future__ import annotations

import collections
import os
import re

from .. import config
from .entities import fold

COMMON_MAX = int(os.environ.get("IMGSEARCH_FACT_COMMON_MAX", "15"))
MAX_HOLDERS = 25          # a value held by more entities is a type, not an answer
SKIP_PIDS = {"P140"}      # religion: churches / pagodas are types in this data
ORDER_TOP = 3
_CORPORATE = ("tong cong ty", "cong ty co phan", "cong ty tnhh", "cong ty", "tap doan")
_ORDER = {("co", "nhat"): ("year_built", 1), ("lau", "doi", "nhat"): ("year_built", 1),
          ("xua", "nhat"): ("year_built", 1), ("som", "nhat"): ("year_built", 1),
          ("moi", "nhat"): ("year_built", -1), ("cao", "nhat"): ("height_m", -1)}
_LEAD_STOP = {"tim", "xem", "anh", "hinh", "cho", "toi", "nhung", "cac"}
# Relation words next to a value pick which kind of edge may answer (holder -pid-> value). "cha của Tự Đức":
# the answer holds Tự Đức as its child (P40); "con của X": X is its father / mother. Folded words.
RELATION_BEFORE = {("cha", "cua"): {"P40"}, ("bo", "cua"): {"P40"}, ("me", "cua"): {"P40"},
                   ("con", "cua"): {"P22", "P25"}, ("vo", "cua"): {"P26"}, ("chong", "cua"): {"P26"},
                   ("kien", "truc", "su"): {"P84"}, ("theo", "ten"): {"P138"}}
RELATION_AFTER = {("thiet", "ke"): {"P84"}, ("dau", "tu"): {"BUILT_BY"}, ("xay", "dung"): {"BUILT_BY", "P84"}}
RELATIONS = os.environ.get("IMGSEARCH_FACT_RELATIONS", "1")   # 0 = value only (before 2026-11-24); 1 = relation
# first, nothing of that kind -> any edge; strict = relation only (A/B, plan doc 8.22)


def relation_pids(before: list[str], after: list[str]) -> set[str]:
    """Edge kinds the words around a value ask for; empty = any."""
    for key, pids in RELATION_BEFORE.items():
        if tuple(before[-len(key):]) == key:
            return pids
    for key, pids in RELATION_AFTER.items():
        if tuple(after[:len(key)]) == key:
            return pids
    return set()


def _phrases(label: str) -> list[tuple[str, ...]]:
    """Folded words of one value label. Short lower-case labels are ordinary words ("bảo vệ",
    "nhà thơ", "hoàng đế") that a photo description can contain: a label is kept when it has a
    capitalised word (a name: "nhà Trần", "Vingroup") or at least three words."""
    raw = re.sub(r"\s*\(.*$", "", label).split()
    if len(raw) < 3 and not any(w[:1].isupper() for w in raw):
        return []
    words = fold(label)
    for head in _CORPORATE:
        if words.startswith(head + " "):
            words = words[len(head) + 1:]
    words = re.sub(r"\s*\(.*$", "", words).split()
    if not words or len(words) > 6:
        return []
    if len(words) == 1 and len(words[0]) < 6:
        return []
    return [tuple(words)]


class FactIndex:
    def __init__(self, store, tenant: str = config.DEFAULT_TENANT):
        self.store = store
        from .. import serving
        own = collections.defaultdict(list)
        for record in serving.images():
            for link in record["links"]:
                own[link["entity_id"]] += [link["entity_name"], link["mo_ta"]]
        own_text = {e: f" {fold(' | '.join(t))} " for e, t in own.items()}
        postings = collections.defaultdict(set)
        for e, t in own_text.items():
            for w in set(t.split()):
                postings[w].add(e)

        def common(phrase: tuple) -> bool:
            cand = set.intersection(*(postings.get(w, set()) for w in phrase))
            needle = f" {' '.join(phrase)} "
            return sum(1 for e in cand if needle in own_text[e]) > COMMON_MAX

        # Who is a place for: person -> entities.
        self.for_person = collections.defaultdict(set)
        for e in store.edges_of("COMMEMORATES", tenant):
            self.for_person[e["dst"]].add(e["src"])
        # value node -> [(holder, edge)]
        holders = collections.defaultdict(list)
        for pred in ("HAS_FACT", "BUILT_BY"):
            for e in store.edges_of(pred, tenant):
                if e.get("pid") not in SKIP_PIDS:
                    holders[e["dst"]].append(e)
        self.holders = holders
        self.phrases: dict[tuple, set[str]] = collections.defaultdict(set)
        self.dropped_common = 0
        for value in holders:
            node = store.nodes.get(value, {})
            for text in [node.get("label", "")] + list(node.get("aliases", [])):
                for ph in _phrases(text):
                    if common(ph):
                        self.dropped_common += 1
                        continue
                    self.phrases[ph].add(value)
        self.max_len = max((len(p) for p in self.phrases), default=0)
        self.with_attr = {attr: [(nid, n[attr]) for nid, n in store.nodes.items()
                                 if n.get("kind") == "entity" and isinstance(n.get(attr), (int, float))]
                          for attr in ("year_built", "height_m")}

    def _entities_of(self, value: str, hop: int = 1, back_to: str = "", pids: set[str] | None = None) -> dict[str, list[str]]:
        """entity id -> evidence path, for one value node. A value held by another value (the
        neighbour pass: architect -quốc tịch-> Pháp) is followed back one step to its holders."""
        label = self.store.label
        out, via = {}, {}
        for e in self.holders.get(value, []):
            if pids and (e.get("pid") or e["predicate"]) not in pids:
                continue  # the query asked for another relation ("cha của" is not "vợ của")
            prop = e.get("prop") or ("do ai xây / đầu tư" if e["predicate"] == "BUILT_BY" else e["predicate"])
            src_word = "Wikidata" if e.get("evidence_source") == "wikidata" else "bài báo"
            if e["src"].startswith("wdv:"):
                if pids:  # a named relation is one step: the holder itself, through the places for it
                    for ent in self.for_person.get("person:" + e["src"].split(":", 1)[1], ()):
                        out.setdefault(ent.split(":", 1)[1], [label(ent), "COMMEMORATES", label(e["src"]),
                                                              f"{prop} ({src_word})", label(value)])
                elif hop == 1:  # two-step paths, used only when the value has no direct holder
                    # back_to: skip the loop "Tự Đức -vợ-> Vũ Thị Duyên -chồng-> Tự Đức"
                    for eid, path in self._entities_of(e["src"], 2, value.split(":", 1)[1]).items():
                        via.setdefault(eid, path + [f"{prop} ({src_word})", label(value)])
                continue
            if e["src"].startswith("entity:"):
                out.setdefault(e["src"].split(":", 1)[1], [label(e["src"]), f"{prop} ({src_word})", label(value)])
            elif e["src"].startswith("person:") and e["src"].split(":", 1)[1] != back_to:
                for ent in self.for_person.get(e["src"], ()):
                    out.setdefault(ent.split(":", 1)[1], [label(ent), "COMMEMORATES", label(e["src"]),
                                                          f"{prop} ({src_word})", label(value)])
        return out or via  # "Thiệu Trị": Lăng Minh Mạng (con) beats Lăng Tự Đức (cha của cha)

    def match(self, text: str, within: set[str] | None = None) -> list[tuple[str, list[str]]]:
        """[(entity_id, evidence path)] for one query text; [] when no fact applies."""
        words = fold(text).split()
        found: list[dict[str, list[str]]] = []
        i = 0
        while i < len(words):
            for n in range(min(self.max_len, len(words) - i), 0, -1):
                values = self.phrases.get(tuple(words[i:i + n]))
                if values:
                    merged: dict[str, list[str]] = {}
                    pids = relation_pids(words[max(0, i - 3):i], words[i + n:i + n + 2]) if RELATIONS != "0" else set()
                    for v in sorted(values):
                        got = self._entities_of(v, pids=pids) if pids else {}
                        if pids and RELATIONS == "strict":
                            chosen = got
                        else:
                            chosen = got or self._entities_of(v)  # nothing of that kind: as before
                        for eid, path in chosen.items():
                            merged.setdefault(eid, path)
                    if 0 < len(merged) <= MAX_HOLDERS:
                        found.append(merged)
                    i += n
                    break
            else:
                i += 1
        result: dict[str, list[str]] = {}
        if found:
            common_ids = set.intersection(*(set(f) for f in found))
            for f in found:
                for eid in (common_ids or set(f)):
                    if eid in f:
                        result.setdefault(eid, f[eid])
        ordered = self._order(words, within)
        for eid, path in ordered:
            result.setdefault(eid, path)
        if within is not None:
            result = {e: p for e, p in result.items() if e in within}
        return sorted(result.items())

    def _order(self, words: list[str], within: set[str] | None) -> list[tuple[str, list[str]]]:
        for i in range(1, len(words)):
            for key, (attr, sign) in _ORDER.items():
                if tuple(words[i:i + len(key)]) != key:
                    continue
                head = [w for w in words[:i] if w not in _LEAD_STOP][:2]
                if not head:
                    return []
                needle = f"{' '.join(head)} "
                cands = [(nid, v) for nid, v in self.with_attr[attr]
                         if f"{fold(self.store.nodes[nid].get('label', ''))} ".startswith(needle)
                         and (within is None or nid.split(':', 1)[1] in within)]
                cands.sort(key=lambda x: (sign * x[1], x[0]))
                out = []
                for nid, v in cands[:ORDER_TOP]:
                    src = self.store.nodes[nid].get(f"{attr}_source", "Wikidata")
                    out.append((nid.split(":", 1)[1], [self.store.label(nid), f"{attr} = {v:g}", f"nguồn: {src}"]))
                return out
        return []
