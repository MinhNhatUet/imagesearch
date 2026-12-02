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
from .knowledge_p1 import ALTERNATIVES, ALTERNATIVES_FOLDED, B, DESC_STOP, K1, KnowledgeIndex, LEAD_KINDS, MEMORIAL_LEADS, MIN_COVERAGE, MIN_MATCHED, PASSAGES, PASSAGE_COVERAGE, PATH, PERSON_CUES, PERSON_FILLER, STOP, SURNAMES, TITLES, TOP, TOP_PASSAGES, _group, _nfc_words, accented_terms, document  # noqa: F401
from .knowledge_p2 import MEASURE_WORDS, NEAR_WORDS, NumberIndex, PersonIndex, UNITS, _NUMBER  # noqa: F401
