"""Part 3 of knowledge.py (split under 300 lines, 30/11); import from knowledge, not from here."""
from __future__ import annotations

import collections
import json
from .knowledge_p1 import OUT, wd_items
from .knowledge_p2 import ITEM_PROPS, NUMBER_PROPS, TIME_PROPS, _labels, _statements, passages, wp_fulltext


def build_facts() -> dict:
    """Reads knowledge.jsonl; writes wiki_facts.jsonl (layer 1) and passages.jsonl (layer 2)."""
    rows = [json.loads(line) for line in (OUT / "knowledge.jsonl").open(encoding="utf-8")]
    pages = {}  # qid -> page
    for k in rows:
        for p in ([k["place"]] if k.get("place") else []) + k.get("subjects", []):
            if p.get("qid"):
                pages[p["qid"]] = p
    items = wd_items(pages)
    value_qids = {f["qid"] for it in items.values() for f in _statements(it)[0]}
    labels = _labels(value_qids)
    counts = collections.Counter()
    with (OUT / "wiki_facts.jsonl").open("w", encoding="utf-8") as fh:
        for qid, page in sorted(pages.items()):
            facts, values = _statements(items.get(qid, {}))
            facts = [{**f, "prop": ITEM_PROPS[f["pid"]], **labels.get(f["qid"], {"label": f["qid"], "aliases": []})}
                     for f in facts if labels.get(f["qid"], {}).get("label")]
            values = {pid: {**v, "prop": NUMBER_PROPS.get(pid) or TIME_PROPS[pid]} for pid, v in values.items()}
            counts["items"] += 1
            counts["statements"] += len(facts)
            counts["numbers"] += len(values)
            fh.write(json.dumps({"qid": qid, "title": page["title"], "url": page.get("url", ""),
                                 "facts": facts, "values": values}, ensure_ascii=False) + "\n")
    with (OUT / "passages.jsonl").open("w", encoding="utf-8") as fh:
        for qid, page in sorted(pages.items()):
            for n, text in enumerate(passages(wp_fulltext(page["title"]))):
                counts["passages"] += 1
                fh.write(json.dumps({"qid": qid, "title": page["title"], "url": page.get("url", ""), "n": n,
                                     "text": text}, ensure_ascii=False) + "\n")
    stats = dict(counts)
    (OUT / "facts_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    return stats
