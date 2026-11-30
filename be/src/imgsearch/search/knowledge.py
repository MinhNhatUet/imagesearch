"""Knowledge branch: match a query against what Wikipedia says about each entity.

Documents come from db/external/wiki/knowledge.jsonl (external.knowledge): for each entity the
lead and categories of its own Wikipedia page and of the person it is named for ("Lăng Minh Mạng":
"Lăng tẩm các vua, chúa Nguyễn"; "Mộ và đền thờ Nguyễn Bỉnh Khiêm": "Công tước nhà Mạc").
Scoring is BM25 over accent-folded words and word pairs (search.lexical.terms), in memory.

An entity is returned only when its document covers most of the query's content words
(MIN_COVERAGE, at least MIN_MATCHED words), so a generic query does not pull in every page
that shares one word. Words keep their accents when the query has them ("nhà thờ" is not
"nhà thơ"); a query typed without accents is matched on folded words. The service turns the
returned entities into one more ranked list (their images, ordered by the caption vector) fused
with the other branches, and puts them first when the document holds every content word
(coverage 1.0). It never filters.

Wikipedia must ADD something: at least one matched content word must be absent from the
entity's own name and approved captions ("công thần", "nhà Mạc"). Otherwise the ordinary
branches already see the match, and "chùa ở Hà Nội" would put a shop on "Chùa Bộc" street first.
"""
from __future__ import annotations

import math
import os
import re
import unicodedata
from collections import Counter

from .. import config
from .lexical import terms

PATH = config.DATA / "external" / "wiki" / "knowledge.jsonl"
K1, B = 1.2, 0.75
TOP = 5
MIN_COVERAGE = float(os.environ.get("IMGSEARCH_KB_COVERAGE", "1.0"))  # 0.75 pulled in "nhà thờ ban đêm", "cầu nhìn từ trên cao"
MIN_MATCHED = 2
STOP = {"cua", "la", "va", "cac", "nhung", "o", "tai", "co", "duoc", "voi", "cho", "anh", "hinh", "mot",
        "nao", "gi", "the", "nay", "kia", "trong", "tim", "xem", "cho", "toi", "ve", "nhu"}


# A query word also counts as matched by these page words (2026-11-25: "trường DẠY khoa học cơ bản"
# against "trường ... ĐÀO TẠO, nghiên cứu khoa học cơ bản").
ALTERNATIVES = {"dạy": ["đào_tạo", "giảng_dạy"], "học": ["đào_tạo"]}
ALTERNATIVES_FOLDED = {"day": ["dao_tao", "giang_day"]}


def accented_terms(text: str) -> list[str]:
    words = re.findall(r"\w+", unicodedata.normalize("NFC", text.lower()))
    return words + [f"{a}_{b}" for a, b in zip(words, words[1:])]


def document(k: dict) -> tuple[str, list[dict]]:
    """Text of one entity's knowledge (its own name too), and the pages it came from."""
    parts, sources = [k.get("entity_name", "")], []
    for page in ([k["place"]] if k.get("place") else []) + k.get("subjects", []) + k.get("institutions", []):
        parts += [page["title"], page.get("extract", ""), " ".join(page.get("categories", [])),
                  " ".join(page.get("family", []))]
        sources.append({"title": page["title"], "url": page.get("url", "")})
    return " ".join(parts), sources


