"""Part 1 of group_a.py (split under 300 lines, 30/11); import from group_a, not from here."""
from __future__ import annotations

from .. import config
from .. import records
from ..search.entities import CAP_WORD
from ..search.entities import fold
import collections
import csv
import json
import re


ANSWERS = config.DATA / "attributes" / "manual" / "group_a_answers.json"


KNOWLEDGE = config.DATA / "external" / "wiki" / "knowledge.jsonl"


WIKI_FACTS = config.DATA / "external" / "wiki" / "wiki_facts.jsonl"


PARISHES = config.INPUTS / "entity_giao_xu.csv"


GROUP = "Tôn giáo, thờ tự"


PROVINCE_CHURCH = "Giáo tỉnh Hà Nội"


# leaf_label prefix -> (short type, religion, sect). "*": the sect is the label's own part after "—".
LABELS = (
    ("Nhà thờ Công giáo", "Nhà thờ", "Công giáo", ""), ("Chùa Bắc Tông", "Chùa", "Phật giáo", "Bắc tông"),
    ("Chùa Khmer", "Chùa Khmer", "Phật giáo", "Nam tông Khmer"), ("Tịnh xá", "Tịnh xá", "Phật giáo", "Khất sĩ"),
    ("Tháp mộ", "Tháp mộ cao tăng", "Phật giáo", ""), ("Tịnh thất", "Cơ sở thờ tự nhỏ", "", ""),
    ("Cơ sở thờ tự Phật giáo Hòa Hảo", "Cơ sở thờ tự", "Phật giáo Hòa Hảo", ""),
    ("Cơ sở thờ tự Bửu Sơn", "Cơ sở thờ tự", "Bửu Sơn Kỳ Hương, Tứ Ân Hiếu Nghĩa", ""),
    ("Nhà thờ Tin Lành", "Nhà thờ", "Tin Lành", ""), ("Thánh đường Hồi giáo", "Thánh đường", "Hồi giáo", ""),
    ("Thánh thất", "Thánh thất", "Cao Đài", "*"), ("Phủ & điện", "Phủ, điện", "Tín ngưỡng thờ Mẫu", ""),
    ("Quán & cung", "Đạo quán", "Đạo giáo", ""), ("Văn miếu", "Văn miếu", "Nho giáo", ""),
    ("Tháp Chăm", "Tháp Chăm", "Bà La Môn", ""), ("Từ đường", "Từ đường", "Thờ tổ tiên", ""),
    ("Đền thờ", "Đền", "Tín ngưỡng dân gian", ""), ("Hội quán", "Hội quán người Hoa", "Tín ngưỡng người Hoa", ""),
    ("Tượng & phù điêu nhân vật tôn giáo", "Tượng tôn giáo", "", ""),
)


# Suggestions for names whose label gives no religion; the user approves them.
GUESS = ((r"phật|quan âm|quan thế âm|di lặc|bồ tát|thích ca|a di đà|\bchùa\b|tịnh thất|thiền", "Phật giáo"),
         (r"đức mẹ|chúa giê|chúa kitô|thánh giuse|nhà thờ", "Công giáo"),
         (r"thiên hậu|quan công|quan đế|quan thánh", "Tín ngưỡng dân gian"),
         (r"\bmẫu\b", "Tín ngưỡng thờ Mẫu"), (r"cao đài", "Cao Đài"), (r"ngọc hoàng|tam thanh", "Đạo giáo"))


STATUE = ((r"phật|quan âm|quán thế âm|bồ tát|di lặc", "Phật giáo"), (r"đức mẹ", "Công giáo"))


CHURCH_WORDS = re.compile(r"^(?:(?:nhà thờ|đền thánh|giáo xứ|tiểu vương cung thánh đường|vương cung thánh đường)\s+)+", re.I)


CHILD = re.compile(r"^(?:Gian cung thánh|Cung thánh|Tháp chuông|Khuôn viên|Nội thất|Mặt tiền|Hang đá|Tiền đường|Tam quan|Cổng)\s+(?:của\s+)?", re.I)


_NAME = rf"({CAP_WORD}(?:\s+{CAP_WORD})+)"


_TITLE = r"(?:(?:Đức|Quản cơ|Tiến sĩ|Danh tướng|Danh nhân|Vua|Tổ nghề|Tổ|Trạng nguyên|Thánh)\s+)*"


WORSHIP = re.compile(r"(?<![Nn]hà )(?:\b[Tt]hờ|\bĐền thờ)\s+" + _TITLE + _NAME)


def church_answers(path) -> dict[str, dict]:
    """entity_giao_xu.csv (the user's file): "-" or empty means there is no such level."""
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return {r["entity_id"]: {key: "" if (v := r[col].strip()) == "-" else v for key, col in
                                 (("parish", "giao_xu"), ("diocese", "giao_phan"))}
                for r in csv.DictReader(fh)}


def label_info(leaf: str) -> tuple[str, str, str] | None:
    for prefix, kind, religion, sect in LABELS:
        if leaf.startswith(prefix):
            if sect == "*":
                sect = leaf.split(" — ", 1)[1].split(" (")[0] if " — " in leaf else ""
            return kind, religion, sect
    return None


