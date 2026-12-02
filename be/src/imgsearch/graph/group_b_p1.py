"""Part 1 of group_b.py (split under 300 lines, 30/11); import from group_b, not from here."""
from __future__ import annotations

from . import enrich
from .. import config
from ..search.entities import CAP_WORD
from ..search.entities import fold
import collections
import csv
import hashlib
import json
import re


GROUPS = config.INPUTS / "leaf_label_nhom_de_xuat.csv"


PASSAGES = config.DATA / "external" / "passages" / "meta.jsonl"


KNOWLEDGE = config.DATA / "external" / "wiki" / "knowledge.jsonl"


NAMES_CACHE = config.DATA / "external" / "wiki" / "name_persons.jsonl"


_W = CAP_WORD


_DYNASTY = r"(?:Hùng Vương|Tây Sơn|Pháp thuộc|Bắc thuộc|Đinh|Tiền Lê|Lê|Lý|Trần|Hồ|Mạc|Nguyễn|Ngô)(?![\w])"


_NAME = rf"({_W}(?:[ -]{_W}){{1,4}})"


EVENT = re.compile(rf"\b((?i:khởi nghĩa|chiến thắng|chiến dịch|thảm sát|xô viết|trận(?:\s+đánh)?(?!\s+địa)))\s+"
                   rf"(?!Đánh\b)({_W}(?:[ -](?:{_W}|\d+)){{0,3}})")


# a war is read freely; a reign only for a known dynasty ("triều Tiên", "thời CHMNVN" are not eras)
ERA = re.compile(rf"\b((?i:kháng chiến chống)(?=\s)|(?i:triều đại|triều|thời|nhà)(?=\s+{_DYNASTY}))\s+"
                 rf"((?<=chống ){_W}(?:[ -]{_W}){{0,1}}|{_DYNASTY}(?:(?:\s*[-–,]\s*|\s+và\s+|\s+){_DYNASTY})*)")


REIGN = re.compile(_DYNASTY)


def eras_in(text: str) -> list[str]:
    """"nhà Đinh Lê" -> ["nhà Đinh", "nhà Lê"]; a war keeps its own name."""
    out = []
    for lead, what in ERA.findall(text):
        lead = lead.lower()
        names = [what] if lead.endswith("chống") else REIGN.findall(what)
        out += [f"{lead} {n}" for n in names]
    return out


DATE = re.compile(r"\b(\d{1,2})\s*(?:[/.-]|\s+tháng\s+)\s*(\d{1,2})\s*(?:[/.-]|\s+năm\s+)\s*((?:1\d|20)\d\d)\b")


COLLECTIVE = re.compile(r"\b(\d{1,5})\s+(?:(?:nữ|cô)\s+)?(thanh niên xung phong|tnxp|cô gái|chiến sĩ|chiến sỹ|liệt sĩ|"
                        r"liệt sỹ|nghĩa sĩ|dân công)", re.I)


KIND = {"tnxp": "thanh niên xung phong", "cô gái": "thanh niên xung phong", "chiến sỹ": "chiến sĩ", "liệt sỹ": "liệt sĩ"}


PERSON_CUE = re.compile(rf"(?i:tưởng niệm|tưởng nhớ|phần mộ|mộ của|an táng)\s+(?:(?i:đồng chí|anh hùng|liệt sĩ|cụ|ông|bà|"
                        rf"vua|danh tướng|chủ tịch|đại tướng)\s+)*{_NAME}")


SCULPTOR = re.compile(rf"(?i:tác giả (?:của )?(?:bức |cụm )?(?:tượng đài|tượng|phù điêu)(?: này)?|nhà điêu khắc|điêu khắc gia)\s+(?:(?i:là|ông|bà)\s+)?{_NAME}")


RECORD = ("khu tưởng niệm", "khu di tích", "quần thể", "khu lưu niệm", "di tích", "khu đền")


ALIASES = {"bac ho": "Hồ Chí Minh"}


NOT_PLACE = {"liet si", "anh hung", "thanh nien", "xung phong", "chu tich", "viet nam", "to quoc", "dai tuong", "quoc gia"}


QUEUES = ("quan_the", "su_kien", "thoi_ky", "nguoi_tuong_niem", "tac_gia")


_labels: set[str] | None = None


def member(leaf: str) -> bool:
    global _labels
    if _labels is None:
        with GROUPS.open(encoding="utf-8-sig", newline="") as fh:
            _labels = {r["leaf_label"] for r in csv.DictReader(fh) if r["nhom"].startswith("B ")}
    return leaf in _labels


