"""Rule-based multi-intent splitting (no LLM, sub-millisecond).

A query is split on connectors that join two requests: " và ", " hoặc ", " cùng với ",
";", " + ". "&" is not used and a lone comma is not either: entity names contain them
("Nhà thờ Phú Nhai, Nam Định", "Asean Resort & Spa Golf"). Commas split only in a list
"A, B và C" (before the last connector), when each piece has 3+ words and is not a province.

The split is deliberately permissive. "và" also joins details of one request
("xe xúc và công nhân"), so the search keeps the whole query as one of the
lists it interleaves (see SearchService.search_text): a wrong split costs a few
slots, not the answer.
"""
from __future__ import annotations

import re

from ..graph import gazetteer
from ..records import strip_accents

VERSION = 2
CONNECTORS = re.compile(r"(\s+(?:và|va|hoặc|hoac|cùng với|cung voi)\s+|\s*;\s*|\s+\+\s+)", re.IGNORECASE)
MIN_WORDS = 2
MAX_INTENTS = 4
COMMA_MIN_WORDS = 3
# Fixed phrases with a connector inside: "cửa hàng mẹ và bé bibo mart" is one request (user, 2026-11-25).
_FIXED = re.compile(r"\b(mẹ|me)\s+(và|va)\s+(bé|be)\b", re.IGNORECASE)
_JOIN = "\ue000"
_PLACES = {strip_accents(p).lower() for p in gazetteer.PROVINCES} | {
    strip_accents(s).lower() for v in gazetteer.SPELLINGS.values() for s in v}


def split(query: str, protected: tuple[str, ...] = ()) -> list[str]:
    """Return the sub-queries, or [query] when it should not be split.

    A piece shorter than MIN_WORDS is glued back to the piece before it, so
    "cửa hàng mẹ và bé" stays one request while "sân golf và cửa hàng mẹ và bé"
    becomes ["sân golf", "cửa hàng mẹ và bé"].
    protected: accent-folded lower-case names that contain a connector and must stay whole.
    """
    folded = strip_accents(query).lower()
    if any(name in folded for name in protected):
        return [query]
    masked = _FIXED.sub(lambda m: m.group(1) + _JOIN + m.group(2) + _JOIN + m.group(3), query)
    pieces = [p.replace(_JOIN, " ") for p in CONNECTORS.split(masked)]  # text, connector, text, ...
    parts: list[str] = []
    for n in range(0, len(pieces), 2):
        text = pieces[n].strip(" ,.")
        if parts and (len(text.split()) < MIN_WORDS or len(parts[-1].split()) < MIN_WORDS):
            parts[-1] = parts[-1] + pieces[n - 1] + text
        elif text:
            parts.append(text)
    if parts and len(parts[-1].split()) < MIN_WORDS and len(parts) > 1:
        tail = parts.pop()
        parts[-1] = parts[-1] + " " + tail
    if len(parts) > 1:  # a list "A, B và C": commas before the last connector separate requests too
        parts = [p for part in parts[:-1] for p in _comma_list(part)] + parts[-1:]
    if len(parts) < 2 or len(parts) > MAX_INTENTS:
        return [query]
    return parts


def _comma_list(text: str) -> list[str]:
    """Split one piece on commas only when every piece is a request of its own (>= COMMA_MIN_WORDS words)
    and none is a province, so "nhà thờ phú nhai, nam định" stays whole."""
    pieces = [p.strip() for p in text.split(",")]
    if len(pieces) < 2 or any(len(p.split()) < COMMA_MIN_WORDS or strip_accents(p).lower() in _PLACES for p in pieces):
        return [text]
    return pieces
