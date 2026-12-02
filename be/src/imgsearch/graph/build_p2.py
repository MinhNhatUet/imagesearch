"""Part 2 of build.py (split under 300 lines, 30/11); import from build, not from here."""
from __future__ import annotations

from .. import config
from .. import records
import collections
import json
from .build_p1 import WIKI_NUMBER_PROPS, WIKI_YEAR_PROPS


def add_wiki_facts(entities, nodes, node, edge, edges) -> dict:
    """Layer 1 of the knowledge plan, from db/external/wiki/wiki_facts.jsonl (external.knowledge):
    holder -HAS_FACT {pid, prop}-> value, where holder is the entity (its own Wikipedia page) or the
    person it is for (person:<qid>), and value a Wikidata item (label + Vietnamese aliases).
    "instance of" (P31) is left out: types come from the data. Years and sizes go on the entity
    node (year_built, height_m ...) with their source; an entity without a Wikidata year takes the
    year from its articles (YEAR_BUILT, the one most articles give), marked year_built_source=article."""
    wiki = config.DATA / "external" / "wiki"
    counts = collections.Counter()
    if not (wiki / "wiki_facts.jsonl").exists():
        return {}
    place_of, person_of = collections.defaultdict(set), {}
    for line in (wiki / "knowledge.jsonl").open(encoding="utf-8"):
        k = json.loads(line)
        if k["entity_id"] not in entities:
            continue
        if k.get("place") and k["place"].get("qid"):
            place_of[k["place"]["qid"]].add("entity:" + k["entity_id"])
        for sub in k["subjects"]:
            person_of[sub["qid"]] = "person:" + sub["qid"]
    for line in (wiki / "wiki_facts.jsonl").open(encoding="utf-8"):
        row = json.loads(line)
        holders = sorted(place_of.get(row["qid"], set())) + ([person_of[row["qid"]]] if row["qid"] in person_of else [])
        for holder in holders:
            if holder not in nodes:
                continue
            for f in row["facts"]:
                if f["pid"] == "P31":
                    continue
                dst = node("wdv:" + f["qid"], "value", f["label"])
                if f.get("aliases"):
                    nodes[dst]["aliases"] = f["aliases"]
                edge(holder, "HAS_FACT", dst, "wikidata", f"https://www.wikidata.org/wiki/{row['qid']}#{f['pid']} | {row['title']}",
                     pid=f["pid"], prop=f["prop"])
                counts["HAS_FACT"] += 1
            for pid, v in row["values"].items():
                if pid in WIKI_YEAR_PROPS and "year_built" not in nodes[holder]:
                    nodes[holder].update(year_built=int(v["value"]), year_built_source=f"wikidata {pid} {row['title']}")
                    counts["year_wikidata"] += 1
                elif pid in WIKI_NUMBER_PROPS:
                    nodes[holder][WIKI_NUMBER_PROPS[pid]] = v["value"]
                    counts[WIKI_NUMBER_PROPS[pid]] += 1
    # Neighbours (external.knowledge build_neighbours): the values' own statements, one more step.
    # Only from value nodes already in the graph; the neighbour values get nodes of their own.
    if (wiki / "wiki_neighbours.jsonl").exists():
        for line in (wiki / "wiki_neighbours.jsonl").open(encoding="utf-8"):
            row = json.loads(line)
            src = "wdv:" + row["qid"]
            if src not in nodes:
                continue
            for f in row["facts"]:
                dst = node("wdv:" + f["qid"], "value", f["label"])
                if f.get("aliases") and not nodes[dst].get("aliases"):
                    nodes[dst]["aliases"] = f["aliases"]
                edge(src, "HAS_FACT", dst, "wikidata", f"https://www.wikidata.org/wiki/{row['qid']}#{f['pid']} | {row['label']}",
                     pid=f["pid"], prop=f["prop"], hop=2)
                counts["HAS_FACT_hop2"] += 1
            for pid, v in row["values"].items():
                nodes[src][{"P569": "year_born", "P570": "year_died"}.get(pid, "year")] = int(v["value"])
    best: dict[str, dict] = {}
    for e in edges:
        if e["predicate"] == "YEAR_BUILT" and e["evidence_source"] == "article":
            if e["src"] not in best or e.get("n_articles", 1) > best[e["src"]].get("n_articles", 1):
                best[e["src"]] = e
    for src, e in best.items():
        if src in nodes and "year_built" not in nodes[src]:
            try:
                year = int(nodes[e["dst"]]["label"])
            except (KeyError, ValueError):
                continue
            nodes[src].update(year_built=year, year_built_source=f"article {e.get('evidence_url', '')}")
            counts["year_article"] += 1
    return dict(counts)


SHARED_PREDICATES = ("LOCATED_IN", "MEMBER_OF", "SUPERLATIVE", "COMMEMORATES")


def share_within_places(entities, nodes, node, edge, edges) -> dict:
    """Records that are one place (db/attributes: place_confidence "confirmed" by the user or
    "same") share their LOCATED_IN, MEMBER_OF and SUPERLATIVE edges: "Đền Thánh Phú Nhai" gets the
    "Nam Định" and "Bùi Chu" its sibling names carry. Article edges are not shared (unchecked).
    LOCATED_IN / MEMBER_OF are shared only when the group agrees on a single target and only to
    members without one. Every member also gets SAME_PLACE -> place group, so "cùng tỉnh với X"
    can leave X's other records out. Evidence names the sibling the edge came from."""
    path = config.DATA / "attributes" / "entities.jsonl"
    if not path.exists():
        return {}
    groups = collections.defaultdict(list)
    for line in path.read_text(encoding="utf-8").splitlines():
        a = json.loads(line)
        if a["entity_id"] in entities and a.get("place_confidence") in ("confirmed", "same"):
            groups[a["place_id"]].append(a["entity_id"])
    out = collections.defaultdict(lambda: collections.defaultdict(list))  # entity -> pred -> edges
    for e in edges:
        if e["predicate"] in SHARED_PREDICATES and e["evidence_source"] != "article" and e["src"].startswith("entity:"):
            out[e["src"]][e["predicate"]].append(e)
    counts = collections.Counter()
    for pid, members in groups.items():
        if len(members) < 2:
            continue
        # Readable label (was the accent-free id, "chua kos thum"): the main name most records of the place use.
        names = collections.Counter(records.main_name(entities[m][0]) for m in members if m in entities)
        label = min(names, key=lambda n: (-names[n], len(n))) if names else pid.split(":", 1)[1]
        gnode = node("same_place:" + pid.split(":", 1)[1], "place_group", label)
        ids = ["entity:" + m for m in members]
        for m in ids:
            edge(m, "SAME_PLACE", gnode, "attributes.place_id", pid)
        for pred in SHARED_PREDICATES:
            found = [e for m in ids for e in out[m][pred]]
            targets = {e["dst"] for e in found}
            if not targets or (pred != "SUPERLATIVE" and len(targets) > 1):
                counts[f"{pred}_conflict" if targets else "none"] += 1
                continue
            for m in ids:
                have = {e["dst"] for e in out[m][pred]}
                if pred != "SUPERLATIVE" and have:
                    continue
                for e in found:
                    if e["dst"] not in have and e["src"] != m:
                        edge(m, pred, e["dst"], "same_place+" + e["evidence_source"],
                             f"{entities[e['src'].split(':', 1)[1]][0]} | {e['evidence_text']}", **(
                                 {"scope": e["scope"]} if "scope" in e else {}))
                        have.add(e["dst"])
                        counts[pred] += 1
    return dict(counts)
