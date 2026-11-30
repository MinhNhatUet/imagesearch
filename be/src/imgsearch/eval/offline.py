"""Offline model benchmark: exact (brute-force) search over stored embeddings.

Measures retrieval quality of each model alone and of their RRF fusion, plus the
time to encode one query on this machine. No index is involved, so these numbers
are the ceiling an ANN index can reach with the same vectors.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.offline --models e5-base siglip2-base
"""
from __future__ import annotations

import argparse
import collections
import json
import statistics
import time

import numpy as np

from .. import config
from ..embed.build import load_store
from ..embed.encoders import load_encoder
from .metrics import hit_at_k, recall_at_k, rrf

DEPTH = 100  # candidates each branch contributes to fusion


def load_tests(name: str) -> list[dict]:
    with (config.EVAL / name).open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


def summarize(tests: list[dict], rankings: list[list[str]]) -> dict:
    """Recall@10 and Hit@10 per query type and overall. For multi-intent queries also
    intent coverage: share of their intents with at least one relevant image in the top 10."""
    by_type = collections.defaultdict(lambda: {"recall": [], "hit": [], "coverage": []})
    for test, ranked in zip(tests, rankings):
        relevant = set(test["relevant"])
        for bucket in (by_type[test["type"]], by_type["ALL"]):
            bucket["recall"].append(recall_at_k(ranked, relevant))
            bucket["hit"].append(hit_at_k(ranked, relevant))
        if "intent_relevant" in test:
            by_type[test["type"]]["coverage"].append(
                float(np.mean([hit_at_k(ranked, set(r)) for r in test["intent_relevant"]])))
    out = {}
    for t, v in sorted(by_type.items()):
        out[t] = {"n": len(v["recall"]), "recall@10": round(float(np.mean(v["recall"])), 4),
                  "hit@10": round(float(np.mean(v["hit"])), 4)}
        if v["coverage"]:
            out[t]["intent_coverage@10"] = round(float(np.mean(v["coverage"])), 4)
    return out


def run(models: list[str], testset: str) -> dict:
    tests = load_tests(testset)
    queries = [t["query"] for t in tests]
    per_model, report = {}, {"testset": testset, "queries": len(tests), "corpus": {}, "encode_ms": {}, "quality": {}}
    for key in models:
        ids, _, vectors = load_store(key)
        if not ids:
            raise SystemExit(f"no embeddings for {key}; run imgsearch.embed.build --model {key}")
        encoder = load_encoder(key)
        encoder.encode_queries(queries[:2])  # warm-up
        timings, qvecs = [], []
        for q in queries:
            t0 = time.perf_counter()
            qvecs.append(encoder.encode_queries([q])[0])
            timings.append((time.perf_counter() - t0) * 1000)
        scores = np.stack(qvecs) @ vectors.T
        top = np.argsort(-scores, axis=1)[:, :DEPTH]
        per_model[key] = [[ids[j] for j in row] for row in top]
        timings.sort()
        report["corpus"][key] = len(ids)
        report["encode_ms"][key] = {"p50": round(statistics.median(timings), 1),
                                    "p90": round(timings[int(len(timings) * 0.9)], 1),
                                    "p95": round(timings[int(len(timings) * 0.95)], 1)}
        report["quality"][key] = summarize(tests, per_model[key])
        del encoder
    if len(models) > 1:
        fused = [rrf([per_model[m][n] for m in models]) for n in range(len(tests))]
        report["quality"]["rrf(" + "+".join(models) + ")"] = summarize(tests, fused)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--models", nargs="+", required=True, choices=sorted(config.MODELS))
    parser.add_argument("--testset", default="testset_v0.jsonl")
    parser.add_argument("--out", default=None, help="file name under db/eval/results/")
    args = parser.parse_args()
    report = run(args.models, args.testset)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    if args.out:
        out = config.EVAL / "results" / args.out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
