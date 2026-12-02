"""Part 2 of knowledge.py (split under 300 lines, 30/11); import from knowledge, not from here."""
from __future__ import annotations

from . import wikidata as wd
from .. import config
from .. import records
import collections
import json
import re
from .knowledge_p1 import HUMAN, MAX_GENERATIONS, OUT, WP_API, _AREA_PAGE, _cached, _ids, _label, _nfc, aliases, institution_titles, subject_names, wd_items, wp_pages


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
