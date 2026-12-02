"""Core graph: the pre-merger administrative tree with every entity hung on its node (user, 2026-11-27).

Nodes tinh / huyen / xa carry the short name as label plus the list's own "type" ("Nam Định" Tỉnh
and "Nam Định" Thành phố stay apart); edges are
xã -PART_OF-> huyện -PART_OF-> tỉnh. Search still expects the node kinds admin / place: adapt it
before enabling the graph.

Units: db/external/admin_units/dvhcvn_20240501.json (github.com/daohoangson/dvhcvn, 63 provinces,
before the 2023-2025 commune merges). Addresses: entity_dia_chi_day_du.csv at the project root.
An entity hangs on its smallest matched unit (xã, else huyện, else tỉnh). A name the list does not
have is kept in the node's "unmatched" and the entity goes one level up; nothing is guessed.

Attributes (graph.enrich) and group A (graph.group_a) are added on top; what is unclear becomes a
question on /admin. Output: db/graph/{nodes,edges}.jsonl and stats.json (previous in graph.prev).
Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.graph.admin_graph [--units-only] [--images] [--dry-run]
Default: units, vùng / miền and entities. --units-only: the official list alone (tỉnh, huyện, xã).
--images adds image -DEPICTS-> entity.
"""
from __future__ import annotations

import collections
import csv
import json
import re
import shutil
import sys

from .. import config, records
from ..search.entities import fold, norm
from . import admin_tree, group_a
from .build import GRAPH_DIR, find_places
from .admin_graph_p1 import ADDRESSES, ASK, EVIDENCE, FLOWS, QUEUES, REVIEW, SOURCE, UNSURE, _key, _parts, add_shortcuts, build, flow_memorial, flow_religion, group_a_answers, group_a_questions, inbox, is_memorial, match, same_place_records, split_prefix  # noqa: F401
from .admin_graph_p2 import main, shrunk, swap_in  # noqa: F401


if __name__ == "__main__":
    raise SystemExit(main())
