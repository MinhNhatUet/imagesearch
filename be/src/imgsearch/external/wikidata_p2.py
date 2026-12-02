"""Part 2 of wikidata.py (split under 300 lines, 30/11); import from wikidata, not from here."""
from __future__ import annotations

from .. import records
from ..graph import gazetteer
from ..search.entities import fold
import json
import re
from .wikidata_p1 import ADMIN_HEADS, NOT_PLACE, OUT, PROPS, VIETNAM, WP_API, _contained, _get, _key, claim_values, complete, label, labels, pass2_strings, search
from . import wikidata as _f  # names of later parts, read at call time


def wp_search(text: str) -> list[dict]:
    """Vietnamese Wikipedia full-text search: [{title, redirecttitle?}], cached."""
    path = OUT / "wpsearch" / f"{_key(text)}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))["results"]
    body = _get({"action": "query", "list": "search", "srsearch": text, "srlimit": 5,
                 "srprop": "redirecttitle"}, WP_API)
    results = [{"title": r["title"], "redirecttitle": r.get("redirecttitle")} for r in body.get("query", {}).get("search", [])]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"text": text, "results": results}, ensure_ascii=False), encoding="utf-8")
    return results


def wp_qids(titles) -> dict[str, str | None]:
    """Wikipedia title -> Wikidata QID (None when the page has no item), cached per title."""
    out, missing = {}, []
    for t in sorted(set(titles)):
        path = OUT / "wptitle" / f"{_key(t)}.json"
        if path.exists():
            out[t] = json.loads(path.read_text(encoding="utf-8"))["qid"]
        else:
            missing.append(t)
    for n in range(0, len(missing), 50):
        batch = missing[n:n + 50]
        body = _get({"action": "query", "titles": "|".join(batch), "prop": "pageprops", "ppprop": "wikibase_item",
                     "redirects": 1}, WP_API)
        q = body.get("query", {})
        rename = {x["from"]: x["to"] for x in q.get("normalized", []) + q.get("redirects", [])}
        by_title = {p["title"]: p.get("pageprops", {}).get("wikibase_item") for p in q.get("pages", {}).values()}
        for t in batch:
            final = t
            for _ in range(3):
                final = rename.get(final, final)
            out[t] = by_title.get(final)
            path = OUT / "wptitle" / f"{_key(t)}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"title": t, "qid": out[t]}, ensure_ascii=False), encoding="utf-8")
    return out


def fetch2() -> None:
    """Pass 2 downloads for the entities pass 1 left without a _f.match."""
    summary = _f.match(pass2=False)
    unmatched = [json.loads(line) for line in (OUT / "matches.jsonl").open(encoding="utf-8")]
    unmatched = [m for m in unmatched if m["qid"] is None]
    print(f"pass 1: {summary['matched']} matched, {len(unmatched)} left for pass 2", flush=True)
    candidates, titles = set(), set()
    for n, m in enumerate(unmatched):
        main = " ".join(records.main_name(m["entity_name"]).split())
        for text, _ in pass2_strings(m["entity_name"]):
            candidates |= {c["id"] for c in search(text)}
        for r in wp_search(main):
            titles.add(r["title"])
        if n % 200 == 0:
            print(f"pass 2 search {n}/{len(unmatched)}", flush=True)
    qids = wp_qids(titles)
    candidates |= {q for q in qids.values() if q}
    print(f"pass 2: {len(candidates)} candidate items", flush=True)
    complete(candidates)


PROVINCE_BY_FOLD = {fold(p): p for p in gazetteer.PROVINCES}


for _p, _spellings in gazetteer.SPELLINGS.items():
    for _s in _spellings:
        PROVINCE_BY_FOLD.setdefault(fold(_s), _p)


def admin_name(text: str) -> str:
    f = fold(text)
    for head in ADMIN_HEADS:
        if f.startswith(head + " "):
            return f[len(head) + 1:]
    return f


def chain(qid: str, cache: dict, depth: int = 6) -> list[str]:
    """All admin units reachable through P131 (every statement, breadth first)."""
    seen, frontier = [], [qid]
    for _ in range(depth):
        nxt = []
        for q in frontier:
            for v in claim_values(cache.get(q, {}), "P131"):
                if v not in seen:
                    seen.append(v)
                    nxt.append(v)
        frontier = nxt
    return seen


def provinces_of(qid: str, cache: dict) -> list[str]:
    out = []
    for q in chain(qid, cache):
        if q in cache:
            p = PROVINCE_BY_FOLD.get(admin_name(label(cache[q])))
            if p and p not in out:
                out.append(p)
    return out


def text_provinces(qid: str, cache: dict) -> list[str]:
    """Provinces named in the item's Vietnamese label or description ("chùa ở Bắc Ninh").
    Used only when the item has no P131 chain: many Vietnamese items on Wikidata have none."""
    from ..graph.build import find_places
    it = cache.get(qid, {})
    text = f"{label(it)} . {it.get('descriptions', {}).get('vi', {}).get('value', '')}"
    return list(dict.fromkeys(p[0] for p in find_places(text)))


def name_province(name: str) -> str | None:
    from ..graph.build import find_places
    places = find_places(name)
    return places[-1][0] if places else None


