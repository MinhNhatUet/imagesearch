"""Basic search: encode the query, run the retrieval branches in Qdrant, fuse with weighted RRF.

No LLM is involved on this path. Every Qdrant request carries the tenant filter.

Latency design:
  - Each encoder has one worker that encodes whatever queries are waiting as a
    single batch, so throughput rises under load instead of threads fighting for CPU.
  - The caption and lexical branches are required. The image-text branch has a
    deadline; when its encoder cannot answer in time the request is served
    without it and marked degraded.
"""
from __future__ import annotations

import os
import threading
import time
from .. import config
from ..graph.era_view import EraView, MODES as ERA_MODES
from ..graph.store import open_store
from .batcher import Batcher
from .entities import EntityLinker
from .multihop import MultiHop
from .rerank import load_reranker, rerank_hits
from .service_common import CAPTION_MAX_BATCH, DEFAULT_ERA, IMAGE_MAX_BATCH, MAX_BATCH, RESULT_CACHE_SIZE, _negated, split_negation
from .spelling import Speller
from collections import OrderedDict
from qdrant_client import QdrantClient
from .service_core import _Core
from .service_modes import _Modes
from .service_query import _Query
from .service_common import *  # noqa: F401,F403  re-exported: callers import them from search.service
from .service_common import _negated  # noqa: F401
from .service_common import _material, find_material
from . import intents
from .batcher import Batcher  # noqa: F401


