"""Build test sets v0 (single intent) and v1 (v0 + visual + single-with-"và" + multi-intent).

Two query types, both with relevance known by construction:

  entity  query = an entity's main name (every third one typed without accents);
          relevant = all approved images of entities sharing that main name.
  aspect  hand-written "entity + aspect" queries from handset_v0.json;
          relevant = the listed images of that entity.

Limits: relevance outside the named entity is assumed to be zero, and aspect
labels were judged from captions. Treat the numbers as a first baseline.

v1 adds, from handset_v1.json and by construction:

  visual     known-item queries written while looking at the image (no names)
  single_va  one request containing "và"; checks that intent splitting does no harm
  multi      two v0/visual queries from different groups joined by "và" or "hoặc";
             relevant = union of both; per-intent lists kept for coverage

v2 = v1 + multi-hop queries generated from real graph paths (db/graph, built by
imgsearch.graph.build):

  same diocese   "nhà thờ cùng giáo phận với <church>"   relevant = other churches of that diocese
  same chain     "cửa hàng cùng chuỗi với <store>"       relevant = other stores of that brand
  in place       "<type> ở <province>"                   relevant = entities of that type located there
  same province  "<type> cùng tỉnh với <entity>"         relevant = same type, same province, anchor excluded

Caveat: relevance comes from the same graph the search uses, so these queries test
query understanding, traversal and ranking, not whether the graph is complete or
correct. Edge precision is checked separately by sampling.

Run:  PYTHONPATH=be/src python3 -m imgsearch.eval.build_testset
"""
from __future__ import annotations

import collections
import copy
import json
import random
import re
from pathlib import Path

from .. import config, records
from . import judgments
from ..search.entities import fold

SEED = 20261112
SKIPPED: list[str] = []  # hand queries dropped because a labelled image is no longer approved
ENTITY_QUERIES = 150


def build() -> list[dict]:
    images = records.load_images()
    by_entity = collections.defaultdict(set)
    by_name = collections.defaultdict(set)
    names, labels = {}, {}
    for r in images:
        for link in r["links"]:
            by_entity[link["entity_id"]].add(r["image_id"])
            name = records.main_name(link["entity_name"])
            by_name[name.casefold()].add(r["image_id"])
            names[link["entity_id"]] = name
            labels[link["entity_id"]] = link["leaf_label"]

    rng = random.Random(SEED)
    # Round-robin over groups so large groups do not dominate the sample.
    per_label = collections.defaultdict(list)
    for eid in sorted(names):
        per_label[labels[eid]].append(eid)
    for group in per_label.values():
        rng.shuffle(group)
    order = sorted(per_label)
    rng.shuffle(order)
    picked, seen = [], set()
    while len(picked) < ENTITY_QUERIES and any(per_label.values()):
        for label in order:
            if per_label[label] and len(picked) < ENTITY_QUERIES:
                eid = per_label[label].pop()
                if names[eid].casefold() not in seen:
                    seen.add(names[eid].casefold())
                    picked.append(eid)

    tests = []
    for n, eid in enumerate(picked):
        query = names[eid]
        if n % 3 == 2:
            query = records.strip_accents(query).lower()
        tests.append({"qid": f"entity-{n:03d}", "type": "entity", "query": query,
                      "relevant": sorted(by_name[names[eid].casefold()])})

    hand = json.loads((Path(__file__).parent / "handset_v0.json").read_text(encoding="utf-8"))
    for n, (entity_prefix, query, image_prefixes) in enumerate(hand["queries"]):
        matches = [eid for eid in by_entity if eid.startswith(entity_prefix)]
        if len(matches) > 1:
            raise SystemExit(f"hand query {n}: entity prefix {entity_prefix} matches {len(matches)} entities")
        relevant = []
        for prefix in image_prefixes:
            ids = [i for i in by_entity[matches[0]] if i.startswith(prefix)] if matches else []
            if len(ids) > 1:
                raise SystemExit(f"hand query {n}: image prefix {prefix} matches {len(ids)} images")
            relevant.extend(ids)
        # Images lose approval over time. A hand query whose labelled images are no longer all
        # approved is left out (and counted), so the remaining labels stay exactly as judged.
        if len(relevant) != len(image_prefixes):
            SKIPPED.append(f"aspect-{n:03d}")
            continue
        if n % 4 == 3:
            query = records.strip_accents(query).lower()
        tests.append({"qid": f"aspect-{n:03d}", "type": "aspect", "query": query, "relevant": sorted(relevant)})
    return tests


