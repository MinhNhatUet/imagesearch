"""A/B of the reranker through the running API: Recall@10 and latency, one user at a time.

Uses the queries of eval.rerank_ab (run its "cands" step first). Restart the API before running so
that no answer comes from the result cache.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.rerank_live
"""
from __future__ import annotations

import json
import time

import httpx
import numpy as np

from .. import config
from .rerank_ab import OUT, load, recall


def main() -> None:
    client = httpx.Client(timeout=60, headers=config.api_headers())
    ms: dict[bool, list[float]] = {False: [], True: []}
    out, skipped = {}, 0
    for path in sorted(p for p in OUT.glob("*.jsonl") if "." not in p.stem):
        rows = []
        for n, r in enumerate(load(path)):
            got = {}
            for on in (False, True) if n % 2 else (True, False):  # neither side always runs second (warm encoder cache)
                t0 = time.perf_counter()
                j = client.get("http://127.0.0.1:8100/search", params={"q": r["q"], "k": 10, "rerank": on}).raise_for_status().json()
                if not j["cached"]:
                    ms[on].append((time.perf_counter() - t0) * 1000)
                skipped += on and not j["reranked"]
                got[on] = recall([h["image_id"] for h in j["hits"]], r["relevant"])
            rows.append((r["group"], r["split"], got[False], got[True]))
        for group in [None] + sorted({x[0] for x in rows}):
            for split in ("dev", "test"):
                v = [x for x in rows if x[1] == split and group in (None, x[0])]
                out[f"{path.stem}/{group or 'ALL'}/{split}"] = {"n": len(v), "off": round(float(np.mean([x[2] for x in v])), 3),
                                                               "on": round(float(np.mean([x[3] for x in v])), 3)}
    for key, value in out.items():
        print(key, value)
    out["latency_ms"] = {("on" if on else "off"): {f"p{p}": round(float(np.percentile(v, p))) for p in (50, 90, 95)} | {"n": len(v)}
                         for on, v in ms.items()}
    out["skipped"] = skipped
    print(out["latency_ms"], "skipped", skipped)
    (OUT / "rerank_live.json").write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
