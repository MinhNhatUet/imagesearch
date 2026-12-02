"""Facts about approved entities from Wikidata, kept as their own layer (offline only).

Nothing here runs at query time and nothing in the synced records changes. Output under
db/external/wikidata/:

  search/<sha1>.json    wbsearchentities answer for one search string (Vietnamese)
  items/<qid>.json      the Wikidata item (claims, vi/en labels, aliases, descriptions)
  matches.jsonl         one line per entity: chosen QID or why none, how it was matched, wiki links
  entities_wiki.csv     one row per entity: Wikipedia (vi, en) and Wikidata links, "không có" when none
  facts.jsonl           one line per fact: entity, QID, predicate, value, Wikidata property

Matching (precision first; an entity without a safe match gets no facts):
  1. Search the entity's main name on Wikidata (Vietnamese).
  2. Keep candidates whose Vietnamese label or alias equals the main name or the full name
     (accent-folded), that are in Vietnam (P17 = Q881, or a P131 chain reaching Vietnam) and are
     places or buildings, not people, companies or brands.
  3. When the entity name carries a province, the candidate's P131 chain must contain it
     (any statement, including ones ended by the 2025 merger): match = "name+province".
     When it carries none, a single remaining candidate is accepted as "name_only".
  4. Several candidates left -> no match (ambiguous).

Predicates (property -> graph predicate):
  P131 located in admin unit   -> LOCATED_IN (province of the 63 used by the data; district too)
  P708 diocese                 -> MEMBER_OF member:diocese:...
  P361 part of                 -> PART_OF
  P127 owned by, P137 operator -> OWNED_BY
  P149 architectural style     -> STYLE
  P571 inception               -> YEAR_BUILT
  P140 religion                -> RELIGION
  P625 coordinate location     -> COORD (lat, lon)
  vi aliases                   -> ALIAS

Politeness: generic User-Agent, one request at a time with a pause, answers cached so a
search or an item is never fetched twice.

Pass 2 (only for entities pass 1 did not match): search the tails of the name that start with a
place noun ("Bãi container cảng Chu Lai" -> "cảng Chu Lai"; relation part_of) and the name without a
trailing province, plus Vietnamese Wikipedia full-text search (title or redirect must equal one of
those strings). Same filters and province check as pass 1.

Run:  IMGSEARCH_WIKI_CONTACT=... PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.external.wikidata all
      (or the steps fetch, fetch2, match; match needs no network)
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
import time
import unicodedata
from urllib.parse import unquote

from .. import config, records
from ..graph import gazetteer
from ..search.entities import fold
from .wikidata_p1 import ADMIN_HEADS, API, CONTACT, HEADS, NOT_PLACE, OUT, PAUSE_S, PROPS, USER_AGENT, VIETNAM, WP_API, _HEADS, _contact, _contained, _get, _key, _trailing_place_stripped, claim_values, complete, entities, fetch, items, label, labels, pass2_strings, search  # noqa: F401
from .wikidata_p2 import PROVINCE_BY_FOLD, _ADMIN_UNITS, _cached_search, _choose, _facts, _pass1, _pass2, _usable, admin_name, chain, fetch2, name_province, provinces_of, text_provinces, wp_qids, wp_search  # noqa: F401
from .wikidata_p3 import KIND_VI, NONE, REASONS, UNSURE_KINDS, UNSURE_REASONS, _apply_answers, _write_review, human_answers, kind_vi, main, match, write_link_table  # noqa: F401


if __name__ == "__main__":
    sys.exit(main())