class SearchService(_Query, _Modes, _Core):
    hidden_points: frozenset = frozenset()  # point ids an admin took down (set_hidden)
    reranker = None  # search/rerank.py; None = off or the model is not on disk
    active = 0  # searches being computed now (guarded by result_lock)

    def __init__(self):
        cores = os.cpu_count() or 2
        self.client = QdrantClient(url=config.QDRANT_URL, api_key=config.QDRANT_API_KEY, prefer_grpc=True, timeout=5)
        self.caption_encoder = self._query_encoder(config.CAPTION_MODEL, config.CAPTION_QUERY_THREADS)
        self.image_text_encoder = self._query_encoder(config.IMAGE_QUERY_MODEL, config.IMAGE_QUERY_THREADS)
        # PyTorch, whole model: only uploaded images need it, so it is loaded by the first one.
        self._image_encoder, self._image_lock = None, threading.Lock()
        # The caption encoder is on every request's critical path; the image-text encoder is
        # optional and slow, so it gets fewer cores and small batches: a short run finishes
        # within the deadline instead of holding the CPU for queries that will be shed.
        onnx_caption = type(self.caption_encoder).__name__ == "OnnxTextEncoder"  # session.run is thread-safe
        self.cap_batcher = Batcher(self.caption_encoder.encode_queries, CAPTION_MAX_BATCH if onnx_caption else MAX_BATCH,
                                   max(1, cores * 3 // 8), config.CAPTION_QUERY_WORKERS if onnx_caption else 1)
        self.img_batcher = Batcher(self.image_text_encoder.encode_queries, IMAGE_MAX_BATCH, max(1, cores // 4))
        self.results: OrderedDict[tuple, dict] = OrderedDict()
        self.result_lock = threading.Lock()
        self.result_generation = 0
        self.cap_batcher.submit("khởi động").result()  # warm both models
        self.img_batcher.submit("khởi động").result()
        self.reranker = load_reranker()
        self.reload_metadata()

    def reload_metadata(self) -> dict:
        """Re-read entity names and the graph after offline/update.sh; vectors live in Qdrant."""
        from .. import serving
        from ..index.qdrant_index import point_id
        serving.refresh()  # PostgreSQL copy of names, attributes, wiki pages (files when it is down)
        self.view_by_point = {point_id(a["image_id"]): set(a["view"]) for a in serving.image_attributes()}
        protected = self._names_with_connectors()
        linker = EntityLinker()
        self.speller = Speller()
        enabled = config.graph_enabled()
        store, backend, fallback = open_store() if enabled else (None, "", "")
        views = {m: EraView(store, m) for m in ERA_MODES} if enabled else {}
        for view in views.values():
            view.warm()
        # unknown connector words guessed with the caption encoder (hop_connectors.py); IMGSEARCH_HOP_GUESS=0: rules only
        guess = self.caption_encoder if os.environ.get("IMGSEARCH_HOP_GUESS", "1") != "0" else None
        multihops = {m: MultiHop(view, linker, guess) for m, view in views.items()}
        multihop = multihops.get(DEFAULT_ERA) or multihops.get("cu")  # "cu_moi" plans with the old system first
        old_store = getattr(self, "graph_store", None)
        self.display_names = self._display_names()
        from .facts import FactIndex
        from .knowledge import KnowledgeIndex, NumberIndex, PersonIndex
        from .passages import PassageIndex
        self.knowledge = KnowledgeIndex()
        self.persons = PersonIndex()
        self.numbers = NumberIndex()
        self.facts = FactIndex(store) if store is not None else None
        self.passages = PassageIndex(getattr(self, "client", None))
        self.protected_names, self.linker, self.multihop, self.multihops = protected, linker, multihop, multihops  # swap together
        self.__dict__.pop("_entity_by_label", None)  # labels of the new graph (_superlative_first)
        self.graph_store, self.graph_backend, self.graph_fallback = store, backend, fallback
        if old_store is not None and old_store is not store and hasattr(old_store, "close"):
            # Requests started before the swap may still use the old planner: close its driver later.
            threading.Timer(60, old_store.close).start()
        with self.result_lock:  # answers computed against the old index or names are dropped
            self.results.clear()
            self.result_generation += 1
        return {"entity_names": len(linker.names), "graph_enabled": enabled,
                "graph_nodes": len(store.nodes) if store else 0, "graph_backend": backend,
                "graph_fallback": fallback, "graph_stale": bool(getattr(store, "stale", False)),
                "approved_images": config.approved_image_count(), "graph_min_images": config.GRAPH_MIN_IMAGES}

    def search_text(self, query: str, k: int = 10, tenant: str = config.DEFAULT_TENANT,
                    branches: tuple[str, ...] = ("cap", "img", "bm25"), split_intents: bool = True,
                    use_graph: bool = True, rerank: bool = True, era: str = DEFAULT_ERA) -> dict:
        """Answers a repeated request from the result cache. The key holds the tenant and every
        switch; degraded answers are not stored; reload_metadata (run after each index update)
        empties the cache, so a cached answer is never older than the index."""
        query = " ".join(query.split())
        positive, negatives = split_negation(query)
        if negatives:
            return self._without(positive, negatives, k, tenant, branches, split_intents, use_graph, rerank, era)
        material = find_material(query)
        if material and getattr(_material, "word", None) is None and len(intents.split(query)) == 1:
            return self._with_material(query, material, k, tenant, branches, split_intents, use_graph, rerank, era)
        if era == "cu_moi":
            return self._old_then_new(query, k, tenant, branches, split_intents, use_graph, rerank)
        key = (tenant, query, k, branches, split_intents, use_graph, rerank, era, getattr(_negated, "ids", frozenset()),
               getattr(_material, "word", None))
        t0 = time.perf_counter()
        with self.result_lock:
            cached = self.results.get(key)
            if cached is not None:
                self.results.move_to_end(key)
        if cached is not None:
            return {**cached, "cached": True, "timings_ms": {"total": round((time.perf_counter() - t0) * 1000, 2)}}
        generation = self.result_generation
        model = self.reranker if rerank else None
        with self.result_lock:
            self.active += 1
        try:
            result = self._search_text(query, max(k, model.depth) if model else k, tenant, branches, split_intents, use_graph, era)
            reranked = skipped = False
            if model:
                t1 = time.perf_counter()
                # Only with the machine to itself: at 10 concurrent searches reranking took p90 past
                # 400 ms while reaching under 10% of them (2026-11-26).
                hits = rerank_hits(model, result["query"], result["hits"]) if self.active == 1 else None
                reranked, skipped = hits is not None, hits is None
                result["hits"] = (hits if reranked else result["hits"])[:k]
                spent = round((time.perf_counter() - t1) * 1000, 1)
                result["timings_ms"] = {**result["timings_ms"], "rerank": spent,
                                        "total": round(result["timings_ms"]["total"] + spent, 1)}
        finally:
            with self.result_lock:
                self.active -= 1
        result["reranked"] = reranked
        result["hits"] = self._superlative_first(query, result["hits"], tenant, bool(result.get("multihop")))
        # An answer that skipped the busy reranker is not stored: the next asker may get it ranked.
        if RESULT_CACHE_SIZE and not result["degraded"] and not skipped:
            with self.result_lock:
                if generation == self.result_generation:  # no reload happened while this was computed
                    self.results[key] = result
                    if len(self.results) > RESULT_CACHE_SIZE:
                        self.results.popitem(last=False)
        return {**result, "cached": False}
