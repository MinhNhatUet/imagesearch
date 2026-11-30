"""Typo correction for the lexical side of a query (no LLM, no index change).

A name typed with one wrong character ("Sunwah Twer", "Phng Nha") produces terms the
keyword index has never seen, and entity linking fails with it: on the 10,506-image corpus
one typo per query lowered Recall@10 of name queries from about 1.0 to 0.877.

Rule, deliberately conservative:
  - Only a word that occurs nowhere in the indexed text (names, captions, group labels) is
    touched. A typo that happens to be another real word ("chua" -> "cua") is left alone.
  - Candidates are corpus words one edit away (insert, delete, substitute, swap neighbours),
    compared accent-folded.
  - A candidate is accepted when it forms a word pair seen in the corpus with the word before
    or after it. Without such context it is accepted only for words of at least
    MIN_LEN_NO_CONTEXT letters that have exactly one candidate.
  - Among several, the one whose pairs with its neighbours are more common wins, then the more
    frequent word.

The corrected text is used for keyword terms and entity linking. Dense encoders still get
what the user typed.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from ..records import caption_document, strip_accents

VERSION = 1
MIN_LEN = 3
MIN_LEN_NO_CONTEXT = 6  # Vietnamese syllables this long are rare, so a lone near match is a safe bet
_TOKEN = re.compile(r"[a-z0-9]+")


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(strip_accents(text).lower())


def _deletes(word: str) -> set[str]:
    return {word[:i] + word[i + 1:] for i in range(len(word))}


def within_one_edit(a: str, b: str) -> bool:
    """True when a and b differ by one insert, delete, substitution or adjacent swap."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        return a[i + 1:] == b[i + 1:] or (i + 1 < len(a) and a[i] == b[i + 1] and a[i + 1] == b[i] and a[i + 2:] == b[i + 2:])
    return a[i:] == b[i + 1:]


class Speller:
    def __init__(self, documents: list[str] | None = None):
        """Without arguments, reads the text indexed for every approved image. Tests pass documents."""
        if documents is None:
            from .. import serving
            documents = [caption_document(r) for r in serving.images()]
        self.words: Counter[str] = Counter()
        self.pairs: Counter[tuple[str, str]] = Counter()  # how many documents' texts contain the pair
        for document in documents:
            toks = tokens(document)
            self.words.update(toks)
            self.pairs.update(zip(toks, toks[1:]))
        self.by_delete: dict[str, list[str]] = defaultdict(list)
        for word in self.words:
            if len(word) >= MIN_LEN and not word.isdigit():
                for key in _deletes(word) | {word}:
                    self.by_delete[key].append(word)

    def _candidates(self, word: str) -> list[str]:
        found = {c for key in _deletes(word) | {word} for c in self.by_delete.get(key, ())}
        return [c for c in found if within_one_edit(word, c)]

    def correct(self, text: str) -> tuple[str, list[tuple[str, str]]]:
        """(accent-folded corrected text, [(typed word, replacement), ...]). No change -> (text, [])."""
        toks = tokens(text)
        changes = []
        for n, word in enumerate(toks):
            if word in self.words or len(word) < MIN_LEN or word.isdigit():
                continue
            candidates = self._candidates(word)
            if not candidates:
                continue
            before = toks[n - 1] if n else None
            after = toks[n + 1] if n + 1 < len(toks) else None
            in_context = [c for c in candidates if (before, c) in self.pairs or (c, after) in self.pairs]
            if in_context:
                best = max(in_context, key=lambda c: (((before, c) in self.pairs) + ((c, after) in self.pairs),
                                                      self.pairs[(before, c)] + self.pairs[(c, after)],
                                                      self.words[c], c))
            elif len(candidates) == 1 and len(word) >= MIN_LEN_NO_CONTEXT:
                best = candidates[0]
            else:
                continue
            changes.append((word, best))
            toks[n] = best
        return (" ".join(toks), changes) if changes else (text, [])
