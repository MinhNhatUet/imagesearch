"""SearchService._search_text: intents, graph plans, branches, RRF fusion (mixin)."""
from __future__ import annotations

import time
from .. import config
from . import service_common as sc  # tunables eval/rrf_sweep patches
from ..attributes.build import view_tags
from .entities import fold
from .multihop import Plan, diversify, head_first, route, spread
from .passages import MARGIN as PASSAGE_MARGIN
from .service_common import BRANCH_LIMIT, BRAND_DIVERSIFY, DEFAULT_ERA, DESC_WEIGHT, DIVERSIFY_CAP, HEAD_FIRST, NAMED_QUERY_SKIPS, NAME_ONLY, REGION_CAP, SKIP_IMG_WHEN_PLANNED, SLOT_ALLOCATION, SPELLING, SURE_PART_WORDS, SURE_SPLIT, UNNAMED_ANSWERS, USE_FACTS, USE_PASSAGES, VIEW_WEIGHT, WHOLE_FIRST_ALLOCATED, WHOLE_QUERY_FIRST, expand_terms, share_page, soft_merge
from qdrant_client import models


class _Core:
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
        gate = [sc.KNOWLEDGE_WEIGHT > 0 and "cap" in per_text[n] and plans[n] is None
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
            weights = [{**(sc.BRANCH_WEIGHTS if links[n] else sc.DESCRIPTIVE_WEIGHTS), "kb": sc.KNOWLEDGE_WEIGHT}
                       for n in range(len(texts))]
            names_of: dict = {}
            ids_of: dict = {}
            for (n, branch), response in zip(requests_plan, responses):
                for rank, point in enumerate(response.points):
                    scores[n][point.id] = scores[n].get(point.id, 0.0) + weights[n][branch] / (sc.RRF_K + rank + 1)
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
                        scores[n][point.id] = scores[n].get(point.id, 0.0) + DESC_WEIGHT / (sc.RRF_K + rank + 1)
            if VIEW_WEIGHT:
                for n, text in enumerate(texts):
                    wanted = set(view_tags(text))
                    if wanted:
                        for pid in scores[n]:
                            if wanted & self.view_by_point.get(str(pid), set()):
                                scores[n][pid] += VIEW_WEIGHT / (sc.RRF_K + 1)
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
                    final_score[pid] = max(final_score.get(pid, 0.0), 1.0 / (sc.RRF_K + rank + 1))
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
