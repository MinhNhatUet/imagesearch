"""Relation test set: multi-hop questions over graph relations that had no query form before
25/11 (BUILT_BY, YEAR_BUILT, PART_OF, ADDRESS), worded by a model that never saw the parser.

  prepare  picks fact groups from the graph (an anchor and the entities it reaches, each with
           approved images) and writes db/eval/relation/groups.json, the input for the writer.
  build    reads the writer's answer (db/eval/relation/queries.json: per group a query and the
           entity names it asks for) and writes db/eval/testset_relation_v1.jsonl.

The queries were written by Gemini 4 Argon (medium) through Antigravity CLI on 2026-11-25, on the
user's request, from the group facts alone: the wording is the model's, the answer set is the
graph's (narrowed to the entities the model says its query asks for, e.g. after a type word).

  extend   appends school / farm groups the same-place filter dropped (user rule, 25/11).

Run:  PYTHONPATH=be/src python3 -m imgsearch.eval.build_relation_testset prepare|extend|build
"""
from __future__ import annotations

import collections
import json
import random
import re
import sys

from .. import config
from ..search.entities import fold

DIR = config.DATA / "eval" / "relation"
OUT = config.DATA / "eval" / "testset_relation_v1.jsonl"
PER_PREDICATE = 20
MAX_ENTITIES = 30


def _images_by_entity() -> tuple[dict[str, set[str]], dict[str, dict]]:
    imgs, ents = collections.defaultdict(set), {}
    for line in (config.CURRENT / "images.jsonl").open(encoding="utf-8"):
        rec = json.loads(line)
        for link in rec.get("links") or []:
            imgs[link["entity_id"]].add(rec["image_id"])
    for line in (config.CURRENT / "entities.jsonl").open(encoding="utf-8"):
        e = json.loads(line)
        ents[e["entity_id"]] = e
    return imgs, ents


def _year_groups(nodes: dict, has_img) -> dict[str, tuple[str, list[str]]]:
    years = {nid.split(":", 1)[1]: n["year_built"] for nid, n in nodes.items()
             if nid.startswith("entity:") and isinstance(n.get("year_built"), int) and has_img(nid.split(":", 1)[1])}
    out = {}
    for label, test in [("xây trước năm 1900", lambda y: y < 1900), ("xây từ 1900 đến 1945", lambda y: 1900 <= y <= 1945),
                        ("xây trong thập niên 1990", lambda y: 1990 <= y <= 1999), ("xây sau năm 2015", lambda y: y > 2015)]:
        es = sorted(e for e, y in years.items() if test(y))
        if 2 <= len(es) <= MAX_ENTITIES:  # a larger set cannot be shown whole to the writer
            out[label] = (label, es)
    by_year = collections.defaultdict(list)
    for e, y in years.items():
        by_year[y].append(e)
    for y in sorted((y for y, es in by_year.items() if 2 <= len(es) <= MAX_ENTITIES), key=lambda y: -len(by_year[y]))[:8]:
        out[f"xây năm {y}"] = (f"xây năm {y}", sorted(by_year[y]))
    return out


