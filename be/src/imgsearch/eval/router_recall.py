"""Recall@10 of the experimental router (search.router) on free phrasing, through the running API.

db/eval/router/paraphrase_v1.jsonl: 90 queries of the older test sets (30 single / multi / multihop)
rewritten freely, with the same relevant images. For each: the original wording, the free wording as served
today, and the free wording after router.rewrite (only when the rules find no plan). The rewrite of the
original wording is measured too, to show what it would break.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.router_recall
"""
from __future__ import annotations

import collections
import json
import time

import httpx
import numpy as np

from .. import config
from ..graph.store import open_store
from ..search.entities import EntityLinker, fold
from ..search.multihop import MultiHop, route
from ..search.router import rewrite
from .metrics import recall_at_k
from .router_ab import DIR, build_model


def main() -> None:
    store, _, _ = open_store()
    linker = EntityLinker()
    hop = MultiHop(store, linker)
    tests = [json.loads(l) for l in (DIR / "paraphrase_v1.jsonl").open(encoding="utf-8")]
    predict, spot = build_model(store, linker, {fold(t[k]) for t in tests for k in ("query", "original")})
    client = httpx.Client(timeout=60, headers=config.api_headers())

    def recall(q, t):
        hits = client.get("http://127.0.0.1:8100/search", params={"q": q, "k": 10}).raise_for_status().json()["hits"]
        return recall_at_k([h["image_id"] for h in hits], set(t["relevant"]), 10)

    def routed(q):
        t0 = time.perf_counter()
        r = route(q, hop, config.DEFAULT_TENANT)
        new = None
        if not any(r.plans) and len(r.texts) == 1:  # the rules found neither a relation nor several requests
            new = rewrite(q, predict(q), linker, spot)
        return new or q, (time.perf_counter() - t0) * 1000
    scores, ms, rows = collections.defaultdict(list), [], []
    for t in tests:
        new, took = routed(t["query"])
        again, _ = routed(t["original"])
        ms.append(took)
        r = {"original": recall(t["original"], t), "free": recall(t["query"], t), "free_routed": recall(new, t),
             "original_routed": recall(again, t)}
        for key in (t["group"], "ALL", f"{t['group']}/{t['split']}"):
            scores[key].append(r)
        rows.append({"group": t["group"], "split": t["split"], "query": t["query"], "rewritten": None if new == t["query"] else new, **r})
    out = {k: {"n": len(v), **{m: round(float(np.mean([x[m] for x in v])), 3) for m in v[0]}} for k, v in sorted(scores.items())}
    out["rewritten"] = sum(r["rewritten"] is not None for r in rows)
    out["router_ms"] = {"p50": round(float(np.percentile(ms, 50)), 1), "p90": round(float(np.percentile(ms, 90)), 1), "max": round(max(ms), 1)}
    (DIR / "router_recall.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    (DIR / "router_recall_rows.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
