"""Attributes the pipeline finds by itself (design docs/graph-pipeline-tu-dong-20261127.md).

Sources: the entity name; offline NER facts from the article sentences that mention the entity
(db/external/articles/facts.jsonl); the WHOLE Vietnamese Wikipedia page of the place (same NER
and cue rules on every sentence); Wikidata years. A value goes into the graph only when it is
clear; everything else is a question in the /admin inbox. The user's CSV files always win, then the
answers on /admin.

  address  filled below what the graph already has: tỉnh -> huyện inside it -> xã inside that, only
           names in the pre-merger list. Clear: one candidate, named by the entity name, by the
           place's own Wikipedia page, or by 2+ articles.
  years    YEAR_BUILT ("xây dựng", "khởi công") and YEAR_COMPLETED ("khánh thành", "hoàn thành").
           Tiers (27/11): Wikidata > a Wikipedia sentence naming the entity > article sentences naming
           it > sentences without the name. Tiers 0-1: clear when they give one year; tiers 2-3: the
           same year in 2+ sources, more than any other.
  builder  BUILT_BY. Clear: one value from 2+ sources (or from the Wikipedia page alone).
"""
from __future__ import annotations

import collections
import hashlib
import json
import re

from .. import config, records
from ..search.entities import UPPER, fold
from . import admin_graph, admin_tree, group_a
from .build import find_places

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
    for eid, items in wiki_pages(ids, ner).items():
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


def wiki_pages(ids: set[str], ner=None) -> dict[str, list[dict]]:
    """Every sentence of the place's own Wikipedia page, plus NER facts on all of them (cached by text)."""
    path = WIKI / "knowledge.jsonl"
    if not path.exists():
        return {}
    chunks = collections.defaultdict(list)
    if (WIKI / "passages.jsonl").exists():
        for line in (WIKI / "passages.jsonl").open(encoding="utf-8"):
            p = json.loads(line)
            chunks[p["title"]].append(p["text"])
    cache = {}
    if WIKI_CACHE.exists():
        for line in WIKI_CACHE.open(encoding="utf-8"):
            r = json.loads(line)
            cache[r["key"]] = r["facts"]
    out = {}
    from ..external import article_facts as AF
    for line in path.read_text(encoding="utf-8").splitlines():
        k = json.loads(line)
        page = k.get("place")
        if k["entity_id"] not in ids or not page:
            continue
        text = "\n".join([page.get("extract") or ""] + chunks.get(page["title"], []))
        key = hashlib.sha1(f"{k['entity_id']}|{text}".encode()).hexdigest()
        if key not in cache:
            ner = ner or AF.load_ner()
            item = {"entity_id": k["entity_id"], "entity_name": k["entity_name"], "title": page["title"],
                    "text": text, "header": text, "url": page.get("url", "")}  # header = all: read every sentence
            cache[key] = AF.extract_page(item, ner)
            with WIKI_CACHE.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"key": key, "facts": cache[key]}, ensure_ascii=False) + "\n")
        url = page.get("url", "")
        sentences = dict.fromkeys(s.strip() for s in AF.SENT_SPLIT.split(text) if len(s.strip()) >= 20)
        out[k["entity_id"]] = [{"text": s, "source": "wiki", "url": url} for s in sentences] + \
            [{"text": f["sentence"], "source": "wiki", "url": url, "predicate": f["predicate"], "value": f["value"]}
             for f in cache[key]]
    return out


def wikidata_years(ids: set[str]) -> dict[str, list[dict]]:
    path = WIKI / "wiki_facts.jsonl"
    if not path.exists():
        return {}
    place = collections.defaultdict(set)
    for line in (WIKI / "knowledge.jsonl").read_text(encoding="utf-8").splitlines():
        k = json.loads(line)
        if k["entity_id"] in ids and (k.get("place") or {}).get("qid"):
            place[k["place"]["qid"]].add(k["entity_id"])
    out = collections.defaultdict(list)
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        for pid, pred in (("P571", "YEAR_BUILT"), ("P1619", "YEAR_COMPLETED")):
            if pid in row.get("values", {}):
                for eid in place.get(row["qid"], ()):
                    out[eid].append({"predicate": pred, "value": int(row["values"][pid]["value"]), "source": "wikidata",
                                     "url": f"https://www.wikidata.org/wiki/{row['qid']}#{pid}", "text": row["title"]})
    return out


def chain_of(uid: str, index: Index) -> str:
    if uid.startswith("place:"):
        return index.districts[uid][0]["province"]
    u = index.by_id[uid]
    return ", ".join([u["label"]] + ([index.by_id[u["district"]]["label"]] if u["district"] != uid else []) + [u["province"]])


