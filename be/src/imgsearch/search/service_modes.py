"""SearchService modes: "… nhất", negation, old/new admin systems, image search (mixin)."""
from __future__ import annotations

import time
from .. import config
from .entities import fold
from .multihop import route
from .service_common import NEGATION_DEPTH, NEGATION_WORDS, NEW_TAIL, _material, _negated
from pathlib import Path
from qdrant_client import models


class _Modes:
    def _superlative_first(self, query: str, hits: list[dict], tenant: str, planned: bool = False) -> list[dict]:
        """"<word> nhất" also when the query names no place ("tòa nhà cao nhất", "tượng Phật lớn nhất"): among the
        hits, those with the measure (height / area / length / year built, MultiHop.ORDER_ATTR) come first from
        the most to the least, then those whose page title says it (SUPERLATIVE edges); the rest keep their order.
        With a kind in the query ("tượng"), only entities of that kind count, and the graph's biggest of that kind
        are added when the search missed them. A graph plan already did this inside its own set; this only reorders the page."""
        hop = self.multihop
        if hop is None or not hits:
            return hits
        words = fold(query).split()
        key, at = next(((k, i) for adj, k in hop.superlative_words.items()
                        for i in range(len(words)) if tuple(words[i:i + len(adj)]) == adj and words[i + len(adj):i + len(adj) + 1] == ["nhat"]),
                       (None, 0))
        if key is None:
            return hits
        kind = hop.kind_of(words[:at])  # "tượng Phật lớn nhất": only statues are ranked by their height
        if not hasattr(self, "_entity_by_label"):
            self._entity_by_label = {n["label"]: n for n in hop.store.nodes.values() if n.get("kind") == "entity"}
        titled = {hop.store.label(e["src"]) for e in hop.store.incoming(f"superlative:{fold(key)}", "SUPERLATIVE", tenant)}
        attr, sign = hop.order_attr(key, query) or (None, 1)

        def rank(hit):
            # a measure beats a page title: "cao nhất" in a 2011 title (Keangnam) is not the tallest today;
            # an own measure beats that of what the entity is part of (MultiHop.measure tiers 0 / 1)
            names = hit["entity_names"]
            nodes = [self._entity_by_label.get(n, {}) for n in names]
            found = [hop.measure(node, attr) for node in nodes if not kind or hop.of_kind(node, kind)] if attr else []
            if found := [(tier, sign * v) for tier, v in found if v is not None]:
                return min(found)
            return (2, 0) if any(n in titled for n in names) else (3, 0)
        if planned or not (kind and attr):
            return sorted(hits, key=rank)  # stable: hits with no evidence keep the search order
        # The search finds pictures like the words, not the biggest one: "tượng Phật lớn nhất" missed the 72 m
        # statue of Núi Bà Đen. The graph's top measured entities of the kind are added (one image each) and the
        # page keeps its length. Not with a graph plan ("... miền Tây"): the plan already ranked its own set.
        # ponytail: scans every entity node per query (5.5k, ~ms); index by kind if the graph grows a lot
        shown = {n for h in hits for n in h["entity_names"]}
        top = sorted((sign * v, node["id"].split(":", 1)[1], v) for node in self._entity_by_label.values()
                     if hop.of_kind(node, kind) and node["label"] not in shown
                     for tier, v in [hop.measure(node, attr)] if tier == 0)[:hop.ORDER_TOP]
        added = []
        for _, eid, v in top:
            flt = self._tenant_filter(tenant)
            flt.must.append(models.FieldCondition(key="entity_ids", match=models.MatchAny(any=[eid])))
            points, _ = self.client.scroll(config.COLLECTION, scroll_filter=flt, limit=1, with_payload=True)
            for hit in self._hits([(p.payload, 0.0) for p in points]):
                hit["evidence"] = [hop.store.label(f"entity:{eid}"), f"{attr} = {v:g}", "thêm từ graph: lớn nhất cùng loại"]
                added.append(hit)
        return sorted(hits + added, key=rank)[:len(hits)]

    def _without(self, positive: str, negatives: list[str], k: int, tenant: str, branches: tuple[str, ...],
                 split_intents: bool, use_graph: bool, rerank: bool, era: str) -> dict:
        """A query with "không phải / không có / trừ ... X": the rest is searched (X out of the text, so it
        does not pull X in), then images whose names, provinces, labels or captions mention X are dropped."""
        # named places in X ("chùa Thiên Mụ") are kept out of the retrieval itself: filtering afterwards
        # left nothing when the rest ("chùa ở Huế") was all about them
        # every entity whose name holds X: "chùa Thiên Mụ" also rules out "Tháp Xá Lợi chùa Thiên Mụ (Huế)"
        wanted = [f" {fold(n)} " for n in negatives]
        _negated.ids = frozenset(e for e, name in self.linker._padded if any(w in name for w in wanted))
        try:
            # empty is a right answer: "chùa ở Huế không phải chùa Thiên Mụ" when Thiên Mụ is the only one
            # held (30/11); searching without the graph then only brought other provinces
            result = self.search_text(positive, k * NEGATION_DEPTH, tenant, branches, split_intents, use_graph, rerank, era)
        finally:
            _negated.ids = frozenset()
        banned = [f" {w} " for n in negatives for w in NEGATION_WORDS.get(fold(n), [fold(n)])]
        kept = [h for h in result["hits"]
                if not any(b in f" {fold(' '.join(h['entity_names'] + h['provinces'] + h['leaf_labels'] + h['captions']))} "
                           for b in banned)]
        return {**result, "hits": kept[:k], "negated": negatives}

    def _with_material(self, query: str, material: str, k: int, tenant: str, branches: tuple[str, ...],
                       split_intents: bool, use_graph: bool, rerank: bool, era: str) -> dict:
        """"cầu gỗ", "chùa bằng gỗ" (user 01/12): images whose captions name the material first; when fewer
        than k do, the plain results fill the page."""
        args = (query, k, tenant, branches, split_intents, use_graph, rerank, era)
        _material.word = material
        try:
            result = self.search_text(*args)
        finally:
            _material.word = None
        hits = result["hits"]
        if len(hits) < k:
            _material.word = ""  # handled: search without the filter, do not come back here
            try:
                plain = self.search_text(*args)
            finally:
                _material.word = None
            seen = {h["image_id"] for h in hits}
            hits = hits + [h for h in plain["hits"] if h["image_id"] not in seen]
            result = {**result, "degraded": result.get("degraded") or plain.get("degraded")}
        return {**result, "hits": hits[:k], "material": material}

    def _old_then_new(self, query: str, k: int, tenant: str, branches: tuple[str, ...], split_intents: bool,
                      use_graph: bool, rerank: bool) -> dict:
        """Mode "cu_moi" (user 30/11): place words read in the old 63-province system first; the images the new
        34-province system adds (Bình Định for "Gia Lai") follow in the last NEW_TAIL share of the page.
        A query whose graph plans are the same in both systems (no province word, or an unchanged
        province) is searched once."""
        args = (query, k, tenant, branches, split_intents, use_graph, rerank)
        old = self.search_text(*args, era="cu")
        plans = lambda era: route(query, self.multihops.get(era), tenant, self.protected_names, split_intents).plans
        if not use_graph or plans("cu") == plans("moi"):
            return old
        new = self.search_text(*args, era="moi")
        seen = {h["image_id"] for h in old["hits"]}
        # Tried 30/11: qualified old, then qualified new, then filler. testset_chot 0.8662 -> 0.8659 (in_place +3,
        # same_province -4, by_org -6 points): its labels follow the new system, so no order here closes that gap.
        added = [h for h in new["hits"] if h["image_id"] not in seen]
        head = old["hits"][:k - min(len(added), max(1, round(k * NEW_TAIL)))]
        # a short old page is filled from the new one ("den o quang tri": 4 old images left 3 of 28 answers)
        return {**old, "hits": head + added[:k - len(head)], "degraded": old["degraded"] or new["degraded"],
                "timings_ms": {"total": round(old["timings_ms"]["total"] + new["timings_ms"]["total"], 1)}}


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
                from ..embed.onnx_encoders import MODELS_DIR, OnnxImageEncoder
                if (MODELS_DIR / config.IMAGE_MODEL / "vision.onnx").exists():  # onnx_export_vision (02/12)
                    self._image_encoder = OnnxImageEncoder(config.IMAGE_MODEL)
                else:  # PyTorch + HuggingFace weights: needs torch and the weights (or network)
                    from ..embed.encoders import load_encoder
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
