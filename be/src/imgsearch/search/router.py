"""Experimental router (2026-11-26, not wired into the service): when the rules find nothing in a query,
rewrite it into the canonical wording the rules do understand, using two general signals instead of more
patterns: the query TYPE from a small model (eval.router_ab) and the NAMES recognised in the text
(provinces, districts, communes, entity names). Retrieval and graph execution stay as they are."""
from __future__ import annotations

import re

from ..graph.build import find_places
from . import intents
from .entities import fold

# Connectors people use between two requests, beyond the ones intents.split knows.
JOINS = re.compile(r"\s*(?:[,;+:]|\b(?:và|va|hoặc|hoac|hay là|với lại|voi lai|với cả|voi ca|cùng với|cung voi|kèm theo|kem theo|"
                   r"kèm|kem|lẫn|lan|vs|hay|rồi|roi|còn|con|thêm|them|tiện cho xem|tien cho xem|cả|ca)\b)\s*", re.I)
FILLER = re.compile(r"^(?:(?:cho (?:mình |minh )?(?:xin|xem)|cho|xin|mình cần|minh can|tìm|tim|kiếm|kiem|giùm|gium|giúp|giup|"
                    r"lấy|lay|xem|cần|can|\d+ thứ|\d+ thu|ảnh|anh|hình|hinh|cảnh|canh)\b\s*)+|(?:\s*\b(?:nữa|nua|đều được|deu duoc|cũng được|cung duoc))+$", re.I)
ASK = {"cho", "minh", "xin", "xem", "tim", "anh", "hinh", "giup", "kiem", "gium", "lay", "cac", "nhung", "co", "nao", "gi",
       "nam", "o", "tai", "thuoc", "ben", "khu", "vuc", "dia", "ban", "ve", "thi", "cung", "chung", "tinh", "huyen", "quan",
       "voi", "giao", "phan", "trong", "may", "cai", "hoi", "khong", "dep", "di", "vao", "con", "khac", "nhe", "duoc", "do",
       "lang", "dau", "thanh", "pho"}


def _what(query: str, drop: str) -> str:
    """The words of the query that are neither the anchor nor asking words: what is being looked for."""
    gone = set(fold(drop).split())
    return " ".join(w for w in query.split() if fold(w.strip("?!.,")) not in gone | ASK).strip(" ,?!.")


def split_requests(query: str) -> list[str]:
    parts = [FILLER.sub("", p).strip(" ?!.") for p in JOINS.split(query)]
    parts = [p for p in parts if len(p.split()) >= 2]
    return parts if 2 <= len(parts) <= intents.MAX_INTENTS else []


def rewrite(query: str, label: str, linker, spotter) -> str | None:
    """Canonical wording for a query the rules found nothing in; None = leave it as typed."""
    if label == "multi":
        parts = split_requests(query)
        return " ; ".join(parts) if parts else None
    if label == "in_place":
        found = find_places(query)
        place = found[-1][0] if found else spotter.place_in(query)
        spelled = found[-1][1] if found else place
        what = _what(query, spelled or "") if place else ""
        return f"{what} ở {place}" if what else None
    if label in ("same_province", "same_district", "same_diocese"):
        names = [l for l in linker.link(query) if l.kind == "name"]
        if not names:
            return None
        anchor = max(names, key=lambda l: len(l.name)).name
        relation = {"same_province": "tỉnh", "same_district": "huyện", "same_diocese": "giáo phận"}[label]
        what = "nhà thờ" if label == "same_diocese" else _what(query, anchor) or "địa điểm"
        return f"{what} cùng {relation} với {anchor}"
    return None
