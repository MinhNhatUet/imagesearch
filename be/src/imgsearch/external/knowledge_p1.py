"""Part 1 of knowledge.py (split under 300 lines, 30/11); import from knowledge, not from here."""
from __future__ import annotations

from . import wikidata as wd
from .. import config
from .. import records
import hashlib
import json
import re
import unicodedata


OUT = config.DATA / "external" / "wiki"


WP_API = "https://vi.wikipedia.org/w/api.php"


HUMAN = "Q5"


MAX_GENERATIONS = 8


# Words that introduce the person a place is for. Longest first.
_SUBJECT_LEAD = ["lăng mộ", "mộ phần", "khu mộ", "lăng", "mộ", "đền thờ", "nhà thờ họ", "từ đường",
                 "khu lưu niệm", "nhà lưu niệm", "khu tưởng niệm", "tượng đài", "đền"]


# Titles that may sit between the lead word and the name ("Lăng vua Gia Long", "Mộ Đại tướng ...").
_TITLES = ["vua", "chúa", "chủ tịch nước", "chủ tịch", "tổng bí thư", "đại tướng", "tả quân", "thủ khoa", "nhà thơ",
           "đại danh y", "danh y", "cụ", "ông", "bà", "hoàng hậu", "thái hậu", "tướng quân"]


_AREA_PAGE = re.compile(r"\((?:thành phố|tỉnh|huyện|thị xã|thị trấn|xã|phường|quận)\)$|^Du lịch ")


_STOP = re.compile(r"\s*(\(|,| - | – | — | tại | ở |&| và | trên | trong |$)")


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def subject_names(entity_name: str) -> list[str]:
    """Person names a place may be for, read from its name; [] when the name follows no such form.

    Every lead word is tried, not only the longest that matches ("Mộ Chủ tịch Hồ Chí Minh tại
    Lăng Ba Đình" gives "Hồ Chí Minh" and "Ba Đình"; build() keeps only names whose page is a
    human). The name is the run of capitalised words after the lead and title, so trailing words
    do not hide it ("Quảng trường Lăng Bác Hồ buổi sáng" -> "Bác Hồ", a redirect to Hồ Chí Minh)."""
    name = _nfc(records.main_name(entity_name))
    low = name.lower()
    found = []
    for lead in sorted(_SUBJECT_LEAD, key=len, reverse=True):
        for m in re.finditer(rf"(?:^|\s){re.escape(lead)}\s+", low):
            rest = name[m.end():]
            # "Mộ và đền thờ Chu Văn An": skip joined lead words.
            joined = re.match(r"(?:và|&)\s+(?:" + "|".join(map(re.escape, _SUBJECT_LEAD)) + r")\s+", rest.lower())
            if joined:
                rest = rest[joined.end():]
            for title in sorted(_TITLES, key=len, reverse=True):
                if rest.lower().startswith(title + " "):
                    rest = rest[len(title) + 1:]
                    break
            cut = _STOP.search(rest)
            words = (rest[:cut.start()] if cut else rest).split()
            run = []
            for w in words:  # a person's name: 2-5 capitalised words ("Minh Mạng", "Nguyễn Bỉnh Khiêm")
                if not w[:1].isupper() or len(run) == 5:
                    break
                run.append(w)
            if len(run) >= 2:
                found.append(" ".join(run))
    return list(dict.fromkeys(found))


# ---- institutions a facility belongs to (2026-11-25): "Bể bơi Đại học Bách Khoa Hà Nội",
# "Bảo tàng Sinh học - Trường ĐH KHTN", "Bãi giữ xe Đại học Quốc gia Hà Nội". Their Wikipedia page
# says what the school teaches and what it belongs to ("trường thành viên của Đại học Quốc gia").
_ABBR = [(r"\bĐHQG\b", "Đại học Quốc gia"), (r"\bĐH\b", "Đại học"), (r"\bKHTN\b", "Khoa học Tự nhiên"),
         (r"\bKHXH&NV\b", "Khoa học Xã hội và Nhân văn"), (r"\bBK\b", "Bách khoa"), (r"\bTP\.?\s?HCM\b", "Thành phố Hồ Chí Minh"),
         (r"\bTP\.\s?Hồ Chí Minh\b", "Thành phố Hồ Chí Minh"), (r"\bHN\b", "Hà Nội")]


_INSTITUTION = re.compile(r"(?:Trường\s+)?(?:Đại học|Học viện|Viện Đại học)\s+[^()\-–—,]+", re.UNICODE)


_CITY_SUFFIX = {"Hà Nội": "Đại học Quốc gia Hà Nội", "Thành phố Hồ Chí Minh": "Đại học Quốc gia Thành phố Hồ Chí Minh"}


