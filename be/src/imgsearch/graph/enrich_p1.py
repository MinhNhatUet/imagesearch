"""Part 1 of enrich.py (split under 300 lines, 30/11); import from enrich, not from here."""
from __future__ import annotations

from . import admin_graph
from . import admin_tree
from .. import config
from ..search.entities import UPPER
from ..search.entities import fold
from .build import find_places
import collections
import json
import re
from . import enrich as _f  # names of later parts, read at call time


ARTICLE_FACTS = config.DATA / "external" / "articles" / "facts.jsonl"


WIKI = config.DATA / "external" / "wiki"


WIKI_CACHE = WIKI / "ner_facts.jsonl"


_CAP = rf"(?:[{UPPER}][\w']*|\d{{1,2}}\b)"


UNIT = re.compile(rf"\b((?i:xã|phường|thị trấn|quận|huyện|thị xã|thành phố))\s+({_CAP}(?:[ -]{_CAP}){{0,3}})")


YEAR_CUE = re.compile(r"(xây dựng|khởi công|khánh thành|hoàn thành|khởi dựng|đặt viên đá đầu tiên|xây)"
                      r"(?:[^.;]{0,40}?)\b(1[5-9]\d\d|20[0-2]\d)\b", re.I)


COMPLETED = ("khánh thành", "hoàn thành")


NATION = re.compile(r"\b(?:do|được)\s+(người\s+(?:Pháp|Mỹ|Nhật|Hoa|Chăm|Khmer))\s+(?:cho\s+)?"
                    r"(?:khởi công|xây dựng|xây|thiết kế|đầu tư)")


BYLINE = re.compile(r"\s·\s.*?\d{4}-\d{2}-\d{2}\.?")


SITE = re.compile(r"\s+(?:\|[^|]*|[-–—]\s+(?:(?:Công [Tt]y|Báo|BÁO|Tạp chí|VnExpress|Cổng thông tin)\b[^-–—|]*|"
                  r"[\w.]+\.(?:vn|com|net|org)|[^-–—|]*\b(?:Online|News)))\s*$")


def headline(sentence: str) -> str:
    """The header line of an article is "title - site · author · date": only the title is evidence
    (user, 27/11: no newspaper name, writer or date). Other sentences come back unchanged."""
    m = BYLINE.search(sentence)
    if not m:
        return sentence
    return (SITE.sub("", sentence[:m.start()]) + " " + sentence[m.end():]).strip()


# Sources a written-out address needs to enter the graph by itself. Hold-out of 27/11 (5,079 entities with
# a known xã): 1 source 86.5% right at xã level, 2 sources 90.5%, 3 sources 90.3%.
CHAIN_MIN = 2


FROM_TEXT = False  # True: also infer addresses from the name, articles and wiki (address(), tested 27/11)


class Index:
    """Official units by province and by district, from admin_tree.load."""

    def __init__(self, units: list[dict]):
        self.by_id = {u["id"]: u for u in units}
        self.districts, self.communes = collections.defaultdict(list), collections.defaultdict(list)
        for u in units:
            if u["id"] == u["district"]:
                self.districts["place:" + fold(u["province"])].append(u)
            else:
                self.communes[u["district"]].append(u)

    def province(self, text: str) -> str:
        found = find_places(re.sub(r"\b(?:Thành phố|thành phố|Tỉnh|tỉnh)\s+(?!Hồ Chí Minh)", "", text))
        pid = "place:" + fold(found[-1][0]) if found else ""
        return pid if pid in self.districts else ""

    def unit(self, target: str) -> tuple[str, str, str]:
        """(province, district, commune) ids of a LOCATED_IN target."""
        if target.startswith("place:"):
            return target, "", ""
        u = self.by_id[target]
        return "place:" + fold(u["province"]), u["district"], "" if u["id"] == u["district"] else u["id"]

    def parse(self, answer: str) -> str:
        """"Xã X, Huyện Y, Tỉnh Z" -> the smallest unit id that matches in order, "" when none does."""
        parts = [p.strip() for p in answer.split(",") if p.strip()]
        if not parts or not (province := self.province(parts[-1])):
            return ""
        target, district = province, None
        for part in reversed(parts[:-1]):
            if district is None:
                if hit := admin_graph.match(self.districts[province], part, any_type=True):
                    district, target = hit, hit["id"]
            elif hit := admin_graph.match(self.communes[district["id"]], part):
                return hit["id"]
        return target


def _name_parts(name: str) -> list[str]:
    """The pieces of a name that may be places: brackets and what follows a dash, not the name itself."""
    inner = re.findall(r"\(([^)]*)\)", name)
    tail = re.split(r"\s+[-–—]\s+", re.sub(r"\([^)]*\)", "", name))[1:]
    return [p.strip() for chunk in inner + tail for p in re.split(r"[,;/—–]", chunk) if p.strip()]