def within(inner: str, outer: str, index: Index) -> bool:
    """`inner` is `outer` or lies in it."""
    return outer in (inner, *index.unit(inner))


def cross(ner: str, question: dict | None, model: str, index: Index) -> tuple[str, str, dict | None]:
    """The two address flows together: (unit to add, its source, question). Agreement enters by itself;
    the NER flow alone keeps its own rule; a model value alone, or a disagreement, is asked."""
    if not model:
        return ner, "auto_address", question
    ask = {"goi_y": chain_of(model, index), "ly_do": "model đoán, chưa có nguồn thứ hai"}
    if ner:
        if within(model, ner, index) or within(ner, model, index):
            return (model if within(model, ner, index) else ner), "ner+model", None
        return "", "", {**ask, "ly_do": f"hai luồng khác nhau, NER: {chain_of(ner, index)}"}
    guess = index.parse(question.get("goi_y", "")) if question else ""
    if guess and guess == model:
        return model, "ner+model", None
    return "", "", {**(question or {}), **ask}


_SKIP_WORDS = set("nha tho chua den khu bia vung nuoi ca long be ban buon lang trang trai pho di bo song xom do "
                  "cuoi tuan sang toi ha noi tinh thanh huyen xa quan tp ho chi minh va cua tai o ve".split())


def _words(text: str) -> set[str]:
    return {w for w in fold(text).split() if w not in _SKIP_WORDS and len(w) > 1}


def from_system(eid: str, name: str, have: list[str], communes: dict[str, str], names: dict[str, str],
                siblings: dict[str, list[str]], index: Index) -> tuple[str, dict | None]:
    """The xã other records already give (user, 27/11: "tra trong hệ thống có mà").
    communes: entity -> its one xã unit. Records of the same place (siblings) whose xã lies inside this
    entity's unit are taken by themselves; a sibling xã outside it is a data error, asked with a note.
    Entities with a similar name (2+ distinctive words) in the same unit only give a suggestion."""
    unit = have[0] if have else ""
    sib = {communes[s] for s in siblings.get(eid, []) if s in communes}
    inside = {c for c in sib if not unit or within(c, unit, index)}
    if len(inside) == 1:
        return next(iter(inside)), None
    if sib - inside:
        bad = ", ".join(chain_of(c, index) for c in sorted(sib - inside))
        return "", {"goi_y": "", "ly_do": f"bản ghi cùng nơi ghi xã ở chỗ khác: {bad}, cần kiểm lại"}
    mine = _words(name) - (_words(nodes_label(unit, index)) if unit else set())
    votes = collections.Counter()
    for other, c in communes.items():
        if other != eid and (not unit or within(c, unit, index)) and len(mine & _words(names.get(other, ""))) >= 2:
            votes[c] += 1
    if votes:
        best, n = votes.most_common(1)[0]
        return "", {"goi_y": chain_of(best, index), "ly_do": f"{n} entity tên giống trong cùng huyện ghi xã này"}
    return "", None


def nodes_label(uid: str, index: Index) -> str:
    return chain_of(uid, index) if uid else ""


