"""The LLM image descriptions (external/gemini_desc, user 2026-11-30) joined to the caption text.

The caption vector ("cap") is embedded from `cap_text`: records.caption_document, then " | " and the image's
description when it has one. A/B on the described images (eval/desc_ab, e5-small, testset_chot singles): aspect
0.86 -> 0.905, visual 0.26 -> 0.35, names -0.02. The BM25 terms keep caption_document alone (not A/B'd).
"""
from __future__ import annotations

import json
from functools import lru_cache

from . import config, records

FILE = config.DATA / "external" / "gemini_desc" / "descriptions.jsonl"


@lru_cache(maxsize=1)
def load() -> dict[str, str]:
    """image_id -> description; the first non-empty one of an image wins (as eval/desc_ab read them)."""
    out: dict[str, str] = {}
    if FILE.exists():
        with FILE.open(encoding="utf-8") as fh:
            for line in fh:
                d = json.loads(line)
                if d.get("description"):
                    out.setdefault(d["image_id"], d["description"])
    return out


def cap_text(record: dict) -> str:
    text = records.caption_document(record)
    desc = load().get(record["image_id"])
    return f"{text} | {desc}" if desc else text