def full_addresses(evidence: list[dict], index: Index, province: str, district: str) -> dict[str, list[dict]]:
    """Communes written out as an address, "xã X, huyện Y[, tỉnh Z]": the district (and the province, when
    given) must hold that commune and agree with what is already known. commune id -> [evidence]."""
    found = collections.defaultdict(list)
    for e in evidence:
        parts = [p.strip(" .;:()") for p in re.split(r"[,–]|\s-\s", e["text"])]
        for i, part in enumerate(parts[:-1]):
            units = list(UNIT.finditer(part))
            if not units or units[-1].group(1).lower() not in ("xã", "phường", "thị trấn") \
                    or units[-1].end() != len(part):  # the commune closes its segment
                continue
            second = UNIT.match(parts[i + 1])
            if not second or second.group(1).lower() in ("xã", "phường", "thị trấn"):
                continue
            rest = parts[i + 2] if i + 2 < len(parts) else ""
            said = index.province(" ".join(rest.split()[:5])) if rest else ""
            hits = []
            for pid in [said or province] if said or province else list(index.districts):
                words = second.group(2).split()
                for n in range(len(words), 0, -1):
                    d = admin_graph.match(index.districts[pid], f"{second.group(1).capitalize()} {' '.join(words[:n])}",
                                          any_type=True)
                    if d:
                        lead, names = units[-1].group(1).capitalize(), units[-1].group(2).split()
                        c = admin_graph.match(index.communes[d["id"]], f"{lead} {' '.join(names)}")
                        if c:
                            hits.append((pid, c))
                        break
            if len(hits) == 1:
                pid, c = hits[0]
                if province in ("", pid) and district in ("", c["district"]):
                    found[c["id"]].append(e)
    return found


def address(name: str, targets: list[str], evidence: list[dict], index: Index) -> tuple[str, dict | None]:
    """(new smaller unit or "", question or None). evidence: {"text", "source": "wiki"|"bao", "url"}."""
    if len(targets) > 1:
        return "", None  # spans several units: nothing to narrow
    province, district, commune = index.unit(targets[0]) if targets else ("", "", "")
    if commune:
        return "", None
    parts = _name_parts(name)
    named = {p for text in parts + [name] if (p := index.province(text))}
    # 1. a written-out address wins over loose unit names: one commune, or one with most (2+) sources
    chains = full_addresses(evidence, index, province or (next(iter(named)) if len(named) == 1 else ""), district)
    if chains:
        urls = {c: len({e["url"] or e["source"] for e in v}) for c, v in chains.items()}
        best = max(urls, key=urls.get)
        if (len(urls) == 1 or urls[best] > sorted(urls.values())[-2]) and urls[best] >= CHAIN_MIN:
            return best, None
    if not province:
        seen = {p for text in parts + [name] if (p := index.province(text))}
        if not seen:  # from the text: the place's own wiki page, or 2+ articles naming the same province
            said = collections.defaultdict(set)
            for e in evidence:
                for _, n in UNIT.findall(e["text"]):
                    if p := index.province(n):
                        said[p].add("wiki" if e["source"] == "wiki" else e["url"])
            seen = {p for p, urls in said.items() if len(said) > 1 or "wiki" in urls or len(urls) >= 2}
        if len(seen) != 1:
            return "", None if not seen else {"goi_y": "", "ly_do": "nhiều tỉnh được nhắc"}
        province = seen.pop()
    start = district or province

    used: set[str] = set()  # name parts that already gave the district: "(Thọ Xuân)" is not also its Thị trấn

    def search(pool: list[dict]) -> dict[str, list[dict]]:
        found = collections.defaultdict(list)
        for part in parts:
            if part in used and not admin_tree.split(part)[0] or index.province(part):  # "(… - Cà Mau)" names the province, not Thành phố Cà Mau
                continue
            if hit := admin_graph.match(pool, part):
                found[hit["id"]].append({"source": "ten", "text": name, "url": ""})
        for e in evidence:
            for lead, unit_name in UNIT.findall(e["text"]):
                words = unit_name.split()
                for n in range(len(words), 0, -1):  # "huyện Hải An Hải Phòng": longest name that is a unit
                    if hit := admin_graph.match(pool, f"{lead.capitalize()} {' '.join(words[:n])}", any_type=True):
                        found[hit["id"]].append(e)
                        break
        return found

    def clear(found: dict) -> str:
        if len(found) != 1:
            return ""
        uid, why = next(iter(found.items()))
        sources = {w["source"] for w in why}
        return uid if sources & {"ten", "wiki"} or len({w["url"] for w in why}) >= 2 else ""

    unsure: dict[str, list[dict]] = {}
    if not district:
        found = search(index.districts[province])
        if not found:  # a commune named without its district, unique in the province
            found_c = search([c for d in index.districts[province] for c in index.communes[d["id"]]])
            if (uid := clear(found_c)) and all(w["source"] == "ten" for w in found_c[uid]):
                return uid, None
            unsure = found_c
        elif uid := clear(found):
            district = uid
            used.update(p for p in parts if admin_graph.match(index.districts[province], p))
        else:
            unsure = found
    if district:
        found = search(index.communes[district])
        if uid := clear(found):
            return uid, None
        unsure = found
    new = district if district and district != start else ""
    new = new or (province if not targets else "")
    if not unsure:
        return new, None
    uid, why = max(unsure.items(), key=lambda kv: len({w["url"] or w["source"] for w in kv[1]}))
    u = index.by_id[uid]
    chain = [u["label"]] + ([index.by_id[u["district"]]["label"]] if u["district"] != uid else []) + [u["province"]]
    return new, {"goi_y": ", ".join(chain), "cau": why[0]["text"][:400], "url": why[0]["url"]}


