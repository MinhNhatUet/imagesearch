"""Group A (religion and worship) on top of the admin graph (user's choices, 2026-11-27, sample page
docs/graph_mau_nhom_A.html).

  entity -INSTANCE_OF-> loai -SUBCLASS_OF-> nhom
  entity -THUOC_TON_GIAO-> he_phai -PART_OF-> ton_giao      (entity -> ton_giao when there is no sect)
  entity -PART_OF-> giao_xu -PART_OF-> giao_phan; giao_tinh -PART_OF-> Công giáo
  entity -THO-> nguoi          only a name that says so ("thờ X", "Đền thờ X") or Wikidata / Wikipedia
  entity -SAME_PLACE-> nha_tho <-PART_OF- hạng mục con      "nhà thờ / đền thánh / giáo xứ ABC" is one
                                                            "Nhà thờ ABC" (same commune or parish)
  other hạng mục con -PART_OF-> its temple                  only when exactly one record fits
  entity -SAME_PLACE-> place_group                          other groups the user approved

Parish chains come from entity_giao_xu.csv at the project root, not from the old answers. Everything uncertain is only a
suggestion (see `review`) until it is in db/attributes/manual/group_a_answers.json:
  {"religion": {id: [religion, sect]}, "church": {id: {"parish","diocese"}},
   "part_of": {child_id: parent_id}, "same_place": [[id, id, ...]]}
("church" there, if present, replaces the CSV.)
"""
from __future__ import annotations

import collections
import csv
import json
import re

from .. import config, records
from ..search.entities import CAP_WORD, fold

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


