"""Facts about approved entities from Wikidata, kept as their own layer (offline only).

Nothing here runs at query time and nothing in the synced records changes. Output under
db/external/wikidata/:

  search/<sha1>.json    wbsearchentities answer for one search string (Vietnamese)
  items/<qid>.json      the Wikidata item (claims, vi/en labels, aliases, descriptions)
  matches.jsonl         one line per entity: chosen QID or why none, how it was matched, wiki links
  entities_wiki.csv     one row per entity: Wikipedia (vi, en) and Wikidata links, "không có" when none
  facts.jsonl           one line per fact: entity, QID, predicate, value, Wikidata property

Matching (precision first; an entity without a safe match gets no facts):
  1. Search the entity's main name on Wikidata (Vietnamese).
  2. Keep candidates whose Vietnamese label or alias equals the main name or the full name
     (accent-folded), that are in Vietnam (P17 = Q881, or a P131 chain reaching Vietnam) and are
     places or buildings, not people, companies or brands.
  3. When the entity name carries a province, the candidate's P131 chain must contain it
     (any statement, including ones ended by the 2025 merger): match = "name+province".
     When it carries none, a single remaining candidate is accepted as "name_only".
  4. Several candidates left -> no match (ambiguous).

Predicates (property -> graph predicate):
  P131 located in admin unit   -> LOCATED_IN (province of the 63 used by the data; district too)
  P708 diocese                 -> MEMBER_OF member:diocese:...
  P361 part of                 -> PART_OF
  P127 owned by, P137 operator -> OWNED_BY
  P149 architectural style     -> STYLE
  P571 inception               -> YEAR_BUILT
  P140 religion                -> RELIGION
  P625 coordinate location     -> COORD (lat, lon)
  vi aliases                   -> ALIAS

Politeness: generic User-Agent, one request at a time with a pause, answers cached so a
search or an item is never fetched twice.

Pass 2 (only for entities pass 1 did not match): search the tails of the name that start with a
place noun ("Bãi container cảng Chu Lai" -> "cảng Chu Lai"; relation part_of) and the name without a
trailing province, plus Vietnamese Wikipedia full-text search (title or redirect must equal one of
those strings). Same filters and province check as pass 1.

Run:  IMGSEARCH_WIKI_CONTACT=... PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.external.wikidata all
      (or the steps fetch, fetch2, match; match needs no network)
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
import time
import unicodedata
from urllib.parse import unquote

from .. import config, records
from ..graph import gazetteer
from ..search.entities import fold

OUT = config.DATA / "external" / "wikidata"
API = "https://www.wikidata.org/w/api.php"
# Wikimedia's User-Agent policy requires contact details; requests without them get 429.
# Set IMGSEARCH_WIKI_CONTACT to a URL or e-mail the project owner agreed to share.
def _contact() -> str:
    """IMGSEARCH_WIKI_CONTACT from the environment, else from .env (mode 600)."""
    value = __import__("os").environ.get("IMGSEARCH_WIKI_CONTACT", "")
    if not value and config.ENV_FILE.exists():
        for line in config.ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith("IMGSEARCH_WIKI_CONTACT="):
                value = line.split("=", 1)[1].strip()
    return value


CONTACT = _contact()
USER_AGENT = f"imgsearch-enrichment/0.1 ({CONTACT})"
PAUSE_S = 0.3
VIETNAM = "Q881"
# Instances that are not places: human, business, enterprise, company, brand, organization,
# public company, chain store, retail chain, website, film, TV series, given name, family name.
NOT_PLACE = {"Q5", "Q4830453", "Q6881511", "Q783794", "Q431289", "Q43229", "Q891723", "Q507619", "Q18043413",
             "Q35127", "Q11424", "Q5398426", "Q202444", "Q101352", "Q13442814", "Q4167410"}
PROPS = {"P131": "LOCATED_IN", "P708": "MEMBER_OF", "P361": "PART_OF", "P127": "OWNED_BY", "P137": "OWNED_BY",
         "P149": "STYLE", "P571": "YEAR_BUILT", "P140": "RELIGION", "P625": "COORD"}
ADMIN_HEADS = ["thanh pho truc thuoc trung uong", "thanh pho", "tinh", "quan", "huyen", "thi xa", "phuong", "xa",
               "thi tran"]


def _get(params: dict, api: str = API) -> dict:
    import httpx
    if not CONTACT:
        raise SystemExit("set IMGSEARCH_WIKI_CONTACT (URL or e-mail for the Wikimedia User-Agent policy)")
    for attempt in range(5):
        try:
            r = httpx.get(api, params={**params, "format": "json"}, headers={"User-Agent": USER_AGENT}, timeout=30)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(float(r.headers.get("retry-after", 5 * (attempt + 1))))
                continue
            r.raise_for_status()
            time.sleep(PAUSE_S)
            return r.json()
        except Exception:  # network hiccup: back off and retry
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"Wikidata request failed: {params}")


def _key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def search(text: str) -> list[dict]:
    path = OUT / "search" / f"{_key(text)}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))["search"]
    body = _get({"action": "wbsearchentities", "search": text, "language": "vi", "uselang": "vi", "limit": 7,
                 "type": "item"})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"text": text, "search": body.get("search", [])}, ensure_ascii=False), encoding="utf-8")
    return body.get("search", [])


def items(qids) -> dict[str, dict]:
    """Items by QID, from cache or fetched 50 at a time."""
    out, missing = {}, []
    for q in sorted(set(qids)):
        path = OUT / "items" / f"{q}.json"
        cached = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        if cached is not None and "sitelinks" in cached:
            out[q] = cached
        else:
            missing.append(q)  # also items cached before sitelinks were kept
    for n in range(0, len(missing), 50):
        body = _get({"action": "wbgetentities", "ids": "|".join(missing[n:n + 50]),
                     "props": "labels|aliases|descriptions|claims|sitelinks/urls", "languages": "vi|en",
                     "sitefilter": "viwiki|enwiki"})
        for q, item in body.get("entities", {}).items():
            if "missing" in item:
                continue
            slim = {"id": q, "labels": item.get("labels", {}), "aliases": item.get("aliases", {}),
                    "descriptions": item.get("descriptions", {}),
                    # Readable links ("…/wiki/Vương_cung_thánh_đường_Phú_Nhai"); browsers accept both forms.
                    "sitelinks": {k: unquote(v.get("url", "")) for k, v in item.get("sitelinks", {}).items()},
                    "claims": {p: item["claims"][p] for p in item.get("claims", {})
                               if p in PROPS or p in ("P17", "P31")}}
            path = OUT / "items" / f"{q}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(slim, ensure_ascii=False), encoding="utf-8")
            out[q] = slim
    return out


def entities() -> dict[str, str]:
    """entity_id -> full entity name, approved entities only."""
    names = {}
    for r in records.load_images():
        for link in r["links"]:
            names[link["entity_id"]] = link["entity_name"]
    return names


def claim_values(item: dict, prop: str) -> list:
    out = []
    for c in item.get("claims", {}).get(prop, []):
        if c.get("rank") == "deprecated":
            continue
        dv = c.get("mainsnak", {}).get("datavalue")
        if not dv:
            continue
        v = dv["value"]
        out.append(v.get("id") if isinstance(v, dict) and "id" in v else v)
    return out


def labels(item: dict) -> set[str]:
    out = {item.get("labels", {}).get(lang, {}).get("value", "") for lang in ("vi", "en")}
    out |= {a["value"] for a in item.get("aliases", {}).get("vi", [])}
    return {fold(x) for x in out if x}


def label(item: dict) -> str:
    for lang in ("vi", "en"):
        if lang in item.get("labels", {}):
            return item["labels"][lang]["value"]
    return item["id"]


def fetch() -> None:
    names = entities()
    texts = sorted({" ".join(records.main_name(n).split()) for n in names.values()})
    print(f"{len(names)} entities, {len(texts)} search strings", flush=True)
    candidates = set()
    for n, text in enumerate(texts):
        candidates |= {c["id"] for c in search(" ".join(text.split()))}
        if n % 200 == 0:
            print(f"search {n}/{len(texts)}", flush=True)
    print(f"{len(candidates)} candidate items", flush=True)
    complete(candidates)


def complete(candidates) -> dict:
    """Fetch candidate items, their P131 chains (up to 5 levels) and the targets of the other properties."""
    got = items(candidates)
    frontier = {v for it in got.values() for v in claim_values(it, "P131")}
    for level in range(5):
        frontier -= set(got)
        if not frontier:
            break
        got.update(items(frontier))
        frontier = {v for q in frontier if q in got for v in claim_values(got[q], "P131")}
        print(f"admin level {level + 1}: {len(got)} items", flush=True)
    targets = {v for it in got.values() for p in ("P708", "P361", "P127", "P137", "P149", "P140")
               for v in claim_values(it, p) if isinstance(v, str)}
    got.update(items(targets - set(got)))
    print(f"done: {len(got)} items cached", flush=True)
    return got


# ---- pass 2: parts of a known place, and Wikipedia search ------------------------------------
# Many entities are a part or a view of a place that has its own Wikipedia article:
# "Bãi container cảng Chu Lai" -> "Cảng Chu Lai", "Tháp chuông Nhà thờ Cửa Bắc Hà Nội" -> "Nhà thờ Cửa Bắc".
# Pass 2 runs only for entities pass 1 could not match, and records the relation ("same" or
# "part_of") so a part never takes over the aliases of the whole.

WP_API = "https://vi.wikipedia.org/w/api.php"
HEADS = ["nhà thờ", "chùa", "đền", "đình", "miếu", "phủ", "tu viện", "thiền viện", "thánh thất", "thánh địa",
         "cảng", "bến cảng", "cầu", "sân vận động", "sân bay", "sân golf", "chợ", "nhà ga", "ga", "bến xe", "bến tàu",
         "khu đô thị", "tòa nhà", "toà nhà", "tháp", "trung tâm thương mại", "công viên", "vườn quốc gia", "bảo tàng",
         "lăng", "nhà hát", "khách sạn", "bệnh viện", "trường", "đại học", "quảng trường", "khu du lịch", "nhà máy",
         "nghĩa trang", "di tích", "thành", "hồ", "núi", "đèo", "đảo", "vịnh", "động", "hang", "bãi biển", "làng",
         "phố", "đường", "đại lộ", "khu công nghiệp", "thủy điện", "nhà tưởng niệm", "tượng đài", "văn miếu",
         "hội quán", "dinh", "cung", "thác"]
# Heads are matched with diacritics: folded, "phủ" (temple) would hit "Phú Nhai" and "động" (cave) "sân vận động".
_HEADS = sorted({tuple(h.split()) for h in HEADS}, key=len, reverse=True)


def _trailing_place_stripped(words: list[str]) -> list[str] | None:
    """The words without a trailing province or city name ("chùa keo thái bình" -> "chùa keo")."""
    f = [fold(w) for w in words]
    places = {tuple(k.split()) for k in PROVINCE_BY_FOLD} | {tuple(fold(c).split()) for c in gazetteer.CITIES}
    for n in range(min(4, len(f) - 2), 0, -1):
        if tuple(" ".join(f[-n:]).split()) in places:
            return words[:-n]
    return None


def pass2_strings(name: str) -> list[tuple[str, str]]:
    """(search string, relation) pairs for an entity: its main name without a trailing place
    ("same"), and every tail of the name that starts with a place noun ("part_of")."""
    main = " ".join(records.main_name(name).split())
    words = main.split()
    out = []
    stripped = _trailing_place_stripped(words)
    if stripped and len(stripped) >= 2:
        out.append((" ".join(stripped), "same"))
    lower = [unicodedata.normalize("NFC", w.lower()) for w in words]
    covered = set()  # positions inside a multi-word head that started earlier ("sân vận động")
    for j in range(len(lower)):
        for h in _HEADS:
            if tuple(lower[j:j + len(h)]) == h and len(h) > 1:
                covered |= set(range(j + 1, j + len(h)))
    for i in range(1, len(words) - 1):
        if i not in covered and any(tuple(lower[i:i + len(h)]) == h for h in _HEADS) and len(words) - i >= 2:
            tail = words[i:]
            out.append((" ".join(tail), "part_of"))
            t2 = _trailing_place_stripped(tail)
            if t2 and len(t2) >= 2:
                out.append((" ".join(t2), "part_of"))
    seen, uniq = set(), []
    for text, rel in out:
        if fold(text) not in seen and fold(text) != fold(main):
            seen.add(fold(text))
            uniq.append((text, rel))
    return uniq[:4]


def _contained(title: str, main: str) -> str | None:
    """A Wikipedia title found inside the entity's name, starting with a place noun and at least
    3 words: "Chợ Bình Tây" in "Chợ Bình Tây - Chợ Lớn" (same: the rest follows a separator),
    "Sân vận động Quốc gia Mỹ Đình" in "Khán đài B sân vận động Quốc gia Mỹ Đình" (part_of)."""
    t = re.sub(r"\s*\([^)]*\)\s*$", "", title).strip()  # "Chùa Đậu (Hà Nội)" -> "Chùa Đậu"
    words = t.split()
    if len(words) < 3 or not any(tuple(unicodedata.normalize("NFC", t.lower()).split()[:len(h)]) == h for h in _HEADS):
        return None
    ft, fm = f" {fold(t)} ", f" {fold(main)} "
    if ft not in fm:
        return None
    if fm.startswith(ft):
        rest = main[len(t):].strip() if fold(main[:len(t)]) == fold(t) else None
        return "same" if rest is None or not rest or rest[0] in "-—–,(:/" else "part_of"
    return "part_of"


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
    """Pass 2 downloads for the entities pass 1 left without a match."""
    summary = match(pass2=False)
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


# ---- matching ---------------------------------------------------------------------------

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
    """cands: qid -> relation. Returns (qid or None, match kind or reason, usable candidates)."""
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


def match(pass2: bool = True) -> dict:
    """Pass 1 for every entity; pass 2 (when its downloads exist) for the ones pass 1 left unmatched.
    Match kinds: "name+province", "name_only" (pass 1); "p2_same:<kind>", "p2_part_of:<kind>" (pass 2)."""
    cache = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (OUT / "items").glob("*.json")}
    names = entities()
    stats = collections.Counter()
    matches, facts = [], []
    for eid, name in sorted(names.items()):
        prov = name_province(name)
        q, kind, ok = _choose(_pass1(name, cache), prov, cache)
        relation = "same"
        if q is None and pass2:
            cands = _pass2(name, cache)
            q2, kind2, ok2 = _choose(cands, prov, cache)
            if q2 is not None:
                relation = cands[q2]
                q, kind = q2, f"p2_{relation}:{kind2}"
            elif ok2 and not ok:
                kind, ok = kind2, ok2
        if q is None:
            stats[kind] += 1
            matches.append({"entity_id": eid, "entity_name": name, "qid": None, "reason": kind, "candidates": ok[:5]})
            continue
        it = cache[q]
        stats[kind] += 1
        matches.append({"entity_id": eid, "entity_name": name, "qid": q, "match": kind, "relation": relation,
                        "label": label(it), "description": it.get("descriptions", {}).get("vi", {}).get("value", ""),
                        "wikidata_url": f"https://www.wikidata.org/wiki/{q}",
                        "wikipedia_vi": it.get("sitelinks", {}).get("viwiki"),
                        "wikipedia_en": it.get("sitelinks", {}).get("enwiki")})
        base = {"entity_id": eid, "entity_name": name, "qid": q, "match": kind, "relation": relation}
        facts.extend(_facts(base, it, cache, relation, {fold(records.main_name(name)), fold(name)}))
    # One item matched by entities whose names put them in different provinces is a shared generic
    # name ("Chùa Ông", "Miếu Quan Đế" -> one Hội quán): weak matches to it are dropped.
    provs_by_q = collections.defaultdict(set)
    for m in matches:
        if m["qid"] and name_province(m["entity_name"]):
            provs_by_q[m["qid"]].add(name_province(m["entity_name"]))
    shared = {q for q, ps in provs_by_q.items() if len(ps) > 1}
    weak = ("name_only", "name+province_unchecked")
    dropped = {m["entity_id"] for m in matches if m["qid"] in shared and m["match"].endswith(weak)}
    for m in matches:
        if m["entity_id"] in dropped:
            stats[m["match"]] -= 1
            stats["shared_generic_name"] += 1
            m.clear()
    matches = [m for m in matches if m] + [{"entity_id": eid, "entity_name": names[eid], "qid": None,
                                            "reason": "shared_generic_name", "candidates": []} for eid in sorted(dropped)]
    facts = [f for f in facts if f["entity_id"] not in dropped]
    matches, facts = _apply_answers(matches, facts, cache, stats)
    _write_review(matches, cache)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "matches.jsonl").write_text("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in matches), encoding="utf-8")
    (OUT / "facts.jsonl").write_text("".join(json.dumps(f, ensure_ascii=False) + "\n" for f in facts), encoding="utf-8")
    write_link_table(matches)
    entities_with = collections.defaultdict(set)
    for f in facts:
        entities_with[f["predicate"] + ("/" + f["level"] if "level" in f else "")].add(f["entity_id"])
    with_vi = sum(1 for m in matches if m.get("wikipedia_vi"))
    summary = {"entities": len(names), "matched": sum(1 for m in matches if m["qid"]), "with_wikipedia_vi": with_vi,
               "by_kind": dict(stats), "facts": len(facts),
               "entities_with": {k: len(v) for k, v in sorted(entities_with.items())}}
    (OUT / "stats.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


# ---------------------------------------------------------------- human in the loop (2026-11-24)
# Unsure matches go to the review queue "wikidata" (PostgreSQL; answered on /admin): the right QID
# or "khong". Answers win over the rules on every run.
UNSURE_REASONS = ("ambiguous", "province_mismatch")
UNSURE_KINDS = ("name_only", "name+province_unchecked")


def human_answers() -> dict[str, str]:
    from .. import review
    return {e: a["answer"] for e, a in review.answers("wikidata").items()}


def _apply_answers(matches: list[dict], facts: list[dict], cache: dict, stats) -> tuple[list[dict], list[dict]]:
    answers = human_answers()
    if not answers:
        return matches, facts
    wanted = [q for q in answers.values() if q != "khong" and q not in cache]
    cache.update(items(wanted))  # a QID typed by a person may not be cached yet
    out = []
    for m in matches:
        a = answers.get(m["entity_id"])
        if not a or a == m.get("qid"):
            out.append(m)
            continue
        facts = [f for f in facts if f["entity_id"] != m["entity_id"]]
        stats["human_" + ("rejected" if a == "khong" else "chosen")] += 1
        if a == "khong" or a not in cache:
            out.append({"entity_id": m["entity_id"], "entity_name": m["entity_name"], "qid": None,
                        "reason": "human_rejected" if a == "khong" else "human_qid_missing", "candidates": []})
            continue
        it = cache[a]
        out.append({"entity_id": m["entity_id"], "entity_name": m["entity_name"], "qid": a, "match": "human",
                    "relation": "same", "label": label(it),
                    "description": it.get("descriptions", {}).get("vi", {}).get("value", ""),
                    "wikidata_url": f"https://www.wikidata.org/wiki/{a}",
                    "wikipedia_vi": it.get("sitelinks", {}).get("viwiki"),
                    "wikipedia_en": it.get("sitelinks", {}).get("enwiki")})
        base = {"entity_id": m["entity_id"], "entity_name": m["entity_name"], "qid": a, "match": "human", "relation": "same"}
        name = m["entity_name"]
        facts.extend(_facts(base, it, cache, "same", {fold(records.main_name(name)), fold(name)}))
    return out, facts


def _write_review(matches: list[dict], cache: dict) -> None:
    """Unsure, unanswered matches -> review queue "wikidata"."""
    from .. import review
    answered = human_answers()

    def show(q: str) -> str:
        it = cache.get(q, {})
        desc = it.get("descriptions", {}).get("vi", {}).get("value", "")
        return f"{q}: {label(it)}" + (f" — {desc}" if desc else "")

    items = {}
    for m in matches:
        if m["entity_id"] in answered:
            continue
        if m["qid"] is None and m.get("reason") in UNSURE_REASONS:
            items[m["entity_id"]] = {"entity_name": m["entity_name"], "ly_do": REASONS.get(m["reason"], m["reason"]),
                                     "dang_chon": "", "ung_vien": [show(q) for q in m["candidates"]]}
        elif m["qid"] and m.get("match", "").endswith(UNSURE_KINDS):
            items[m["entity_id"]] = {"entity_name": m["entity_name"],
                                     "ly_do": "ghép được nhưng chưa chắc: " + kind_vi(m["match"]),
                                     "dang_chon": show(m["qid"]), "ung_vien": []}
    review.put("wikidata", items)


NONE = "không có"
REASONS = {"no_candidate": "không tìm thấy trên Wikidata/Wikipedia", "province_mismatch": "có tên trùng nhưng khác tỉnh",
           "ambiguous": "nhiều mục trùng tên, không chọn được",
           "shared_generic_name": "tên chung chung, một mục wiki bị nhiều tỉnh dùng",
           "human_rejected": "người duyệt nói không có", "human_qid_missing": "QID người duyệt gõ không tải được"}
KIND_VI = {"human": "người duyệt chọn", "name+province": "trùng tên và tỉnh", "name+province_text": "trùng tên, tỉnh theo mô tả wiki",
           "name+province_unchecked": "trùng tên, wiki không ghi tỉnh", "name_only": "trùng tên (tên không có tỉnh)"}


def kind_vi(kind: str) -> str:
    if kind.startswith("p2_"):
        rel, base = kind[3:].split(":", 1)
        return ("lượt 2, là một phần của mục wiki, " if rel == "part_of" else "lượt 2, ") + KIND_VI.get(base, base)
    return KIND_VI.get(kind, kind)


def write_link_table(matches: list[dict]) -> None:
    """entities_wiki.csv: one row per approved entity with its wiki links, "không có" when none.
    Opens in Excel (UTF-8 with BOM)."""
    import csv
    images = collections.Counter(l["entity_id"] for r in records.load_images() for l in r["links"])
    group = {l["entity_id"]: l["leaf_label"] for r in records.load_images() for l in r["links"]}
    with (OUT / "entities_wiki.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["entity_id", "entity_name", "leaf_label", "so_anh", "link_wikipedia_vi", "link_wikipedia_en",
                    "link_wikidata", "ten_tren_wiki", "cach_ghep", "ghi_chu"])
        for m in sorted(matches, key=lambda m: m["entity_name"]):
            found = m.get("qid") is not None
            w.writerow([m["entity_id"], m["entity_name"], group.get(m["entity_id"], ""), images[m["entity_id"]],
                        m.get("wikipedia_vi") or NONE, m.get("wikipedia_en") or NONE,
                        m.get("wikidata_url") or NONE, m.get("label", ""), kind_vi(m["match"]) if found else "",
                        "" if found else REASONS.get(m.get("reason"), m.get("reason", ""))])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["fetch", "fetch2", "all", "match"],
                        help="fetch = pass 1 downloads; fetch2 = pass 2 downloads; all = both, then match")
    args = parser.parse_args()
    if args.step in ("fetch", "all"):
        fetch()
    if args.step in ("fetch2", "all"):
        fetch2()
    if args.step in ("match", "all"):
        print(json.dumps(match(), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.exit(main())
