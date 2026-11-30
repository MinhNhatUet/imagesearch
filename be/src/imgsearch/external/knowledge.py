"""Knowledge about approved entities from Vietnamese Wikipedia + Wikidata (offline only).

Answers questions the data itself cannot: "đại học đầu tiên của Việt Nam" (Văn Miếu's article
says so), "mộ công thần thời Hậu Lê" (the person's categories), "lăng con cháu Gia Long"
(Wikidata father links). Nothing here runs at query time.

Per entity, two kinds of page are looked up by EXACT title (redirects followed, disambiguation
pages skipped), never by fuzzy search:
  place    the Wikipedia page already matched by external.wikidata (matches.jsonl), or the
           entity's main name
  subject  the person a tomb, temple or memorial is for, read from the name:
           "Nghi môn Lăng Minh Mạng (Huế)" -> "Minh Mạng", "Mộ và đền thờ Chu Văn An" -> "Chu Văn An".
           Kept only when its Wikidata item is a human (P31 = Q5).
For each subject the father chain (P22) is followed up to 8 generations, so descendants can be
found ("con cháu Gia Long"), and the family / dynasty (P53) is kept.

Output under db/external/wiki/:
  cache/<sha1>.json      raw API answers (a request is never sent twice)
  knowledge.jsonl        one line per entity that has at least one page:
                         entity_id, place {title, url, qid, extract, categories},
                         subjects [{name, title, url, qid, extract, categories, family, ancestors}]
  stats.json

Politeness as in external.wikidata (its User-Agent with the contact the owner agreed to share,
one request at a time, pauses, retry-after honoured).

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.external.knowledge
"""
from __future__ import annotations

import collections
import hashlib
import json
import re
import sys
import unicodedata

from .. import config, records
from . import wikidata as wd

OUT = config.DATA / "external" / "wiki"
WP_API = "https://vi.wikipedia.org/w/api.php"
HUMAN = "Q5"
MAX_GENERATIONS = 8

# Words that introduce the person a place is for. Longest first.
_SUBJECT_LEAD = ["lăng mộ", "mộ phần", "khu mộ", "lăng", "mộ", "đền thờ", "nhà thờ họ", "từ đường",
                 "khu lưu niệm", "nhà lưu niệm", "khu tưởng niệm", "tượng đài", "đền"]
# Titles that may sit between the lead word and the name ("Lăng vua Gia Long", "Mộ Đại tướng ...").
_TITLES = ["vua", "chúa", "chủ tịch nước", "chủ tịch", "tổng bí thư", "đại tướng", "tả quân", "thủ khoa", "nhà thơ",
           "đại danh y", "danh y", "cụ", "ông", "bà", "hoàng hậu", "thái hậu", "tướng quân"]
_AREA_PAGE = re.compile(r"\((?:thành phố|tỉnh|huyện|thị xã|thị trấn|xã|phường|quận)\)$|^Du lịch ")
_STOP = re.compile(r"\s*(\(|,| - | – | — | tại | ở |&| và | trên | trong |$)")


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def subject_names(entity_name: str) -> list[str]:
    """Person names a place may be for, read from its name; [] when the name follows no such form.

    Every lead word is tried, not only the longest that matches ("Mộ Chủ tịch Hồ Chí Minh tại
    Lăng Ba Đình" gives "Hồ Chí Minh" and "Ba Đình"; build() keeps only names whose page is a
    human). The name is the run of capitalised words after the lead and title, so trailing words
    do not hide it ("Quảng trường Lăng Bác Hồ buổi sáng" -> "Bác Hồ", a redirect to Hồ Chí Minh)."""
    name = _nfc(records.main_name(entity_name))
    low = name.lower()
    found = []
    for lead in sorted(_SUBJECT_LEAD, key=len, reverse=True):
        for m in re.finditer(rf"(?:^|\s){re.escape(lead)}\s+", low):
            rest = name[m.end():]
            # "Mộ và đền thờ Chu Văn An": skip joined lead words.
            joined = re.match(r"(?:và|&)\s+(?:" + "|".join(map(re.escape, _SUBJECT_LEAD)) + r")\s+", rest.lower())
            if joined:
                rest = rest[joined.end():]
            for title in sorted(_TITLES, key=len, reverse=True):
                if rest.lower().startswith(title + " "):
                    rest = rest[len(title) + 1:]
                    break
            cut = _STOP.search(rest)
            words = (rest[:cut.start()] if cut else rest).split()
            run = []
            for w in words:  # a person's name: 2-5 capitalised words ("Minh Mạng", "Nguyễn Bỉnh Khiêm")
                if not w[:1].isupper() or len(run) == 5:
                    break
                run.append(w)
            if len(run) >= 2:
                found.append(" ".join(run))
    return list(dict.fromkeys(found))


