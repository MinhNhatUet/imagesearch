"""Text reranker: a small multilingual cross-encoder (ONNX int8) reads query and caption together.

Model: cross-encoder/mmarco-mMiniLMv2-L12-H384-v1 (Apache-2.0) in db/models/reranker-minilm/.
"""
from __future__ import annotations

import logging
import os
import threading

import numpy as np

from .. import config

MODEL_DIR = config.DATA / "models" / "reranker-minilm"
MAX_TOKENS = 48  # p90 134 ms for 20 candidates on 6 threads; 64 tokens: 185 ms (2026-11-26)
DEPTH = int(os.environ.get("IMGSEARCH_RERANK_DEPTH", "20"))
# Retrieval rank 1 : reranker rank WEIGHT, chosen on the dev half (eval.rerank_ab report 48 whole).
WEIGHT = float(os.environ.get("IMGSEARCH_RERANK_WEIGHT", "0.25"))
# Off since 2026-11-26 (user: RRF only): Recall@10 moved by about 0.01 either way and one user's p90 went 81 -> 241 ms.
ENABLED = os.environ.get("IMGSEARCH_RERANK", "0") == "1"


def document(hit: dict) -> str:
    return ", ".join(hit["entity_names"][:2]) + ". " + " ".join(hit["captions"])


def reorder(scores: list[list[float]], weight: float | None) -> list[int]:
    """New order of the candidates. `scores` holds one list per intent over the same candidates, in
    their retrieval order. Retrieval rank and reranker rank are fused (weight None: reranker only),
    then the intents take turns so one request cannot fill the page."""
    n = len(scores[0]) if scores else 0
    per_intent = []
    for s in scores:
        rank = {i: place for place, i in enumerate(sorted(range(n), key=lambda i: -s[i]))}
        fused = lambda i: (1 / (10 + rank[i])) if weight is None else 1 / (10 + i) + weight / (10 + rank[i])
        per_intent.append(sorted(range(n), key=lambda i: -fused(i)))
    out: list[int] = []
    for depth in range(n):
        for order in per_intent:
            if order[depth] not in out:
                out.append(order[depth])
    return out


def rerank_hits(model: Reranker, query: str, hits: list[dict]) -> list[dict] | None:
    """The first model.depth hits reordered, the rest after them. None = another request holds the
    reranker or it failed: the caller keeps the retrieval order, so load never queues behind it."""
    # shortcut: one rerank at a time; add workers or a GPU when concurrent requests must be reranked.
    if not model.lock.acquire(blocking=False):
        return None
    try:
        head = hits[:model.depth]
        order = reorder([model.scores(query, head)], model.weight) if head else []
        return [head[i] for i in order] + hits[model.depth:]
    except Exception:  # ranking is optional: the search answers without it
        logging.getLogger(__name__).exception("rerank failed")
        return None
    finally:
        model.lock.release()


def load_reranker() -> Reranker | None:
    if not ENABLED:
        return None
    try:
        return Reranker()
    except Exception:  # model not downloaded: search works as before
        logging.getLogger(__name__).exception("reranker not loaded")
        return None


class Reranker:
    depth, weight = DEPTH, WEIGHT

    def __init__(self, threads: int = 6):
        self.lock = threading.Lock()
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.tokenizer = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=MAX_TOKENS)
        self.tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        self.session = ort.InferenceSession(str(MODEL_DIR / "onnx" / "model_quint8_avx2.onnx"), options,
                                            providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}

    def scores(self, query: str, hits: list[dict]) -> list[float]:
        if not hits:
            return []
        enc = self.tokenizer.encode_batch([(query, document(h)) for h in hits])
        feed = {"input_ids": np.array([e.ids for e in enc]), "attention_mask": np.array([e.attention_mask for e in enc]),
                "token_type_ids": np.array([e.type_ids for e in enc])}
        out = self.session.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0]
        return [round(float(x), 4) for x in out[:, 0]]
