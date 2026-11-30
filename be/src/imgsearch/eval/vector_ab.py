"""Caption-vector models on today's corpus: exact cosine search over caption_document, text branch only.

  encode KEY   embed every approved caption (kept in db/embeddings/ab-KEY.npz)
  score        Recall@10 of each embedded model and of e5-small on the single-intent descriptive sets

Vietnamese models read word-segmented text (underthesea). Run with imgsearch-api stopped: memory.
Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.vector_ab encode KEY | score
"""
from __future__ import annotations

import json
import sys
import time

import numpy as np

from .. import config, records
from ..embed.encoders import TextEncoder

CANDIDATES = {
    "vn-dvt": {"hf": "dangvantuan/vietnamese-embedding", "segment": True},
    "vn-bkai": {"hf": "bkai-foundation-models/vietnamese-bi-encoder", "segment": True},
    "e5-small": {"hf": "intfloat/multilingual-e5-small", "segment": False},
}
# e5-small: the caption vectors the service already has
store = lambda key: config.DATA / "embeddings" / (f"{key}.npz" if key == "e5-small" else f"ab-{key}.npz")


def encoder(key: str):
    spec = {"kind": "text", "pooling": "mean", "query_prefix": "", "doc_prefix": "", "dim": 768,
            **config.MODELS.get(key, {}), **CANDIDATES[key]}
    config.MODELS[key] = spec
    model = TextEncoder(key)
    if not spec["segment"]:
        return model, lambda texts: texts
    from underthesea import word_tokenize
    return model, lambda texts: [word_tokenize(t, format="text") for t in texts]


def corpus() -> tuple[list[str], list[str]]:
    docs = {r["image_id"]: records.caption_document(r) for r in records.load_images()}
    ids = sorted(docs)
    return ids, [docs[i] for i in ids]


def encode(key: str) -> None:
    ids, docs = corpus()
    model, prepare = encoder(key)
    order = np.argsort([len(d) for d in docs])  # similar lengths in a batch: less padding
    vectors = None
    t0 = time.time()
    for start in range(0, len(order), 64):
        part = order[start:start + 64]
        got = model._encode([model.spec["doc_prefix"] + t for t in prepare([docs[i] for i in part])], 256)
        if vectors is None:
            vectors = np.zeros((len(ids), got.shape[1]), np.float32)
        vectors[part] = got
        if start % 6400 == 0:
            print(key, start, f"{time.time() - t0:.0f}s", flush=True)
    np.savez(store(key), ids=np.array(ids), vectors=vectors)
    print(key, "done", len(ids), f"{time.time() - t0:.0f}s")


def queries() -> list[tuple[str, str, str, set]]:
    """(set/group, split, query, relevant) for single-intent queries; entity queries show what names lose."""
    load = lambda p: [json.loads(l) for l in p.open(encoding="utf-8")]
    sub = {t["query"]: t.get("subtype") for t in load(config.DATA / "eval" / "testset_intents_v1.jsonl")}
    out = []
    for name in ("intents_v1", "v2", "free", "human"):
        for r in load(config.DATA / "eval" / "router" / "rerank" / f"{name}.jsonl"):
            group = sub.get(r["q"]) if name == "intents_v1" and r["group"] == "single" else r["group"]
            if group in ("visual", "aspect", "entity", "single", "name_plain"):
                out.append((f"{name}/{group}", r["split"], r["q"], set(r["relevant"])))
    return out


def score() -> None:
    tests = queries()
    result = {}
    for key in CANDIDATES:
        if not store(key).exists():
            continue
        z = np.load(store(key))
        ids, vectors = z["ids"], z["vectors"]
        model, prepare = encoder(key)
        ms, got = [], {}
        for group, split, query, relevant in tests:
            t0 = time.perf_counter()
            v = model.encode_queries(prepare([query]))[0]
            ms.append((time.perf_counter() - t0) * 1000)
            sims = vectors @ v
            top = ids[np.argsort(-sims)[:10]]
            got.setdefault((group, split), []).append(len(relevant & set(top)) / min(10, len(relevant)))
        result[key] = {f"{g}/{s}": [round(float(np.mean(v)), 3), len(v)] for (g, s), v in sorted(got.items())}
        result[key]["encode_query_ms_p90_pytorch"] = round(float(np.percentile(ms, 90)))
    (config.DATA / "eval" / "router" / "rerank" / "vector_ab.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    keys = list(result)
    print("caption-only Recall@10".ljust(32), *[k.rjust(9) for k in keys])
    for row in result[keys[0]]:
        print(row.ljust(32), *[str(result[k].get(row, ["-"])[0] if isinstance(result[k].get(row), list) else result[k].get(row)).rjust(9) for k in keys])


if __name__ == "__main__":
    encode(sys.argv[2]) if sys.argv[1] == "encode" else score()