# ---- institutions a facility belongs to (2026-11-25): "Bể bơi Đại học Bách Khoa Hà Nội",
# "Bảo tàng Sinh học - Trường ĐH KHTN", "Bãi giữ xe Đại học Quốc gia Hà Nội". Their Wikipedia page
# says what the school teaches and what it belongs to ("trường thành viên của Đại học Quốc gia").
_ABBR = [(r"\bĐHQG\b", "Đại học Quốc gia"), (r"\bĐH\b", "Đại học"), (r"\bKHTN\b", "Khoa học Tự nhiên"),
         (r"\bKHXH&NV\b", "Khoa học Xã hội và Nhân văn"), (r"\bBK\b", "Bách khoa"), (r"\bTP\.?\s?HCM\b", "Thành phố Hồ Chí Minh"),
         (r"\bTP\.\s?Hồ Chí Minh\b", "Thành phố Hồ Chí Minh"), (r"\bHN\b", "Hà Nội")]
_INSTITUTION = re.compile(r"(?:Trường\s+)?(?:Đại học|Học viện|Viện Đại học)\s+[^()\-–—,]+", re.UNICODE)
_CITY_SUFFIX = {"Hà Nội": "Đại học Quốc gia Hà Nội", "Thành phố Hồ Chí Minh": "Đại học Quốc gia Thành phố Hồ Chí Minh"}


def institution_titles(entity_name: str) -> list[str]:
    """Wikipedia titles to try for the school or academy a place belongs to, most specific first."""
    name = _nfc(entity_name)
    for pat, full in _ABBR:
        name = re.sub(pat, full, name)
    m = _INSTITUTION.search(name)
    if not m:
        return []
    inst = re.sub(r"\s+(?:tại|ở|cơ sở|buổi|ban đêm|nhìn|đặc trưng).*$", "", m.group(0)).strip()
    words = inst.split()
    if len(words) < 3:
        return []
    core = re.sub(r"^(?:Trường\s+)?(?:Đại học|Học viện|Viện Đại học)\s+", "", inst)
    kind = "Học viện" if "Học viện" in inst.split(core)[0] else "Đại học"
    out = []
    # A parent university named after a dash: "Trường Đại học Ngoại ngữ - ĐH Đà Nẵng".
    rest = name[m.end():]
    parent = re.search(r"Đại học (?:Quốc gia [^()\-–—,]+|Đà Nẵng|Huế|Thái Nguyên)", rest)
    if parent and kind == "Đại học":
        out.append(f"Trường Đại học {core}, {parent.group(0).strip()}")
    city = next((c for c in _CITY_SUFFIX if c in name), "")
    if city and kind == "Đại học" and not core.startswith("Quốc gia"):
        out.append(f"Trường Đại học {core}, {_CITY_SUFFIX[city]}")
    out += [f"Trường Đại học {core}", f"Đại học {core}"] if kind == "Đại học" else [f"Học viện {core}"]
    for c in (city,) if city else ():
        out.append(f"Đại học {core} {c}")
    return list(dict.fromkeys(out))


