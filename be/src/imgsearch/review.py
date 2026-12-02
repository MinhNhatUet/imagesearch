"""Human-in-the-loop inbox of the automatic pipeline, in PostgreSQL (table review_items).

The pipeline never waits for a person: each step puts what needs a decision in a queue, carries on
with the safe default, and reads the answers on its next run. Admins answer on the web page
/admin (or with `review answer-set`). Every answer keeps who gave it and when; answers are never
deleted, so a question that comes back keeps its earlier answer.

Queues (choices accepted):
  gate                go / no-go of the pipeline: shrink, quality_drop     dong_y | tu_choi
  place               same-place groups (attributes.build)                 yes | no
  wikidata            unsure Wikidata matches (external.wikidata)          Q<number> | khong
  article_fact        samples of untrusted article relations (graph.build) 1 | 0
  knowledge_question  knowledge test questions (eval.build_knowledge_testset) 1 | 2
  dia_chi, giao_xu, nam_xay, nam_hoan_thanh, ai_xay, ton_giao, hang_muc_con   unsure graph
                      attributes (graph.admin_graph)                dong_y | bo | typed value
  trung_noi, quan_the same-place groups / complexes of the graph   yes | no
  su_kien, thoi_ky, nguoi_tuong_niem, tac_gia   unsure monument attributes   dong_y | bo | typed value

Run:  PYTHONPATH=be/src python3 -m imgsearch.review summary
      ... review gate <name> "<detail>" | answer <name> | clear <name>
      ... review import-files       (one time: answers kept in the former CSV files)
"""
from __future__ import annotations

import csv
import io
import json
import re
import sys
from datetime import datetime

from . import config, db
from .review_p1 import DIR, NO, QUEUES, YES, _FORMULA, _cell, _uncell, answer, answered, answers, clear, export_rows, gate, import_csv, import_files, main, pending, put, set_answer, summary, to_csv, valid_answer  # noqa: F401


if __name__ == "__main__":
    sys.exit(main())