def prepare(seed: int = 25) -> dict:
    imgs, ents = _images_by_entity()
    nodes = {json.loads(l)["id"]: json.loads(l) for l in (config.DATA / "graph" / "nodes.jsonl").open(encoding="utf-8")}
    has_img = lambda eid: eid in ents and bool(imgs.get(eid))  # noqa: E731
    by = collections.defaultdict(lambda: collections.defaultdict(set))
    edges = [json.loads(line) for line in (config.DATA / "graph" / "edges.jsonl").open(encoding="utf-8")]
    place_of = {e["src"].split(":", 1)[1]: e["dst"] for e in edges if e.get("predicate") == "SAME_PLACE"}
    places = lambda es: len({place_of.get(x, x) for x in es})  # noqa: E731  records of one place count once
    for e in edges:
        p = e.get("predicate")
        if p in ("BUILT_BY", "PART_OF", "ADDRESS") and e["src"].startswith("entity:"):
            eid = e["src"].split(":", 1)[1]
            if has_img(eid):
                by[p][e["dst"]].add(eid)
    rng = random.Random(seed)
    groups = []
    for p, anchors in by.items():
        ok = [a for a, es in anchors.items() if places(es) >= 2 and len(es) <= MAX_ENTITIES]
        for a in rng.sample(sorted(ok), min(PER_PREDICATE, len(ok))):
            groups.append({"predicate": p, "anchor": nodes.get(a, {}).get("label", a), "anchor_id": a, "entity_ids": sorted(anchors[a])})
    years = _year_groups(nodes, has_img)
    for key in rng.sample(sorted(years), min(PER_PREDICATE, len(years))):
        label, es = years[key]
        groups.append({"predicate": "YEAR_BUILT", "anchor": label, "anchor_id": key, "entity_ids": es})
    for i, g in enumerate(groups):
        g["group"] = f"g{i:02d}"
        g["entities"] = [{"name": ents[e]["entity_name"], "kind": ents[e].get("leaf_label", "")[:80],
                          **({"year_built": nodes[f"entity:{e}"]["year_built"]} if g["predicate"] == "YEAR_BUILT" else {})}
                         for e in g["entity_ids"]]
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "groups.json").write_text(json.dumps(groups, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"groups": len(groups), "by_predicate": dict(collections.Counter(g["predicate"] for g in groups))}


SCHOOL_FARM = re.compile(r"\b(mam non|nha tre|truong (hoc|tieu hoc|thcs|thpt|dai hoc|quoc te)|trang trai|nong trai|farm)\b")


def extend_schools_farms() -> dict:
    """Append groups whose records the same-place filter dropped but that are schools or farms:
    the user (2026-11-25) keeps those (several records of one school or farm are still worth a
    query), while "several records of one single place" groups stay out."""
    imgs, ents = _images_by_entity()
    nodes = {json.loads(l)["id"]: json.loads(l) for l in (config.DATA / "graph" / "nodes.jsonl").open(encoding="utf-8")}
    groups = json.loads((DIR / "groups.json").read_text(encoding="utf-8"))
    seen = {frozenset(g["entity_ids"]) for g in groups}
    by = collections.defaultdict(set)
    for line in (config.DATA / "graph" / "edges.jsonl").open(encoding="utf-8"):
        e = json.loads(line)
        if e.get("predicate") in ("BUILT_BY", "PART_OF", "ADDRESS") and e["src"].startswith("entity:"):
            eid = e["src"].split(":", 1)[1]
            if eid in ents and imgs.get(eid):
                by[(e["predicate"], e["dst"])].add(eid)
    added = 0
    for (p, a), es in sorted(by.items(), key=lambda kv: -len(nodes.get(kv[0][1], {}).get("label", ""))):
        key = frozenset(es)
        if len(es) < 2 or len(es) > MAX_ENTITIES or key in seen:
            continue
        if not all(SCHOOL_FARM.search(fold(ents[x]["entity_name"])) for x in es):
            continue
        seen.add(key)
        g = {"predicate": p, "anchor": nodes.get(a, {}).get("label", a), "anchor_id": a, "entity_ids": sorted(es),
             "group": f"g{len(groups):02d}", "school_or_farm": True}
        g["entities"] = [{"name": ents[x]["entity_name"], "kind": ents[x].get("leaf_label", "")[:80]} for x in g["entity_ids"]]
        groups.append(g)
        added += 1
    (DIR / "groups.json").write_text(json.dumps(groups, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"added": added, "groups": len(groups)}


def build() -> dict:
    imgs, _ = _images_by_entity()
    groups = {g["group"]: g for g in json.loads((DIR / "groups.json").read_text(encoding="utf-8"))}
    answers = json.loads((DIR / "queries.json").read_text(encoding="utf-8"))
    tests, skipped = [], []
    for a in answers:
        g = groups.get(a.get("group"))
        if g is None:
            skipped.append(a)
            continue
        by_name = {e["name"]: eid for e, eid in zip(g["entities"], g["entity_ids"])}
        chosen = [by_name[n] for n in a.get("entities", []) if n in by_name] or g["entity_ids"]
        rel = sorted({i for eid in chosen for i in imgs.get(eid, ())})
        tests.append({"qid": f"relation-{g['predicate'].lower()}-{g['group']}", "type": "multihop",
                      "subtype": g["predicate"].lower(), "query": a["query"], "relevant": rel,
                      "relevant_entity_ids": chosen, "anchor": g["anchor"], "writer": "gemini-4-argon-medium"})
    OUT.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tests), encoding="utf-8")
    return {"tests": len(tests), "skipped": skipped, "by_subtype": dict(collections.Counter(t["subtype"] for t in tests))}


if __name__ == "__main__":
    print(json.dumps({"prepare": prepare, "extend": extend_schools_farms, "build": build}[sys.argv[1]](), ensure_ascii=False, indent=1))