def add_addresses(nodes: dict, edges: list[dict], index: Index, evidence: dict, answers: dict,
                  shared: dict | None = None, siblings: dict | None = None) -> tuple[dict, dict]:
    """Narrow each entity's address; the user's CSV edges are only replaced by a unit inside them.
    shared: entity_id -> row of entity_dia_chi_chung.csv (the model flow, graph.address_file)."""
    located = collections.defaultdict(list)
    for e in edges:
        if e["predicate"] == "LOCATED_IN":
            located[e["src"]].append(e)
    stats, questions, drop, new = collections.Counter(), {}, set(), []
    communes = {nid.split(":", 1)[1]: es[0]["dst"] for nid, es in located.items()
                if len(es) == 1 and es[0]["dst"] in index.by_id and index.unit(es[0]["dst"])[2]}
    names = {nid.split(":", 1)[1]: n["label"] for nid, n in nodes.items() if n["kind"] == "entity"}
    for nid, n in nodes.items():
        if n["kind"] != "entity":
            continue
        eid = nid.split(":", 1)[1]
        have = [e["dst"] for e in located[nid]]
        if len(have) > 1 or have and index.unit(have[0])[2]:
            continue
        given = answers.get(eid, {})
        answer = given.get("answer", "")
        if answer == "bo":
            continue
        question, source, text, url = None, "user", "", ""
        if answer:
            text = given.get("payload", {}).get("goi_y", "") if answer == "dong_y" else answer
            target = index.parse(text)
            stats["address_answer_unmatched"] += not target
        else:
            # addresses come from the CSV files only (user, 27/11); NER is for the other attributes
            target, question = address(n["label"], have, evidence.get(eid, []), index) if FROM_TEXT else ("", None)
            row = (shared or {}).get(eid) or {}
            model = index.parse(", ".join(v for k in ("xa_phuong", "huyen_quan", "tinh_thanh") if (v := row.get(k))))
            if model and have and (model == have[0] or not within(model, have[0], index)):
                model = ""  # nothing finer than what the graph already has, or outside it
            target, source, question = cross(target, question, model, index)
            text = n["label"]
            if not target and siblings is not None:
                found, note = from_system(eid, n["label"], have, communes, names, siblings, index)
                if found:
                    target, source, question = found, "same_place", None
                elif note and not (question and question.get("goi_y")):
                    question = note
        if target and target not in have:
            if have and index.unit(target)[0] != index.unit(have[0])[0] and source != "user":
                continue
            drop.update(id(e) for e in located[nid])
            new.append({"src": nid, "predicate": "LOCATED_IN", "dst": target, "tenant_id": config.DEFAULT_TENANT,
                        "evidence_source": source, "evidence_text": text, **({"evidence_url": url} if url else {})})
            stats["address_" + source] += 1
        final = target or (have[0] if have else "")
        island = final and (d := index.unit(final)[1]) and not index.communes[d]  # huyện đảo: no xã level
        if not answer and not question and not island and not (final and index.unit(final)[2]):
            question = {"goi_y": "", "ly_do": "không tìm ra xã"}  # user: what is not found goes to /admin
        if question:
            questions[eid] = {"dia_diem": n["label"], "hien_co": ", ".join(nodes[t]["label"] for t in have),
                              **question, "dinh_dang": "Xã …, Huyện …, Tỉnh …"}
    edges[:] = [e for e in edges if id(e) not in drop] + new
    return dict(stats), questions


def parishes(entities: dict[str, tuple[str, str]], chains: dict, evidence: dict, answers: dict) -> tuple[dict, dict]:
    """Catholic entities the CSV does not list. Clear: the name is a parish already known in exactly one
    diocese. Returns (chains to add, questions)."""
    known = collections.defaultdict(set)
    for c in chains.values():
        if c.get("parish"):
            known[fold(c["parish"].replace("Giáo xứ", "").strip())].add((c["parish"], c.get("diocese", "")))
    add, questions = {}, {}
    for eid, (name, leaf) in entities.items():
        if eid in chains or not leaf.startswith("Nhà thờ Công giáo"):
            continue
        given = answers.get(eid, {})
        answer = given.get("answer", "")
        if answer == "dong_y":
            answer = given.get("payload", {}).get("goi_y", "")
        if answer and answer != "bo":
            parts = [p.strip() for p in answer.split(",")]
            add[eid] = {"parish": parts[0], "diocese": parts[1] if len(parts) > 1 else ""}
            continue
        if answer == "bo":
            continue
        core = fold(group_a.church_name(group_a.CHILD.sub("", name), set()))
        if len(known.get(core, ())) == 1:
            parish, diocese = next(iter(known[core]))
            add[eid] = {"parish": parish, "diocese": diocese}
            continue
        text = " ".join(e["text"] for e in evidence.get(eid, []))
        found = {kind: collections.Counter(re.findall(rf"(?i:{kind})\s+({_CAP}(?:\s+{_CAP}){{0,3}})", text))
                 for kind in ("giáo xứ", "giáo phận")}
        guess = [f"{kind.capitalize()} {c.most_common(1)[0][0]}" for kind, c in found.items() if c]
        questions[eid] = {"dia_diem": name, "goi_y": ", ".join(guess), "dinh_dang": "Giáo xứ …, Giáo phận …"}
    return add, questions


TIER_NAMES = {0: "wikidata", 1: "wiki_co_ten", 2: "bao_co_ten", 3: "khong_co_ten"}
CONFLICTS: list[dict] = []  # entities whose lower tier disagrees with the one used (for a person to judge)


def tier_of(e: dict, keys: list[str]) -> int:
    """0 Wikidata, 1 a Wikipedia sentence naming the entity, 2 an article sentence naming it,
    3 a sentence without the name (rest of the wiki page, article context)."""
    from ..external import article_facts as AF
    if e["source"] == "wikidata":
        return 0
    named = AF.mentions(e["text"], keys) and not e.get("context")
    if e["source"] == "wiki":
        return 1 if named else 3
    if e["source"] == "user":
        return 0
    return 2 if named else 3


