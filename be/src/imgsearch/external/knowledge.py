"""Knowledge about approved entities from Vietnamese Wikipedia + Wikidata (offline only).

Answers questions the data itself cannot: "đại học đầu tiên của Việt Nam" (Văn Miếu's article
says so), "mộ công thần thời Hậu Lê" (the person's categories), "lăng con cháu Gia Long"
(Wikidata father links). Nothing here runs at query time.

Per entity, two kinds of page are looked up by EXACT title (redirects followed, disambiguation
pages skipped), never by fuzzy search:
  place    the Wikipedia page already matched by external.wikidata (matches.jsonl), or the
           entity's main name
  subject  the person a tomb, temple or memorial is for, read from the name:
           "Nghi môn Lăng Minh Mạng (Huế)" -> "Minh Mạng", "Mộ và đền thờ Chu Văn An" -> "Chu Văn An".
           Kept only when its Wikidata item is a human (P31 = Q5).
For each subject the father chain (P22) is followed up to 8 generations, so descendants can be
found ("con cháu Gia Long"), and the family / dynasty (P53) is kept.

Output under db/external/wiki/:
  cache/<sha1>.json      raw API answers (a request is never sent twice)
  knowledge.jsonl        one line per entity that has at least one page:
                         entity_id, place {title, url, qid, extract, categories},
                         subjects [{name, title, url, qid, extract, categories, family, ancestors}]
  stats.json

Politeness as in external.wikidata (its User-Agent with the contact the owner agreed to share,
one request at a time, pauses, retry-after honoured).

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.external.knowledge
"""
from __future__ import annotations

import collections
import hashlib
import json
import re
import sys
import unicodedata

from .. import config, records
from . import wikidata as wd
from .knowledge_p1 import ALIAS_PROPS, HUMAN, MAX_GENERATIONS, OUT, WP_API, _ABBR, _AREA_PAGE, _CITY_SUFFIX, _INSTITUTION, _STOP, _SUBJECT_LEAD, _TITLES, _cached, _ids, _label, _nfc, aliases, institution_titles, subject_names, wd_items, wp_pages  # noqa: F401
from .knowledge_p2 import ITEM_PROPS, NEIGHBOUR_FROM_SKIP, NEIGHBOUR_PROPS, NEIGHBOUR_TIME, NUMBER_PROPS, PASSAGE_CHARS, SKIP_SECTIONS, TIME_PROPS, _labels, _statements, build, build_neighbours, passages, wp_fulltext  # noqa: F401
from .knowledge_p3 import build_facts  # noqa: F401


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False))
    print(json.dumps(build_facts(), ensure_ascii=False))
    print(json.dumps(build_neighbours(), ensure_ascii=False))
    sys.exit(0)