def add(nodes: dict, edges: list[dict], labels: dict[str, str], wiki: dict | None = None,
        answers: dict | None = None) -> tuple[dict, dict]:
    """labels: entity id -> leaf_label. Returns (stats, review suggestions)."""
    if answers is None:
        answers = json.loads(ANSWERS.read_text(encoding="utf-8")) if ANSWERS.exists() else {}
        answers.setdefault("church", church_answers(PARISHES))  # "church" in the file replaces the CSV
    ids = {e: i for e, lab in labels.items() if "entity:" + e in nodes and (i := label_info(lab))}
    wiki = _wiki_worship(set(ids)) if wiki is None else wiki
    stats, seen = collections.Counter(), set()

    def node(nid: str, kind: str, label: str) -> str:
        nodes.setdefault(nid, {"id": nid, "kind": kind, "label": label, "tenant_id": config.DEFAULT_TENANT})
        return nid

    def edge(src: str, pred: str, dst: str, source: str, text: str) -> None:
        if src != dst and (src, pred, dst) not in seen:
            seen.add((src, pred, dst))
            edges.append({"src": src, "predicate": pred, "dst": dst, "tenant_id": config.DEFAULT_TENANT,
                          "evidence_source": source, "evidence_text": text})
            stats[pred] += 1

    def religion(name: str) -> str:
        return node("religion:" + fold(name), "ton_giao", name)

    where = collections.defaultdict(set)
    for e in edges:
        if e["predicate"] == "LOCATED_IN":
            where[e["src"].split(":", 1)[1]].add(e["dst"])
    up = {e["src"]: e["dst"] for e in edges if e["predicate"] == "PART_OF" and e["src"] in nodes}

    def chain(unit: str):
        while unit in nodes:
            yield unit
            unit = up.get(unit)
    review = {"religion": [], "part_of": [], "same_place": [], "worship": [], "church": []}
    people = {}  # folded name -> node id, so a name and its Wikidata record are one person
    group = node("group:ton giao", "nhom", GROUP)
    for eid, (kind, rel, sect) in sorted(ids.items()):
        ent = "entity:" + eid
        name = nodes[ent]["label"]
        kid = node("type:" + fold(kind), "loai", kind)
        edge(ent, "INSTANCE_OF", kid, "leaf_label", labels[eid])
        edge(kid, "SUBCLASS_OF", group, "leaf_label", kind)
        source, given = "leaf_label", answers.get("religion", {}).get(eid)
        if not rel and kind == "Tượng tôn giáo":  # the user's rule for statues
            rel = next((r for p, r in STATUE if re.search(p, name.lower())), "")
            source = "name_rule" if rel else source
        if not rel and "tổ đình" in name.lower():  # user's rule
            rel, source = "Phật giáo", "name_rule"
        if given:
            rel, sect, source = given[0], given[1], "user"
        if rel:
            top = religion(rel)
            if sect:
                sid = node(f"sect:{fold(rel)}|{fold(sect)}", "he_phai", sect)
                edge(sid, "PART_OF", top, source, labels[eid])
                top = sid
            edge(ent, "THUOC_TON_GIAO", top, source, labels[eid])
        else:
            guess = next((g for p, g in GUESS if re.search(p, name.lower())), "")
            review["religion"].append({"id": eid, "name": name, "type": kind, "guess": guess})
        if rel == "Công giáo" and labels[eid].startswith("Nhà thờ Công giáo"):
            review["church"].append({"id": eid, "name": name})
            if PROVINCE_CHURCH in labels[eid]:
                gt = node("church_province:" + fold(PROVINCE_CHURCH), "giao_tinh", PROVINCE_CHURCH)
                edge(gt, "PART_OF", religion(rel), "leaf_label", labels[eid])
        c = answers.get("church", {}).get(eid)
        if c:
            parent = ent
            for key, level in (("parish", "giao_xu"), ("diocese", "giao_phan")):  # no deanery (user, 27/11)
                if c.get(key):
                    n = node(f"{level}:{fold(c[key])}|{fold(c.get('diocese', ''))}", level, c[key])
                    edge(parent, "PART_OF", n, "user", c[key])
                    parent = n
            if parent != ent and c.get("diocese") and PROVINCE_CHURCH in labels[eid]:
                edge(parent, "PART_OF", node("church_province:" + fold(PROVINCE_CHURCH), "giao_tinh", PROVINCE_CHURCH),
                     "leaf_label", labels[eid])
        wrong = answers.get("worship", {}).get(eid) == "wrong"
        found = [] if wrong else sorted(wiki.get(eid, ()))
        for who, qid, url in found:
            pid = node("person:" + qid, "nguoi", who)
            people[fold(who)] = pid
            edge(ent, "THO", pid, "wikidata", url)
    for eid in sorted(ids):
        if labels[eid].startswith("Tháp Chăm"):  # relics: "Đền thờ Po Nagar" names the monument (user)
            continue
        units = [u for unit in where[eid] for u in chain(unit)]
        who = worshipped(nodes["entity:" + eid]["label"], tuple(nodes[u]["label"] for u in units))
        if who and answers.get("worship", {}).get(eid) != "wrong":
            pid = people.get(fold(who)) or node("person:" + fold(who), "nguoi", who)
            edge("entity:" + eid, "THO", pid, "entity_name", nodes["entity:" + eid]["label"])
            if eid not in answers.get("worship", {}):
                review["worship"].append({"id": eid, "name": nodes["entity:" + eid]["label"], "who": who})

    names = {e: nodes["entity:" + e]["label"] for e in ids}
    children = {e for e, n in names.items() if CHILD.match(n)}
    parts = church_nodes(sorted(ids), children, names, labels, where, answers.get("church", {}), nodes, node, edge)
    for eid in sorted(children - parts):
        rest = core_name(CHILD.sub("", names[eid]))
        fits = [p for p in sorted(ids) if p not in children and rest and core_name(names[p]) == rest]
        near = [p for p in fits if where[p] & where[eid]]
        parent = answers.get("part_of", {}).get(eid) or (near[0] if len(near) == 1 else None)
        source = "user" if eid in answers.get("part_of", {}) else "entity_name"
        if parent and "entity:" + parent in nodes:
            edge("entity:" + eid, "PART_OF", "entity:" + parent, source, names[eid])
        else:
            nearby = [p for p in sorted(ids) if p not in children and where[p] & where[eid]]
            review["part_of"].append({"id": eid, "name": names[eid],
                                      "candidates": [{"id": p, "name": names[p]} for p in (near or fits or nearby)]})
    same = collections.defaultdict(list)
    grouped = {e["src"].split(":", 1)[1] for e in edges if e["predicate"] == "SAME_PLACE"}
    for eid in sorted(set(ids) - children - grouped):
        for unit in where[eid]:
            same[(unit, core_name(names[eid]))].append(eid)
    shown = set()
    for (unit, core), members in sorted(same.items()):
        if any(set(members) <= set(g) for g in answers.get("same_place", [])):
            continue  # already answered
        if len(members) > 1 and core and tuple(members) not in shown:
            shown.add(tuple(members))
            review["same_place"].append({"unit": nodes[unit]["label"], "members": [{"id": m, "name": names[m]} for m in members]})
    for members in answers.get("same_place", []):
        live = [m for m in members if "entity:" + m in nodes]
        if len(live) > 1:
            gid = node("same_place:" + live[0], "place_group", records.main_name(nodes["entity:" + live[0]]["label"]))
            for m in live:
                edge("entity:" + m, "SAME_PLACE", gid, "user", gid)
    stats["entities"] = len(ids)
    return dict(stats), review