def _cached_search(text: str, folder: str = "search") -> list[dict]:
    path = OUT / folder / f"{_key(' '.join(text.split()))}.json"
    if not path.exists():
        return []
    body = json.loads(path.read_text(encoding="utf-8"))
    return body.get("search", body.get("results", []))


_ADMIN_UNITS: set[str] = set()


def _usable(q: str, cache: dict) -> bool:
    """A place or building in Vietnam (not a person, company, brand, nor an administrative unit:
    "Hasaki Cầu Giấy" must not become part of the district Cầu Giấy)."""
    if not _ADMIN_UNITS:
        _ADMIN_UNITS.update(v for it in cache.values() for v in claim_values(it, "P131"))
    it = cache.get(q)
    if not it or q in _ADMIN_UNITS or set(claim_values(it, "P31")) & NOT_PLACE:
        return False
    name = fold(label(it))
    if name in PROVINCE_BY_FOLD or admin_name(label(it)) != name:  # "Thành Phố Hà Nội", "Quận 1", "Hà Nội"
        return False
    path = [q] + chain(q, cache)
    return VIETNAM in path or any(VIETNAM in claim_values(cache.get(x, {}), "P17") for x in path)


def _choose(cands: dict[str, str], prov: str | None, cache: dict) -> tuple[str | None, str, list[str]]:
    """cands: qid -> relation. Returns (qid or None, _f.match kind or reason, usable candidates)."""
    ok = [q for q in sorted(cands) if _usable(q, cache)]
    if prov:
        # Province from P131; an item without P131 is checked against provinces in its label or
        # description ("text"), and one that names no province at all is kept as "unchecked".
        by_chain = [q for q in ok if prov in provinces_of(q, cache)]
        by_text = [q for q in ok if not provinces_of(q, cache) and prov in text_provinces(q, cache)]
        unchecked = [q for q in ok if not provinces_of(q, cache) and not text_provinces(q, cache)]
        if by_chain:
            kept, kind = by_chain, "name+province"
        elif by_text:
            kept, kind = by_text, "name+province_text"
        else:
            kept, kind = unchecked, "name+province_unchecked"
    else:
        kept, kind = ok, "name_only"
    if len(kept) > 1:  # prefer the item that is the entity itself over one it is part of
        same = [q for q in kept if cands[q] == "same"]
        kept = same if len(same) == 1 else kept
    if len(kept) != 1:
        return None, ("no_candidate" if not ok else ("province_mismatch" if not kept else "ambiguous")), ok
    return kept[0], kind, ok


def _pass1(name: str, cache: dict) -> dict[str, str]:
    main = records.main_name(name)
    wanted = {fold(main), fold(name)}
    return {c["id"]: "same" for c in _cached_search(main) if c["id"] in cache and labels(cache[c["id"]]) & wanted}


def _pass2(name: str, cache: dict) -> dict[str, str]:
    main = " ".join(records.main_name(name).split())
    cands: dict[str, str] = {}
    variants = {fold(t): rel for t, rel in pass2_strings(name)}
    variants.setdefault(fold(main), "same")
    for text, rel in pass2_strings(name):
        for c in _cached_search(text):
            if c["id"] in cache and fold(text) in labels(cache[c["id"]]):
                cands.setdefault(c["id"], rel)
    titles = [r for r in _cached_search(main, "wpsearch")]
    for r in titles:
        rel = variants.get(fold(r["title"])) or variants.get(fold(r.get("redirecttitle") or "")) \
            or _contained(r["title"], main)
        if rel:
            path = OUT / "wptitle" / f"{_key(r['title'])}.json"
            q = json.loads(path.read_text(encoding="utf-8"))["qid"] if path.exists() else None
            if q and q in cache:
                cands.setdefault(q, rel)
    return cands


def _facts(base: dict, it: dict, cache: dict, relation: str, wanted: set[str]) -> list[dict]:
    q, facts = it["id"], []
    for p in provinces_of(q, cache)[:3]:
        facts.append({**base, "predicate": "LOCATED_IN", "property": "P131", "level": "province", "value": p})
    for v in claim_values(it, "P131"):
        if v in cache and not PROVINCE_BY_FOLD.get(admin_name(label(cache[v]))):
            facts.append({**base, "predicate": "LOCATED_IN", "property": "P131", "level": "admin",
                          "value": label(cache[v]), "value_qid": v})
    for prop, pred in PROPS.items():
        if prop == "P131":
            continue
        for v in claim_values(it, prop):
            if prop == "P625":
                facts.append({**base, "predicate": pred, "property": prop,
                              "value": [round(v["latitude"], 6), round(v["longitude"], 6)]})
            elif prop == "P571":
                year = re.match(r"[+-](\d{4})", v.get("time", "")) if isinstance(v, dict) else None
                if year:
                    facts.append({**base, "predicate": pred, "property": prop, "value": int(year.group(1))})
            elif isinstance(v, str):
                facts.append({**base, "predicate": pred, "property": prop,
                              "value": label(cache[v]) if v in cache else v, "value_qid": v})
    if relation == "part_of":
        # The entity is part of the item: the item itself is what it is part of; its names are not the entity's.
        facts.append({**base, "predicate": "PART_OF", "property": "pass2", "value": label(it), "value_qid": q})
    else:
        for a in it.get("aliases", {}).get("vi", []):
            if fold(a["value"]) not in wanted:
                facts.append({**base, "predicate": "ALIAS", "property": "alias", "value": a["value"]})
    return facts
