"""Group A (religion and worship) on top of the admin graph (user's choices, 2026-11-27, sample page
docs/graph_mau_nhom_A.html).

  entity -INSTANCE_OF-> loai -SUBCLASS_OF-> nhom
  entity -THUOC_TON_GIAO-> he_phai -PART_OF-> ton_giao      (entity -> ton_giao when there is no sect)
  entity -PART_OF-> giao_xu -PART_OF-> giao_phan; giao_tinh -PART_OF-> Công giáo
  entity -THO-> nguoi          only a name that says so ("thờ X", "Đền thờ X") or Wikidata / Wikipedia
  entity -SAME_PLACE-> nha_tho <-PART_OF- hạng mục con      "nhà thờ / đền thánh / giáo xứ ABC" is one
                                                            "Nhà thờ ABC" (same commune or parish)
  other hạng mục con -PART_OF-> its temple                  only when exactly one record fits
  entity -SAME_PLACE-> place_group                          other groups the user approved

Parish chains come from entity_giao_xu.csv at the project root, not from the old answers. Everything uncertain is only a
suggestion (see `review`) until it is in db/attributes/manual/group_a_answers.json:
  {"religion": {id: [religion, sect]}, "church": {id: {"parish","diocese"}},
   "part_of": {child_id: parent_id}, "same_place": [[id, id, ...]]}
("church" there, if present, replaces the CSV.)
"""
from __future__ import annotations

import collections
import csv
import json
import re

from .. import config, records
from ..search.entities import CAP_WORD, fold
from .group_a_p1 import ANSWERS, CHILD, CHURCH_WORDS, GROUP, GUESS, KNOWLEDGE, LABELS, PARISHES, PROVINCE_CHURCH, STATUE, WIKI_FACTS, WORSHIP, _NAME, _TITLE, _wiki_worship, church_answers, church_name, church_nodes, core_name, label_info, worshipped  # noqa: F401
from .group_a_p2 import add  # noqa: F401
