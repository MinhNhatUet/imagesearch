"""Part 2 of group_a.py (split under 300 lines, 30/11); import from group_a, not from here."""
from __future__ import annotations

from .. import config
from .. import records
from ..search.entities import fold
import collections
import json
import re
from .group_a_p1 import ANSWERS, CHILD, GROUP, GUESS, PARISHES, PROVINCE_CHURCH, STATUE, _wiki_worship, church_answers, church_nodes, core_name, label_info, worshipped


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