def _cached(params: dict, api: str) -> dict:
    key = hashlib.sha1(json.dumps([api, params], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    path = OUT / "cache" / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    data = wd._get(params, api=api)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def wp_pages(titles: list[str]) -> dict[str, dict]:
    """Exact-title lookup on vi.wikipedia: asked title -> page (title, url, qid, extract, categories).
    Missing pages and disambiguation pages are left out."""
    out: dict[str, dict] = {}
    titles = list(dict.fromkeys(t for t in titles if t))
    for i in range(0, len(titles), 20):  # extracts with exintro: at most 20 per request
        chunk = titles[i:i + 20]
        data = _cached({"action": "query", "titles": "|".join(chunk), "redirects": 1,
                        "prop": "extracts|categories|pageprops|info", "inprop": "url",
                        "exintro": 1, "explaintext": 1, "exlimit": "max", "cllimit": "max",
                        "clshow": "!hidden", "ppprop": "wikibase_item|disambiguation"}, WP_API)
        q = data.get("query", {})
        to = {t: t for t in chunk}
        for step in q.get("normalized", []) + q.get("redirects", []):
            for asked, now in list(to.items()):
                if now == step["from"]:
                    to[asked] = step["to"]
        pages = {p["title"]: p for p in q.get("pages", {}).values() if "missing" not in p}
        for asked, final in to.items():
            p = pages.get(final)
            if p is None or "disambiguation" in p.get("pageprops", {}):
                continue
            out[asked] = {"title": p["title"], "url": p.get("fullurl", ""),
                          "qid": p.get("pageprops", {}).get("wikibase_item"),
                          "extract": (p.get("extract") or "").strip(),
                          "categories": [c["title"].split(":", 1)[1] for c in p.get("categories", [])]}
    return out


def wd_items(qids) -> dict[str, dict]:
    qids = sorted({q for q in qids if q})
    out = {}
    for i in range(0, len(qids), 50):
        data = _cached({"action": "wbgetentities", "ids": "|".join(qids[i:i + 50]),
                        "props": "claims|labels", "languages": "vi|en"}, wd.API)
        out.update(data.get("entities", {}))
    return out


def _ids(item: dict, prop: str) -> list[str]:
    vals = []
    for s in item.get("claims", {}).get(prop, []):
        v = s.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(v, dict) and v.get("id"):
            vals.append(v["id"])
    return vals


ALIAS_PROPS = ("P1477", "P742", "P1449")  # birth name, pseudonym, nickname (monolingual text)


def aliases(item: dict) -> list[str]:
    """Other names of a person (2026-11-25, "lăng Nguyễn Sinh Cung"): Wikidata labels and aliases in
    Vietnamese, plus birth name, pseudonyms and nicknames."""
    out = [item.get("labels", {}).get("vi", {}).get("value", "")]
    out += [a["value"] for a in item.get("aliases", {}).get("vi", [])]
    for prop in ALIAS_PROPS:
        for claim in item.get("claims", {}).get(prop, []):
            value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
            if isinstance(value, dict) and value.get("language") in ("vi", "mul", None):
                out.append(value.get("text", ""))
    return [a for a in dict.fromkeys(_nfc(a).strip() for a in out) if len(a.split()) >= 2]


def _label(item: dict) -> str:
    labels = item.get("labels", {})
    return (labels.get("vi") or labels.get("en") or {}).get("value", "")


def build() -> dict:
    images = records.load_images()
    names = {}
    for r in images:
        for link in r["links"]:
            names[link["entity_id"]] = link["entity_name"]
    matched = {}
    mpath = config.DATA / "external" / "wikidata" / "matches.jsonl"
    if mpath.exists():
        for line in mpath.read_text(encoding="utf-8").splitlines():
            m = json.loads(line)
            if m.get("wikipedia_vi"):
                matched[m["entity_id"]] = m
    subjects = {eid: subject_names(n) for eid, n in names.items()}

    place_titles = {}
    for eid, n in names.items():
        if eid in matched:
            place_titles[eid] = re.sub(r"_", " ", matched[eid]["wikipedia_vi"].rsplit("/wiki/", 1)[1])
            place_titles[eid] = wd.unquote(place_titles[eid])
        else:
            place_titles[eid] = _nfc(records.main_name(n))
    institutions = {eid: institution_titles(n) for eid, n in names.items()}
    pages = wp_pages(list(place_titles.values()) + [s for ss in subjects.values() for s in ss]
                     + [t for ts in institutions.values() for t in ts])

    # People: subject pages whose Wikidata item is a human; then their father chain.
    person_qids = {pages[s]["qid"] for ss in subjects.values() for s in ss if s in pages and pages[s]["qid"]}
    items = wd_items(person_qids)
    humans = {q for q, it in items.items() if HUMAN in _ids(it, "P31")}
    # Aliases: a separate small request, so the cached claims|labels answers stay valid.
    for chunk in [sorted(humans)[i:i + 50] for i in range(0, len(humans), 50)]:
        data = _cached({"action": "wbgetentities", "ids": "|".join(chunk), "props": "aliases", "languages": "vi"}, wd.API)
        for q, it in data.get("entities", {}).items():
            items[q]["aliases"] = it.get("aliases", {})
    frontier = {f for q in humans for f in _ids(items[q], "P22")}
    for _ in range(MAX_GENERATIONS):
        new = frontier - set(items)
        if not new:
            break
        items.update(wd_items(new))
        frontier = {f for q in new if q in items for f in _ids(items[q], "P22")}
    family_ids = {f for q in humans for f in _ids(items[q], "P53")}
    families = wd_items(family_ids - set(items))
    families.update({q: items[q] for q in family_ids if q in items})

    def ancestors(qid: str) -> list[dict]:
        chain, seen, cur = [], {qid}, qid
        for _ in range(MAX_GENERATIONS):
            fathers = _ids(items.get(cur, {}), "P22")
            if not fathers or fathers[0] in seen or fathers[0] not in items:
                break
            cur = fathers[0]
            seen.add(cur)
            chain.append({"qid": cur, "label": _label(items[cur])})
        return chain

    counts = collections.Counter()
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "knowledge.jsonl").open("w", encoding="utf-8") as fh:
        for eid in sorted(names):
            place = pages.get(place_titles[eid])
            # A place page found only by the entity's own main name must not be a person.
            if place and eid not in matched and place["qid"] in humans:
                place = None
            # Nor an administrative area or a travel overview ("Quy Nhơn (thành phố)", "Chợ Đồn
            # (huyện)", "Du lịch Tây Ninh"): the page is about a whole area, not this place.
            if place and _AREA_PAGE.search(place["title"]):
                place = None
                counts["area_pages_dropped"] += 1
            subs = []
            for s in subjects[eid]:
                p = pages.get(s)
                if not p or p["qid"] not in humans:
                    continue
                it = items[p["qid"]]
                subs.append({"name": s, **p, "family": [_label(families[f]) for f in _ids(it, "P53") if f in families],
                             "ancestors": ancestors(p["qid"]), "aliases": aliases(it)})
            # The first title that exists and is not the place's own page nor a person.
            inst = next((pages[t] for t in institutions[eid] if t in pages and pages[t]["qid"] not in humans
                         and (not place or pages[t]["title"] != place["title"])), None)
            if inst and place is None and eid not in matched:
                place, inst = None, inst
            if not place and not subs and not inst:
                continue
            counts["entities"] += 1
            counts["with_place_page"] += bool(place)
            counts["with_subject"] += bool(subs)
            counts["with_ancestors"] += any(s["ancestors"] for s in subs)
            counts["with_institution"] += bool(inst)
            fh.write(json.dumps({"entity_id": eid, "entity_name": names[eid], "place": place, "subjects": subs,
                                 "institutions": [inst] if inst else []}, ensure_ascii=False) + "\n")
    stats = {"entities_total": len(names), **counts,
             "subject_names_read": sum(bool(v) for v in subjects.values()), "people": len(humans)}
    (OUT / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    return stats


# ---------------------------------------------------------------- layer 1 + 2 (2026-11-23)
# Layer 1: Wikidata statements of each place and person, as graph facts (graph.build add_wiki_facts).
# Layer 2: the full text of their Wikipedia pages, cut into passages (search.passages).

ITEM_PROPS = {  # item-valued properties kept, with the Vietnamese words used in questions
    "P31": "là", "P140": "tôn giáo", "P708": "giáo phận", "P1435": "xếp hạng di tích", "P138": "đặt theo tên",
    "P84": "kiến trúc sư", "P149": "phong cách kiến trúc", "P361": "thuộc", "P547": "tưởng niệm",
    "P825": "thờ", "P417": "thánh bổn mạng", "P2348": "thời kỳ", "P793": "sự kiện", "P127": "chủ sở hữu",
    "P137": "đơn vị quản lý", "P53": "dòng họ / triều đại", "P39": "chức vụ", "P106": "nghề nghiệp",
    "P166": "giải thưởng", "P22": "cha", "P25": "mẹ", "P40": "con", "P26": "vợ / chồng",
    # added 2026-11-24 with the neighbour pass
    "P19": "nơi sinh", "P20": "nơi mất", "P119": "nơi an táng", "P607": "tham chiến", "P1344": "tham gia sự kiện",
    "P3373": "anh chị em", "P800": "tác phẩm",  # not P1038 "họ hàng": vague, pulled Lý Thái Tổ into "chồng của Dương Vân Nga"
    "P69": "học tại", "P463": "thành viên của",
    "P108": "nơi làm việc", "P135": "phong trào", "P112": "người sáng lập", "P170": "người tạo ra",
    "P88": "người đặt làm", "P737": "chịu ảnh hưởng", "P27": "quốc tịch",
}
# Neighbour pass: statements of the values themselves (one more step): "kiến trúc sư người Pháp"
# (architect -> P27), "di tích kháng chiến chống Pháp" (event -> P361 war), "phong cách Gothic"
# (Gothic Revival -> P279 Gothic), "lăng vợ vua Gia Long" stays in hop 1. Values that are types,
# jobs, titles or awards (P31, P106, P39, P166, P140, P1435) are not expanded: their neighbours
# describe the type, not the place.
NEIGHBOUR_FROM_SKIP = {"P31", "P106", "P39", "P166", "P140", "P1435", "P27", "P708", "P137", "P127"}
NEIGHBOUR_PROPS = {
    "P279": "là một loại", "P361": "thuộc", "P27": "quốc tịch", "P53": "dòng họ / triều đại",
    "P22": "cha", "P25": "mẹ", "P26": "vợ / chồng", "P40": "con",  # not P3373: 14k sibling lists, reachable via P22
    "P607": "tham chiến", "P1344": "tham gia sự kiện", "P710": "bên tham gia", "P276": "địa điểm",
    "P112": "người sáng lập", "P138": "đặt theo tên", "P84": "kiến trúc sư", "P170": "người tạo ra",
    "P135": "phong trào", "P19": "nơi sinh",
}
NEIGHBOUR_TIME = {"P585": "thời điểm", "P580": "bắt đầu", "P582": "kết thúc", "P569": "năm sinh", "P570": "năm mất",
                  "P571": "năm thành lập"}
NUMBER_PROPS = {"P2048": "chiều cao", "P2043": "chiều dài", "P2049": "chiều rộng", "P2046": "diện tích",
                "P1083": "sức chứa"}
TIME_PROPS = {"P571": "năm xây dựng / thành lập", "P1619": "năm khánh thành", "P569": "năm sinh", "P570": "năm mất"}
SKIP_SECTIONS = {"tham khảo", "chú thích", "liên kết ngoài", "xem thêm", "đọc thêm", "nguồn", "ghi chú",
                 "thư mục", "hình ảnh", "thư viện ảnh"}
PASSAGE_CHARS = 400


def _statements(item: dict, item_props=None, time_props=None) -> tuple[list[dict], dict]:
    """(item-valued statements, {pid: number or year}) of one Wikidata item; deprecated ranks skipped."""
    item_props = ITEM_PROPS if item_props is None else item_props
    time_props = TIME_PROPS if time_props is None else time_props
    facts, values = [], {}
    for pid, claims in item.get("claims", {}).items():
        for c in claims:
            if c.get("rank") == "deprecated":
                continue
            v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
            if pid in item_props and isinstance(v, dict) and v.get("id"):
                facts.append({"pid": pid, "qid": v["id"]})
            elif pid in NUMBER_PROPS and isinstance(v, dict) and "amount" in v and pid not in values:
                unit = v.get("unit", "").rsplit("/", 1)[-1]
                values[pid] = {"value": float(v["amount"]), "unit": unit}
            elif pid in time_props and isinstance(v, dict) and v.get("time") and pid not in values:
                m = re.match(r"([+-])(\d+)-", v["time"])
                if m and v.get("precision", 9) >= 7:  # century or finer
                    values[pid] = {"value": int(m.group(2)) * (-1 if m.group(1) == "-" else 1),
                                   "precision": v.get("precision")}
    return facts, values


def wp_fulltext(title: str) -> str:
    data = _cached({"action": "query", "titles": title, "prop": "extracts", "explaintext": 1,
                    "exsectionformat": "wiki", "redirects": 1}, WP_API)
    pages = data.get("query", {}).get("pages", {})
    return next((p.get("extract") or "" for p in pages.values() if "missing" not in p), "")


def passages(text: str) -> list[str]:
    """Paragraphs of a page cut to about PASSAGE_CHARS, with the section heading in front;
    reference / link sections dropped."""
    out, section, skip = [], "", False
    for line in text.splitlines():
        line = line.strip()
        h = re.match(r"^=+\s*(.*?)\s*=+$", line)
        if h:
            section, skip = h.group(1), h.group(1).lower() in SKIP_SECTIONS
            continue
        if skip or len(line) < 40:
            continue
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-ZĐÀ-Ỹ0-9\"“])", line)
        chunk = ""
        for sent in sentences:
            if chunk and len(chunk) + len(sent) > PASSAGE_CHARS:
                out.append((f"{section}: " if section else "") + chunk)
                chunk = ""
            chunk = f"{chunk} {sent}".strip()
        if chunk:
            out.append((f"{section}: " if section else "") + chunk)
    return out


def _labels(qids) -> dict[str, dict]:
    """qid -> {label, aliases (Vietnamese)}."""
    labels = {}
    qids = sorted(qids)
    for i in range(0, len(qids), 50):
        data = _cached({"action": "wbgetentities", "ids": "|".join(qids[i:i + 50]), "props": "labels|aliases",
                        "languages": "vi|en"}, wd.API)
        for q, it in data.get("entities", {}).items():
            vi = [a["value"] for a in it.get("aliases", {}).get("vi", [])]
            labels[q] = {"label": _label(it), "aliases": vi}
    return labels


def build_neighbours() -> dict:
    """Reads wiki_facts.jsonl; writes wiki_neighbours.jsonl: for every value a place or person
    holds (except types, jobs, titles, awards), that value's own statements (NEIGHBOUR_PROPS) and
    dates. graph.build adds them as wdv:<value> -HAS_FACT {hop: 2}-> wdv:<neighbour>."""
    rows = [json.loads(line) for line in (OUT / "wiki_facts.jsonl").open(encoding="utf-8")]
    hop1 = sorted({f["qid"] for r in rows for f in r["facts"] if f["pid"] not in NEIGHBOUR_FROM_SKIP})
    items = wd_items(hop1)
    stmts = {q: _statements(items.get(q, {}), NEIGHBOUR_PROPS, NEIGHBOUR_TIME) for q in hop1}
    labels = _labels({f["qid"] for facts, _ in stmts.values() for f in facts} | set(hop1))
    counts = collections.Counter()
    with (OUT / "wiki_neighbours.jsonl").open("w", encoding="utf-8") as fh:
        for q in hop1:
            facts, values = stmts[q]
            facts = [{**f, "prop": NEIGHBOUR_PROPS[f["pid"]], **labels[f["qid"]]}
                     for f in facts if labels.get(f["qid"], {}).get("label") and f["qid"] != q]
            values = {pid: {**v, "prop": NEIGHBOUR_TIME[pid]} for pid, v in values.items() if pid in NEIGHBOUR_TIME}
            if not facts and not values:
                continue
            counts["values_expanded"] += 1
            counts["statements"] += len(facts)
            counts["dates"] += len(values)
            for f in facts:
                counts[f"pid_{f['pid']}"] += 1
            fh.write(json.dumps({"qid": q, **labels.get(q, {"label": q, "aliases": []}), "facts": facts,
                                 "values": values}, ensure_ascii=False) + "\n")
    stats = {"hop1_values": len(hop1), **dict(counts)}
    (OUT / "neighbours_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    return stats


def build_facts() -> dict:
    """Reads knowledge.jsonl; writes wiki_facts.jsonl (layer 1) and passages.jsonl (layer 2)."""
    rows = [json.loads(line) for line in (OUT / "knowledge.jsonl").open(encoding="utf-8")]
    pages = {}  # qid -> page
    for k in rows:
        for p in ([k["place"]] if k.get("place") else []) + k.get("subjects", []):
            if p.get("qid"):
                pages[p["qid"]] = p
    items = wd_items(pages)
    value_qids = {f["qid"] for it in items.values() for f in _statements(it)[0]}
    labels = _labels(value_qids)
    counts = collections.Counter()
    with (OUT / "wiki_facts.jsonl").open("w", encoding="utf-8") as fh:
        for qid, page in sorted(pages.items()):
            facts, values = _statements(items.get(qid, {}))
            facts = [{**f, "prop": ITEM_PROPS[f["pid"]], **labels.get(f["qid"], {"label": f["qid"], "aliases": []})}
                     for f in facts if labels.get(f["qid"], {}).get("label")]
            values = {pid: {**v, "prop": NUMBER_PROPS.get(pid) or TIME_PROPS[pid]} for pid, v in values.items()}
            counts["items"] += 1
            counts["statements"] += len(facts)
            counts["numbers"] += len(values)
            fh.write(json.dumps({"qid": qid, "title": page["title"], "url": page.get("url", ""),
                                 "facts": facts, "values": values}, ensure_ascii=False) + "\n")
    with (OUT / "passages.jsonl").open("w", encoding="utf-8") as fh:
        for qid, page in sorted(pages.items()):
            for n, text in enumerate(passages(wp_fulltext(page["title"]))):
                counts["passages"] += 1
                fh.write(json.dumps({"qid": qid, "title": page["title"], "url": page.get("url", ""), "n": n,
                                     "text": text}, ensure_ascii=False) + "\n")
    stats = dict(counts)
    (OUT / "facts_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    return stats


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False))
    print(json.dumps(build_facts(), ensure_ascii=False))
    print(json.dumps(build_neighbours(), ensure_ascii=False))
    sys.exit(0)
