"""Recall@10 of the queries people typed on the cards of eval.human_tasks, through the running API.

Each card is searched three ways: its original test-set wording, the typed wording, and the typed
wording with the graph off. Details of failures are printed for the dev half only.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.human_recall FILLED.csv
"""
from __future__ import annotations

import csv
import json
import sys

import httpx
import numpy as np

from .. import config
from .metrics import recall_at_k
from .router_ab import DIR


def coverage(ids: list[str], intents: list[list[str]] | None) -> float | None:
    """Share of a card's requests with at least one right image in the top 10."""
    return sum(bool(set(ids) & set(rel)) for rel in intents) / len(intents) if intents else None


def main() -> None:
    load = lambda p: [json.loads(l) for l in p.open(encoding="utf-8")]
    tasks = {t["qid"]: t for t in load(DIR / "human_tasks_v1.jsonl")}
    original = {t["qid"]: t["query"] for t in load(DIR.parent / "testset_intents_v1.jsonl")}
    with open(sys.argv[1], encoding="utf-8-sig", newline="") as f:
        typed = {r["qid"]: r["cau_cua_ban"].strip() for r in csv.DictReader(f) if (r["cau_cua_ban"] or "").strip()}
    client = httpx.Client(timeout=60, headers=config.api_headers())
    rows = []
    for qid, query in typed.items():
        task = tasks[qid]
        row = {"qid": qid, "group": task["group"], "subtype": task["subtype"], "split": task["split"], "query": query}
        for name, q, graph in (("original", original[qid], True), ("typed", query, True), ("typed_nograph", query, False)):
            got = client.get("http://127.0.0.1:8100/search", params={"q": q, "k": 10, "graph": graph}).raise_for_status().json()
            ids = [h["image_id"] for h in got["hits"]]
            row[name] = recall_at_k(ids, set(task["relevant"]), 10)
            row[name + "_cover"] = coverage(ids, task["intent_relevant"])
            if name == "typed":
                row["plan"] = got["multihop"] or got["part_plans"]
                row["intents"] = got["intents"]
        rows.append(row)
    (DIR / "human_recall_rows.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    cols = ("original", "typed", "typed_nograph")
    keys = sorted({r["group"] for r in rows}) + sorted({r["subtype"] for r in rows if r["group"] == "multihop"})
    for key in ["ALL", *keys]:
        v = [r for r in rows if key in ("ALL", r["group"], r["subtype"])]
        line = {c: round(float(np.mean([r[c] for r in v])), 3) for c in cols}
        by_split = {s: round(float(np.mean([r["typed"] for r in v if r["split"] == s] or [np.nan])), 3) for s in ("dev", "test")}
        cover = {c: round(float(np.mean([r[c + "_cover"] for r in v])), 3) for c in cols} if key == "multi" else ""
        print(f"{key:18} n={len(v):3} {line} typed by split {by_split} {cover}")
    print("\ndev, typed scores 0.3 or more under original:")
    for r in rows:
        if r["split"] == "dev" and r["original"] - r["typed"] >= 0.3:
            plans = r["plan"] if isinstance(r["plan"], list) else [r["plan"]]
            print(f"  {r['original']:.2f} {r['typed']:.2f} {r['typed_nograph']:.2f} {r['query']!r} plan={[p and (p['kind'], p['anchor']) for p in plans or []]} intents={len(r['intents'])}")


if __name__ == "__main__":
    main()
