"""testset_chot_v2.jsonl: testset_chot with the labels judged on 30/11–01/12 (user: "sửa lại bộ test cho chuẩn";
01/12 the user had Claude Opus 5.5 judge them: JUDGE below names who judged, reports must say so).

testset_chot.jsonl stays frozen. For every query that has judged rows in the judging files below:
    relevant_v2 = (relevant_v1 - judged "2") | judged "1"
so the person's answer always wins and old labels nobody looked at are kept. Each row gets "label_source":
    judged  at least one of its top-10 images was judged (by JUDGE)
    graph   a multi-hop query whose labels come from the knowledge graph (not judged)
    v1      everything else, labels as in testset_chot
and "judge", "judged_yes" / "judged_no" counts, so reports can split Recall@10 by label source.

Run (after the judging CSVs are filled in):
    PYTHONPATH=be/src python -m imgsearch.eval.build_testset_v2 [--allow-partial]
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter

from .. import config

SRC = config.EVAL / "testset_chot.jsonl"
OUT = config.EVAL / "testset_chot_v2.jsonl"
SCORED = config.EVAL / "testset_chot_v2_scored.jsonl"
JUDGE = "claude-opus-5.5 (user asked 01/12: \"tự test tự chấm\")"
# judging file -> who judged it and how
JUDGED = {config.EVAL / "judging" / "chot_v2_visual_20261130.csv": JUDGE,
          config.EVAL / "judging" / "chot_v2_multihop_20261130.csv": JUDGE,
          # round 2 (01/12): top-10 results nobody had judged, judged from entity name, type, province and caption,
          # not from the pixels; 35 rows it could not decide are left empty for a person
          config.EVAL / "judging" / "chot_v3_misses_20261201.csv": "claude-opus-5.5, round 2 01/12 (metadata + caption)"}
ANSWER = "dung (1/2)"


def judged() -> tuple[dict[str, dict[str, set[str]]], int, int]:
    """qid -> {"yes", "no"}; also (rows answered, rows left empty)."""
    out: dict[str, dict[str, set[str]]] = {}
    answered = empty = 0
    for path, judge in JUDGED.items():
        if not path.exists():
            raise SystemExit(f"missing judging file {path}")
        with path.open(encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                a = (row.get(ANSWER) or "").strip()
                if a not in ("1", "2"):
                    empty += 1
                    continue
                answered += 1
                entry = out.setdefault(row["qid"], {"yes": set(), "no": set(), "judges": set()})
                entry["yes" if a == "1" else "no"].add(row["image_id"])
                entry["judges"].add(judge)
    return out, answered, empty


def build(allow_partial: bool = False) -> dict:
    labels, answered, empty = judged()
    if not answered:
        raise SystemExit("the judging files have no answers yet")
    if empty and not allow_partial:
        raise SystemExit(f"{empty} judging rows are still empty; finish them or pass --allow-partial")
    rows = [json.loads(line) for line in SRC.open(encoding="utf-8")]
    stats: Counter = Counter()
    out = []
    for r in rows:
        j = labels.get(r["qid"])
        if j:
            rel = (set(r["relevant"]) - j["no"]) | j["yes"]
            stats["added"] += len(j["yes"] - set(r["relevant"]))
            stats["removed"] += len(set(r["relevant"]) & j["no"])
            r = {**r, "relevant": sorted(rel), "label_source": "judged", "judge": " + ".join(sorted(j["judges"])),
                 "judged_yes": len(j["yes"]), "judged_no": len(j["no"])}
            if not rel:
                stats["no_relevant_left"] += 1
        else:
            r = {**r, "label_source": "graph" if r["type"] == "multihop" else "v1"}
        out.append(r)
    # A multi query is built from single queries ("parts"): its labels are theirs, so a part judged above
    # changes the multi query too (01/12: 79 multi queries had kept the parts' old labels). Images judged on
    # the multi query itself are then added ("1": fits one of its intents) or removed ("2": fits none).
    by_qid = {r["qid"]: r for r in out}
    for n, r in enumerate(out):
        parts = [by_qid.get(p) for p in r.get("parts") or []]
        if not parts or None in parts:
            continue
        own = labels.get(r["qid"], {"yes": set(), "no": set(), "judges": set()})
        judged_parts = [p for p in parts if p["label_source"] == "judged"]
        if not judged_parts and not (own["yes"] or own["no"]):
            continue
        intents = [sorted(set(p["relevant"]) - own["no"]) for p in parts]
        judges = set(own["judges"]) | {p["judge"] + " (via parts)" for p in judged_parts}
        out[n] = {**r, "intent_relevant": intents, "relevant": sorted((set().union(*intents) - own["no"]) | own["yes"]),
                  "label_source": "judged", "judge": " + ".join(sorted(judges)),
                  "judged_yes": len(own["yes"]), "judged_no": len(own["no"])}
        stats["multi_from_parts"] += 1
    with OUT.open("w", encoding="utf-8") as fh, SCORED.open("w", encoding="utf-8") as fs:
        for r in out:
            stats[r["label_source"]] += 1
            line = json.dumps(r, ensure_ascii=False) + "\n"
            fh.write(line)
            if r["relevant"]:  # _scored: only queries that still have a right answer
                fs.write(line)
    return {"out": str(OUT), "scored": str(SCORED), "queries": len(out), "rows_answered": answered, "rows_empty": empty, **stats}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--allow-partial", action="store_true", help="build although some judging rows are empty")
    print(json.dumps(build(ap.parse_args().allow_partial), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