def institution_titles(entity_name: str) -> list[str]:
    """Wikipedia titles to try for the school or academy a place belongs to, most specific first."""
    name = _nfc(entity_name)
    for pat, full in _ABBR:
        name = re.sub(pat, full, name)
    m = _INSTITUTION.search(name)
    if not m:
        return []
    inst = re.sub(r"\s+(?:tại|ở|cơ sở|buổi|ban đêm|nhìn|đặc trưng).*$", "", m.group(0)).strip()
    words = inst.split()
    if len(words) < 3:
        return []
    core = re.sub(r"^(?:Trường\s+)?(?:Đại học|Học viện|Viện Đại học)\s+", "", inst)
    kind = "Học viện" if "Học viện" in inst.split(core)[0] else "Đại học"
    out = []
    # A parent university named after a dash: "Trường Đại học Ngoại ngữ - ĐH Đà Nẵng".
    rest = name[m.end():]
    parent = re.search(r"Đại học (?:Quốc gia [^()\-–—,]+|Đà Nẵng|Huế|Thái Nguyên)", rest)
    if parent and kind == "Đại học":
        out.append(f"Trường Đại học {core}, {parent.group(0).strip()}")
    city = next((c for c in _CITY_SUFFIX if c in name), "")
    if city and kind == "Đại học" and not core.startswith("Quốc gia"):
        out.append(f"Trường Đại học {core}, {_CITY_SUFFIX[city]}")
    out += [f"Trường Đại học {core}", f"Đại học {core}"] if kind == "Đại học" else [f"Học viện {core}"]
    for c in (city,) if city else ():
        out.append(f"Đại học {core} {c}")
    return list(dict.fromkeys(out))


def _cached(params: dict, api: str) -> dict:
    key = hashlib.sha1(json.dumps([api, params], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    path = OUT / "cache" / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    data = wd._get(params, api=api)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def wp_pages(titles: list[str]) -> dict[str, dict]:
    """Exact-title lookup on vi.wikipedia: asked title -> page (title, url, qid, extract, categories).
    Missing pages and disambiguation pages are left out."""
    out: dict[str, dict] = {}
    titles = list(dict.fromkeys(t for t in titles if t))
    for i in range(0, len(titles), 20):  # extracts with exintro: at most 20 per request
        chunk = titles[i:i + 20]
        data = _cached({"action": "query", "titles": "|".join(chunk), "redirects": 1,
                        "prop": "extracts|categories|pageprops|info", "inprop": "url",
                        "exintro": 1, "explaintext": 1, "exlimit": "max", "cllimit": "max",
                        "clshow": "!hidden", "ppprop": "wikibase_item|disambiguation"}, WP_API)
        q = data.get("query", {})
        to = {t: t for t in chunk}
        for step in q.get("normalized", []) + q.get("redirects", []):
            for asked, now in list(to.items()):
                if now == step["from"]:
                    to[asked] = step["to"]
        pages = {p["title"]: p for p in q.get("pages", {}).values() if "missing" not in p}
        for asked, final in to.items():
            p = pages.get(final)
            if p is None or "disambiguation" in p.get("pageprops", {}):
                continue
            out[asked] = {"title": p["title"], "url": p.get("fullurl", ""),
                          "qid": p.get("pageprops", {}).get("wikibase_item"),
                          "extract": (p.get("extract") or "").strip(),
                          "categories": [c["title"].split(":", 1)[1] for c in p.get("categories", [])]}
    return out


def wd_items(qids) -> dict[str, dict]:
    qids = sorted({q for q in qids if q})
    out = {}
    for i in range(0, len(qids), 50):
        data = _cached({"action": "wbgetentities", "ids": "|".join(qids[i:i + 50]),
                        "props": "claims|labels", "languages": "vi|en"}, wd.API)
        out.update(data.get("entities", {}))
    return out


def _ids(item: dict, prop: str) -> list[str]:
    vals = []
    for s in item.get("claims", {}).get(prop, []):
        v = s.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(v, dict) and v.get("id"):
            vals.append(v["id"])
    return vals


ALIAS_PROPS = ("P1477", "P742", "P1449")  # birth name, pseudonym, nickname (monolingual text)


def aliases(item: dict) -> list[str]:
    """Other names of a person (2026-11-25, "lăng Nguyễn Sinh Cung"): Wikidata labels and aliases in
    Vietnamese, plus birth name, pseudonyms and nicknames."""
    out = [item.get("labels", {}).get("vi", {}).get("value", "")]
    out += [a["value"] for a in item.get("aliases", {}).get("vi", [])]
    for prop in ALIAS_PROPS:
        for claim in item.get("claims", {}).get(prop, []):
            value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
            if isinstance(value, dict) and value.get("language") in ("vi", "mul", None):
                out.append(value.get("text", ""))
    return [a for a in dict.fromkeys(_nfc(a).strip() for a in out) if len(a.split()) >= 2]


def _label(item: dict) -> str:
    labels = item.get("labels", {})
    return (labels.get("vi") or labels.get("en") or {}).get("value", "")
