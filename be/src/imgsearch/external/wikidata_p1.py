"""Part 1 of wikidata.py (split under 300 lines, 30/11); import from wikidata, not from here."""
from __future__ import annotations

from .. import config
from .. import records
from ..graph import gazetteer
from ..search.entities import fold
from urllib.parse import unquote
import hashlib
import json
import re
import time
import unicodedata
from . import wikidata as _f  # names of later parts, read at call time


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
    places = {tuple(k.split()) for k in _f.PROVINCE_BY_FOLD} | {tuple(fold(c).split()) for c in gazetteer.CITIES}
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