def worshipped(name: str, places: tuple[str, ...] = ()) -> str | None:
    """"... - thờ Quản cơ Trần Văn Thành" -> "Trần Văn Thành"; None when the name does not say."""
    m = WORSHIP.search(name)
    if not m:
        return None
    who = m.group(1)
    for place in places:  # "Đền thờ Lê Đại Hành Hoa Lư": the temple's own district is not part of the name
        if who.endswith(" " + place) and len(who[:-len(place) - 1].split()) >= 2:
            who = who[:-len(place) - 1]
    return who


def core_name(name: str) -> str:
    text = fold(records.main_name(name.split(" - ")[0]))
    return re.sub(r"^(?:(?:nha tho|den thanh|den tho|den|chua|tu duong|giao xu|vuong cung thanh duong|thanh that) )+", "", text)


def church_name(name: str, provinces: set[str]) -> str:
    """"Nhà thờ Đền Thánh Phú Nhai (Bùi Chu)", "Giáo xứ Phú Nhai" -> "Phú Nhai": the ABC of "nhà thờ ABC"."""
    abc = CHURCH_WORDS.sub("", records.main_name(re.split(r"\s+[-–/]\s+", name)[0]))
    abc = re.sub(r"\s+cũ$", "", abc).strip()
    for p in provinces:  # a trailing province is not part of the name, except in "Lớn Hà Nội"
        short = abc[:-len(p) - 1] if abc.endswith(" " + p) else ""
        if short and fold(short) not in ("lon", "chinh toa"):
            return short
    return abc


def church_nodes(ids, children, names, labels, where, chains, nodes, node, edge) -> set[str]:
    """One node "Nhà thờ ABC" for the records called nhà thờ / đền thánh / giáo xứ ABC in one commune or
    parish (entity -SAME_PLACE->), and every part of a church -PART_OF-> it; made from the parish's name
    when no record of the church exists. Returns the parts linked."""
    provinces = {n["label"] for n in nodes.values() if n["kind"] == "tinh"}
    parish = {e: (c["parish"], c.get("diocese", "")) for e, c in chains.items() if c.get("parish")}
    catholic = {e for e in ids if labels[e].startswith("Nhà thờ Công giáo")}
    groups = []
    for eid in sorted(catholic - children):
        if not CHURCH_WORDS.match(names[eid]):
            continue
        abc = church_name(names[eid], provinces)
        new = {"abc": {abc}, "core": fold(abc), "members": [eid], "units": set(where[eid]),
               "parishes": {parish[eid]} if eid in parish else set()}
        for g in [g for g in groups if g["core"] == new["core"]
                  and (g["units"] & new["units"] or g["parishes"] & new["parishes"])]:
            groups.remove(g)
            for key in ("abc", "units", "parishes"):
                new[key] |= g[key]
            new["members"] += g["members"]
        groups.append(new)
    linked = set()
    for eid in sorted(catholic & children):
        rest, mine = fold(CHURCH_WORDS.sub("", CHILD.sub("", names[eid]))), parish.get(eid)
        near = [g for g in groups if mine in g["parishes"] or g["units"] & where[eid]]
        own = church_name(mine[0], provinces) if mine else ""
        fits = [g for g in near if rest == g["core"] or rest.startswith(g["core"] + " ")] or \
               [g for g in near if own and g["core"] == fold(own)]
        if fits:
            g = max(fits, key=lambda g: (len(g["core"]), len(g["members"])))
        elif own:
            g = {"abc": {own}, "core": fold(own), "members": [], "units": set(where[eid]), "parishes": {mine}}
            groups.append(g)
        else:
            continue
        g.setdefault("parts", []).append(eid)
        linked.add(eid)
    for g in groups:
        if len(g["members"]) < 2 and not g.get("parts"):
            continue
        label = "Nhà thờ " + min(g["abc"], key=lambda a: (len(a), a))
        gid = node("church:" + g["core"] + "|" + min(g["members"] or g["parts"]), "nha_tho", label)
        for m in g["members"]:
            edge("entity:" + m, "SAME_PLACE", gid, "church_name", names[m])
        for m in g.get("parts", []):
            edge("entity:" + m, "PART_OF", gid, "church_name", names[m])
    return linked


def _wiki_worship(ids: set[str]) -> dict[str, set[tuple[str, str, str]]]:
    """entity -> {(name, qid, url)}: Wikipedia subjects and Wikidata "dedicated to" (P825)."""
    out, place = collections.defaultdict(set), collections.defaultdict(set)
    if KNOWLEDGE.exists():
        for line in KNOWLEDGE.read_text(encoding="utf-8").splitlines():
            k = json.loads(line)
            if k["entity_id"] not in ids:
                continue
            for s in k["subjects"]:
                out[k["entity_id"]].add((s["title"], s["qid"], s["url"]))
            if k.get("place") and k["place"].get("qid"):
                place[k["place"]["qid"]].add(k["entity_id"])
    if WIKI_FACTS.exists():
        for line in WIKI_FACTS.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            for f in row["facts"] if row["qid"] in place else []:
                if f["pid"] == "P825":
                    for eid in place[row["qid"]]:
                        out[eid].add((f["label"], f["qid"], f"https://www.wikidata.org/wiki/{row['qid']}#P825"))
    return out
