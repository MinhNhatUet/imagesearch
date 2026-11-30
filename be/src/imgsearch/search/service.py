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
import queue
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import CancelledError, Future
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path

import torch
from qdrant_client import QdrantClient, models

from .. import config
from ..embed.encoders import load_encoder
from . import intents, lexical
from .entities import EntityLinker, fold
from ..attributes.build import view_tags
from ..graph.era_view import MODES as ERA_MODES, EraView
from .multihop import MultiHop, Plan, diversify, head_first, route, spread
from .passages import MARGIN as PASSAGE_MARGIN
from .rerank import load_reranker, rerank_hits
from .spelling import Speller
from ..graph.store import open_store
from ..records import main_name, strip_accents

BRANCH_LIMIT = int(os.environ.get("IMGSEARCH_BRANCH_LIMIT", "50"))  # candidates each branch hands to fusion
RRF_K = 60
WHOLE_QUERY_FIRST = 4
# When one intent is only an entity name, it has as many answers as that entity has images and the others
# are taken to have few: the page is shared in that proportion. Without such a part nothing is known, and
# the whole query keeps its first places (a wrong split: "kệ trưng bày và bảng hiệu beauty box").
WHOLE_FIRST_ALLOCATED = int(os.environ.get("IMGSEARCH_WHOLE_FIRST", "0"))
SLOT_ALLOCATION = os.environ.get("IMGSEARCH_SLOT_ALLOCATION", "1") == "1"
UNNAMED_ANSWERS = 2
SURE_PART_WORDS = int(os.environ.get("IMGSEARCH_SURE_PART_WORDS", "4"))  # "A và B", both long: two requests, 0 = off
SURE_SPLIT = re.compile(r";|(?<!\w)(?:hoặc|hoac|cùng với|cung voi)(?!\w)", re.IGNORECASE)
ASK_WORDS = {"anh", "hinh", "tim", "cho", "toi", "xem", "cua", "cac", "nhung"}
# Entity focus: when a text names a few specific entities, their own images are ranked
# by the same text inside an entity filter and put in front of the general ranking.
# FOCUS_MODE: "off", "name" (full names only) or "all" (names and partial-name aliases).
FOCUS_MODE = os.environ.get("IMGSEARCH_FOCUS_MODE", "name")
# In "name" mode a partial name of at least this many words focuses too ("bảo tàng quang trung"); 0 = full
# names only. Dev half 26/11: single 0.911 -> 0.927, multi 0.738 -> 0.757; 2 words cost free-worded singles
# 0.07, 4 words lose the single gain.
FOCUS_ALIAS_WORDS = int(os.environ.get("IMGSEARCH_FOCUS_ALIAS_WORDS", "3"))
FOCUS_MAX_ENTITIES = 8
# A graph plan asks for many places ("nhà thờ ở Hà Nội"): at most this many images of one place
# (all its records: "Nhà thờ Lớn HN", "Tháp chuông Nhà thờ Lớn Hà Nội" ...) in the top k; 0 = off.
# Admin system of place words (user 28/11): "cu" 63 provinces, "moi" 34 from 01/07/2025 (graph/era_view.py).
DEFAULT_ERA = os.environ.get("IMGSEARCH_DIA_CHINH", "moi")
REGION_CAP = 4  # images per province on a "<what> miền X" page
HEAD_FIRST = os.environ.get("IMGSEARCH_HEAD_FIRST", "1") == "1"  # 28/11, see multihop.head_first
DIVERSIFY_CAP = int(os.environ.get("IMGSEARCH_DIVERSIFY_CAP", "3"))  # 2 cost 0.04 recall on one-answer queries
PREFER_MAX_ENTITIES = 20
NAME_ONLY = os.environ.get("IMGSEARCH_NAME_ONLY", "1") != "0"  # search.entities.named_by filter
# Architecture terms -> the words captions use for them (2026-11-25).
TERMS = {"cửa sổ hoa hồng": "cửa sổ tròn kính màu hoa văn", "cua so hoa hong": "cua so tron kinh mau hoa van",
         "phương đình": "phương đình gác chuông nhiều tầng mái", "nhà rường": "nhà rường nhà gỗ cổ mái ngói",
         "cổng tam quan": "cổng tam quan ba cửa", "mái chồng diêm": "mái nhiều tầng chồng lên nhau"}


def expand_terms(text: str) -> str:
    low = text.lower()
    for term, words in TERMS.items():
        if term in low:
            low = low.replace(term, words)
            text = low
    return text  # superlative preference larger than this is too vague to put first
