"""Sizes read from text, for external.sizes when Wikidata has none:
  from_articles  the article attributes (attributes.article_attrs: quy_mo, kich_thuoc, chieu_dai, so_tang ...)
  from_pages     heights in the article pages, kept only when the sentence is about the entity itself
"""
from __future__ import annotations

import collections
import json
import re
import unicodedata

from .. import config, kinds, records
from ..search.entities import fold, norm


NUM = r"(\d+(?:[.,]\d+)*)"
AREA_UNITS = {"km2": 1_000_000, "km²": 1_000_000, "ha": 10_000, "hecta": 10_000, "héc-ta": 10_000,
              "m2": 1, "m²": 1, "mét vuông": 1}
LEN_UNITS = {"km": 1000, "m": 1, "mét": 1}


def number(text: str) -> float | None:
    """Vietnamese numbers: "1.000" is a thousand, "1,3" is one point three; None for a malformed one ("643.423.00")."""
    try:
        if "," in text:
            return float(text.replace(".", "").replace(",", "."))
        parts = text.split(".")
        return float("".join(parts)) if len(parts) > 1 and all(len(p) == 3 for p in parts[1:]) else float(text)
    except ValueError:
        return None


def _unit(text: str, units: dict, after: str = "") -> float | None:
    for u in sorted(units, key=len, reverse=True):
        m = re.search(after + NUM + r"\s*" + re.escape(u) + r"(?![\w²])", text)
        if m and (v := number(m.group(1))) is not None:
            return round(v * units[u], 2)
    return None


def from_articles() -> dict[str, dict]:
    """entity_id -> sizes read from the article attributes (attributes.article_attrs): quy_mo / dien_tich_san
    (area), kich_thuoc ("cao 72m", "dài 34m", "148ha"), chieu_dai, so_tang. The largest value seen wins."""
    out: dict[str, dict] = {}
    for line in open(config.DATA / "attributes" / "article_attrs.jsonl", encoding="utf-8"):
        r = json.loads(line)
        key, text, found = r["key"], r["value"].lower(), {}
        if key in ("quy_mo", "kich_thuoc", "dien_tich_san"):
            found["area_m2"] = _unit(text, AREA_UNITS)
        if key == "kich_thuoc":
            found["height_m"] = _unit(text, LEN_UNITS, r"cao(?: khoảng| gần| hơn| trên)?\s*")
            found["length_m"] = _unit(text, LEN_UNITS, r"dài(?: khoảng| gần| hơn| trên)?\s*")
        if key == "chieu_dai":
            found["length_m"] = _unit(text, LEN_UNITS)
        if key == "so_tang" and (m := re.match(r"\s*(\d{1,3})\b", text)):
            found["floors"] = int(m.group(1))
        sizes = out.setdefault(r["entity_id"], {})
        for k, v in found.items():
            if v:
                sizes[k] = max(v, sizes.get(k, 0))
    return {eid: s for eid, s in out.items() if s}


# Heights in the article pages (articles.pages, several pages an entity, often about something nearby):
# "<noun> ... cao 24m" counts only when the nearest object noun before "cao" is the entity's own kind
# ("tượng" for "Tượng Quán Thế Âm ...") or "công trình", and the entity's name is in that sentence or the
# one before. "mái / tháp chuông / cột ... cao 14m" in a church article is not the church; "ở độ cao 500m"
# is altitude.
PAGE_HEIGHT = re.compile(r"(?<!độ )\b(?:chiều )?cao(?: khoảng| gần| hơn| trên| tới| đến| chừng)?\s*(\d+(?:[.,]\d+)?)\s*(?:m|mét)\b"
                         r"(?!\s*(?:so với|trên mực))")
SENTENCE = re.compile(r"(?<!\d)[.!?;\n]+(?!\d)")
OBJECT_NOUNS = sorted({*kinds.KINDS, *kinds.PART_NOUNS}, key=len, reverse=True)
NOUN = re.compile(r"(?<!\w)(" + "|".join(map(re.escape, OBJECT_NOUNS)) + r")(?!\w)")


MAX_FLOOR_M = 5.5  # a height from articles above floors x this is dropped


def _core(name: str, places: set[str]) -> str:
    """Folded name before any " - ", comma, parenthesis or slash, without a trailing province."""
    c = fold(re.split(r" - | – |,|\(|/", records.main_name(name))[0])
    return next((c[:-len(p) - 1] for p in places if c.endswith(" " + p)), c)


def _name_end(low: str, names: list[list[str]]) -> int:
    """Where the last of the (folded) names ends in the text, -1 when none is in it."""
    words = [(m.end(), fold(m.group())) for m in re.finditer(r"\w+", low)]
    folded = [w for _, w in words]
    ends = [words[i + len(n) - 1][0] for n in names for i in range(len(folded) - len(n) + 1) if folded[i:i + len(n)] == n]
    return max(ends, default=-1)


def page_height(name: str, text: str, places: set[str]) -> float | None:
    core = _core(name, places)
    if len(core.split()) < 2:
        return None
    m0 = NOUN.match(norm(records.main_name(name)))
    kind = m0.group(1) if m0 else None
    # a name with no kind noun ("Lotte Center Hà Nội") is a building when an article says so
    ok = kinds.same_kind(kind or "tòa nhà") | {"công trình"}
    tail = " ".join(core.split()[-2:])
    sentences = SENTENCE.split(text)
    for i, sentence in enumerate(sentences):
        near = f" {fold(' '.join(sentences[max(0, i - 1):i + 1]))} "
        if f" {core} " not in near and f" {tail} " not in near:
            continue
        low = unicodedata.normalize("NFC", sentence.lower())
        for m in PAGE_HEIGHT.finditer(low):
            end = _name_end(low[:m.start()], [core.split(), tail.split()])
            if end >= 0:  # the name is in the sentence: only a noun after it can be another subject
                after = NOUN.findall(low[end:m.start()])
                fits = not after or after[-1] in ok
            else:
                nouns = NOUN.findall(low[:m.start()])
                fits = bool(nouns) and nouns[-1] in ok
            if fits and (v := number(m.group(1))) and 3 <= v < 700:
                return v
    return None


def from_pages() -> dict[str, dict]:
    """entity_id -> {"height_m"}: the height most pages give (ties: the first seen)."""
    from ..graph import gazetteer
    from .wikidata import PROVINCE_BY_FOLD
    places = set(PROVINCE_BY_FOLD) | {fold(c) for c in gazetteer.CITIES}
    seen: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for line in open(config.DATA / "external" / "articles" / "pages.jsonl", encoding="utf-8"):
        r = json.loads(line)
        if (v := page_height(r["entity_name"], r.get("text") or "", places)) is not None:
            seen[r["entity_id"]][v] += 1
    return {eid: {"height_m": c.most_common(1)[0][0]} for eid, c in seen.items()}
