"""Per-group attributes of each entity from its source pages (design "Enrichment và Graph Search POI.txt", pillar 3).

Steps per entity (offline, never on the search path):
  1. its pages (page_url of its approved images), text from articles.text_pages(), raw HTML for
     Schema.org JSON-LD (Place / LocalBusiness ...) and the publish date (htmldate; JSON-LD datePublished first);
  2. the sentences that mention it (article_facts.pick: header + intro + mentions), at most 3 pages;
  3. Gemini (agy, JSON schema) names the attributes of the entity's group (GROUP_KEYS) with a quote;
  4. a value is kept only if its quote is in the text given and the value's digits / most words are in the quote.
User 28/11: newspapers allowed, any source, "trust gemini": checked values go to the graph without review.

Output: db/attributes/article_attrs.jsonl (one value per line) + article_attrs_done.jsonl (entities read).
Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.external.article_attrs [--limit N]
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from .. import config
from ..search.entities import fold
from . import article_facts as AF
from .articles import OUT, page_entities, shared_raw, text_pages
from .article_attrs_p1 import ATTR, BATCH, COMMON, DONE_FILE, GROUP_KEYS, LD, MAX_CHARS, MAX_PAGES, MODELS, NO_WAIT, OUT_FILE, PLACE_TYPES, QUOTA, SCHEMA, WORKERS, _ld_items, _model, _raw, _stop, ask, context, domain, entities, keep, norm, page_facts  # noqa: F401
from .article_attrs_p2 import main, run  # noqa: F401


if __name__ == "__main__":
    sys.exit(main())