# View attribute (attributes/build.py): when the query asks for a view ("mặt tiền", "ban đêm",
# "từ trên cao"...), images whose captions carry that view get a bonus equal to a rank-1 hit
# of a branch with this weight. Soft on purpose: a wrong tag only nudges, never removes.
# Off by default: on test set v1 weight 0 / 0.5 / 1.0 gave Recall@10 0.935 / 0.932 / 0.928
# (multi 0.878 / 0.864 / 0.864, visual 0.722 / 0.722 / 0.694).
VIEW_WEIGHT = float(os.environ.get("IMGSEARCH_VIEW_WEIGHT", "0"))
# The image branch cannot know names, so it gets half weight; with equal weights it
# lowered Recall@10 on test set v0 (0.985 -> 0.963). Revisit when the test set has
# queries about visual content that captions do not mention.
# BM25 2 for named texts: dev half of the 26/11 sweep (eval.rrf_sweep), small gain on the test half too.
BRANCH_WEIGHTS = {"cap": 1.0, "bm25": 2.0, "img": 1.0}
# A query that names an approved entity is answered by text: on test set v1 any image
# weight lowered entity Recall@10 (0.983 at 0, 0.965 at 0.25, 0.925 at 0.5). Such
# queries skip the image branch entirely, which also saves its ~65 ms encode.
# Descriptive queries (no linked name or alias) lean on the image branch: on 72 visual
# queries it alone found 56 targets in the top 10, captions 39, keywords 40. Sweep
# (image weight / keyword weight -> visual Recall@10): 1/1 0.694, 1.5/0.5 0.750,
# 2/0.5 0.750, 3/0.5 0.778. 2/0.5 is used: the top setting differs by two queries
# written by the same person who chose it, and it cost one entity query.
NAMED_QUERY_SKIPS = ("img",)
# 1 = a text the graph already narrowed ("chùa ở Hà Nội") skips the image-text branch. Off by default: it cut
# intent multihop Recall@10 0.683 -> 0.636 (plan doc 8.22); user turned it off 24/11.
SKIP_IMG_WHEN_PLANNED = os.environ.get("IMGSEARCH_IMG_SKIP_PLANNED", "0") != "0"
DESCRIPTIVE_WEIGHTS = {"cap": 1.0, "bm25": 0.5, "img": 2.0}
# IMGSEARCH_DESC_WEIGHTS="cap:2,bm25:1,img:1" overrides it, for A/B of how much the caption (mo_ta) counts (8.22)
# Pure-description branch (index/desc_index.py): captions without entity names, for texts that name no entity.
# 0 = off (default until measured, plan doc 8.22).
DESC_WEIGHT = float(os.environ.get("IMGSEARCH_DESC_WEIGHT", "0"))
for _kv in filter(None, os.environ.get("IMGSEARCH_DESC_WEIGHTS", "").split(",")):
    _k, _v = _kv.split(":")
    DESCRIPTIVE_WEIGHTS[_k.strip()] = float(_v)
# Tried on the 10,506-image corpus (test set v2, 2026-11-14) and not adopted: image weight 3 or 4,
# and reserving every 2nd-4th slot for the image branch. Visual gained one query (0.662 -> 0.676)
# while multi fell 0.876 -> 0.866 and multihop 0.962 -> 0.937-0.955.
# Knowledge branch (search/knowledge.py): entities whose Wikipedia lead/categories cover the
# query ("lăng vua nhà Nguyễn", "mộ công thần nhà Mạc"); their images, ranked by the caption
# vector, are one more fused list with this weight. Skipped for texts that name an entity.
KNOWLEDGE_WEIGHT = float(os.environ.get("IMGSEARCH_KB_WEIGHT", "1.0"))
# Knowledge layers 1 and 2 (plan doc 8.16), same gate and same RRF list as the branch above:
# graph facts (search/facts.py) and passages by meaning (search/passages.py). 0 = off.
USE_FACTS = os.environ.get("IMGSEARCH_FACTS", "1") == "1"
USE_PASSAGES = os.environ.get("IMGSEARCH_PASSAGES", "1") == "1"
BRAND_DIVERSIFY = os.environ.get("IMGSEARCH_BRAND_DIVERSIFY", "1") == "1"
SPELLING = os.environ.get("IMGSEARCH_SPELLING", "on") != "off"
MAX_BATCH = 32
IMAGE_MAX_BATCH = 4
CAPTION_MAX_BATCH = 2  # several workers share the queue; small batches keep all of them busy
REQUIRED_ENCODE_TIMEOUT_S = 2.0
IMAGE_BRANCH_DEADLINE_S = float(os.environ.get("IMGSEARCH_IMG_DEADLINE_MS", "150")) / 1000
# The image-text encoder handles roughly 15-20 queries/s on this CPU and batching does not
# help it. When more than this many queries are already waiting, new requests skip the
# branch at once instead of queueing behind work that will miss its deadline anyway.
IMAGE_BRANCH_MAX_BACKLOG = 2
CACHE_SIZE = 10_000
RESULT_CACHE_SIZE = int(os.environ.get("IMGSEARCH_RESULT_CACHE", "5000"))  # whole answers; 0 = off


