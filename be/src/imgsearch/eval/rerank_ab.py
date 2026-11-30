"""Offline test of a text reranker over the top 50 of the running API.

  cands            fetch candidates for the test sets (API) into db/eval/router/rerank/
  latency          time one query at several candidate counts
  score N          score the top 30 of every query, texts cut to N tokens
  report N KEY     choose depth and blend weight on the dev half; KEY is "scores" or "whole"

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.rerank_ab STEP
"""
from __future__ import annotations

import json
import sys
import time

import httpx
import numpy as np

from .. import config
from ..search import rerank
from ..search.rerank import Reranker, reorder
from .router_ab import DIR

OUT = DIR / "rerank"
SCORED_DEPTH = 30


def load(path):
    return [json.loads(l) for l in path.open(encoding="utf-8")]


def cands() -> None:
    tasks = {t["qid"]: t for t in load(DIR / "human_tasks_v1.jsonl")}
    typed = json.loads((DIR / "human_recall_rows.json").read_text(encoding="utf-8"))
    sets = {"human": [(r["query"], tasks[r["qid"]]["relevant"], r["group"], r["split"]) for r in typed],
            "free": [(t["query"], t["relevant"], t["group"], t["split"]) for t in load(DIR / "paraphrase_v1.jsonl")]}
    for name, file in (("intents_v1", "testset_intents_v1.jsonl"), ("v2", "testset_v2.jsonl")):
        rows = [(t["query"], t["relevant"], t["type"], "dev" if i % 2 == 0 else "test")
                for i, t in enumerate(load(DIR.parent / file))]
        # v2 "specific" and "entity" are at 0.99 already; every fourth keeps the run small
        sets[name] = [r for i, r in enumerate(rows) if r[2] not in ("specific", "entity") or i % 4 < 2]
    client = httpx.Client(timeout=60, headers=config.api_headers())
    for name, rows in sets.items():
        with (OUT / f"{name}.jsonl").open("w", encoding="utf-8") as f:
            for query, relevant, group, split in rows:
                got = {k: client.get("http://127.0.0.1:8100/search", params={"q": query, "k": k}).raise_for_status().json()
                       for k in (10, 50)}
                f.write(json.dumps({"q": query, "relevant": relevant, "group": group, "split": split,
                                    "intents": got[50]["intents"], "top10": [h["image_id"] for h in got[10]["hits"]],
                                    "hits": [{k: h[k] for k in ("image_id", "entity_names", "captions")}
                                             for h in got[50]["hits"]]}, ensure_ascii=False) + "\n")
        print(name, len(rows), flush=True)


def latency(threads: int) -> None:
    model = Reranker(threads=threads)
    rows = load(OUT / "intents_v1.jsonl")[::13][:40]
    for depth in (10, 20, 30):
        ms = []
        for r in rows:
            t0 = time.perf_counter()
            model.scores(r["q"], r["hits"][:depth])
            ms.append((time.perf_counter() - t0) * 1000)
        print(f"threads={threads} depth={depth} p50 {np.percentile(ms, 50):.0f} ms p90 {np.percentile(ms, 90):.0f} ms", flush=True)


def score(max_tokens: int) -> None:
    rerank.MAX_TOKENS = max_tokens
    model = Reranker(threads=6)
    for path in sorted(OUT.glob("*.jsonl")):
        if "." in path.stem:  # an earlier .scored file
            continue
        with (OUT / f"{path.stem}.t{max_tokens}.jsonl").open("w", encoding="utf-8") as f:
            for r in load(path):
                hits = r["hits"][:SCORED_DEPTH]
                r["whole"] = [model.scores(r["q"], hits)]
                r["scores"] = [model.scores(q, hits) for q in r["intents"]] if len(r["intents"]) > 1 else r["whole"]
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print("scored", path.stem, flush=True)


def recall(ids, relevant) -> float:
    return len(set(ids) & set(relevant)) / min(10, len(relevant))


def report(max_tokens: int, key: str) -> None:
    data = {p.name.split(".")[0]: load(p) for p in sorted(OUT.glob(f"*.t{max_tokens}.jsonl"))}
    print(f"max_tokens={max_tokens} multi-intent scored by {'each intent' if key == 'scores' else 'the whole query'}")

    def run(r, depth, weight):
        order = reorder([s[:depth] for s in r[key]], weight)
        return recall([r["hits"][i]["image_id"] for i in order[:10]], r["relevant"])

    def mean(rows, fn):
        return float(np.mean([fn(r) for r in rows])) if rows else float("nan")
    base = lambda r: recall(r["top10"], r["relevant"])
    grid = [(d, w) for d in (20, 30) for w in (0.25, 0.5, 1, 2, 4, None)]
    dev = {name: [r for r in rows if r["split"] == "dev"] for name, rows in data.items()}
    gain = {c: float(np.mean([mean(v, lambda r: run(r, *c)) - mean(v, base) for v in dev.values()])) for c in grid}
    for c in sorted(grid, key=lambda c: -gain[c])[:6]:
        print(f"dev mean gain depth={c[0]} weight={c[1]} {gain[c]:+.4f}")
    for depth in (20, 30):
        best = max((c for c in grid if c[0] == depth), key=gain.get)
        print(f"\nbest on dev at depth {depth}: weight={best[1]}")
        for name, rows in data.items():
            for group in [None] + sorted({r["group"] for r in rows}):
                line = f"  {name:10} {group or 'ALL':9}"
                for split in ("dev", "test"):
                    v = [r for r in rows if r["split"] == split and group in (None, r["group"])]
                    line += f" {split} n={len(v):3} {mean(v, base):.3f}->{mean(v, lambda r: run(r, *best)):.3f}"
                print(line)


if __name__ == "__main__":
    step, args = sys.argv[1], sys.argv[2:]
    if step == "cands":
        cands()
    elif step == "latency":
        latency(int(args[0]))
    elif step == "score":
        score(int(args[0]))
    else:
        report(int(args[0]), args[1])
