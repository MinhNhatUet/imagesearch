"""Attributes the pipeline finds by itself (design docs/graph-pipeline-tu-dong-20261127.md).

Sources: the entity name; offline NER facts from the article sentences that mention the entity
(db/external/articles/facts.jsonl); the WHOLE Vietnamese Wikipedia page of the place (same NER
and cue rules on every sentence); Wikidata years. A value goes into the graph only when it is
clear; everything else is a question in the /admin inbox. The user's CSV files always win, then the
answers on /admin.

  address  filled below what the graph already has: tỉnh -> huyện inside it -> xã inside that, only
           names in the pre-merger list. Clear: one candidate, named by the entity name, by the
           place's own Wikipedia page, or by 2+ articles.
  years    YEAR_BUILT ("xây dựng", "khởi công") and YEAR_COMPLETED ("khánh thành", "hoàn thành").
           Tiers (27/11): Wikidata > a Wikipedia sentence naming the entity > article sentences naming
           it > sentences without the name. Tiers 0-1: clear when they give one year; tiers 2-3: the
           same year in 2+ sources, more than any other.
  builder  BUILT_BY. Clear: one value from 2+ sources (or from the Wikipedia page alone).
"""
from __future__ import annotations

import collections
import hashlib
import json
import re

from .. import config, records
from ..search.entities import UPPER, fold
from . import admin_graph, admin_tree, group_a
from .build import find_places
from .enrich_p1 import ARTICLE_FACTS, BYLINE, CHAIN_MIN, COMPLETED, FROM_TEXT, HEAD, Index, NATION, SITE, UNIT, WIKI, WIKI_CACHE, YEAR_CUE, _CAP, _name_parts, address, article_context, decide, evidence_by_entity, full_addresses, headline, years_in  # noqa: F401
from .enrich_p2 import CONFLICTS, TIER_NAMES, _SKIP_WORDS, _words, add_addresses, chain_of, cross, from_system, nodes_label, parishes, tier_of, wiki_pages, wikidata_years, within  # noqa: F401
from .enrich_p3 import add_facts  # noqa: F401
