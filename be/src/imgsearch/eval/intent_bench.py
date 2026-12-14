"""Acceptance benchmark per intent type (single / multi / multihop) on testset_intents_v1.jsonl.

Three parts:

  routing   offline, no services needed: does query understanding send each query down the
            path its subtype needs? (multi-hop plan found, number of intents split out,
            multi-hop plan for each part of a multi-intent query). Explains quality misses.
  quality   through the API: Recall@10, Hit@10 and intent coverage per type and subtype.
  latency   through the API, cold: every request is a never-seen string, made unique with a
            PREFIX token. (eval/online.py appends a suffix, which turns "nhà thờ ở Nam Định"
            into "nhà thờ ở Nam Định 8x12", no longer a place, so its multi-hop latency rows
            measure the fallback path.) Mixed load, equal share of each type, percentiles
            reported overall and per type, with error and degraded rates.

Targets (doc section 1): Recall@10 > 0.85 over the whole set; p90 <= 300 ms, p95 <= 500 ms at
SLA_CONCURRENCY concurrent requests on this machine (user decision 2026-11-28: one request at a time; was ~10 since 20/11). Other
concurrency levels are reported but do not gate. Exit status 1 when a measured target fails.
Works on any test set with a `type` field (testset_v2.jsonl too; `subtype` is optional).

Run (from nhat/):
  PYTHONPATH=be/src python3 -m imgsearch.eval.intent_bench --routing-only
  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.intent_bench --out intents_x.json
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import json
import os
import platform
import random
import time

from .. import config
from .metrics import hit_at_k, recall_at_k

TESTSET = "testset_intents_v1.jsonl"
RECALL_TARGET, P90_TARGET, P95_TARGET = 0.9, 300.0, 500.0  # recall: overall and per type (user 01/12)
SLA_CONCURRENCY = 1  # user 28/11: "p90 đo 1 request thôi" (was 10, decision 20/11)
EXTRA_PARAMS: dict = {}  # --dia-chinh: sent with every /search request
EXPECTED_PARTS = {"va_2": 2, "hoac_2": 2, "semicolon_2": 2, "cungvoi_2": 2, "named_visual": 2,
                  "x_multihop": 2, "three": 3, "comma_3": 3}


def load(name: str) -> list[dict]:
    with (config.EVAL / name).open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(len(ordered) * p))], 1)


def subkey(t: dict) -> str | None:
    return f"{t['type']}/{t['subtype']}" if t.get("subtype") else None


# ---- routing (offline) ------------------------------------------------------------------

def routing(tests: list[dict]) -> dict:
    """What query understanding does with each query, compared with what its subtype needs.
    Uses the same routing as SearchService (search/multihop.py:route)."""
    from ..graph.store import open_store
    from ..search.entities import EntityLinker
    from ..search.multihop import MultiHop
    from ..search.service import SearchService
    from ..search.multihop import route
    linker = EntityLinker()
    enc = None
    if os.environ.get("IMGSEARCH_HOP_GUESS", "1") != "0":  # same connector guessing as the service (hop_connectors.py)
        from ..embed.onnx_encoders import OnnxTextEncoder
        enc = OnnxTextEncoder(config.CAPTION_MODEL, "fp32")
    hop = MultiHop(open_store()[0], linker, enc) if config.graph_enabled() else None
    protected = SearchService._names_with_connectors()
    by = collections.defaultdict(lambda: {"n": 0, "ok": 0, "examples": []})
    for t in tests:
        r = route(t["query"], hop, config.DEFAULT_TENANT, protected)
        parts = r.parts
        plan = r.plans[0] if len(parts) == 1 else None
        if t["type"] == "multihop":
            ok, got = plan is not None, f"plan={plan.kind if plan else None}"
        elif t["type"] == "multi":
            want = EXPECTED_PARTS.get(t.get("subtype"), 2)
            ok, got = len(parts) == want, f"parts={len(parts)}/{want}"
            if ok and t.get("subtype") == "x_multihop":
                found = sum(p is not None for p in r.plans[1:])
                ok, got = found == len(parts), f"parts={len(parts)}, part plans={found}"
        else:
            ok, got = plan is None and len(parts) == 1, f"plan={plan.kind if plan else None}, parts={len(parts)}"
        for key in [k for k in (subkey(t), t["type"], "ALL") if k]:
            b = by[key]
            b["n"] += 1
            b["ok"] += ok
            if not ok and len(b["examples"]) < 3 and key != "ALL" and (subkey(t) is None or "/" in key):
                b["examples"].append({"query": t["query"], "got": got})
    return {k: {"n": v["n"], "routed_ok": round(v["ok"] / v["n"], 3), **({"misrouted": v["examples"]} if v["examples"] else {})}
            for k, v in sorted(by.items())}


# ---- quality and latency (API) ----------------------------------------------------------

async def fire(url: str, items: list[tuple[str, str]], concurrency: int) -> list[dict]:
    """items: (label, query). Returns one record per request."""
    import httpx
    out: list[dict] = []
    semaphore = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(timeout=30, headers=config.api_headers(), limits=httpx.Limits(max_connections=concurrency)) as client:
        async def one(label: str, q: str) -> None:
            async with semaphore:
                t0 = time.perf_counter()
                rec = {"label": label, "query": q, "error": False, "degraded": False, "cached": False, "hits": []}
                try:
                    r = await client.get(f"{url}/search", params={"q": q, "k": 10, **EXTRA_PARAMS})
                    r.raise_for_status()
                    body = r.json()
                    rec.update(degraded=bool(body.get("degraded")), cached=bool(body.get("cached")),
                               hits=[h["image_id"] for h in body["hits"]], server_ms=body.get("timings_ms", {}).get("total"))
                except Exception:
                    rec["error"] = True
                rec["ms"] = (time.perf_counter() - t0) * 1000
                out.append(rec)
        await asyncio.gather(*(one(label, q) for label, q in items))
    return out


def quality(tests: list[dict], ranked: dict[str, list[str]]) -> dict:
    by = collections.defaultdict(lambda: {"recall": [], "hit": [], "cov": []})
    for t in tests:
        hits, rel = ranked.get(t["qid"], []), set(t["relevant"])
        for key in [k for k in ("ALL", t["type"], subkey(t)) if k]:
            by[key]["recall"].append(recall_at_k(hits, rel))
            by[key]["hit"].append(hit_at_k(hits, rel))
            if "intent_relevant" in t:
                by[key]["cov"].append(sum(hit_at_k(hits, set(r)) for r in t["intent_relevant"]) / len(t["intent_relevant"]))
    out = {}
    for k, v in sorted(by.items()):
        out[k] = {"n": len(v["recall"]), "recall@10": round(sum(v["recall"]) / len(v["recall"]), 4),
                  "hit@10": round(sum(v["hit"]) / len(v["hit"]), 4)}
        if v["cov"]:
            out[k]["intent_coverage@10"] = round(sum(v["cov"]) / len(v["cov"]), 4)
    return out


def latency_rows(records: list[dict], concurrency: int, elapsed: float) -> dict:
    groups = collections.defaultdict(list)
    for r in records:
        groups["ALL"].append(r)
        groups[r["label"].split("|")[0]].append(r)
    rows = {}
    for label, rs in sorted(groups.items()):
        ms = [r["ms"] for r in rs]
        rows[label] = {"n": len(rs), "p50_ms": percentile(ms, 0.5), "p90_ms": percentile(ms, 0.9),
                       "p95_ms": percentile(ms, 0.95), "p99_ms": percentile(ms, 0.99),
                       "error_rate": round(sum(r["error"] for r in rs) / len(rs), 4),
                       "degraded_rate": round(sum(r["degraded"] for r in rs) / len(rs), 4),
                       "cached_rate": round(sum(r["cached"] for r in rs) / len(rs), 4)}
    rows["ALL"]["qps"] = round(len(records) / elapsed, 1)
    rows["ALL"]["concurrency"] = concurrency
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:8100")
    parser.add_argument("--testset", default=TESTSET)
    parser.add_argument("--routing-only", action="store_true", help="offline check, no API needed")
    parser.add_argument("--quality-only", action="store_true")
    parser.add_argument("--concurrency", type=int, nargs="+", default=[1, SLA_CONCURRENCY, 32])
    parser.add_argument("--load-requests", type=int, default=450, help="per concurrency level, split equally by type")
    parser.add_argument("--out", default=None, help="file name under db/eval/results/")
    parser.add_argument("--dia-chinh", choices=["cu", "moi", "cu_moi"], default=None, help="admin system mode of the API (28/11)")
    args = parser.parse_args()
    if args.dia_chinh:
        EXTRA_PARAMS["dia_chinh"] = args.dia_chinh

    tests = load(args.testset)
    report: dict = {"testset": args.testset, "queries": len(tests), "routing": routing(tests)}
    failures: list[str] = []
    if not args.routing_only:
        import httpx
        from qdrant_client import QdrantClient
        health = httpx.get(f"{args.url}/healthz", timeout=10).json()
        points = QdrantClient(url=config.QDRANT_URL, api_key=config.QDRANT_API_KEY).count(config.COLLECTION, exact=True).count
        report["conditions"] = {
            "service": health, "dia_chinh": EXTRA_PARAMS.get("dia_chinh", "server default"), "corpus_points": points, "approved_images": config.approved_image_count(),
            "hardware": f"{platform.processor() or platform.machine()}, {os.cpu_count()} logical CPUs, no GPU",
            "load_average_at_start": os.getloadavg(), "client": "same machine, HTTP/1.1",
        }
        if points != config.approved_image_count():
            report["conditions"]["warning"] = "index point count differs from approved images: run offline/update.sh"
        # Quality: each test query once, sequentially (concurrency 1; results may come from cache if seen before).
        records = asyncio.run(fire(args.url, [(t["qid"], t["query"]) for t in tests], 1))
        ranked = {r["label"]: r["hits"] for r in records}
        report["quality"] = quality(tests, ranked)
        report["quality_run"] = {"errors": sum(r["error"] for r in records),
                                 "degraded": sum(r["degraded"] for r in records),
                                 "cached": sum(r["cached"] for r in records)}
        for key in ["ALL", *sorted({t["type"] for t in tests})]:
            if report["quality"][key]["recall@10"] < RECALL_TARGET:
                failures.append(f"Recall@10 {key} {report['quality'][key]['recall@10']} < {RECALL_TARGET}")
        per_query = [{"qid": t["qid"], "type": subkey(t) or t["type"], "query": t["query"],
                      "recall@10": recall_at_k(ranked.get(t["qid"], []), set(t["relevant"])),
                      "hits": ranked.get(t["qid"], []), "relevant": t["relevant"]} for t in tests]
        if not args.quality_only:
            by_type = collections.defaultdict(list)
            for t in tests:
                by_type[t["type"]].append(t)
            report["latency"] = []
            rng = random.Random(7)
            for c in args.concurrency:
                items = []
                per_type = args.load_requests // len(by_type)
                stamp = int(time.time()) % 100000
                for label, queries in sorted(by_type.items()):
                    for n in range(per_type):
                        t = queries[n % len(queries)]
                        items.append((f"{label}|{t['qid']}", f"z{stamp}c{c}n{n:04d} {t['query']}"))  # cold: never seen
                rng.shuffle(items)
                t0 = time.perf_counter()
                recs = asyncio.run(fire(args.url, items, c))
                rows = latency_rows(recs, c, time.perf_counter() - t0)
                # Quality of the answers actually served under this load (degraded ones included).
                # The prefix token matches nothing, so rankings are those of the plain query.
                served = {r["label"].split("|")[1]: r["hits"] for r in recs}
                under_load = quality([t for t in tests if t["qid"] in served], served)
                report["latency"].append({"cache": "cold (unique prefixed strings), mixed types", "concurrency": c,
                                          "rows": rows,
                                          "quality_under_load": {k: v for k, v in under_load.items() if "/" not in k}})
                p90, p95 = rows["ALL"]["p90_ms"], rows["ALL"]["p95_ms"]
                if c == SLA_CONCURRENCY and (p90 > P90_TARGET or p95 > P95_TARGET):
                    failures.append(f"concurrency {c}: p90 {p90} ms / p95 {p95} ms")
    report["targets"] = {"recall@10_ge": RECALL_TARGET, "p90_ms_le": P90_TARGET, "p95_ms_le": P95_TARGET,
                         "sla_concurrency": SLA_CONCURRENCY,
                         "failed": failures}
    text = json.dumps(report, ensure_ascii=False, indent=1)
    print(text)
    if args.out:
        out = config.EVAL / "results" / args.out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        if not args.routing_only:  # misses to inspect: <out>.perquery.jsonl
            out.with_suffix(".perquery.jsonl").write_text(
                "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in per_query), encoding="utf-8")
    raise SystemExit(1 if failures else 0)


if __name__ == "__main__":
    main()
