"""Query side of SearchService: encoders, filters, focus, hits (mixin)."""
from __future__ import annotations

import time
from . import intents, lexical, service_common as sc
from .. import config
from ..records import main_name, strip_accents
from .service_common import FOCUS_ALIAS_WORDS, FOCUS_MAX_ENTITIES, FOCUS_MODE, IMAGE_BRANCH_DEADLINE_S, IMAGE_BRANCH_MAX_BACKLOG, PREFER_MAX_ENTITIES, REQUIRED_ENCODE_TIMEOUT_S, UNNAMED_ANSWERS, _negated, is_only_a_name
from concurrent.futures import CancelledError, TimeoutError as FutureTimeout
from qdrant_client import models


class _Query:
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
                scores[n][point.id] = scores[n].get(point.id, 0.0) + 1.0 / (sc.RRF_K + rank + 1)
        return {n: sorted(s, key=lambda i: (-s[i], str(i)))[:k] for n, s in scores.items()}

    @staticmethod
    def _query_encoder(key: str, threads: int):
        """ONNX Runtime encoder when exported, else the PyTorch one (same encode_queries interface)."""
        if config.QUERY_ENCODER_RUNTIME == "onnx":
            from ..embed.onnx_encoders import MODELS_DIR, OnnxTextEncoder
            if (MODELS_DIR / key / "model.onnx").exists():
                return OnnxTextEncoder(key, config.ONNX_VARIANT, threads)
        from ..embed.encoders import load_encoder  # PyTorch fallback, not installed on Heroku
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

    @classmethod
    def _tenant_filter(cls, tenant: str) -> models.Filter:
        flt = models.Filter(must=[models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant))],
                            must_not=[])
        if cls.hidden_points:  # taken down by an admin (imgsearch.takedown)
            flt.must_not.append(models.HasIdCondition(has_id=sorted(cls.hidden_points)))
        negated = getattr(_negated, "ids", None)  # entities a "không phải X" query rules out (_without)
        if negated:
            flt.must_not.append(models.FieldCondition(key="entity_ids", match=models.MatchAny(any=sorted(negated))))
        material = getattr(sc._material, "word", None)  # "cầu gỗ" (_with_material)
        if material:
            flt.must.append(models.FieldCondition(key="captions", match=models.MatchText(text=material)))
        return flt

    def set_hidden(self, image_ids) -> None:
        """Takedowns apply at once: cached answers may hold (or lack) the image, so they are dropped."""
        from ..index.qdrant_index import point_id
        with self.result_lock:
            type(self).hidden_points = frozenset(point_id(i) for i in image_ids)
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
                try:
                    vectors["cap"] = cap[t].result(timeout=REQUIRED_ENCODE_TIMEOUT_S)
                except (FutureTimeout, CancelledError):
                    if "bm25" not in vectors:
                        raise
                    # encoder stalled (CPU starved, 01/12 a first query hit 2 s): serve from BM25, not a 500
                    self.cap_batcher.abandon(t)
                    degraded = True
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
