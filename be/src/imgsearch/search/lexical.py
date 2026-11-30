"""Accent-insensitive lexical matching as BM25 sparse vectors.

Vietnamese users often type without accents, and dense encoders handle that
badly. Tokens here are lower-cased and accent-folded, so "nha tho lon" and
"Nhà thờ Lớn" produce the same terms. Word pairs are added as extra terms because
Vietnamese words are usually two syllables.

Qdrant applies the IDF part (collection created with Modifier.IDF); this module
supplies the term-frequency part with BM25 length normalisation.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter

from ..records import strip_accents

VERSION = 1
K1, B = 1.2, 0.75
_TOKEN = re.compile(r"[a-z0-9]+")


def terms(text: str) -> list[str]:
    words = _TOKEN.findall(strip_accents(text).lower())
    return words + [f"{a}_{b}" for a, b in zip(words, words[1:])]


def _term_id(term: str) -> int:
    return int(hashlib.sha1(term.encode("utf-8")).hexdigest()[:8], 16)


def document_vector(text: str, average_length: float) -> tuple[list[int], list[float]]:
    counts = Counter(terms(text))
    length = sum(counts.values())
    weights: dict[int, float] = {}
    for term, tf in counts.items():
        value = tf * (K1 + 1) / (tf + K1 * (1 - B + B * length / max(average_length, 1.0)))
        weights[_term_id(term)] = max(weights.get(_term_id(term), 0.0), value)
    return list(weights), list(weights.values())


def query_vector(text: str) -> tuple[list[int], list[float]]:
    ids = sorted({_term_id(t) for t in terms(text)})
    return ids, [1.0] * len(ids)