def add_facts(nodes: dict, edges: list[dict], ids: set[str], evidence: dict, wikidata: dict,
              answers: dict[str, dict], strict: dict | None = None) -> tuple[dict, dict]:
    """YEAR_BUILT, YEAR_COMPLETED, BUILT_BY for `ids`. answers / questions: queue -> key -> ...;
    queues nam_xay, nam_hoan_thanh, ai_xay. strict (entity -> sentences, group B): a value counts only
    from a sentence with this entity's full main name, and a year only when there is just one."""
    stats = collections.Counter()
    questions = {"nam_xay": {}, "nam_hoan_thanh": {}, "ai_xay": {}}
    for eid in sorted(ids):
        nid = "entity:" + eid
        if nid not in nodes:
            continue
        found = {p: collections.defaultdict(list) for p in ("YEAR_BUILT", "YEAR_COMPLETED", "BUILT_BY")}
        from ..external import article_facts as AF
        keys = AF.mention_keys(nodes[nid]["label"])
        main = fold(records.main_name(nodes[nid]["label"]))
        pool = evidence.get(eid, []) + (strict.get(eid, []) if strict is not None else [])
        for e in pool:
            # an article sentence counts when it names the entity; the wiki page is about it
            if strict is not None:
                if main not in fold(e["text"]):
                    continue
            elif e["source"] == "bao" and not e.get("context") and not AF.mentions(e["text"], keys):
                continue
            for pred, year in years_in(e["text"]):
                found[pred][year].append(e)
            for who in dict.fromkeys(NATION.findall(e["text"])):
                found["BUILT_BY"][who].append(e)
            if e.get("predicate") == "BUILT_BY":
                found["BUILT_BY"][e["value"]].append(e)
        for w in wikidata.get(eid, []):
            found[w["predicate"]][w["value"]].append(w)
        # Source tiers (27/11): the first tier with a value decides; a lower tier is only reported on a conflict.
        chosen = {}
        for pred in found:
            tiers = collections.defaultdict(lambda: collections.defaultdict(list))
            for v, evs in found[pred].items():
                for x in evs:
                    tiers[tier_of(x, keys)][v].append(x)
            first = min(tiers, default=None)
            if first is None:
                continue
            chosen[pred] = first
            found[pred] = tiers[first]
            others = {t: sorted(map(str, vs)) for t, vs in tiers.items() if t != first and set(vs) - set(tiers[first])}
            if others:
                CONFLICTS.append({"id": eid, "name": nodes[nid]["label"], "pred": pred,
                                  "values": {TIER_NAMES[t]: {str(v): ev[0]["text"][:300] for v, ev in vs.items()}
                                             for t, vs in tiers.items()}, "url": {TIER_NAMES[t]: next(iter(vs.values()))[0]["url"]
                                                                                 for t, vs in tiers.items()}})
        for pred, queue in (("YEAR_BUILT", "nam_xay"), ("YEAR_COMPLETED", "nam_hoan_thanh"), ("BUILT_BY", "ai_xay")):
            given = answers.get(queue, {}).get(eid, {})
            answer = given.get("answer", "")
            best, sure = decide(found[pred], min_articles=2 if pred == "BUILT_BY" else 1)
            tier = chosen.get(pred)
            if tier is not None and best is not None:
                urls = {x["url"] for x in found[pred][best]}
                if tier in (0, 1):
                    sure = len(found[pred]) == 1
                elif tier in (2, 3):  # articles naming it, and sentences without the name: 2 sources agree
                    sure = sure and len(urls) >= 2
            source = "auto"
            if strict is not None and pred != "BUILT_BY" and len(found[pred]) > 1:
                sure = False
            if answer == "bo":
                continue
            if answer:
                best = given.get("payload", {}).get("goi_y", "") if answer == "dong_y" else answer
                sure, source = bool(best), "user"
            if best is None:
                continue
            if not sure:
                ev = found[pred][best][0]
                questions[queue][eid] = {"dia_diem": nodes[nid]["label"], "goi_y": str(best),
                                         "gia_tri_khac": [str(v) for v in found[pred] if v != best],
                                         "cau": ev["text"][:400], "url": ev["url"]}
                continue
            ev = (found[pred].get(best) or [{"source": "user", "text": str(best), "url": ""}])[0]
            kind = "chu_xay" if pred == "BUILT_BY" else "nam"
            vid = f"{kind}:{fold(str(best))}"
            nodes.setdefault(vid, {"id": vid, "kind": kind, "label": str(best), "tenant_id": config.DEFAULT_TENANT})
            edges.append({"src": nid, "predicate": pred, "dst": vid, "tenant_id": config.DEFAULT_TENANT,
                          "evidence_source": "user" if source == "user" else ev["source"],
                          "evidence_text": ev["text"][:400], "evidence_url": ev["url"]})
            stats[pred] += 1
    return dict(stats), questions