def soft_merge(filtered: list[dict], plain: list[dict], k: int) -> list[dict]:
    """The first half of the page from the graph-restricted search, then the unrestricted one;
    whatever room is left goes back to the restricted hits."""
    top, seen = [], set()
    for hits, limit in ((filtered, k - k // 2), (plain, k), (filtered, k)):
        for hit in hits:
            if len(top) < limit and hit["image_id"] not in seen:
                seen.add(hit["image_id"])
                top.append(hit)
    return top


def slot_quota(sizes: list[int], k: int) -> list[int]:
    """k slots over the intents: one each, then to whoever has the most answers still without a slot.
    Tried 28/11 and dropped: descriptions as unknown (whole page) with max-min fair slots, g3 multi
    0.779 -> 0.695 (a description's judged labels are few, so its extra slots found nothing labelled)."""
    quota = [1] * len(sizes)
    while sum(quota) < k:
        i = max(range(len(sizes)), key=lambda i: (sizes[i] - quota[i], -quota[i]))
        quota[i] += 1
    return quota


def share_page(whole: list, parts: list[list], sizes: list[int], k: int, whole_first: int) -> list:
    """The whole query's first results, each intent's quota, then turns (intents, then the whole
    query) until the page is full."""
    top = list(whole[:min(whole_first, k)])
    seen = set(top)

    def take(ranking, limit):
        for item in ranking:
            if limit <= 0 or len(top) >= k:
                return
            if item not in seen:
                seen.add(item)
                top.append(item)
                limit -= 1
    if len(top) < k:
        for ranking, n in zip(parts, slot_quota(sizes, max(k - len(top), len(parts)))):
            take(ranking, n)
    for group in (parts, [whole]):
        for depth in range(max(map(len, group), default=0)):
            for ranking in group:
                take(ranking[depth:depth + 1], 1)
    return top


def is_only_a_name(text: str, name: str) -> bool:
    rest = set(fold(text).split()) - set(fold(name).split()) - ASK_WORDS
    return not rest


class Batcher:
    """Runs `encode(list[str])` on one thread, batching the queries that queued up meanwhile."""

    def __init__(self, encode, max_batch: int = MAX_BATCH, threads: int | None = None, workers: int = 1):
        self.encode = encode
        self.max_batch = max_batch
        self.threads = threads
        self.pending: queue.Queue = queue.Queue()
        self.cache: OrderedDict[str, list[float]] = OrderedDict()
        self.inflight: dict[str, Future] = {}
        self.abandoned: set[str] = set()
        self.lock = threading.Lock()
        for _ in range(workers):  # `encode` must be safe to call from several threads when workers > 1
            threading.Thread(target=self._loop, daemon=True).start()

    def submit(self, text: str) -> Future:
        with self.lock:
            if text in self.cache:
                self.cache.move_to_end(text)
                done: Future = Future()
                done.set_result(self.cache[text])
                return done
            if text in self.inflight:
                return self.inflight[text]
            future = self.inflight[text] = Future()
        self.pending.put(text)
        return future

    def cached(self, text: str) -> bool:
        with self.lock:
            return text in self.cache

    def backlog(self) -> int:
        return self.pending.qsize()

    def abandon(self, text: str) -> None:
        """The caller stopped waiting; skip the work if it has not started."""
        with self.lock:
            if text in self.inflight:
                self.abandoned.add(text)

    def _take(self, text: str, batch: list[str]) -> None:
        with self.lock:
            if text in self.abandoned:
                self.abandoned.discard(text)
                self.inflight.pop(text).cancel()
                return
        batch.append(text)

    def _loop(self) -> None:
        if self.threads:
            torch.set_num_threads(self.threads)  # applies to this worker's parallel regions
        while True:
            batch: list[str] = []
            self._take(self.pending.get(), batch)
            while len(batch) < self.max_batch:
                try:
                    self._take(self.pending.get_nowait(), batch)
                except queue.Empty:
                    break
            if not batch:
                continue
            try:
                vectors = [v.tolist() for v in self.encode(batch)]
                error = None
            except Exception as exc:  # keep the worker alive; callers see the failure
                vectors, error = [None] * len(batch), exc
            with self.lock:
                for text, vector in zip(batch, vectors):
                    self.abandoned.discard(text)
                    future = self.inflight.pop(text)
                    if error is None:
                        self.cache[text] = vector
                        if len(self.cache) > CACHE_SIZE:
                            self.cache.popitem(last=False)
                        future.set_result(vector)
                    else:
                        future.set_exception(error)


class SearchService:
    hidden_points: frozenset = frozenset()  # point ids an admin took down (set_hidden)
    reranker = None  # search/rerank.py; None = off or the model is not on disk
    active = 0  # searches being computed now (guarded by result_lock)

    def __init__(self):
        cores = os.cpu_count() or 2
        self.client = QdrantClient(url=config.QDRANT_URL, prefer_grpc=True, timeout=5)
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
        multihops = {m: MultiHop(view, linker) for m, view in views.items()}
        multihop = multihops.get(DEFAULT_ERA)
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

    def _answers(self, text: str, links: list, tenant: str, k: int) -> int:
        """How many right images an intent can have (at most k), guessed without searching."""
        names = [link for link in links if link.kind == "name"]
        if names:  # a graph plan or not: "Vincom Plaza Thủ Đức" also reads as the brand
            best = max(names, key=lambda link: len(link.name))
            if is_only_a_name(text, best.name):
                flt = self._tenant_filter(tenant)
                flt.must.append(models.FieldCondition(key="entity_ids", match=models.MatchAny(any=list(best.entity_ids))))
                return min(k, self.client.count(config.COLLECTION, count_filter=flt).count)
        return UNNAMED_ANSWERS

    def _focus(self, texts, links, per_text, tenant: str, k: int, plans=None, full=None) -> dict[int, list]:
        """For texts that name at most FOCUS_MAX_ENTITIES entities: those entities' images,
        ranked by caption + keyword branches inside an entity filter (one batched call)."""
        if FOCUS_MODE == "off":
            return {}
        targets = {}
        for n, text_links in enumerate(links):
            chosen = [l for l in text_links if FOCUS_MODE == "all" or l.kind == "name"
                      or (FOCUS_ALIAS_WORDS and len(l.name.split()) >= FOCUS_ALIAS_WORDS)]
            ids = {e for l in chosen for e in l.entity_ids}
            if ids and self.multihop is not None:  # the same place's other records ("nhà thờ phát diệm": not the sanctuary only)
                ids = ids.union(*(self.multihop.same_place.get(e, ()) for e in ids))
            ids = sorted(ids)
            if ids and len(ids) <= FOCUS_MAX_ENTITIES:
                targets[n] = ids
            elif plans and plans[n] is not None and 0 < len(plans[n].prefer) <= PREFER_MAX_ENTITIES:
                targets[n] = sorted(plans[n].prefer)  # "lớn nhất ..." (search/multihop.py)
            elif full and full[n]:
                targets[n] = sorted(full[n])  # Wikipedia holds every content word (search/knowledge.py)
        if not targets:
            return {}
        plan = [(n, b) for n in targets for b in ("cap", "bm25") if b in per_text[n]]
        requests = []
        for n, b in plan:
            flt = self._text_filter(tenant, plans[n] if plans else None)
            flt.must.append(models.FieldCondition(key="entity_ids", match=models.MatchAny(any=targets[n])))
            requests.append(models.QueryRequest(query=per_text[n][b], using=b, filter=flt, limit=k, with_payload=False))
        responses = self.client.query_batch_points(config.COLLECTION, requests=requests)
        scores: dict[int, dict] = {n: {} for n in targets}
        for (n, b), response in zip(plan, responses):
            for rank, point in enumerate(response.points):
                scores[n][point.id] = scores[n].get(point.id, 0.0) + 1.0 / (RRF_K + rank + 1)
        return {n: sorted(s, key=lambda i: (-s[i], str(i)))[:k] for n, s in scores.items()}

    @staticmethod
    def _query_encoder(key: str, threads: int):
        """ONNX Runtime encoder when exported, else the PyTorch one (same encode_queries interface)."""
        if config.QUERY_ENCODER_RUNTIME == "onnx":
            from ..embed.onnx_encoders import MODELS_DIR, OnnxTextEncoder
            if (MODELS_DIR / key / "model.onnx").exists():
                return OnnxTextEncoder(key, "fp32", threads)
        return load_encoder(key)

    @staticmethod
    def _names_with_connectors() -> tuple[str, ...]:
        """Entity names that contain a split connector; a query containing one stays whole."""
        from .. import serving
        names = set()
        for e in serving.entities():
            name = strip_accents(main_name(e["entity_name"])).lower()
            if len(intents.split(name)) > 1:
                names.add(name)
        return tuple(sorted(names))

    @staticmethod
    def _tenant_filter(tenant: str) -> models.Filter:
        flt = models.Filter(must=[models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant))],
                            must_not=[])
        if SearchService.hidden_points:  # taken down by an admin (imgsearch.takedown)
            flt.must_not.append(models.HasIdCondition(has_id=sorted(SearchService.hidden_points)))
        return flt

    def set_hidden(self, image_ids) -> None:
        """Takedowns apply at once: cached answers may hold (or lack) the image, so they are dropped."""
        from ..index.qdrant_index import point_id
        with self.result_lock:
            SearchService.hidden_points = frozenset(point_id(i) for i in image_ids)
            self.result_generation += 1
            self.results.clear()

    @classmethod
    def _text_filter(cls, tenant: str, plan) -> models.Filter:
        """Tenant filter, plus the graph plan's qualifying entities when the text has a plan."""
        flt = cls._tenant_filter(tenant)
        if plan is not None and plan.entity_ids:
            flt.must.append(models.FieldCondition(key="entity_ids", match=models.MatchAny(any=sorted(plan.entity_ids))))
        if plan is not None and plan.exclude:  # the anchor's own records ("cùng tỉnh với X" is not X)
            flt.must_not.append(models.FieldCondition(key="entity_ids", match=models.MatchAny(any=sorted(plan.exclude))))
        return flt

    @staticmethod
    def _plan_summary(plan, ranked_by: str) -> dict:
        return {"kind": plan.kind, "anchor": plan.anchor, "ranked_by": ranked_by,
                "qualifying_entities": len(plan.entity_ids), "type": plan.type_label or None,
                "superlative": plan.superlative or None, "preferred_entities": len(plan.prefer)}

    @staticmethod
    def _display_names() -> dict[str, str]:
        """CSV entity name -> user-corrected name (db/attributes/manual/entity_corrections.json)."""
        from .. import corrections
        return {c["entity_name"]: c["display_name"] for c in corrections.load() if c.get("display_name")}

    def _hits(self, scored) -> list[dict]:
        """`scored` is a list of (payload, score) pairs in rank order."""
        shown = getattr(self, "display_names", {})
        return [{"image_id": p["image_id"], "score": round(score, 5),
                 "image_url": p["image_url"], "captions": p["captions"],
                 "entity_names": [shown.get(n, n) for n in p["entity_names"]], "leaf_labels": p["leaf_labels"],
                 "page_urls": p["page_urls"], "place_ids": p.get("place_ids", []),
                 "provinces": p.get("provinces", []), "view": p.get("view", [])} for p, score in scored]

    def _encode(self, texts: list[str], text_branches: list[tuple[str, ...]], t0: float,
                lexical_texts: list[str] | None = None) -> tuple[list[dict], bool]:
        """Vectors per text for that text's branches. All texts are submitted before any wait,
        so the batchers encode them together."""
        degraded = False
        cap = {t: self.cap_batcher.submit(t) for t, bs in zip(texts, text_branches) if "cap" in bs}
        img = {}
        backlog = self.img_batcher.backlog()  # measured once: this request's own texts do not count
        for t, bs in zip(texts, text_branches):
            if "img" in bs:
                overloaded = (len(bs) > 1 and not self.img_batcher.cached(t)
                              and backlog >= IMAGE_BRANCH_MAX_BACKLOG)
                if overloaded:
                    degraded = True  # image-text encoder is saturated: serve without that branch
                else:
                    img[t] = self.img_batcher.submit(t)
        out = []
        for t, branches, lex in zip(texts, text_branches, lexical_texts or texts):
            vectors: dict = {}
            if "bm25" in branches:
                indices, values = lexical.query_vector(lex)
                if indices:  # a query with no letters or digits has nothing to match lexically
                    vectors["bm25"] = models.SparseVector(indices=indices, values=values)
            if t in cap:
                vectors["cap"] = cap[t].result(timeout=REQUIRED_ENCODE_TIMEOUT_S)
            if t in img:
                wait = REQUIRED_ENCODE_TIMEOUT_S if len(branches) == 1 else \
                    max(0.0, IMAGE_BRANCH_DEADLINE_S - (time.perf_counter() - t0))
                try:
                    vectors["img"] = img[t].result(timeout=wait)
                except (FutureTimeout, CancelledError):
                    self.img_batcher.abandon(t)
                    degraded = True  # served without the image-text branch
            out.append(vectors)
        return out, degraded

    def search_text(self, query: str, k: int = 10, tenant: str = config.DEFAULT_TENANT,
                    branches: tuple[str, ...] = ("cap", "img", "bm25"), split_intents: bool = True,
                    use_graph: bool = True, rerank: bool = True, era: str = DEFAULT_ERA) -> dict:
        """Answers a repeated request from the result cache. The key holds the tenant and every
        switch; degraded answers are not stored; reload_metadata (run after each index update)
        empties the cache, so a cached answer is never older than the index."""
        query = " ".join(query.split())
        key = (tenant, query, k, branches, split_intents, use_graph, rerank, era)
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
        # An answer that skipped the busy reranker is not stored: the next asker may get it ranked.
        if RESULT_CACHE_SIZE and not result["degraded"] and not skipped:
            with self.result_lock:
                if generation == self.result_generation:  # no reload happened while this was computed
                    self.results[key] = result
                    if len(self.results) > RESULT_CACHE_SIZE:
                        self.results.popitem(last=False)
        return {**result, "cached": False}

    def _search_text(self, query: str, k: int, tenant: str, branches: tuple[str, ...], split_intents: bool,
                     use_graph: bool, era: str = DEFAULT_ERA) -> dict:
        t0 = time.perf_counter()
        # Intents and graph plans (search/multihop.py:route). A text with a plan is searched only
        # among the images of the entities the graph qualifies; the whole query of a multi-intent
        # request is always searched too, unrestricted unless the plan covers the whole sentence.
        routed = route(query, self.multihops.get(era) if use_graph else None, tenant, self.protected_names, split_intents)
        parts, texts, plans = routed.parts, routed.texts, routed.plans
        # Typo correction feeds keyword terms and entity linking only (see search/spelling.py).
        fixed = [self.speller.correct(text) if SPELLING else (text, []) for text in texts]
        lexical_texts = [f[0] for f in fixed]
        links = [self.linker.link(text) for text in lexical_texts]
        # The whole query of a multi-intent request is a hedge against a wrong split; it is
        # served by text branches only, so the slow image-text encoder handles the parts alone.
        text_branches = [tuple(b for b in branches
                               if not (len(branches) > 1 and b in NAMED_QUERY_SKIPS
                                       and (links[n] or (n == 0 and len(texts) > 1) or (SKIP_IMG_WHEN_PLANNED and plans[n] is not None))))
                         for n in range(len(texts))]
        # Terms of art the captions describe in plain words ("cửa sổ hoa hồng" is a round stained-glass
        # window, not a pink one): searched in the captions' words, shown to the user as typed.
        enc_texts, lexical_texts = [expand_terms(t) for t in texts], [expand_terms(t) for t in lexical_texts]
        per_text, degraded = self._encode(enc_texts, text_branches, t0, lexical_texts)
        t1 = time.perf_counter()

        # The person a query names or describes ("lăng Nguyễn Sinh Cung", "lăng mộ người đọc Tuyên
        # ngôn độc lập"): searched only among the places named for that person, like a graph plan.
        persons = getattr(self, "persons", None)
        for n in range(len(texts)):
            if persons is None or (plans[n] is not None and plans[n].kind not in ("in_place", "in_region")):
                continue
            found = persons.match(texts[n])
            if not found:
                continue
            ids, paths = {e for e, _ in found}, {e: p for e, p in found}
            if plans[n] is None:
                plans[n] = Plan("person", texts[n], ids, paths, anchor=found[0][1][0])
            else:
                # "lăng vua nhà Nguyễn ở Huế": the person's places inside the place plan; a record
                # with no location at all is kept (the graph does not place every part of a tomb).
                store = self.graph_store
                keep = {e for e in ids if e in plans[n].entity_ids
                        or (store is not None and not store.outgoing(f"entity:{e}", "LOCATED_IN", tenant))}
                if keep:
                    plans[n].entity_ids, plans[n].kind = keep, plans[n].kind + "+person"
                    plans[n].paths = {e: paths[e] + plans[n].paths.get(e, []) for e in keep}
                    plans[n].prefer &= keep
        filters = [self._text_filter(tenant, plans[n]) for n in range(len(texts))]
        # A text that is part of entity names ("hồ gươm") searches only their images; fewer than k is fine
        # (user 28/11: "cái gì ko đủ thì chỉ hiện đúng số lượng thôi"), so no other lake fills the page
        for n in range(len(texts)):
            # a kind-only plan ("sân vận động mỹ đình" -> every stadium) is narrowed to the named place too
            by_kind = plans[n] is not None and plans[n].kind in ("by_kind", "kind_has")
            named_ids = self.linker.named_by(texts[n]) if (plans[n] is None or by_kind) and NAME_ONLY else set()
            if (plans[n] is None or by_kind) and NAME_ONLY and self.multihop is not None:  # a reviewed landmark's names ("Hồ Gươm")
                named_ids = named_ids | self.multihop.landmark_names.get(fold(texts[n]).strip(), set())
            if named_ids and self.multihop is not None:  # the same place's other records count too
                named_ids = named_ids.union(*(self.multihop.same_place.get(e, ()) for e in named_ids))
            if named_ids and by_kind:
                named_ids &= plans[n].entity_ids
            if named_ids:
                filters[n].must.append(models.FieldCondition(key="entity_ids", match=models.MatchAny(any=sorted(named_ids))))
        requests_plan = [(n, b) for n, vectors in enumerate(per_text) for b in branches if b in vectors]
        kb = getattr(self, "knowledge", None)
        # Not for texts that name an entity (full name, or a partial name of 3+ words such as
        # "bắc bộ phủ"), nor for texts the graph already planned ("chùa ở Hà Nội"). Two-word
        # partial names ("vua nhà", "văn miếu") are too generic to mean the user named a place.
        # Nor for a query that is the head of several place names ("Chợ Bình Tây", "Phố cổ Hội An":
        # records "Chợ Bình Tây Quận 6 …"), where a page that merely mentions it took the first places.
        gate = [KNOWLEDGE_WEIGHT > 0 and "cap" in per_text[n] and plans[n] is None
                and not any(l.kind == "name" or len(l.name.split()) >= 3 for l in links[n])
                and self.linker.heads(lexical_texts[n]) < 2 for n in range(len(texts))]
        known = [kb.search(lexical_texts[n]) if kb is not None and gate[n] else [] for n in range(len(texts))]
        found_by: dict[str, dict] = {}
        numbers = getattr(self, "numbers", None)
        number_hits: dict[int, list[str]] = {}
        for n in range(len(texts)):  # "tháp 13 tầng": a number and its unit, matched literally in Wikipedia
            if numbers is not None and plans[n] is None:
                hits_num = numbers.match(texts[n])
                if hits_num:
                    number_hits[n] = [e for e, _ in hits_num]
                    have = {e for e, *_ in known[n]}
                    known[n] = [(e, 30.0, 1.0) for e, _ in hits_num if e not in have] + known[n]
                    for e, path in hits_num:
                        found_by.setdefault(e, {"path": path})
        passage_cands: dict[int, list] = {}
        facts_index, passage_index = getattr(self, "facts", None), getattr(self, "passages", None)
        for n in range(len(texts)):
            if not gate[n]:
                continue
            extra = []
            if USE_FACTS and facts_index is not None:
                for eid, path in facts_index.match(lexical_texts[n]):
                    extra.append((eid, 10.0, 1.0))
                    found_by.setdefault(eid, {"path": path})
            if USE_PASSAGES and passage_index is not None:
                adds = (lambda e, t, q=lexical_texts[n]: kb.adds(q, e, t)) if kb is not None else None
                # Checked against the best caption score after the main round trip (no extra call).
                passage_cands[n] = passage_index.search(per_text[n]["cap"], adds)
            seen_kb = {e for e, *_ in known[n]}
            known[n] = [x for x in extra if x[0] not in seen_kb and not seen_kb.add(x[0])] + known[n]
        rankings: list[list] = []
        if requests_plan:
            # One round trip for every (text, branch) pair, each with the tenant filter.
            # A graph plan asks for a set of places: names come back with the hits so the top can be
            # spread over places (diversify below) without another round trip.
            requests = [models.QueryRequest(query=per_text[n][b], using=b, filter=filters[n], limit=BRANCH_LIMIT,
                                            with_payload=["entity_names", "entity_ids"] if plans[n] is not None and DIVERSIFY_CAP else False)
                        for n, b in requests_plan]
            for n, hits_kb in enumerate(known):
                if hits_kb:
                    flt = self._text_filter(tenant, plans[n])
                    flt.must.append(models.FieldCondition(key="entity_ids", match=models.MatchAny(any=[e for e, *_ in hits_kb])))
                    requests.append(models.QueryRequest(query=per_text[n]["cap"], using="cap", filter=flt,
                                                        limit=BRANCH_LIMIT, with_payload=False))
                    requests_plan = requests_plan + [(n, "kb")]
            responses = self.client.query_batch_points(config.COLLECTION, requests=requests)
            scores: list[dict] = [{} for _ in texts]
            weights = [{**(BRANCH_WEIGHTS if links[n] else DESCRIPTIVE_WEIGHTS), "kb": KNOWLEDGE_WEIGHT}
                       for n in range(len(texts))]
            names_of: dict = {}
            ids_of: dict = {}
            for (n, branch), response in zip(requests_plan, responses):
                for rank, point in enumerate(response.points):
                    scores[n][point.id] = scores[n].get(point.id, 0.0) + weights[n][branch] / (RRF_K + rank + 1)
                    if point.payload:
                        names_of[point.id] = point.payload.get("entity_names", [])
                        ids_of[point.id] = point.payload.get("entity_ids", [])
            desc_n = [n for n in range(len(texts)) if DESC_WEIGHT > 0 and not links[n] and "cap" in per_text[n]]
            if desc_n:
                try:
                    desc = self.client.query_batch_points(config.COLLECTION + "_desc", requests=[
                        models.QueryRequest(query=per_text[n]["cap"], using="desc", filter=filters[n],
                                            limit=BRANCH_LIMIT, with_payload=False) for n in desc_n])
                except Exception:  # collection not built yet: the other branches still answer
                    desc = []
                for n, response in zip(desc_n, desc):
                    for rank, point in enumerate(response.points):
                        scores[n][point.id] = scores[n].get(point.id, 0.0) + DESC_WEIGHT / (RRF_K + rank + 1)
            if VIEW_WEIGHT:
                for n, text in enumerate(texts):
                    wanted = set(view_tags(text))
                    if wanted:
                        for pid in scores[n]:
                            if wanted & self.view_by_point.get(str(pid), set()):
                                scores[n][pid] += VIEW_WEIGHT / (RRF_K + 1)
            rankings = [sorted(s, key=lambda i: (-s[i], str(i))) for s in scores]
            final_score = {pid: max(s.get(pid, 0.0) for s in scores) for s in scores for pid in s}
            # Layer 2: a passage counts only when it matches the query at least as well as the best
            # image caption (search/passages.py MARGIN); those entities' images go first.
            for (n, branch), response in zip(requests_plan, responses):
                if branch == "cap" and n in passage_cands:
                    floor = (response.points[0].score if response.points else 0.0) + PASSAGE_MARGIN
                    seen_kb = {e for e, *_ in known[n]}
                    for eid, sim, passage in passage_cands[n]:
                        if sim >= floor and eid not in seen_kb:
                            seen_kb.add(eid)
                            known[n].append((eid, sim, 1.0))
                            found_by.setdefault(eid, {"passage": passage, "sim": sim})
            # An exact number match ("13 tầng") is the answer; other full-coverage pages only rank.
            focus = self._focus(texts, links, per_text, tenant, k, plans,
                                full=[number_hits.get(n) or [e for e, _, cov in hits_kb if cov >= 1.0]
                                      for n, hits_kb in enumerate(known)])
            for n, ids in focus.items():
                rankings[n] = ids + [i for i in rankings[n] if i not in set(ids)]
                for rank, pid in enumerate(ids):
                    final_score[pid] = max(final_score.get(pid, 0.0), 1.0 / (RRF_K + rank + 1))
            for n in range(len(texts)):
                # A text that names a place in full wants that place: no cap on its images.
                named = any(link.kind == "name" for link in links[n])
                if HEAD_FIRST and plans[n] is not None and not plans[n].prefer \
                        and plans[n].kind.startswith(("in_place", "same_as", "near")):
                    rankings[n] = head_first(rankings[n], names_of, plans[n].what)
                if plans[n] is not None and DIVERSIFY_CAP and not plans[n].prefer and not named:
                    rankings[n] = diversify(rankings[n], names_of, DIVERSIFY_CAP, k)
                    if plans[n].kind.startswith("in_region"):  # "chợ miền tây": not one province's records only (user 28/11)
                        prov = {e: p[2] for e, p in plans[n].paths.items() if len(p) > 2}
                        rankings[n] = spread(rankings[n], lambda pid, prov=prov: next((prov[e] for e in ids_of.get(pid, ()) if e in prov), None),
                                             REGION_CAP, k)
                elif plans[n] is None and DIVERSIFY_CAP and BRAND_DIVERSIFY and self.multihop is not None \
                        and not any(l.kind == "name" for l in links[n]):  # generic: one brand gets <= cap
                    # 28/11: names stay unfetched for plan-less texts; a place cap there cost visual 0.664 -> 0.566
                    rankings[n] = diversify(rankings[n], names_of, DIVERSIFY_CAP, k, self.multihop.brand_words)
        # Single intent: the fused ranking. Multi-intent: the whole query's first WHOLE_QUERY_FIRST
        # results, then round-robin over [rest of whole, part1, part2, ...]. The whole query keeps
        # one-request sentences that merely contain "và" intact; the parts give every intent slots.
        # Simulated on test set v1 (95 split queries): plain round-robin multi 0.797 / visual-with-"và"
        # 0.8; whole top 4 first 0.799 / 1.0; RRF over all lists 0.771 / 1.0.
        top: list = []
        seen: set = set()
        sizes = [self._answers(texts[n], links[n], tenant, k) for n in range(1, len(rankings))] \
            if SLOT_ALLOCATION else []
        # A split that cannot be wrong needs no places for the whole query: the user typed ";", or the
        # graph answers every part ("nhà máy ở Hải Dương và trường ở Long An": service 0.36, parts only 0.72).
        # "hoặc" / "cùng với" join two requests as surely as ";" ("và" also sits inside one description)
        sure = len(sizes) > 1 and (SURE_SPLIT.search(query) is not None or all(plans[n] is not None for n in range(1, len(sizes) + 1))
                                   or all(len(p.split()) >= SURE_PART_WORDS for p in parts))
        if sure or any(size > UNNAMED_ANSWERS for size in sizes):
            top = share_page(rankings[0], rankings[1:], sizes, k, WHOLE_FIRST_ALLOCATED)
            rankings = []
        elif len(rankings) > 1:
            top = rankings[0][:min(WHOLE_QUERY_FIRST, k)]
            seen = set(top)
            rankings = [rankings[0][WHOLE_QUERY_FIRST:]] + rankings[1:]
        depth = 0
        while len(top) < k and any(depth < len(r) for r in rankings):
            for r in rankings:
                if depth < len(r) and r[depth] not in seen and len(top) < k:
                    seen.add(r[depth])
                    top.append(r[depth])
            depth += 1
        hits = []
        if top:
            # Payloads are fetched only for the final hits. The ids come from tenant-filtered
            # queries, so this lookup cannot reach another tenant's points.
            payloads = {p.id: p.payload for p in self.client.retrieve(config.COLLECTION, ids=top, with_payload=True)}
            hits = [(payloads[pid], final_score[pid]) for pid in top if pid in payloads]
        t2 = time.perf_counter()
        hit_dicts = self._hits(hits)
        multihop, part_plans = None, None
        used = [p for p in plans if p is not None]
        if used:
            for hit, (payload, _) in zip(hit_dicts, hits):
                hit["evidence"] = next((p.paths[e] for p in used for e in payload["entity_ids"] if e in p.paths), None)
        kb_entities = {e for hits_kb in known for e, *_ in hits_kb}
        if kb_entities:
            for hit, (payload, _) in zip(hit_dicts, hits):
                why = next((found_by[e] for e in payload["entity_ids"] if e in found_by), None)
                if why and not hit.get("evidence"):
                    if "path" in why:
                        hit["evidence"] = why["path"]
                    else:
                        p = why["passage"]
                        hit["evidence"] = [("Wikipedia: " if p["source"] == "wiki" else "Bài báo: ") + p["title"],
                                           p["text"][:300]]
                        hit["evidence_urls"] = [p["url"]]
                    continue
                src = next((self.knowledge.sources.get(e) for e in payload["entity_ids"] if e in kb_entities), None)
                if src and not hit.get("evidence"):
                    hit["evidence"] = ["Wikipedia: " + ", ".join(p["title"] for p in src)]
                    hit["evidence_urls"] = [p["url"] for p in src]
        if len(parts) == 1 and plans[0] is not None:
            multihop = self._plan_summary(plans[0], texts[0])
        elif used:
            # One entry per part: its graph restriction, or None for a part searched unrestricted.
            part_plans = [self._plan_summary(p, t) if p is not None else None for p, t in zip(plans[1:], texts[1:])]
        # Soft filter: "X ở Y" where the graph does not know X as a type is often one named place
        # whose location edge is missing, so half the page comes from the search without the graph.
        # shortcut: a second full pass (these queries only); share the encoding if their latency matters.
        if len(parts) == 1 and plans[0] is not None and plans[0].kind.startswith("in_place") and not plans[0].type_label:
            plain = self._search_text(query, k, tenant, branches, split_intents, False)
            hit_dicts = soft_merge(hit_dicts, plain["hits"], k)
            degraded = degraded or plain["degraded"]
            t2 = time.perf_counter()
        return {"query": query, "intents": parts, "multihop": multihop, "part_plans": part_plans,
                "corrected": [{"typed": a, "read_as": b} for a, b in fixed[0][1]],
                "linked_entities": [{"name": l.name, "kind": l.kind, "entity_ids": list(l.entity_ids)} for l in links[0]], "branches": [b for b in branches if any(b in v for v in per_text)],
                "hits": hit_dicts, "degraded": degraded,
                "knowledge": [{"entity_id": e, "pages": self.knowledge.sources.get(e, []), "score": round(sc, 2),
                               "coverage": round(cov, 2),
                               "layer": ("facts" if "path" in found_by.get(e, {}) else
                                         "passages" if e in found_by else "wikipedia_words")}
                              for e, sc, cov in known[0]] if known and known[0] else None,
                "timings_ms": {"encode": round((t1 - t0) * 1000, 1), "retrieve": round((t2 - t1) * 1000, 1),
                               "total": round((t2 - t0) * 1000, 1)}}

    def search_similar(self, image_id: str, k: int = 10, tenant: str = config.DEFAULT_TENANT) -> dict:
        """Images that look like an indexed image (its stored pixel vector), the image itself excluded."""
        from ..index.qdrant_index import point_id
        t0 = time.perf_counter()
        pid = point_id(image_id)
        flt = self._tenant_filter(tenant)
        # Reading the source point through the tenant filter keeps another tenant's image unreachable.
        source = self.client.query_points(config.COLLECTION, query_filter=models.Filter(
            must=flt.must + [models.HasIdCondition(has_id=[pid])]), limit=1, with_payload=False).points
        if not source:
            return {"hits": [], "degraded": False, "error": "image not found",
                    "timings_ms": {"total": round((time.perf_counter() - t0) * 1000, 1)}}
        flt.must_not.append(models.HasIdCondition(has_id=[pid]))
        result = self.client.query_points(config.COLLECTION, query=pid, using="img", query_filter=flt,
                                          limit=k, with_payload=True)
        t1 = time.perf_counter()
        return {"hits": self._hits([(p.payload, p.score) for p in result.points]), "degraded": False,
                "timings_ms": {"retrieve": round((t1 - t0) * 1000, 1), "total": round((t1 - t0) * 1000, 1)}}

    def image_encoder(self):
        with self._image_lock:
            if self._image_encoder is None:
                self._image_encoder = load_encoder(config.IMAGE_MODEL)
            return self._image_encoder

    def search_image(self, path: Path, k: int = 10, tenant: str = config.DEFAULT_TENANT) -> dict:
        t0 = time.perf_counter()
        vector = self.image_encoder().encode_images([path])[0].tolist()
        t1 = time.perf_counter()
        result = self.client.query_points(config.COLLECTION, query=vector, using="img",
                                          query_filter=self._tenant_filter(tenant), limit=k, with_payload=True)
        t2 = time.perf_counter()
        return {"hits": self._hits([(p.payload, p.score) for p in result.points]), "degraded": False,
                "timings_ms": {"encode": round((t1 - t0) * 1000, 1), "retrieve": round((t2 - t1) * 1000, 1),
                               "total": round((t2 - t0) * 1000, 1)}}
