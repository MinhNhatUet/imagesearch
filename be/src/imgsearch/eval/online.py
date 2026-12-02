"""End-to-end evaluation against the running API.

Quality:  Recall@10 and Hit@10 of what the API actually returns.
Index:    ANN Recall@10 per vector branch (Qdrant top 10 vs exact top 10 on the same query vector).
Latency:  client-side wall time per request at several concurrency levels, with
          the cache cold (every query sent once) and reported with error and degraded rates.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.online --url http://127.0.0.1:8100
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import time

import httpx
import numpy as np

from .. import config
from ..embed.build import load_store
from .metrics import ann_recall_at_k
from .offline import load_tests, summarize


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(len(ordered) * p))], 1)


async def fire(url: str, queries: list[str], concurrency: int, branches: str = "cap,img,bm25", split: bool = True,
               graph: bool = True) -> dict:
    latencies, errors, degraded, results = [], 0, 0, {}
    semaphore = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(timeout=30, headers=config.api_headers(), limits=httpx.Limits(max_connections=concurrency)) as client:
        async def one(q: str) -> None:
            nonlocal errors, degraded
            async with semaphore:
                t0 = time.perf_counter()
                try:
                    r = await client.get(f"{url}/search", params={"q": q, "k": 10, "branches": branches, "split": str(split).lower(),
                                                                    "graph": str(graph).lower()})
                    r.raise_for_status()
                    body = r.json()
                    degraded += bool(body.get("degraded"))
                    results[q] = [h["image_id"] for h in body["hits"]]
                except Exception:
                    errors += 1
                latencies.append((time.perf_counter() - t0) * 1000)
        started = time.perf_counter()
        await asyncio.gather(*(one(q) for q in queries))
        elapsed = time.perf_counter() - started
    return {"concurrency": concurrency, "requests": len(queries), "qps": round(len(queries) / elapsed, 1),
            "p50_ms": percentile(latencies, 0.5), "p90_ms": percentile(latencies, 0.9),
            "p95_ms": percentile(latencies, 0.95), "p99_ms": percentile(latencies, 0.99),
            "error_rate": round(errors / len(queries), 4), "degraded_rate": round(degraded / len(queries), 4),
            "_results": results}


def ann_recall(tests: list[dict]) -> dict:
    """Compare Qdrant's top 10 with exact top 10 for each vector branch."""
    from qdrant_client import QdrantClient
    from ..embed.encoders import load_encoder
    client = QdrantClient(url=config.QDRANT_URL, api_key=config.QDRANT_API_KEY)
    out = {}
    for branch, key in (("cap", config.CAPTION_MODEL), ("img", config.IMAGE_MODEL)):
        ids, _, vectors = load_store(key)
        encoder = load_encoder(key)
        scores = []
        for test in tests:
            qv = encoder.encode_queries([test["query"]])[0]
            exact = [ids[j] for j in np.argsort(-(vectors @ qv))[:10]]
            points = client.query_points(config.COLLECTION, query=qv.tolist(), using=branch, limit=10,
                                         with_payload=["image_id"]).points
            scores.append(ann_recall_at_k([p.payload["image_id"] for p in points], exact))
        out[branch] = round(float(np.mean(scores)), 4)
        del encoder
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:8100")
    parser.add_argument("--testset", default="testset_v0.jsonl")
    parser.add_argument("--concurrency", type=int, nargs="+", default=[1, 8, 32])
    parser.add_argument("--load-requests", type=int, default=400)
    parser.add_argument("--skip-ann", action="store_true")
    parser.add_argument("--branches", default="cap,img,bm25", help="retrieval branches to use (for ablations)")
    parser.add_argument("--quality-only", action="store_true", help="skip the load runs and the ANN check")
    parser.add_argument("--no-split", action="store_true", help="disable multi-intent splitting (ablation)")
    parser.add_argument("--no-graph", action="store_true", help="disable multi-hop graph planning (ablation)")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    tests = load_tests(args.testset)
    queries = [t["query"] for t in tests]
    health = httpx.get(f"{args.url}/healthz", timeout=10).json()

    first = asyncio.run(fire(args.url, queries, 1, args.branches, not args.no_split, not args.no_graph))  # cold cache: each query seen for the first time
    rankings = [first["_results"].get(q, []) for q in queries]
    report = {
        "service": health, "testset": args.testset, "branches": args.branches,
        "conditions": {"corpus_points": None, "hardware": f"{platform.processor() or platform.machine()}, "
                       f"{os.cpu_count()} logical CPUs, no GPU", "client": "same machine, HTTP/1.1"},
        "quality": summarize(tests, rankings),
        "latency": [],
    }
    from qdrant_client import QdrantClient
    report["conditions"]["corpus_points"] = QdrantClient(url=config.QDRANT_URL, api_key=config.QDRANT_API_KEY).count(config.COLLECTION, exact=True).count
    first.pop("_results")
    report["latency"].append({"cache": "test-set queries, sent once (warm if the server saw them before)", **first})

    if args.quality_only:
        print(json.dumps({"branches": args.branches, "split": not args.no_split, "graph": not args.no_graph,
                          "quality": report["quality"]}, ensure_ascii=False))
        return

    # Unique queries so the embedding cache cannot help: suffix a counter the encoders will see.
    for c in args.concurrency:
        load = [f"{queries[n % len(queries)]} {c}x{n}" for n in range(args.load_requests)]  # never seen before
        run = asyncio.run(fire(args.url, load, c, args.branches))
        run.pop("_results")
        report["latency"].append({"cache": "cold (unique query strings)", **run})
    warm = asyncio.run(fire(args.url, queries, 8, args.branches))
    warm.pop("_results")
    report["latency"].append({"cache": "warm (queries repeated)", **warm})

    if not args.skip_ann:
        report["ann_recall@10"] = ann_recall(tests)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    if args.out:
        out = config.EVAL / "results" / args.out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
