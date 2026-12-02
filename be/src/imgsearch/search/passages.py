"""Layer 2 of the knowledge plan: find the entity a question is about by the meaning of passages.

Passages (external.passages): Wikipedia leads and full-page passages of each place and of the
person it is for, and the sentences of the image's source articles that mention the entity.
The query vector is the e5-small vector the caption branch already computed (nothing more is
encoded); since 2026-11-24 the passages live in their own Qdrant collection (one extra query).

An entity is returned when its best passage scores at least MIN_SIM (cosine) and at least the
best image caption's score + MARGIN (checked by the service on the caption branch's own answer,
no extra call); its images are then put first. Thresholds set on the knowledge test set and
checked for no loss on the intent and v2 sets (plan doc 8.16).
"""
from __future__ import annotations

import json
import os

import numpy as np

from .. import config

DIR = config.DATA / "external" / "passages"
MIN_SIM = float(os.environ.get("IMGSEARCH_PASSAGE_MIN", "0.87"))
TOP = int(os.environ.get("IMGSEARCH_PASSAGE_TOP", "5"))
# A passage must match the query at least as well as the best image caption does (+ MARGIN):
# otherwise the photos already explain the query, which then describes what a photo shows
# ("cửa sổ hoa hồng tròn trên tường vàng nhà thờ"), not a fact about a place. Offline, on the
# knowledge set vs the 1,441 intent + v2 queries at MIN_SIM 0.87: without it 96/161 answers first
# but 265 ordinary queries fired; with margin 0: 68/161 and 34.
MARGIN = float(os.environ.get("IMGSEARCH_PASSAGE_MARGIN", "0.0"))
SOURCES = set(os.environ.get("IMGSEARCH_PASSAGE_SOURCES", "wiki").split(","))


class PassageIndex:
    """Passages in their own Qdrant collection (config.PASSAGE_COLLECTION, filled by
    external.passages upload); the local matrix only when that collection is missing."""

    def __init__(self, client=None):
        self.client, self.meta = None, []
        self.matrix = np.zeros((0, 384), np.float32)
        try:
            from qdrant_client import QdrantClient
            client = client or QdrantClient(url=config.QDRANT_URL, api_key=config.QDRANT_API_KEY, prefer_grpc=True, timeout=5)
            if client.collection_exists(config.PASSAGE_COLLECTION):
                self.client = client
                return
        except Exception:  # noqa: BLE001 - Qdrant down at start: fall back to the files
            pass
        if not (DIR / "meta.jsonl").exists() or not (DIR / "vectors.npy").exists():
            return
        meta = [json.loads(line) for line in (DIR / "meta.jsonl").open(encoding="utf-8")]
        vectors = np.load(DIR / "vectors.npy")
        keep = [i for i, m in enumerate(meta) if m["source"] in SOURCES]
        self.meta = [meta[i] for i in keep]
        self.matrix = np.ascontiguousarray(vectors[keep].astype(np.float32))

    def _candidates(self, vector) -> list[tuple[float, dict]]:
        """(cosine, passage) with cosine >= MIN_SIM, best first, at most 200."""
        if self.client is not None:
            from qdrant_client import models
            res = self.client.query_points(
                config.PASSAGE_COLLECTION, query=list(map(float, vector)), limit=200, score_threshold=MIN_SIM,
                query_filter=models.Filter(must=[models.FieldCondition(key="source", match=models.MatchAny(any=sorted(SOURCES)))]),
                with_payload=True)
            return [(p.score, p.payload) for p in res.points]
        if not len(self.meta):
            return []
        sims = self.matrix @ np.asarray(vector, np.float32)
        n = min(200, len(sims))
        idx = np.argpartition(-sims, n - 1)[:n]
        return [(float(sims[i]), self.meta[i]) for i in idx[np.argsort(-sims[idx])] if sims[i] >= MIN_SIM]

    def search(self, vector, adds=None) -> list[tuple[str, float, dict]]:
        """Up to TOP (entity_id, best cosine, best passage) with cosine >= MIN_SIM.
        `adds(entity_id, passage_text)`, when given, must accept the passage: it checks that the
        passage says something about the query that the entity's own name and captions do not
        (a description of what a photo shows matched a page describing the building)."""
        best: dict[str, tuple[float, dict]] = {}
        for s, m in self._candidates(vector):
            for e in m["entity_ids"]:
                if e not in best and (adds is None or adds(e, m["text"])):
                    best[e] = (s, m)
            if len(best) >= TOP:
                break
        return [(e, s, m) for e, (s, m) in sorted(best.items(), key=lambda x: -x[1][0])][:TOP]