class KnowledgeIndex:
    def __init__(self):
        self.sources: dict[str, list[dict]] = {}
        from .. import serving
        texts, own = {}, {}
        for k in serving.wiki():  # PostgreSQL copy of db/external/wiki/knowledge.jsonl
            texts[k["entity_id"]], self.sources[k["entity_id"]] = document(k)
            own[k["entity_id"]] = [k.get("entity_name", "")]
        if own:
            for record in serving.images():
                for link in record["links"]:
                    if link["entity_id"] in own:
                        own[link["entity_id"]].append(link["mo_ta"])
        # The entity's own words (name + captions), in both views.
        self.own = {"accented": {e: set(accented_terms(" ".join(t))) for e, t in own.items()},
                    "folded": {e: set(terms(" ".join(t))) for e, t in own.items()}}
        # Two views of every document: accented words, and accent-folded words.
        self.views = {name: self._view({e: Counter(fn(t)) for e, t in texts.items()})
                      for name, fn in (("accented", accented_terms), ("folded", terms))}
        self.docs = self.views["folded"]["docs"]

    @staticmethod
    def _view(docs: dict[str, Counter]) -> dict:
        n = len(docs) or 1
        df = Counter(t for c in docs.values() for t in c)
        return {"docs": docs, "idf": {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()},
                "avg": sum(sum(c.values()) for c in docs.values()) / n}

    def adds(self, query: str, entity_id: str, text: str) -> bool:
        """Some content word of the query is in `text` but not in the entity's own name and
        captions (same rule as search(), for passages of layer 2)."""
        accented = not query.isascii()
        fn = accented_terms if accented else terms
        own = self.own["accented" if accented else "folded"].get(entity_id)
        if own is None:
            own = set()
        words = [w for w in dict.fromkeys(fn(query)) if "_" not in w and (terms(w)[:1] or [""])[0] not in STOP]
        have = set(fn(text))
        return any(w in have and w not in own for w in words)

    def search(self, query: str) -> list[tuple[str, float, float]]:
        """Up to TOP (entity_id, BM25 score, coverage of the query's content words)."""
        accented = not query.isascii()
        view = self.views["accented" if accented else "folded"]
        stop = STOP if not accented else {w for w in accented_terms(query) if terms(w) and terms(w)[0] in STOP}
        q = [t for t in dict.fromkeys((accented_terms if accented else terms)(query)) if t not in stop]
        words = [t for t in q if "_" not in t]
        if len(words) < MIN_MATCHED:
            return []
        scored = []
        alts = {w: [a for a in (ALTERNATIVES if accented else ALTERNATIVES_FOLDED).get(w, [])] for w in words}
        for eid, c in view["docs"].items():
            matched = sum(1 for w in words if w in c or any(a in c for a in alts[w]))
            coverage = matched / len(words)
            if matched < MIN_MATCHED or coverage < MIN_COVERAGE:
                continue
            own = self.own["accented" if accented else "folded"].get(eid, set())
            if not any((w in c or any(a in c for a in alts[w])) and w not in own for w in words):
                continue  # Wikipedia adds nothing the name and captions do not already say
            length = sum(c.values())
            score = sum(view["idf"].get(t, 0) * c[t] * (K1 + 1) / (c[t] + K1 * (1 - B + B * length / view["avg"]))
                        for t in q if t in c)
            scored.append((eid, score, coverage))
        scored.sort(key=lambda x: (-x[2], -x[1], x[0]))
        return scored[:TOP]


# ---------------------------------------------------------------- people (2026-11-25)
# "lăng Nguyễn Sinh Cung", "lăng mộ người đọc Tuyên ngôn độc lập", "mộ người sáng lập phong trào
# Đông Du": the answer is a person, and the places are the ones named for that person (subjects in
# knowledge.jsonl). A person matches by one of their names (Wikidata label, aliases, birth name,
# pseudonyms), or by ONE passage of their Wikipedia page holding every content word of the
# description and at least one of its word pairs; whole-document matching let any long page win.

PASSAGES = config.DATA / "external" / "wiki" / "passages.jsonl"
MEMORIAL_LEADS = sorted(["lăng mộ", "khu lưu niệm", "nhà lưu niệm", "khu tưởng niệm", "khu di tích", "đền thờ",
                         "nhà thờ họ", "từ đường", "tượng đài", "khu mộ", "mộ phần", "lăng", "mộ", "đền", "tượng",
                         "quê", "nhà", "nơi an táng", "nơi yên nghỉ"], key=len, reverse=True)
# What each memorial word asks for, matched in the place's name (accent-free).
LEAD_KINDS = {"lăng": ("lang", "mo"), "lăng mộ": ("lang", "mo"), "mộ": ("mo", "lang"), "khu mộ": ("mo", "lang"),
              "mộ phần": ("mo", "lang"), "đền": ("den",), "đền thờ": ("den", "mieu"), "tượng": ("tuong",),
              "tượng đài": ("tuong",), "khu lưu niệm": ("luu niem",), "nhà lưu niệm": ("luu niem",)}
SURNAMES = {"nguyen", "le", "tran", "ly", "pham", "ho", "vu", "dang", "bui", "do", "ngo", "duong", "dinh", "mac",
            "trinh", "phan", "hoang", "huynh", "vo"}
TITLES = sorted(["tả quân", "đại tướng", "chủ tịch", "chủ tịch nước", "tổng bí thư", "danh tướng", "danh nhân",
                 "đại thi hào", "nhà thơ", "thủ khoa", "trạng nguyên", "cụ", "hoàng đế"], key=len, reverse=True)
