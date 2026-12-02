"""Build the semantic graph from the synced records.

Every edge comes from text in the data (or the gazetteer) and carries its
evidence. Nothing is inferred beyond the rules below.

Nodes: image, entity, group (leaf_label), type (part of a label before " — "),
scope (part after " — "), member (item of a label's parenthesised list), place (province).

Edges:
  DEPICTS      image  -> entity   approved CSV row
  INSTANCE_OF  entity -> group    CSV leaf_label
  SUBCLASS_OF  group  -> type     label text before " — " (em dash only: en dashes appear inside names)
  HAS_SCOPE    group  -> scope    label text after " — "
  LISTS        group  -> member|place   items of the label's parenthesised list
  MEMBER_OF    entity -> member|place   the entity name or note contains an item its own group lists
  LOCATED_IN   entity -> place    a province (or gazetteer city) in the entity name or note;
                                  skipped when the same words are a listed member of a group whose
                                  list is not about places (e.g. a diocese named after a province)
  ALIAS        entity -> text     note that is neither a place nor a listed member (stored as text)

From source articles (db/external/articles/facts.jsonl, offline NER + cue words), with
evidence_source "article", the sentence as evidence_text and the page in evidence_url:
  LOCATED_IN   entity -> place (a province) or admin (xã/phường/quận/huyện …); a province that
               disagrees with the one in the entity name is not added (counted as a conflict)
  PART_OF      entity -> org       ("thuộc giáo phận Bùi Chu", "của Novaland")
  BUILT_BY     entity -> org
  ALIAS        entity -> text      ("còn gọi là …")
  ADDRESS      entity -> text
  YEAR_BUILT   entity -> year
Search ignores article edges unless IMGSEARCH_GRAPH_ARTICLE=1 (see graph.store), until
their precision has been checked by a person.

Output: db/graph/{nodes,edges}.jsonl and stats.json.
Run:  PYTHONPATH=be/src python3 -m imgsearch.graph.build
"""
from __future__ import annotations

import collections
import hashlib
import json
import re
import unicodedata

from .. import config, records
from ..search.entities import fold
from . import gazetteer
from .build_p1 import ARTICLE_FACTS, ARTICLE_TARGET, GRAPH_DIR, NON_PLACE_LISTS, PLACES, SAMPLE_PER_STRATUM, TRUSTED_DEFAULT, TRUST_MIN_JUDGED, TRUST_MIN_PRECISION, VERSION, WIKI_NUMBER_PROPS, WIKI_YEAR_PROPS, _SUPERLATIVE, _place_index, _write_article_sample, add_article_facts, add_superlatives, add_wiki_people, article_judgments, entity_note, find_places, norm, note_has_province, parse_label, trusted_strata  # noqa: F401
from .build_p2 import SHARED_PREDICATES, add_wiki_facts, share_within_places  # noqa: F401
from .build_p3 import build  # noqa: F401


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=1))
