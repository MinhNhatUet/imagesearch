"""Part 3 of enrich.py (split under 300 lines, 30/11); import from enrich, not from here."""
from __future__ import annotations

from .. import config
from .. import records
from ..search.entities import fold
import collections
from .enrich_p1 import NATION, decide, years_in
from .enrich_p2 import CONFLICTS, TIER_NAMES, tier_of


def add_facts(nodes: dict, edges: list[dict], ids: set[str], evidence: dict, wikidata: dict,
              answers: dict[str, dict], strict: dict | None = None) -> tuple[dict, dict]:
    """YEAR_BUILT, YEAR_COMPLETED, BUILT_BY for `ids`. answers / questions: queue -> key -> ...;
    queues nam_xay, nam_hoan_thanh, ai_xay. strict (entity -> sentences, group B): a value counts only
    from a sentence with this entity's full main name, and a year only when there is just one."""
    stats = collections.Counter()
    questions = {"nam_xay": {}, "nam_hoan_thanh": {}, "ai_xay": {}}
    for eid in sorted(ids):
        nid = "entity:" + eid
        if nid not in nodes:
            continue
        found = {p: collections.defaultdict(list) for p in ("YEAR_BUILT", "YEAR_COMPLETED", "BUILT_BY")}
        from ..external import article_facts as AF
        keys = AF.mention_keys(nodes[nid]["label"])
        main = fold(records.main_name(nodes[nid]["label"]))
        pool = evidence.get(eid, []) + (strict.get(eid, []) if strict is not None else [])
        for e in pool:
            # an article sentence counts when it names the entity; the wiki page is about it
            if strict is not None:
                if main not in fold(e["text"]):
                    continue
            elif e["source"] == "bao" and not e.get("context") and not AF.mentions(e["text"], keys):
                continue
            for pred, year in years_in(e["text"]):
                found[pred][year].append(e)
            for who in dict.fromkeys(NATION.findall(e["text"])):
                found["BUILT_BY"][who].append(e)
            if e.get("predicate") == "BUILT_BY":
                found["BUILT_BY"][e["value"]].append(e)
        for w in wikidata.get(eid, []):
            found[w["predicate"]][w["value"]].append(w)
        # Source tiers (27/11): the first tier with a value decides; a lower tier is only reported on a conflict.
        chosen = {}
        for pred in found:
            tiers = collections.defaultdict(lambda: collections.defaultdict(list))
            for v, evs in found[pred].items():
                for x in evs:
                    tiers[tier_of(x, keys)][v].append(x)
            first = min(tiers, default=None)
            if first is None:
                continue
            chosen[pred] = first
            found[pred] = tiers[first]
            others = {t: sorted(map(str, vs)) for t, vs in tiers.items() if t != first and set(vs) - set(tiers[first])}
            if others:
                CONFLICTS.append({"id": eid, "name": nodes[nid]["label"], "pred": pred,
                                  "values": {TIER_NAMES[t]: {str(v): ev[0]["text"][:300] for v, ev in vs.items()}
                                             for t, vs in tiers.items()}, "url": {TIER_NAMES[t]: next(iter(vs.values()))[0]["url"]
                                                                                 for t, vs in tiers.items()}})
        for pred, queue in (("YEAR_BUILT", "nam_xay"), ("YEAR_COMPLETED", "nam_hoan_thanh"), ("BUILT_BY", "ai_xay")):
            given = answers.get(queue, {}).get(eid, {})
            answer = given.get("answer", "")
            best, sure = decide(found[pred], min_articles=2 if pred == "BUILT_BY" else 1)
            tier = chosen.get(pred)
            if tier is not None and best is not None:
                urls = {x["url"] for x in found[pred][best]}
                if tier in (0, 1):
                    sure = len(found[pred]) == 1
                elif tier in (2, 3):  # articles naming it, and sentences without the name: 2 sources agree
                    sure = sure and len(urls) >= 2
            source = "auto"
            if strict is not None and pred != "BUILT_BY" and len(found[pred]) > 1:
                sure = False
            if answer == "bo":
                continue
            if answer:
                best = given.get("payload", {}).get("goi_y", "") if answer == "dong_y" else answer
                sure, source = bool(best), "user"
            if best is None:
                continue
            if not sure:
                ev = found[pred][best][0]
                questions[queue][eid] = {"dia_diem": nodes[nid]["label"], "goi_y": str(best),
                                         "gia_tri_khac": [str(v) for v in found[pred] if v != best],
                                         "cau": ev["text"][:400], "url": ev["url"]}
                continue
            ev = (found[pred].get(best) or [{"source": "user", "text": str(best), "url": ""}])[0]
            kind = "chu_xay" if pred == "BUILT_BY" else "nam"
            vid = f"{kind}:{fold(str(best))}"
            nodes.setdefault(vid, {"id": vid, "kind": kind, "label": str(best), "tenant_id": config.DEFAULT_TENANT})
            edges.append({"src": nid, "predicate": pred, "dst": vid, "tenant_id": config.DEFAULT_TENANT,
                          "evidence_source": "user" if source == "user" else ev["source"],
                          "evidence_text": ev["text"][:400], "evidence_url": ev["url"]})
            stats[pred] += 1
    return dict(stats), questions