PERSON_CUES = {"người", "ông", "bà", "cụ", "vị"}
PERSON_FILLER = {"của", "người", "ông", "bà", "cụ", "vị", "là", "đã", "từng", "ảnh", "hình", "các", "những"}
TOP_PASSAGES = 3
PASSAGE_COVERAGE = 0.6  # with 2+ shared word pairs; "sáng lập" vs the page's "khởi xướng"
DESC_STOP = PERSON_FILLER | {"và", "ở", "tại", "có", "được", "với", "cho", "này", "đó", "ai", "nào", "một", "đầu", "tiên"}


def _group(text: str) -> str:
    """"vua triều nguyễn" and "vua nhà nguyễn" name the same group."""
    return re.sub(r"\b(?:triều|vương triều)\s", "nhà ", text)


def _nfc_words(text: str) -> list[str]:
    return re.findall(r"\w+", unicodedata.normalize("NFC", text.lower()))


class PersonIndex:
    def __init__(self):
        from .. import serving
        from ..external.persons import good_alias, nf
        self.entities: dict[str, set[str]] = {}
        self.aliases: dict[str, set[str]] = {}
        self.categories: dict[str, set[str]] = {}
        self.names: dict[str, str] = {}
        for k in serving.wiki():
            self.names[k["entity_id"]] = k.get("entity_name", "")
            for s in k.get("subjects") or []:
                title = s["title"]
                self.entities.setdefault(title, set()).add(k["entity_id"])
                # aliases only when safe for matching text (28/11: "chiến thắng" is a Wikidata alias of Hồ Chí Minh)
                names = {s.get("name", ""), title, *(a for a in s.get("aliases", []) if good_alias(nf(a), title))}
                self.aliases.setdefault(title, set()).update(
                    " ".join(_nfc_words(n)) for n in names if len(_nfc_words(n)) >= 2)
                # Wikipedia categories name groups of people: "Vua nhà Nguyễn", "Võ tướng nhà Nguyễn".
                self.categories.setdefault(title, set()).update(
                    _group(" ".join(_nfc_words(c))) for c in s.get("categories", []) if len(_nfc_words(c)) >= 2)
        self.passages: dict[str, list[tuple[set, str, str]]] = {}
        if self.entities and PASSAGES.exists():
            import json
            with PASSAGES.open(encoding="utf-8") as fh:
                for line in fh:
                    p = json.loads(line)
                    if p.get("title") in self.entities:
                        words = _nfc_words(p["text"])
                        pairs = {f"{a} {b}" for a, b in zip(words, words[1:])}
                        self.passages.setdefault(p["title"], []).append((set(words), pairs, p["text"]))
        # Rarity of word pairs across all people's passages: "đông du" weighs more than "phong trào".
        df = Counter(pair for plist in self.passages.values() for _, pairs, _ in plist for pair in pairs)
        total = sum(len(plist) for plist in self.passages.values()) or 1
        self.pair_idf = {pair: math.log(1 + total / d) for pair, d in df.items()}

    def _folded(self) -> tuple[dict, dict]:
        """Accent-free copies of names and categories, for queries typed without accents."""
        if not hasattr(self, "_fold_cache"):
            from .entities import fold as _f
            self._fold_cache = ({t: {_f(a) for a in names} for t, names in self.aliases.items()},
                                {t: {_f(c) for c in cats} for t, cats in getattr(self, "categories", {}).items()})
        return self._fold_cache

    @staticmethod
    def description(query: str) -> tuple[bool, list[str], bool]:
        """(the query starts with a memorial word, the words after it and its fillers, a person
        word such as "người" / "ông" stood between them: "lăng mộ NGƯỜI sáng lập ...")."""
        words = _nfc_words(query)
        plain = query.isascii()
        from .entities import fold as _f
        same = (lambda a, b: _f(a) == _f(b)) if plain else (lambda a, b: a == b)
        led = False
        for lead in MEMORIAL_LEADS:
            n = len(lead.split())
            if len(words) >= n and all(same(w, l) for w, l in zip(words[:n], lead.split())):
                words, led = words[n:], lead
                break
        person = False
        while words and any(same(words[0], f) for f in PERSON_FILLER):
            person |= any(same(words[0], c) for c in PERSON_CUES)
            words = words[1:]
        for title in TITLES:  # "lăng của Tả quân Lê Văn Duyệt" -> "lê văn duyệt" (only before a name)
            t = title.split()
            if len(words) > len(t) + 1 and all(same(w, x) for w, x in zip(words, t)):
                words = words[len(t):]
                break
        return led, words, person

    def match(self, query: str) -> list[tuple[str, list[str]]]:
        """(entity_id, evidence path) for the places named for the person the query describes."""
        if not self.entities:
            return []
        led, words, person = self.description(query)
        if not led:  # only "lăng / mộ / tượng đài / khu lưu niệm ... <person>" questions
            return []
        # A name must be the whole description (a place after it is allowed): Wikidata aliases
        # include common words ("Chiến Thắng", "Tân Trào"), so "tượng đài chiến thắng Điện Biên"
        # must not become Hồ Chí Minh.
        plain = query.isascii()
        stops = ("o", "tai") if plain else ("ở", "tại")
        name_part = words[:next((i for i, w in enumerate(words) if w in stops), len(words))]
        whole = " ".join(name_part)
        aliases, categories = self._folded() if plain else (self.aliases, self.categories)
        if plain:
            whole = re.sub(r"\b(?:trieu|vuong trieu)\s", "nha ", whole)
        hits: dict[str, tuple[float, str]] = {}
        for title, names in aliases.items():
            if whole in names:
                hits[title] = (100.0 + len(whole), "tên gọi khác")
        dynasty = ""
        if not hits and len(name_part) >= 2:  # a group: "lăng vua nhà Nguyễn" -> every "Vua nhà Nguyễn"
            group = whole if plain else _group(whole)
            for title, cats in categories.items():
                if group in cats:
                    hits[title] = (50.0, f"danh mục Wikipedia: {group}")
            m = re.search(r"\b(?:nhà|nha)\s+(\w+(?:\s+\w+)?)$", group)
            if m and hits:  # only a real group ("vua nhà Đinh"), not "vị vua sáng lập nhà Đinh"
                dynasty = m.group(1)
        if plain or dynasty:  # passages are matched with accents only
            return self._result(hits, led or "", dynasty)
        content = [w for w in words if w not in DESC_STOP]
        # Described, not named: only with a person word ("lăng mộ NGƯỜI đọc tuyên ngôn"), else
        # "tượng đài chiến thắng Điện Biên Phủ" would become the general of that battle.
        if not hits and person and len(content) >= 2:
            pairs = {f"{a} {b}" for a, b in zip(words, words[1:])}
            need = max(2, math.ceil(PASSAGE_COVERAGE * len(content)))  # "sáng lập" vs "khởi xướng"
            for title, plist in self.passages.items():
                scored = []
                for wset, ppairs, ptext in plist:
                    covered = sum(w in wset for w in content)
                    if covered >= need:
                        shared = pairs & ppairs
                        if len(shared) >= 2:
                            scored.append((covered + sum(self.pair_idf.get(x, 0.0) for x in shared), ptext[:160]))
                if scored:
                    # The best TOP_PASSAGES passages together: a person the page keeps coming back to
                    # this about (Hồ Chí Minh and the Declaration) beats one passing mention.
                    scored.sort(reverse=True)
                    hits[title] = (sum(sc for sc, _ in scored[:TOP_PASSAGES]), scored[0][1])
        return self._result(hits, led or "")

    def _result(self, hits: dict, lead: str = "", dynasty: str = "") -> list[tuple[str, list[str]]]:
        out = []
        if hits:
            top = max(score for score, _ in hits.values())
            for title, (score, why) in sorted(hits.items()):
                if score < top:
                    continue
                for eid in sorted(self.entities[title]):
                    out.append((eid, [title, why, "tưởng niệm tại", self.names.get(eid, eid)]))
        if dynasty:
            # Places named after the dynasty itself: "Khu mộ vua nhà Đinh Lê", "Lăng Lý Bát Đế".
            have = {e for e, _ in out}
            from .entities import fold as _f
            d = _f(dynasty)
            for eid, name in self._all_names().items():
                n = " " + _f(name) + " "
                # "lăng Lý Bát Đế" style only for a dynasty name that is not a common surname, else
                # "mộ Nguyễn Văn Cừ" would join "lăng vua nhà Nguyễn"
                loose = any(f" {w} {d} " in n and (d not in SURNAMES or f" {w} {d} bat de " in n)
                            for w in ("lang", "mo", "den", "dien"))  # "Lăng Lý Bát Đế": the eight Lý kings
                if eid not in have and (f" nha {d} " in n or f" vua {d} " in n or loose):
                    out.append((eid, [f"nhà {dynasty}", "tên địa điểm", name]))
        # Only the kind of memorial asked for ("lăng" -> tombs, not statues), when any is left.
        kinds = LEAD_KINDS.get(lead or "", ())
        if kinds:
            from .entities import fold as _f
            names = self._all_names()
            # none of the asked kind (a "lăng" of someone who only has statues): no plan, the
            # ordinary search answers instead of showing the wrong kind of place
            out = [(e, p) for e, p in out if any(f" {k} " in " " + _f(names.get(e, self.names.get(e, ""))) + " " for k in kinds)]
        return out

    def _all_names(self) -> dict[str, str]:
        if not hasattr(self, "_names_all"):
            try:
                from .. import serving
                self._names_all = {e["entity_id"]: e["entity_name"] for e in serving.entities()}
            except Exception:  # noqa: BLE001 - tests without a database
                self._names_all = dict(self.names)
        return self._names_all