def years_in(sentence: str) -> list[tuple[str, int]]:
    return [("YEAR_COMPLETED" if m.group(1).lower() in COMPLETED else "YEAR_BUILT", int(m.group(2)))
            for m in YEAR_CUE.finditer(sentence)]


def decide(found: dict, min_articles: int = 1) -> tuple[object, bool]:
    """found: value -> [evidence]. (best value, clear?). See the module text for the rule."""
    if not found:
        return None, False
    articles = {v: len({e["url"] for e in ev if e["source"] == "bao"}) for v, ev in found.items()}
    best = max(found, key=lambda v: (articles[v], len(found[v])))
    if any(articles.values()):
        if len([v for v in found if articles[v]]) == 1:
            return best, articles[best] >= min_articles or any(e["source"] == "wiki" for e in found[best])
        rest = max(n for v, n in articles.items() if v != best)
        return best, articles[best] >= 2 and articles[best] > rest
    return best, len(found) == 1


def evidence_by_entity(ids: set[str], ner=None) -> dict[str, list[dict]]:
    """entity -> [{"text", "source", "url", "predicate"?, "value"?}] from article facts and whole wiki pages."""
    out = collections.defaultdict(list)
    if ARTICLE_FACTS.exists():
        for line in ARTICLE_FACTS.open(encoding="utf-8"):
            f = json.loads(line)
            text = headline(f["sentence"])
            if f["entity_id"] in ids and fold(f["value"]) in fold(text):  # not a value read from the byline
                out[f["entity_id"]].append({"text": text, "source": "bao", "url": f["url"],
                                            "predicate": f["predicate"], "value": f["value"]})
    for eid, items in _f.wiki_pages(ids, ner).items():
        out[eid].extend(items)
    for eid, items in article_context(ids).items():
        out[eid].extend(items)
    return out


HEAD = re.compile(r"(?i)\b(nhà thờ|thánh đường|chùa|đền|công trình|di tích|tháp|đình|miếu|hội quán|thánh thất|"
                  r"tượng đài|tượng|lăng|đài tưởng niệm|khu tưởng niệm|nghĩa trang|bia)\b")


def article_context(ids: set[str]) -> dict[str, list[dict]]:
    """Sentences that do not repeat the name but still speak of the entity (user, 27/11: the sentences that
    name it miss facts): in an article whose title names the entity, or in a paragraph that names it;
    only sentences with a year cue and a word for the kind of place ("công trình khánh thành năm 1887").
    Marked context=True."""
    from ..external import article_facts as AF
    from ..external.articles import page_entities, text_pages
    out = collections.defaultdict(list)
    entities_of = page_entities()
    for url, page in text_pages().items():
        mine = [e for e in entities_of.get(url, []) if e["entity_id"] in ids]
        if not mine:
            continue
        title = fold(page.get("title") or "")
        paragraphs = [[s.strip() for s in AF.SENT_SPLIT.split(p) if 20 <= len(s.strip()) <= 600]
                      for p in re.split(r"\n+", page.get("text") or "")]
        for e in mine:
            keys = AF.mention_keys(e["entity_name"])
            about = any(k in title for k in keys)
            for para in paragraphs:
                if not (about or any(AF.mentions(s, keys) for s in para)):
                    continue
                for s in para:
                    if YEAR_CUE.search(s) and HEAD.search(s) and not AF.mentions(s, keys):
                        out[e["entity_id"]].append({"text": s, "source": "bao", "url": url, "context": True})
    return out