MULTI_QUERIES = 80


def build_v1(v0: list[dict]) -> list[dict]:
    images = {r["image_id"]: r for r in records.load_images()}
    by_entity = collections.defaultdict(set)
    for r in images.values():
        for link in r["links"]:
            by_entity[link["entity_id"]].add(r["image_id"])
    hand = json.loads((Path(__file__).parent / "handset_v1.json").read_text(encoding="utf-8"))
    tests = list(v0)
    for n, (iid, query) in enumerate(hand["visual"]):
        if iid not in images:
            SKIPPED.append(f"visual-{n:03d}")  # its only relevant image lost approval
            continue
        tests.append({"qid": f"visual-{n:03d}", "type": "visual", "query": query, "relevant": [iid]})
    for n, (entity_prefix, query, image_prefixes) in enumerate(hand["single_va"]):
        relevant = [i for e in by_entity if e.startswith(entity_prefix)
                    for prefix in image_prefixes for i in by_entity[e] if i.startswith(prefix)]
        if len(relevant) != len(image_prefixes):
            SKIPPED.append(f"single_va-{n:03d}")
            continue
        tests.append({"qid": f"single_va-{n:03d}", "type": "single_va", "query": query, "relevant": sorted(relevant)})

    def groups(test: dict) -> set[str]:
        return {l["leaf_label"] for i in test["relevant"] for l in images[i]["links"]}

    rng = random.Random(SEED + 1)
    pool = [t for t in tests if t["type"] in ("entity", "aspect", "visual")]
    made, attempts = 0, 0
    while made < MULTI_QUERIES and attempts < 10_000:
        attempts += 1
        a, b = rng.sample(pool, 2)
        if groups(a) & groups(b):
            continue
        joiner = " hoặc " if made % 5 == 4 else " và "
        tests.append({"qid": f"multi-{made:03d}", "type": "multi", "query": a["query"] + joiner + b["query"],
                      "relevant": sorted(set(a["relevant"]) | set(b["relevant"])),
                      "intent_relevant": [a["relevant"], b["relevant"]], "parts": [a["qid"], b["qid"]]})
        made += 1
    return tests


BRANDS = ["hasaki", "bibo mart", "kids plaza", "owen", "bao tin minh chau", "baya"]


def build_v2(v1: list[dict]) -> list[dict]:
    graph = config.DATA / "graph"
    nodes = {n["id"]: n for n in map(json.loads, (graph / "nodes.jsonl").read_text(encoding="utf-8").splitlines())}
    edges = [json.loads(line) for line in (graph / "edges.jsonl").read_text(encoding="utf-8").splitlines()]
    images_of = collections.defaultdict(set, records.images_of_entities())
    out = collections.defaultdict(lambda: collections.defaultdict(set))
    inc = collections.defaultdict(lambda: collections.defaultdict(set))
    for e in edges:
        out[e["src"]][e["predicate"]].add(e["dst"])
        inc[e["dst"]][e["predicate"]].add(e["src"])

    def type_of(entity: str) -> str | None:
        groups = out[entity]["INSTANCE_OF"]
        types = {t for g in groups for t in out[g]["SUBCLASS_OF"]}
        return next(iter(types)) if len(types) == 1 else None

    def name(entity: str) -> str:
        return records.main_name(nodes[entity]["label"])

    def imgs(entities) -> list[str]:
        return sorted({i for e in entities for i in images_of[e]})

    rng = random.Random(SEED + 2)
    tests: list[dict] = []

    def add(kind: str, query: str, relevant: list[str]) -> None:
        if relevant:
            n = len(tests)
            if n % 3 == 2:
                query = records.strip_accents(query).lower()
            tests.append({"qid": f"multihop-{n:03d}", "type": "multihop", "subtype": kind, "query": query,
                          "relevant": relevant})

    for member, preds in sorted(inc.items()):
        members = sorted(preds["MEMBER_OF"])
        if len(members) < 2:
            continue
        if member.startswith("member:diocese:"):
            head, rel = "nhà thờ", "giáo phận"
        elif member.split(":")[-1] in BRANDS:
            head, rel = "cửa hàng", "chuỗi"
        else:
            continue
        for anchor in rng.sample(members, min(3, len(members))):
            add("same_" + ("diocese" if rel == "giáo phận" else "chain"),
                f"{head} cùng {rel} với {name(anchor)}", imgs(m for m in members if m != anchor))

    places = [p for p, preds in inc.items() if p.startswith("place:") and len(preds["LOCATED_IN"]) >= 3]
    for place in sorted(places):
        by_type = collections.defaultdict(set)
        for entity in inc[place]["LOCATED_IN"]:
            if type_of(entity):
                by_type[type_of(entity)].add(entity)
        for type_node in rng.sample(sorted(by_type), min(2, len(by_type))):
            add("in_place", f"{nodes[type_node]['label'].lower()} ở {nodes[place]['label']}", imgs(by_type[type_node]))
        same = [(tn, ents) for tn, ents in sorted(by_type.items()) if len(ents) >= 2]
        if same:
            type_node, ents = rng.choice(same)
            anchor = rng.choice(sorted(ents))
            add("same_province", f"{nodes[type_node]['label'].lower()} cùng tỉnh với {name(anchor)}",
                imgs(e for e in ents if e != anchor))
    return list(v1) + tests