def sentences(ids: set[str]) -> dict[str, list[dict]]:
    """entity -> sentences of its Wikipedia page and of articles that name it (headline without byline)."""
    out = collections.defaultdict(list)
    if PASSAGES.exists():
        for line in PASSAGES.open(encoding="utf-8"):
            p = json.loads(line)
            hit = ids.intersection(p["entity_ids"])
            if not hit:
                continue
            source = "wiki" if p["source"] == "wiki" else "bao"
            for s in re.split(r"(?<=[.!?…])\s+(?=[A-ZĐÀ-Ỹ\"“])|\n+", enrich.headline(p["text"])):
                for eid in hit:
                    out[eid].append({"text": s.strip(), "source": source, "url": p.get("url", "")})
    return out


def name_persons(names: dict[str, str], ner=None) -> dict[str, list[str]]:
    """entity -> people the NER finds in its name (cached by name)."""
    cache = {}
    if NAMES_CACHE.exists():
        for line in NAMES_CACHE.open(encoding="utf-8"):
            r = json.loads(line)
            cache[r["name"]] = r["persons"]
    todo = sorted(set(names.values()) - set(cache))
    if todo:
        if ner is None:
            from ..external import article_facts as AF
            ner = AF.load_ner()
        NAMES_CACHE.parent.mkdir(parents=True, exist_ok=True)
        with NAMES_CACHE.open("a", encoding="utf-8") as fh:
            for name, spans in zip(todo, ner(todo)):
                cache[name] = [w for sp in spans if sp["entity_group"] == "PERSON" and float(sp["score"]) >= 0.7
                               and len((w := name[sp["start"]:sp["end"]].strip(" -()")).split()) >= 2]
                fh.write(json.dumps({"name": name, "persons": cache[name]}, ensure_ascii=False) + "\n")
    return {e: cache[n] for e, n in names.items()}


def wiki_subjects(ids: set[str]) -> dict[str, list[tuple[str, str, str]]]:
    out = collections.defaultdict(list)
    if KNOWLEDGE.exists():
        for line in KNOWLEDGE.read_text(encoding="utf-8").splitlines():
            k = json.loads(line)
            if k["entity_id"] in ids:
                out[k["entity_id"]] += [(s["title"], s["qid"], s["url"]) for s in k["subjects"]]
    return out


def place_phrases(name: str, skip: set[str]) -> set[str]:
    """Proper-noun runs of two or more words ("Ngã ba Đồng Lộc" -> "Đồng Lộc"), without unit names in `skip`."""
    out = set()
    for piece in re.split(r"[(),;/–—-]", name):
        run: list[str] = []
        for word in piece.split() + [""]:
            if word[:1].isupper():
                run.append(word)
                continue
            while run and fold(run[0]) in {"khu", "tuong", "dai", "bia", "mo", "nghia", "nga", "den", "nha", "cum", "phu", "cong"}:
                run.pop(0)
            if len(run) >= 2:
                phrase = " ".join(run)
                if fold(phrase) not in skip | NOT_PLACE:
                    out.add(phrase)
            run = []
    return out


def complexes(ids: list[str], names: dict[str, str], areas: dict[str, tuple[str, set[str]]]) -> list[dict]:
    """Candidate complexes: entities of one area (district, else province) sharing a place phrase. An
    entity joins only its largest candidate. areas: entity -> (area label, folded unit names to skip)."""
    found = collections.defaultdict(set)
    for eid in ids:
        if eid in areas:
            area, skip = areas[eid]
            for phrase in place_phrases(names[eid], skip):
                found[(area, phrase)].add(eid)
    taken, out = set(), []
    for (area, phrase), members in sorted(found.items(), key=lambda kv: (-len(kv[1]), -len(kv[0][1]), kv[0])):
        free = sorted(members - taken)
        if len(free) > 1:
            taken |= set(free)
            out.append({"key": hashlib.sha1(",".join(free).encode()).hexdigest()[:16], "phrase": phrase, "area": area,
                        "members": free})
    return out


def _dates(items: list[dict], event: str) -> dict[str, list[dict]]:
    out = collections.defaultdict(list)
    for e in items:
        if fold(event) in fold(e["text"]):
            for d, m, y in DATE.findall(e["text"]):
                if 1 <= int(d) <= 31 and 1 <= int(m) <= 12:
                    out[f"{int(d)}/{int(m)}/{y}"].append(e)
    return out
