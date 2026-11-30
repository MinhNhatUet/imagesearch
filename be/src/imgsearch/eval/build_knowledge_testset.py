"""Knowledge test set: questions whose answer is not in the image data, only in Wikipedia.

Input: db/eval/knowledge/questions_draft.tsv (kind, query, answers, evidence), written by hand
(Claude, 2026-11-23) from general knowledge, NOT generated from the graph. `answers` are
Wikipedia page titles: a place page ("Chùa Thiên Mụ") or a person a place is for ("Minh Mạng").

Each answer title is mapped to the approved entities whose knowledge (external.knowledge) points
at that page, plus the other records of the same place (graph SAME_PLACE). Relevant images = the
images of those entities.

Checks, written to judging/knowledge_questions.csv for the user to mark 1 (đúng) / 2 (sai):
  evidence_found  the `evidence` words occur in the answer pages' Wikipedia text (lead + passages)
  passage         the passage holding them (or the lead), so the claim can be read quickly
A question whose answer has no approved image is kept in the file but not scored ("no_images").
Rows the user marked 2 are dropped on the next build; their answers are never overwritten.

Output: db/eval/testset_knowledge_v1.jsonl (same fields as the other sets: query, type,
qid, subtype, relevant (image ids), relevant_entity_ids, answer_titles).

Caveat: the search's knowledge layers read the same Wikipedia pages, so this set measures
whether a question reaches the page and its images, not whether Wikipedia is right.

Run:  PYTHONPATH=be/src python3 -m imgsearch.eval.build_knowledge_testset
"""
from __future__ import annotations

import collections
import csv
import json

from .. import config
from ..search.entities import fold

DIR = config.DATA / "eval" / "knowledge"
WIKI = config.DATA / "external" / "wiki"
OUT = config.DATA / "eval" / "testset_knowledge_v1.jsonl"
JUDGE = DIR / "judging" / "knowledge_questions.csv"
ANSWER_COL = "dung (1/2)"


def _same_place() -> dict[str, set[str]]:
    groups = collections.defaultdict(set)
    path = config.DATA / "graph" / "edges.jsonl"
    for line in path.open(encoding="utf-8"):
        e = json.loads(line)
        if e["predicate"] == "SAME_PLACE":
            groups[e["dst"]].add(e["src"].split(":", 1)[1])
    out = collections.defaultdict(set)
    for members in groups.values():
        for m in members:
            out[m] |= members
    return out


def build() -> dict:
    by_title = collections.defaultdict(set)
    texts = collections.defaultdict(list)
    for line in (WIKI / "knowledge.jsonl").open(encoding="utf-8"):
        k = json.loads(line)
        for page in ([k["place"]] if k.get("place") else []) + k.get("subjects", []):
            by_title[page["title"]].add(k["entity_id"])
            if page.get("extract") and page["extract"] not in texts[page["title"]]:
                texts[page["title"]].append(page["extract"])
    for line in (WIKI / "passages.jsonl").open(encoding="utf-8"):
        p = json.loads(line)
        texts[p["title"]].append(p["text"])
    same = _same_place()
    images = collections.defaultdict(set)
    for line in (config.CURRENT / "images.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        for link in r["links"]:
            images[link["entity_id"]].add(r["image_id"])

    from .. import review
    old = {q: a["answer"] for q, a in review.answers("knowledge_question").items()}

    rows, tests, counts = [], [], collections.Counter()
    with (DIR / "questions_draft.tsv").open(encoding="utf-8") as fh:
        for q in csv.DictReader(fh, delimiter="\t"):
            titles = [t.strip() for t in q["answers"].split(";") if t.strip()]
            eids = set()
            for t in titles:
                for e in by_title.get(t, ()):
                    eids |= {e} | same.get(e, set())
            image_ids = set().union(*(images[e] for e in eids)) if eids else set()
            ev = q["evidence"].strip()
            passage, found = "", ""
            if ev:
                hits = [x for t in titles for x in texts.get(t, []) if fold(ev) in fold(x)]
                found = "yes" if hits else "no"
                passage = hits[0] if hits else ""
            if not passage:
                passage = next((texts[t][0] for t in titles if texts.get(t)), "")
            mark = old.get(q["query"], "")
            status = "no_images" if not image_ids else ("rejected" if mark == "2" else "ok")
            counts[status] += 1
            counts[f"evidence_{found or 'none'}"] += 1
            rows.append({"query": q["query"], "kind": q["kind"], "answers": "; ".join(titles),
                         "n_entities": len(eids), "n_images": len(image_ids), "evidence": ev,
                         "evidence_found": found, "passage": passage[:400], ANSWER_COL: mark})
            if status == "ok":
                tests.append({"qid": f"kn-{len(tests) + 1:03d}", "query": q["query"], "type": "knowledge",
                              "subtype": q["kind"], "relevant": sorted(image_ids), "relevant_entity_ids": sorted(eids),
                              "answer_titles": titles})
    # Questions to judge -> review queue "knowledge_question" (PostgreSQL, /admin): 1 right, 2 wrong.
    review.put("knowledge_question", {r["query"]: {k: v for k, v in r.items() if k != ANSWER_COL}
                                      for r in rows if not r[ANSWER_COL]})
    OUT.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tests), encoding="utf-8")
    return {"questions": len(rows), "scored": len(tests), **counts,
            "by_kind": dict(collections.Counter(t["subtype"] for t in tests))}


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=1))
