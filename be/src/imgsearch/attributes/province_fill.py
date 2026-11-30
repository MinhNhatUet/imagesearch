"""Province suggestions for entities that have none (user request 2026-11-25: "graph chỉ được cái
to", "địa điểm của các entity đang sai"; 1,762 of 5,405 entities had no province search could use).

Suggestions only. Each one names its source and evidence; a person checks them on a judging page,
and only the checked ones are written to db/attributes/manual/province_answers.json, which
graph.build reads (LOCATED_IN with evidence "user"). Sources, strongest first:

  same_place   another record of the same place (place_id, after the merges of 25/11) has one
  admin_name   the entity's name holds a district / city / town whose province is known
               (graph admin nodes with a unanimous province, and gazetteer.CITIES)
  wikidata     the matched Wikidata item's P131 chain reaches a province (cached items only)
  wikipedia    the place's Wikipedia lead names exactly one province
  article      the province most often named in the source-article sentences (unjudged edges)

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.attributes.province_fill
"""
from __future__ import annotations

import collections
import json
import re
import sys

from .. import config
from ..graph import gazetteer
from ..search.entities import fold

OUT = config.DATA / "attributes" / "province"
WD_ITEMS = config.DATA / "external" / "wikidata" / "items"
RANK = {"same_place": 5, "admin_name": 4, "wikidata": 3, "wikipedia": 2, "article": 1}
PROVINCES = {fold(p): p for p in gazetteer.PROVINCES}
for _p, _sp in gazetteer.SPELLINGS.items():
    for _s in _sp:
        PROVINCES.setdefault(fold(_s), _p)
_PROV_RE = re.compile(r"\b(" + "|".join(sorted((re.escape(k) for k in PROVINCES), key=len, reverse=True)) + r")\b")


def _graph():
    nodes = {json.loads(l)["id"]: json.loads(l) for l in (config.DATA / "graph" / "nodes.jsonl").open(encoding="utf-8")}
    served, admins, article = collections.defaultdict(set), collections.defaultdict(set), collections.defaultdict(list)
    for line in (config.DATA / "graph" / "edges.jsonl").open(encoding="utf-8"):
        e = json.loads(line)
        if e["predicate"] != "LOCATED_IN" or not e["src"].startswith("entity:"):
            continue
        eid, ok = e["src"].split(":", 1)[1], e.get("evidence_source") != "article" or e.get("confident")
        if e["dst"].startswith("place:"):
            label = nodes.get(e["dst"], {}).get("label", "")
            (served[eid].add(label) if ok else article[eid].append((label, e.get("evidence_text", ""))))
        elif ok:
            admins[eid].add(e["dst"])
    return nodes, served, admins, article


def _admin_names(nodes, served, admins) -> dict[str, str]:
    """Folded district / town name (without its type word) -> province, when unanimous."""
    votes = collections.defaultdict(set)
    for eid, units in admins.items():
        for u in units:
            votes[u] |= served.get(eid, set())
    out = {}
    for u, provs in votes.items():
        if len(provs) == 1:
            w = fold(nodes[u]["label"]).split()
            for lead in (("thi", "xa"), ("thi", "tran"), ("thanh", "pho"), ("huyen",), ("quan",), ("phuong",), ("xa",)):
                if tuple(w[:len(lead)]) == lead:
                    w = w[len(lead):]
                    break
            if len(w) >= 2:  # one-word names ("Tây", "1") are too ambiguous
                out.setdefault(" ".join(w), next(iter(provs)))
    for city, prov in gazetteer.CITIES.items():
        if len(fold(city).split()) >= 1 and city[:1].isupper():
            out.setdefault(fold(city), prov)
    return out


def _wikidata_province(qid: str, depth: int = 6) -> tuple[str, str] | None:
    seen, cur, chain = set(), qid, []
    for _ in range(depth):
        path = WD_ITEMS / f"{cur}.json"
        if not path.exists() or cur in seen:
            return None
        seen.add(cur)
        item = json.loads(path.read_text(encoding="utf-8"))
        item = item if "claims" in item else next(iter(item.values()), {})
        label = item.get("labels", {}).get("vi", {}).get("value", "")
        if fold(label) in PROVINCES and cur != qid:
            return PROVINCES[fold(label)], " → ".join(chain + [label])
        chain.append(label or cur)
        nxt = [c["mainsnak"]["datavalue"]["value"]["id"] for c in item.get("claims", {}).get("P131", [])
               if c.get("mainsnak", {}).get("datavalue")]
        if not nxt:
            return None
        cur = nxt[0]
    return None


