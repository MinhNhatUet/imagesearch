"""Group B (monuments, memorials, tombs) — the user's choices on docs/graph_mau_nhom_B.html (27/11).

  record -SAME_PLACE-> quan_the <-PART_OF- part     one complex ("Đồng Lộc"): same place-name and same
                                                    district (else province); built by itself
  entity -GAN_VOI-> su_kien (with its date)         from the name; from text only after approval
  entity -THOI_KY-> thoi_ky                         read freely from the name and the articles
  entity -TUONG_NIEM-> nguoi                        everyone the name states (and its Wikipedia subject);
                                                    people from articles only after approval
  entity -TUONG_NIEM-> tap_the <-THUOC- nguoi       "10 nữ thanh niên xung phong"
  YEAR_BUILT / YEAR_COMPLETED only from sentences naming this very entity; several years -> /admin
  entity -BUILT_BY-> / -TAC_GIA->                   builder and sculptor
Text: the article sentences that name the entity and its Wikipedia page (db/external/passages).
"""
from __future__ import annotations

import collections
import csv
import hashlib
import json
import re

from .. import config
from ..search.entities import CAP_WORD, fold
from . import enrich
from .group_b_p1 import ALIASES, COLLECTIVE, DATE, ERA, EVENT, GROUPS, KIND, KNOWLEDGE, NAMES_CACHE, NOT_PLACE, PASSAGES, PERSON_CUE, QUEUES, RECORD, REIGN, SCULPTOR, _DYNASTY, _NAME, _W, _dates, _labels, complexes, eras_in, member, name_persons, place_phrases, sentences, wiki_subjects  # noqa: F401
from .group_b_p2 import flow  # noqa: F401
