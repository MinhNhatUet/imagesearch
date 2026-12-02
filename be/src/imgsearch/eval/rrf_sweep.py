"""Choose the RRF constant and branch weights on the dev half, then check them once on the test half.

Runs the search service in this process (about 4 GB: stop imgsearch-api and the pipeline timer first),
without the reranker and the result cache. Encodings and Qdrant answers are reused between settings,
since weights change neither. One setting is changed at a time from the best so far.

Queries: eval.rerank_ab "cands". Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.rrf_sweep
"""
from __future__ import annotations

import json

import numpy as np

from ..search import service, service_common  # tunables live in service_common since the 30/11 split
from .rerank_ab import OUT, load, recall

SWEEP = [("k", [10, 20, 30, 100]), ("desc.img", [1.0, 1.5, 3.0]), ("desc.bm25", [0.25, 1.0]), ("desc.cap", [0.5, 2.0]),
         ("named.bm25", [0.5, 0.75, 1.5, 2.0]), ("kb", [0.5, 2.0])]
NOW = {"k": 60, "desc.img": 2.0, "desc.bm25": 0.5, "desc.cap": 1.0, "named.bm25": 1.0, "kb": 1.0}
MIN_GAIN = 0.002   # smaller dev gains are one or two queries
MAX_DROP = 0.005   # no test set may lose more than this on dev


def apply(setting: dict) -> None:
    service_common.RRF_K = setting["k"]
    service_common.KNOWLEDGE_WEIGHT = setting["kb"]
    service_common.BRANCH_WEIGHTS = {**service_common.BRANCH_WEIGHTS, "bm25": setting["named.bm25"]}
    service_common.DESCRIPTIVE_WEIGHTS = {name: setting[f"desc.{name}"] for name in ("cap", "bm25", "img")}


def memoise(function, key):
    seen: dict = {}

    def wrapped(*args, **kwargs):
        k = key(*args, **kwargs)
        if k not in seen:
            out = function(*args, **kwargs)
            if isinstance(out, tuple) and out[1]:  # a degraded encoding is not kept
                return out
            seen[k] = out
        return seen[k]
    return wrapped


def main() -> None:
    data = {p.stem: load(p) for p in sorted(OUT.glob("*.jsonl")) if "." not in p.stem}
    search = service.SearchService()
    search._encode = memoise(search._encode, lambda texts, branches, t0, lexical: repr((texts, branches, lexical)))
    search.client.query_batch_points = memoise(search.client.query_batch_points, lambda name, requests: name + repr(requests))
    degraded = [0]

    def scores(split: str) -> dict[str, list[tuple[str, float]]]:
        out = {}
        for name, rows in data.items():
            out[name] = []
            for r in rows:
                if r["split"] == split:
                    got = search._search_text(" ".join(r["q"].split()), 10, service.config.DEFAULT_TENANT,
                                              ("cap", "img", "bm25"), True, True)
                    degraded[0] += got["degraded"]
                    out[name].append((r["group"], recall([h["image_id"] for h in got["hits"]], r["relevant"])))
        return out
    means = lambda s: {name: float(np.mean([x for _, x in v])) for name, v in s.items()}
    apply(NOW)
    best, base = dict(NOW), means(scores("dev"))
    best_means = base
    print("dev now", {k: round(v, 4) for k, v in base.items()}, flush=True)
    for key, values in SWEEP:
        for value in values:
            trial = {**best, key: value}
            apply(trial)
            got = means(scores("dev"))
            gain = np.mean([got[n] - best_means[n] for n in got])
            keep = gain >= MIN_GAIN and all(got[n] - base[n] >= -MAX_DROP for n in got)
            print(f"{key}={value}: " + " ".join(f"{n} {got[n] - best_means[n]:+.4f}" for n in got)
                  + f" | mean {gain:+.4f}{' KEEP' if keep else ''}", flush=True)
            if keep:
                best, best_means = trial, got
    result = {"chosen": best, "degraded_searches": degraded[0]}
    for label, setting in (("now", NOW), ("chosen", best)):
        apply(setting)
        for split in ("dev", "test"):
            s = scores(split)
            result[f"{label}/{split}"] = {f"{n}/{g or 'ALL'}": round(float(np.mean([x for gg, x in v if g in (None, gg)])), 4)
                                          for n, v in s.items() for g in [None] + sorted({gg for gg, _ in v})}
    (OUT / "rrf_sweep.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    print("chosen", best, "degraded", degraded[0])
    for key, value in result["now/test"].items():
        d = result["chosen/test"][key] - value
        print(f"test {key:24} {value:.3f} -> {value + d:.3f}")


if __name__ == "__main__":
    main()