def _to_old(sugg: tuple, entity_name: str, admin_re, admin_names) -> tuple:
    """(source, province, evidence[, old options]). Sources that may use post-2025 names (Wikipedia,
    articles) are mapped back to the 63 old provinces: a district / town of one old province named
    in the entity's name or the evidence picks it; otherwise every old province of the new unit is
    offered ("TP Hồ Chí Minh" may be Bình Dương or Bà Rịa - Vũng Tàu)."""
    source, prov, evidence = sugg[:3]
    olds = gazetteer.MERGED_2025.get(prov)
    if source not in ("wikipedia", "article") or not olds or len(olds) < 2:
        return sugg
    hits = {admin_names[m] for m in admin_re.findall(fold(entity_name + " " + evidence))} & set(olds)
    hits |= {p for p in olds if p != prov and fold(p) in fold(entity_name + " " + evidence)}
    if len(hits) == 1:
        old = next(iter(hits))
        return (source, old, f"{evidence} [tỉnh mới {prov} → tỉnh cũ {old}]", [old])
    # The sentence is about this place (2+ of its identifying words) and names the province: take
    # it as the old province of that name (user, 2026-11-25: "Ba Na Hills Golf Club ... tại Đà Nẵng").
    if not hits and _about(entity_name, evidence):
        return (source, prov, f"{evidence} [câu nói về chính địa điểm và ghi rõ {prov}]", [prov])
    return (source, prov, f"{evidence} [có thể là tên tỉnh mới: tỉnh cũ là một trong {', '.join(olds)}]", list(olds))


def _about(entity_name: str, sentence: str) -> bool:
    from ..search.multihop import place_core
    words = place_core(entity_name) - {"nha", "tho", "chua", "khu", "toa", "cong", "vien", "san", "ben", "cho"}
    have = set(fold(sentence).split())
    return len(words & have) >= 2


