"""Recall@10 of the running API on every query set, by group, for the dev and test halves, with latency.

Queries: eval.rerank_ab "cands" (db/eval/router/rerank/). Restart the API first (result cache).

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.bench LABEL [BASE_LABEL]
"""
from __future__ import annotations

import json
import sys
import time

import httpx
import numpy as np

from .. import config
from .rerank_ab import OUT, load, recall


def main() -> None:
    label, base = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None
    client = httpx.Client(timeout=60, headers=config.api_headers())
    result, ms = {}, []
    for path in sorted(p for p in OUT.glob("*.jsonl") if "." not in p.stem):
        rows = []
        for r in load(path):
            t0 = time.perf_counter()
            got = client.get("http://127.0.0.1:8100/search", params={"q": r["q"], "k": 10}).raise_for_status().json()
            if not got["cached"]:
                ms.append((time.perf_counter() - t0) * 1000)
            rows.append((r["group"], r["split"], recall([h["image_id"] for h in got["hits"]], r["relevant"])))
        for group in [None] + sorted({x[0] for x in rows}):
            for split in ("dev", "test"):
                v = [x[2] for x in rows if x[1] == split and group in (None, x[0])]
                result[f"{path.stem}/{group or 'ALL'}/{split}"] = round(float(np.mean(v)), 4)
    result["latency_ms"] = {f"p{p}": round(float(np.percentile(ms, p))) for p in (50, 90, 95)} if ms else {}
    (OUT / f"bench_{label}.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    old = json.loads((OUT / f"bench_{base}.json").read_text(encoding="utf-8")) if base else {}
    for key, value in result.items():
        if key != "latency_ms" and not key.startswith("v2/single_va"):
            print(f"{key:32} " + (f"{old[key]:.3f} -> " if key in old else "") + f"{value:.3f}")
    print("latency", old.get("latency_ms", ""), "->" if old else "", result["latency_ms"])


if __name__ == "__main__":
    main()
