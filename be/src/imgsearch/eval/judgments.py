"""Human judgments of search results (the filled-in CSV from export_judging).

A judged file has one row per (query, returned image) with the answer in "dung (1/2)":
1 = the image fits the query, 2 or empty = it does not (the judge confirmed on 2026-11-14
that a row left empty means "wrong"). Images that were never shown to the judge are the
only "unjudged" ones.

apply()   widens the relevant set of visual queries (and of the visual half of
          multi-intent queries) with the images judged 1 that are still approved.
report()  asks the running API and reports, for the judged queries, the known-item
          numbers (one labelled image per query) next to the judged ones.

Limit: only images some earlier version of the system returned in its top 10 were
judged. Relevant images nobody saw stay unlabelled, so Recall@10 against these labels
is an upper estimate of true recall. Hit@10 and precision over judged results do not
have that problem.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.judgments
"""
from __future__ import annotations

import argparse
import collections
import csv
import json

from .. import config

JUDGED = config.EVAL / "judging" / "visual_top10_judged.csv"
# Labels for the images added on 24/11 (corpus 44,352): judged by Claude Sonnet, accepted by the user the same day.
# The user's own file comes first and wins when both judged the same (query, image).
JUDGED_FILES = [JUDGED, config.EVAL / "judging" / "visual_top10_claude_20261124.csv",
                config.EVAL / "judging" / "mo_ta_truot_20261127_judged.csv",
                config.EVAL / "judging" / "mo_ta_truot_20261127_test_judged.csv",  # user, dev + test half
                # 29/11: Claude judged the 481 unjudged top-10 images of testset_chot's visual queries (user: "bạn tự chấm luôn đi")
                config.EVAL / "judging" / "mo_ta_chot_20261129_claude_judged.csv",
                config.EVAL / "judging" / "mo_ta_chot_20261129b_claude_judged.csv"]  # 2nd batch: fine-tuned SigLIP top 10
ANSWER = "dung (1/2)"
# a person judged these (no "claude" in the name); testset v2 (30/11) is built from human labels only
HUMAN_FILES = [f for f in JUDGED_FILES if "claude" not in f.name]


def load(path=None) -> dict[str, dict[str, set[str]]]:
    """qid -> {"query": text, "yes": ids, "no": ids}. Empty when there is no judged file."""
    out: dict[str, dict] = {}
    seen: set[tuple[str, str]] = set()
    for p in ([path] if path else JUDGED_FILES):
        if not p.exists():
            continue
        with p.open(encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                key = (row["qid"], row["image_id"])
                if key in seen:
                    continue
                seen.add(key)
                entry = out.setdefault(row["qid"], {"query": row["query"], "yes": set(), "no": set()})
                answer = (row.get(ANSWER) or "").strip()
                if answer == "1":
                    entry["yes"].add(row["image_id"])
                else:  # "2" or left empty: both mean it does not fit
                    entry["no"].add(row["image_id"])
    return out


def apply(tests: list[dict], approved: set[str], judged: dict | None = None) -> dict:
    """Return counts; tests are changed in place. A judgment is used only when the query
    text is still the one that was judged."""
    judged = load() if judged is None else judged
    by_qid = {t["qid"]: t for t in tests}
    extra: dict[str, list[str]] = {}
    for qid, entry in judged.items():
        test = by_qid.get(qid)
        if not test or test["query"] != entry["query"]:
            continue
        test["known_item"] = list(test["relevant"])
        test["judged_no"] = sorted((entry["no"] & approved) - set(test["relevant"]))
        extra[qid] = sorted((entry["yes"] & approved) - set(test["relevant"]))
        test["relevant"] = sorted(set(test["relevant"]) | set(extra[qid]))
    widened = 0
    for test in tests:
        parts = test.get("parts") or []
        if not any(p in extra and extra[p] for p in parts):
            continue
        test["intent_relevant"] = [sorted(set(rel) | set(extra.get(p, []))) for p, rel in zip(parts, test["intent_relevant"])]
        test["relevant"] = sorted({i for rel in test["intent_relevant"] for i in rel})
        widened += 1
    return {"judged_queries_used": len(extra), "images_added": sum(map(len, extra.values())),
            "multi_queries_widened": widened}


def report(url: str, testset: str) -> dict:
    import httpx
    from .metrics import hit_at_k, recall_at_k
    tests = [json.loads(line) for line in (config.EVAL / testset).open(encoding="utf-8")]
    tests = [t for t in tests if "known_item" in t]
    judged = load()
    rows = collections.defaultdict(list)
    marks = collections.Counter()
    missed = []
    with httpx.Client(timeout=30, headers=config.api_headers()) as client:
        for t in tests:
            ranked = [h["image_id"] for h in client.get(f"{url}/search", params={"q": t["query"], "k": 10}).json()["hits"]]
            rows["known_item_recall@10"].append(recall_at_k(ranked, set(t["known_item"])))
            rows["judged_recall@10"].append(recall_at_k(ranked, set(t["relevant"])))
            rows["judged_hit@10"].append(hit_at_k(ranked, set(t["relevant"])))
            rows["top1_relevant"].append(float(ranked[:1] and ranked[0] in t["relevant"]))
            entry = judged[t["qid"]]
            for image_id in ranked:
                marks["yes" if image_id in t["relevant"] else "no" if image_id in entry["no"] else "unjudged"] += 1
            if not set(ranked) & set(t["relevant"]):
                missed.append({"qid": t["qid"], "query": t["query"]})
    out = {"testset": testset, "queries": len(tests)}
    out.update({k: round(sum(v) / len(v), 4) for k, v in rows.items()})
    out["top10_results"] = dict(marks)
    if marks["yes"] + marks["no"]:
        out["precision_over_judged_results"] = round(marks["yes"] / (marks["yes"] + marks["no"]), 4)
    out["no_relevant_in_top10"] = missed
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:8100")
    parser.add_argument("--testset", default="testset_v2.jsonl")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    result = report(args.url, args.testset)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    if args.out:
        (config.EVAL / "results" / args.out).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
