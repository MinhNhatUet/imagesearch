"""Part 1 of knowledge.py (split under 300 lines, 30/11); import from knowledge, not from here."""
from __future__ import annotations

from .. import config
from .lexical import terms
from collections import Counter
import math
import os
import re
import unicodedata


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