SPECIFIC_QUERIES = 120


def build_specific() -> list[dict]:
    """Queries that name one specific entity using the text in its parentheses.

    query    = main name + note, e.g. "Techcombank Tower Hà Nội", "nhà thờ Phú Nhai Xuân Trường"
    relevant = images of entities whose full name folds to the same text (normally just that entity)

    Entities sharing a main name with others are all included (they are the hard case);
    the rest is a random sample of entities with a note. Every third query is typed
    without accents. Strict on purpose: when two entities are the same real place
    written differently, the other one's images count as misses.
    """
    images = records.load_images()
    by_full = collections.defaultdict(set)
    names = {}
    for r in images:
        for link in r["links"]:
            by_full[fold(link["entity_name"])].add(r["image_id"])
            names[link["entity_id"]] = link["entity_name"]
    main_count = collections.Counter(fold(records.main_name(n)) for n in names.values())
    with_note = {eid: n for eid, n in names.items() if re.search(r"\(([^)]*)\)\s*$", n)}
    shared = sorted(eid for eid, n in with_note.items() if main_count[fold(records.main_name(n))] > 1)
    rest = sorted(set(with_note) - set(shared))
    rng = random.Random(SEED + 3)
    picked = shared + rng.sample(rest, max(0, min(len(rest), SPECIFIC_QUERIES - len(shared))))
    tests, seen = [], set()
    for eid in picked:
        name = with_note[eid]
        note = re.search(r"\(([^)]*)\)\s*$", name).group(1)
        query = f"{records.main_name(name)} {re.sub(r'[—–()]', ' ', note)}"
        query = " ".join(query.split())
        if fold(query) in seen:
            continue
        seen.add(fold(query))
        n = len(tests)
        if n % 3 == 2:
            query = records.strip_accents(query).lower()
        tests.append({"qid": f"specific-{n:03d}", "type": "specific", "query": query,
                      "relevant": sorted(by_full[fold(name)]),
                      "shared_name": eid in shared})
    return tests


def write(name: str, tests: list[dict]) -> None:
    config.EVAL.mkdir(parents=True, exist_ok=True)
    path = config.EVAL / name
    path.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tests), encoding="utf-8")
    counts = collections.Counter(t["type"] for t in tests)
    print(json.dumps({"file": str(path), "queries": len(tests), **counts}))


def main() -> None:
    v0 = build()
    write("testset_v0.jsonl", v0)
    v1 = build_v1(v0) + build_specific()
    v2 = build_v2(v1)
    # Human judgments are applied last, on copies, so the sampling of multi-intent and
    # multi-hop queries above is the same with or without a judged file.
    approved = {r["image_id"] for r in records.load_images()}
    for name, tests in (("testset_v1.jsonl", v1), ("testset_v2.jsonl", v2)):
        tests = copy.deepcopy(tests)
        used = judgments.apply(tests, approved)
        write(name, tests)
    print(json.dumps({"skipped_hand_queries": SKIPPED, "judgments": used}))


if __name__ == "__main__":
    main()