def build() -> dict:
    rows = [json.loads(l) for l in (config.DATA / "attributes" / "entities.jsonl").open(encoding="utf-8")]
    nodes, served, admins, article = _graph()
    known = {r["entity_id"]: (served.get(r["entity_id"]) or ({r["province"]} if r.get("province") else set())) for r in rows}
    by_place = collections.defaultdict(set)
    for r in rows:
        by_place[r["place_id"]] |= known[r["entity_id"]]
    admin_names = _admin_names(nodes, served, admins)
    admin_re = re.compile(r"\b(" + "|".join(sorted((re.escape(k) for k in admin_names), key=len, reverse=True)) + r")\b")
    qids = {}
    for line in (config.DATA / "external" / "wikidata" / "matches.jsonl").open(encoding="utf-8"):
        m = json.loads(line)
        if m.get("qid"):
            qids[m["entity_id"]] = m["qid"]
    leads = {}
    kpath = config.DATA / "external" / "wiki" / "knowledge.jsonl"
    if kpath.exists():
        for line in kpath.open(encoding="utf-8"):
            k = json.loads(line)
            if k.get("place"):
                leads[k["entity_id"]] = (k["place"]["title"], k["place"].get("extract", ""))
    images = collections.Counter()
    first = {}
    for line in (config.CURRENT / "images.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        for link in r.get("links") or []:
            images[link["entity_id"]] += 1
            first.setdefault(link["entity_id"], r["image_id"])
    out, counts = [], collections.Counter()
    for r in rows:
        eid = r["entity_id"]
        if known[eid]:
            continue
        sugg = []
        siblings = by_place.get(r["place_id"], set())
        if len(siblings) == 1:
            sugg.append(("same_place", next(iter(siblings)), f"bản ghi cùng địa điểm ({r['place_id']})"))
        m = admin_re.search(fold(r["entity_name"]))
        if m:
            sugg.append(("admin_name", admin_names[m.group(1)], f"tên có “{m.group(1)}”"))
        if eid in qids:
            w = _wikidata_province(qids[eid])
            if w:
                sugg.append(("wikidata", w[0], f"Wikidata {qids[eid]}: {w[1]}"))
        if eid in leads:
            found = {PROVINCES[x] for x in _PROV_RE.findall(fold(leads[eid][1]))}
            if len(found) == 1:
                sugg.append(("wikipedia", next(iter(found)), f"Wikipedia “{leads[eid][0]}”: {leads[eid][1][:160]}"))
        if article.get(eid):
            tally = collections.Counter(p for p, _ in article[eid])
            (top, n), *rest = tally.most_common()
            if not rest or n > rest[0][1]:
                ev = next(t for p, t in article[eid] if p == top)
                sugg.append(("article", top, f"bài báo ({n}/{sum(tally.values())} lần): {ev[:160]}"))
        if not sugg:
            counts["no_suggestion"] += 1
            continue
        sugg = [_to_old(s, r["entity_name"], admin_re, admin_names) for s in sugg]
        sugg.sort(key=lambda s: -RANK[s[0]])
        agree = len({s[1] for s in sugg}) == 1
        counts[sugg[0][0]] += 1
        options = sugg[0][3] if len(sugg[0]) > 3 else [sugg[0][1]]
        out.append({"entity_id": eid, "entity_name": r["entity_name"], "images": images[eid], "image_id": first.get(eid),
                    "suggested": sugg[0][1], "source": sugg[0][0], "agree": agree, "old_options": options,
                    "suggestions": [{"source": s[0], "province": s[1], "evidence": s[2],
                                     "old_options": s[3] if len(s) > 3 else [s[1]]} for s in sugg]})
    # Accepted without a person (user, 2026-11-25: "bài báo ghi rõ Đồng Nai rồi đưa tôi duyệt làm gì"):
    # a strong source, an article / Wikipedia sentence that names a district or commune of exactly
    # that old province, or two independent sources that agree. The rest go to the judging page.
    # An article / Wikipedia sentence that places it in a named district ("quận Bình Thạnh", "huyện
    # Tri Tôn") gives the old province of that district (user, 2026-11-25: "bài báo đặt trên quận huyện").
    district_re = re.compile(r"\b(?:quan|huyen|thi xa|thanh pho|tp|thi tran)\s+(" + admin_re.pattern[3:-3] + r")\b")
    for o in out:
        for x in o["suggestions"]:
            if x["source"] in ("article", "wikipedia") and not o.get("district"):
                found = {admin_names[m] for m in district_re.findall(fold(x["evidence"]))}
                if len(found) == 1:
                    o["district"] = next(iter(found))
                    o["suggested"], o["old_options"] = o["district"], [o["district"]]
                    x["evidence"] += f" [quận/huyện trong câu → {o['district']}]"
    for o in out:
        top = o["suggestions"][0]
        resolved = "→ tỉnh cũ" in top["evidence"] or "câu nói về chính địa điểm" in top["evidence"]
        sources = {x["source"] for x in o["suggestions"] if x["province"] == o["suggested"] and len(x["old_options"]) == 1}
        o["auto"] = ("strong" if o["source"] in ("same_place", "wikidata") else
                     "district_in_text" if o.get("district") else
                     "district_in_text" if resolved else
                     "sources_agree" if len(sources) >= 2 and o["agree"] else "")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "suggestions.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    auto = {o["entity_id"]: {"province": o["suggested"], "rule": o["auto"], "source": o["source"],
                             "evidence": o["suggestions"][0]["evidence"]} for o in out if o["auto"]}
    (OUT / "auto.json").write_text(json.dumps(auto, ensure_ascii=False, indent=1), encoding="utf-8")
    counts["auto_total"] = len(auto)
    counts["to_review"] = len(out) - len(auto)
    return {"missing": sum(1 for r in rows if not known[r["entity_id"]]), "suggested": len(out),
            "by_top_source": dict(counts), "sources_disagree": sum(1 for o in out if not o["agree"])}


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=1))
    sys.exit(0)