# ---------------------------------------------------------------- numbers (2026-11-25)
# "chùa có ngọn tháp 13 tầng": embeddings hardly see numbers, so "tháp nhiều tầng" won. A number
# with its unit ("13 tầng", "100 mét", "72 bậc") is matched literally in the Wikipedia passages of
# each place, together with at least one other content word of the query ("tháp", "chùa").

NEAR_WORDS = 12
MEASURE_WORDS = {"dài", "cao", "rộng", "sâu", "nặng", "lớn", "nhỏ", "khoảng", "gần", "hơn", "có", "với", "gồm", "ngọn"}
UNITS = ("tầng", "mét", "m", "bậc", "gian", "mái", "cột", "km", "ha", "tấn", "pho", "bức", "cửa", "nhịp", "làn", "tuổi")
_NUMBER = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(" + "|".join(UNITS) + r")\b")


class NumberIndex:
    def __init__(self):
        from .. import serving
        import json
        self.entities: dict[str, set[str]] = {}
        self.names: dict[str, str] = {}
        for k in serving.wiki():
            self.names[k["entity_id"]] = k.get("entity_name", "")
            for page in ([k["place"]] if k.get("place") else []) + (k.get("institutions") or []):
                self.entities.setdefault(page["title"], set()).add(k["entity_id"])
        self.by_number: dict[str, list[tuple[str, set, str]]] = {}
        if not PASSAGES.exists():
            return
        with PASSAGES.open(encoding="utf-8") as fh:
            for line in fh:
                p = json.loads(line)
                if p.get("title") not in self.entities:
                    continue
                text = unicodedata.normalize("NFC", p["text"].lower())
                for m in _NUMBER.finditer(text):
                    key = f"{m.group(1).replace(',', '.')} {m.group(2)}"
                    # Only the words near the number: "cầu dài 5 km" must not match "cách thác 5 km".
                    before = _nfc_words(text[:m.start()])[-NEAR_WORDS:]
                    after = _nfc_words(text[m.end():])[:NEAR_WORDS]
                    self.by_number.setdefault(key, []).append((p["title"], set(before + after), p["text"]))

    def match(self, query: str) -> list[tuple[str, list[str]]]:
        text = unicodedata.normalize("NFC", query.lower())
        keys = [f"{m.group(1).replace(',', '.')} {m.group(2)}" for m in _NUMBER.finditer(text)]
        if not keys:
            return []
        rest = [w for w in _nfc_words(_NUMBER.sub(" ", text))
                if w not in DESC_STOP and w not in MEASURE_WORDS and not w.isdigit()]
        best: dict[str, tuple[int, str]] = {}
        for key in keys:
            for title, words, ptext in self.by_number.get(key, []):
                shared = sum(w in words for w in rest)
                if shared >= 1 and shared > best.get(title, (0, ""))[0]:
                    i = ptext.lower().find(key.split()[0])
                    best[title] = (shared, ptext[max(0, i - 80):i + 80])
        if not best:
            return []
        top = max(score for score, _ in best.values())
        return [(eid, [title, f"Wikipedia: …{snip}…", "tại", self.names.get(eid, eid)])
                for title, (score, snip) in sorted(best.items()) if score == top
                for eid in sorted(self.entities[title])]
