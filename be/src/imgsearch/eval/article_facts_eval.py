"""Automatic checks of the facts extracted from source articles (no human labels needed).

1. Province agreement (a precision estimate for LOCATED_IN):
   for entities whose own name already names a province, every article fact that names a
   province is compared with it. agree / (agree + disagree) estimates how often an
   article-derived province is right. Entities without a province in their name are the
   ones the facts are meant to help, so this is an estimate on a different population.
2. Coverage: entities with any fact, per predicate, and entities that had no province
   and get one from articles.
3. Per-predicate counts by number of supporting articles (facts seen in 2+ articles are
   expected to be more reliable).
4. Human judgments, when a judged CSV exists (judging/*.csv or graph_checked.csv).

Run:  PYTHONPATH=be/src python3 -m imgsearch.eval.article_facts_eval
"""
from __future__ import annotations

import collections
import csv
import json
from pathlib import Path

from .. import config, records
from ..graph.build import find_places

FACTS = config.DATA / "external" / "articles" / "facts.jsonl"


def province_of_value(value: str) -> str | None:
    places = find_places(value)
    if not places:
        return None
    # "huyện Xuân Trường, Nam Định" or "tỉnh Nam Định": the right-most province; a bare district has none.
    return places[-1][0]


def run() -> dict:
    names = {}
    for r in records.load_images():
        for l in r["links"]:
            names[l["entity_id"]] = l["entity_name"]
    name_prov = {}
    for eid, name in names.items():
        places = find_places(name)
        if places:
            name_prov[eid] = places[-1][0]
    facts = [json.loads(l) for l in FACTS.open(encoding="utf-8")]
    facts = [f for f in facts if f["entity_id"] in names]

    agree = collections.Counter()
    disagree = collections.Counter()
    examples = []
    for f in facts:
        if f["predicate"] != "LOCATED_IN" or f["entity_id"] not in name_prov:
            continue
        p = province_of_value(f["value"])
        if p is None:
            continue
        bucket = "2+" if f.get("n_articles", 1) >= 2 else "1"
        if p == name_prov[f["entity_id"]]:
            agree[bucket] += 1
        else:
            disagree[bucket] += 1
            if len(examples) < 15:
                examples.append({"entity": f["entity_name"], "fact": f["value"], "sentence": f["sentence"][:160]})

    def prec(a, d):
        return round(a / (a + d), 3) if a + d else None

    by_pred = collections.defaultdict(set)
    for f in facts:
        by_pred[f["predicate"]].add(f["entity_id"])
    gained_province = {f["entity_id"] for f in facts if f["predicate"] == "LOCATED_IN"
                       and f["entity_id"] not in name_prov and province_of_value(f["value"])}
    support = collections.Counter((f["predicate"], "2+" if f.get("n_articles", 1) >= 2 else "1") for f in facts)

    out = {
        "entities": len(names), "facts": len(facts),
        "entities_with_any_fact": len({f["entity_id"] for f in facts}),
        "entities_with_fact_by_predicate": {p: len(s) for p, s in by_pred.items()},
        "province_check": {
            "entities_with_province_in_name": len(name_prov),
            "agree": sum(agree.values()), "disagree": sum(disagree.values()),
            "precision_estimate": prec(sum(agree.values()), sum(disagree.values())),
            "precision_seen_in_1_article": prec(agree["1"], disagree["1"]),
            "precision_seen_in_2plus_articles": prec(agree["2+"], disagree["2+"]),
            "disagree_examples": examples,
        },
        "entities_without_province_in_name": len(names) - len(name_prov),
        "of_those_gaining_a_province_from_articles": len(gained_province),
        "facts_by_predicate_and_support": {f"{p}|{s}": c for (p, s), c in sorted(support.items())},
        "human_judgments": human_judgments(),
    }
    path = config.EVAL / "results" / "article_facts_eval.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def human_judgments() -> dict:
    """Precision per relation from any judged file found (1 = right, 2 or empty = wrong)."""
    files = list((config.DATA / "external" / "articles" / "judging").glob("*.csv"))
    files += [p for p in (config.INPUTS, config.DATA / "graph") for p in Path(p).glob("graph_checked*.csv")]
    res = {}
    for path in files:
        with path.open(encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))
        col = next((c for c in (rows[0] if rows else {}) if c and c.startswith("dung")), None)
        if not col or not any((r[col] or "").strip() for r in rows):
            continue
        per = collections.defaultdict(lambda: [0, 0])
        for r in rows:
            rel = (r["nguon"] + ":" if r.get("nguon") else "") + (r.get("quan_he") or "")
            per[rel][0 if (r[col] or "").strip() == "1" else 1] += 1
        res[path.name] = {k: {"right": v[0], "wrong": v[1], "precision": round(v[0] / sum(v), 3)} for k, v in per.items()}
    return res


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=1))
