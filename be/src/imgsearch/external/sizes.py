"""Sizes from Wikidata for the entities matched to an item as the same thing (matches.jsonl, relation "same"):
height P2048, area P2046, length P2043, floors above ground P1101, in metres / square metres, and the year
built (inception P571, else official opening P1619) for "cổ nhất", which beats the year read from articles.
Search ranks "cao nhất / to nhất / lớn nhất / rộng nhất / dài nhất" by them (search.multihop ORDER_ATTR,
via the graph export graph2.legacy). A "part of" match gives the item's sizes as in_height_m / in_area_m2 ...:
a tower is not as big as its pagoda, so search ranks by them only after the entities measured themselves.
Without Wikidata: the article attributes, then heights read from article pages (page_height).
A QID chosen in the review queue "wikidata" (manual/answers.csv) counts as a "same" match.

Duplicates: one building is often several entities ("Lotte Center Hà Nội", "Mặt tiền Lotte Center Hà Nội",
"Lotte Center Hà Nội văn phòng cao cấp"). Every entity whose name starts with a Wikidata label / alias of a
matched item, or with the matched entity's own name (without a trailing province), gets that item's sizes;
Wikidata beats the numbers read from articles (often only "65 tầng" x 3.5 m). Only the start of the name: a
name that merely contains it is usually something inside or beside it ("Tòa nhà Phú Mỹ Hưng Tower" is not
the 409 ha urban area, "Cột cờ ... đảo Bạch Long Vĩ" not the island). For a building (an item with a height
or floors) a leading "tòa nhà / tòa / cao ốc / tháp" is skipped, and when a person chose the item a one-word
name counts ("Cao ốc Keangnam Landmark Tower" -> "Keangnam Hà Nội" -> "keangnam"). A name that names another
province than the matched entity is left out ("Hilton Sài Gòn" is not "Hilton Đà Nẵng").

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.external.sizes      -> db/external/wikidata/sizes.jsonl
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request

from .. import config, kinds, records
from ..search.entities import fold
from .article_sizes import MAX_FLOOR_M, from_articles, from_pages

DIR = config.DATA / "external" / "wikidata"
OUT = DIR / "sizes.jsonl"
API = "https://www.wikidata.org/w/api.php"
UA = "imgsearch/1.0 (Vietnamese landmark image search; sizes)"
PROPS = {"P2048": "height_m", "P2046": "area_m2", "P2043": "length_m", "P1101": "floors"}
# unit item -> factor to metres (length props) or square metres (area)
UNITS = {"Q11573": 1, "Q828224": 1000, "Q174728": 0.01, "Q3710": 0.3048,  # m, km, cm, foot
         "Q25343": 1, "Q35852": 10_000, "Q712226": 1_000_000, "Q81292": 4046.86,  # m², ha, km², acre
         "Q199": 1, "1": 1}  # a count (floors): Wikidata writes its unit as "1"


def value(claims: list[dict]) -> float | None:
    """The preferred (else first normal) quantity of a property, in SI units."""
    best = sorted(claims, key=lambda c: c.get("rank") != "preferred")
    for c in best:
        if c.get("rank") == "deprecated":
            continue
        dv = (c.get("mainsnak") or {}).get("datavalue", {}).get("value") or {}
        unit = str(dv.get("unit", "1")).rsplit("/", 1)[-1]
        factor = UNITS.get(unit)
        if "amount" in dv and factor:
            return round(float(dv["amount"]) * factor, 2)
    return None


def year(claims: list[dict]) -> int | None:
    """The preferred (else first normal) year of a time property, None when only the decade or century is known."""
    for c in sorted(claims, key=lambda c: c.get("rank") != "preferred"):
        dv = (c.get("mainsnak") or {}).get("datavalue", {}).get("value") or {}
        t = dv.get("time", "")
        if c.get("rank") != "deprecated" and t.startswith("+") and dv.get("precision", 0) >= 9:
            return int(t[1:5])
    return None


def _get(url: str) -> dict:
    for attempt in range(4):  # Wikidata times out or answers 429 now and then
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=60) as r:
                return json.load(r)
        except OSError:
            if attempt == 3:
                raise
            time.sleep(10 * (attempt + 1))


def fetch(qids: list[str]) -> tuple[dict[str, dict], dict[str, set[str]]]:
    """(qid -> sizes, qid -> folded vi / en labels and aliases) for the items that have a size."""
    out, labels = {}, {}
    for i in range(0, len(qids), 50):
        q = urllib.parse.urlencode({"action": "wbgetentities", "ids": "|".join(qids[i:i + 50]),
                                    "props": "claims|labels|aliases", "languages": "vi|en", "format": "json"})
        for qid, item in _get(f"{API}?{q}").get("entities", {}).items():
            claims = item.get("claims") or {}
            sizes = {name: v for p, name in PROPS.items() if p in claims and (v := value(claims[p])) is not None}
            if y := year(claims.get("P571", [])) or year(claims.get("P1619", [])):  # inception, else opening
                sizes["year_built"] = y
            if sizes:
                out[qid] = sizes
                labels[qid] = {fold(x["value"]) for x in item.get("labels", {}).values()} | {
                    fold(a["value"]) for al in item.get("aliases", {}).values() for a in al}
    return out, labels


BUILDING_HEADS = tuple(sorted({fold(k) + " " for k in kinds.same_kind("tòa nhà")}, key=len, reverse=True))


def anchors(same: list[dict], labels: dict[str, set[str]], towers: set[str]) -> dict[str, str]:
    """Folded phrase -> QID: the item's labels and aliases, and the matched entity's main name with and
    without a trailing province ("Landmark 81 TP.HCM" -> "landmark 81"). Short phrases ("hang bai";
    one word of 6+ letters is enough for a building a person matched) and phrases of two items are left out."""
    from ..graph import gazetteer
    from .wikidata import PROVINCE_BY_FOLD
    places = set(PROVINCE_BY_FOLD) | {fold(c) for c in gazetteer.CITIES}
    by_phrase: dict[str, set[str]] = {}
    for m in same:
        if m["qid"] not in labels:
            continue
        main = fold(records.main_name(m["entity_name"]))
        own = {main} | {main[:-len(pl) - 1] for pl in places if main.endswith(" " + pl)}
        for p in labels[m["qid"]] | own:
            if (len(p) >= 10 and len(p.split()) >= 2) or (m["qid"] in towers and m["human"] and len(p) >= 6):
                by_phrase.setdefault(p, set()).add(m["qid"])
    return {p: next(iter(q)) for p, q in by_phrase.items() if len(q) == 1}


def group_of(name: str, phrases: dict[str, str], towers: set[str], province: dict[str, str | None]) -> str | None:
    """The QID of the longest phrase the name starts with (whole words), None when none is or when the
    name is in another province than the entity matched to that QID (province: qid -> its province)."""
    # ponytail: scan over every phrase (5k names x ~300 phrases, a second); an index if it grows
    text = fold(name) + " "
    bare = next((text[len(h):] for h in BUILDING_HEADS if text.startswith(h)), text)
    found = [p for p in phrases if text.startswith(p + " ") or (phrases[p] in towers and bare.startswith(p + " "))]
    best = max(found, key=len, default=None)
    if best is None:
        return None
    from .wikidata import name_province
    here, there = name_province(name), province.get(phrases[best])
    return phrases[best] if not (here and there and here != there) else None


def main() -> int:
    matches = [json.loads(line) for line in open(DIR / "matches.jsonl", encoding="utf-8")]
    names = {m["entity_id"]: m["entity_name"] for m in matches}
    from .. import review
    human = {e: a["answer"] for e, a in review.answers("wikidata").items()}
    same, part_of = [], {}
    for m in matches:
        qid, rel = human.get(m["entity_id"]), m.get("relation")
        if qid and qid != m.get("qid"):
            rel = "same"  # a person typed another item: the entity itself; the same one keeps its relation
        qid = qid or m.get("qid")
        if qid and qid != "khong" and rel == "same":
            same.append({**m, "qid": qid, "human": m["entity_id"] in human})
        elif qid and qid != "khong" and rel == "part_of":
            part_of[m["entity_id"]] = qid
    wikidata, labels = fetch(sorted({m["qid"] for m in same} | set(part_of.values())))
    towers = {q for q, s in wikidata.items() if "height_m" in s or "floors" in s}
    phrases = anchors(same, labels, towers)
    from .wikidata import name_province
    province = {m["qid"]: name_province(m["entity_name"]) for m in same if m["qid"] in wikidata}
    qid_of = {m["entity_id"]: m["qid"] for m in same}
    pages = from_pages()
    merged: dict[str, dict] = {eid: {**sizes, "source": "trang bài viết"} for eid, sizes in pages.items()}
    for eid, sizes in from_articles().items():  # the article attributes beat a sentence of a page
        kept_page = eid in pages and "height_m" not in sizes
        merged[eid] = {**merged.get(eid, {}), **sizes, "source": "bài báo, trang bài viết" if kept_page else "bài báo"}
    for sizes in merged.values():  # a sales page: "68 tầng ... tòa tháp trung tâm cao hơn 400 mét" (5.9 m a floor)
        # ponytail: fixed 5.5 m a floor (Keangnam 4.8, Lotte 4.1, Bitexco 3.9); Wikidata heights are not checked
        if sizes.get("floors") and sizes.get("height_m", 0) > sizes["floors"] * MAX_FLOOR_M:
            del sizes["height_m"]
    for eid, name in names.items():  # Wikidata wins where both have a value, also for a duplicate entity
        qid = qid_of.get(eid) or (group_of(name, phrases, towers, province) if human.get(eid) != "khong" else None)
        if qid in wikidata:
            sized = set(wikidata[qid]) - {"year_built"}  # a year alone does not make the sizes Wikidata's
            merged[eid] = {**merged.get(eid, {}), **wikidata[qid], "qid": qid, **({"source": "Wikidata"} if sized else {}),
                           **({} if qid_of.get(eid) else {"via": "trùng tên"})}
    # A part ("Cổng chùa Bái Đính") keeps the sizes of what it is part of under in_*: search ranks by them only
    # after every entity with its own measure (a gate is not 539 ha, but it is a picture of that pagoda).
    for eid, qid in part_of.items():
        if qid in wikidata and "qid" not in merged.get(eid, {}):
            merged.setdefault(eid, {}).update({f"in_{k}": v for k, v in wikidata[qid].items()}, in_qid=qid)
    for sizes in merged.values():  # "cao nhất" for a building known only by floors: about 3.5 m a floor
        if "height_m" not in sizes and sizes.get("floors"):
            sizes["height_m"], sizes["height_note"] = round(sizes["floors"] * 3.5, 1), "ước từ số tầng"
    with open(OUT, "w", encoding="utf-8") as fh:
        for eid, sizes in merged.items():
            fh.write(json.dumps({"entity_id": eid, "entity_name": names.get(eid, ""), **sizes}, ensure_ascii=False) + "\n")
    print(json.dumps({"entities": len(merged), **{k: sum(k in s for s in merged.values()) for k in [*PROPS.values(), "year_built"]}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
