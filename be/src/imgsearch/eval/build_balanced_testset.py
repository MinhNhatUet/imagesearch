"""Balanced 3-intent test set generated from the DB (240 per intent = 720 queries).

Each intent is evenly split across its cases:
  - single   (240 = 4 x 60): name_plain, name_prefixed, aspect, visual
  - multi    (240 = 8 x 30): va_2, hoac_2, semicolon_2, cungvoi_2, three, comma_3, named_visual, x_multihop
  - multihop (240 = 12 x 20): in_place, in_place_admin, in_place_modifier, same_diocese, same_province,
                              chain_in_place, near, by_org, by_year, class_place, dynasty, kin_child

Uses cu_moi union for multihop ground truth (matching API IMGSEARCH_DIA_CHINH=cu_moi) and
scored/judged labels for single aspect/visual queries.

Run: PYTHONPATH=be/src python -m imgsearch.eval.build_balanced_testset --out testset_balanced_v1.jsonl
"""
from __future__ import annotations

import collections
import json
import random

from .. import config
from ..search.entities import fold
from . import build_intent_testset as bit
from . import build_multihop_extra as bme

OUT = "testset_balanced_v1.jsonl"
SINGLE_PER_CASE = 60
MULTI_PER_CASE = 30
MULTIHOP_PER_CASE = 20
MULTIHOP_CASES = [
    "in_place", "in_place_admin", "in_place_modifier",
    "same_diocese", "same_province", "chain_in_place",
    "near", "by_org", "by_year", "class_place", "dynasty", "kin_child",
]


def _load_desc_pool(corpus: bit.Corpus) -> dict[str, list[dict]]:
    """Collect unique aspect/visual queries, prioritizing judged _scored labels."""
    extra_j_path = config.EVAL / "judging" / "balanced_extra_judged.json"
    extra_j = json.loads(extra_j_path.read_text(encoding="utf-8")) if extra_j_path.exists() else {}
    # Load existing balanced qid -> extra_j mapping by query text if available
    prev_bal = config.EVAL / OUT
    extra_by_q: dict[str, list[str]] = {}
    if prev_bal.exists():
        for line in prev_bal.read_text(encoding="utf-8").splitlines():
            t = json.loads(line)
            if t["qid"] in extra_j:
                extra_by_q[fold(t["query"])] = extra_j[t["qid"]]

    pool: dict[str, list[dict]] = {"aspect": [], "visual": []}
    seen_q: set[str] = set()
    for fname in ("testset_chot_v2_scored.jsonl", "testset_desc_v4.jsonl", "testset_v2.jsonl"):
        p = config.EVAL / fname
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            t = json.loads(line)
            st = t.get("subtype") if t.get("type") == "single" else t.get("type")
            if st not in pool:
                continue
            fq = fold(t["query"])
            rel = sorted({i for i in (t.get("relevant", []) + extra_by_q.get(fq, [])) if i in corpus.approved})
            if not rel or fq in seen_q:
                continue
            seen_q.add(fq)
            pool[st].append({"query": t["query"], "relevant": rel, "source_qid": t.get("qid", "")})
    return pool


def build(era: str = "cu_moi") -> list[dict]:
    corpus = bit.Corpus("cu" if era == "cu" else "moi")
    corpus_cu = bit.Corpus("cu") if era == "cu_moi" else None
    rng = random.Random(bit.SEED)

    # 1. Single intent (4 x 60 = 240)
    bit.PER_SUBTYPE = SINGLE_PER_CASE
    b = bit.Builder(corpus)
    names = sorted(corpus.by_main)
    rng.shuffle(names)
    display = {}
    for _, main in corpus.main_of.items():
        display.setdefault(fold(main), main)
    prefixes = ["ảnh", "hình ảnh", "tìm ảnh", "cho tôi xem ảnh"]
    for name in names:
        main = display[name]
        if len(name.split()) < 2:
            continue
        if sum(t["subtype"] == "name_prefixed" for t in b.tests) < SINGLE_PER_CASE:
            b.add("single", "name_prefixed", f"{rng.choice(prefixes)} {main}", corpus.by_main[name])
        elif sum(t["subtype"] == "name_plain" for t in b.tests) < SINGLE_PER_CASE:
            b.add("single", "name_plain", main.lower(), corpus.by_main[name],
                  accents_off=sum(t["subtype"] == "name_plain" for t in b.tests) % 2 == 1)
        elif (sum(t["subtype"] == "name_prefixed" for t in b.tests) >= SINGLE_PER_CASE
              and sum(t["subtype"] == "name_plain" for t in b.tests) >= SINGLE_PER_CASE):
            break

    desc_pool = _load_desc_pool(corpus)
    for st in ("aspect", "visual"):
        for t in desc_pool[st]:
            b.add("single", st, t["query"], t["relevant"], accents_off=False, source_qid=t["source_qid"])

    singles = [t for t in b.tests if t["type"] == "single"]

    # 2. Multi intent (8 x 30 = 240)
    bit.PER_SUBTYPE = 60
    mh_tmp = bit.Builder(corpus)
    extra = mh_tmp.multihop()

    bit.PER_SUBTYPE = MULTI_PER_CASE
    b.multi(singles, extra["in_place_pairs"])
    multis = [t for t in b.tests if t["type"] == "multi"]

    # 3. Multihop (12 x 20 = 240), merging cu + moi relevant sets when era == cu_moi
    bit.PER_SUBTYPE = 60
    bme.PER_SUBTYPE = 60
    mh_b = bit.Builder(corpus)
    mh_b.multihop()
    cu_rel: dict[str, list[str]] = {}
    if corpus_cu is not None:
        mh_cu = bit.Builder(corpus_cu)
        mh_cu.multihop()
        for t in mh_cu.tests:
            cu_rel[fold(t["query"])] = t["relevant"]

    mh_pool: dict[str, list[dict]] = collections.defaultdict(list)
    for t in mh_b.tests + bme.build():
        if t["subtype"] in MULTIHOP_CASES:
            t = dict(t)
            t["relevant"] = sorted(set(t["relevant"]) | set(cu_rel.get(fold(t["query"]), ())))
            mh_pool[t["subtype"]].append(t)

    multihops: list[dict] = []
    seen_mh: set[str] = set()
    for st in MULTIHOP_CASES:
        items = mh_pool[st]
        rng.shuffle(items)
        kept = 0
        for it in items:
            fq = fold(it["query"])
            if fq in seen_mh:
                continue
            seen_mh.add(fq)
            it = dict(it)
            it["qid"] = f"multihop-{st}-{kept:03d}"
            multihops.append(it)
            kept += 1
            if kept >= MULTIHOP_PER_CASE:
                break
        if kept < MULTIHOP_PER_CASE:
            raise RuntimeError(f"multihop/{st} only has {kept} < {MULTIHOP_PER_CASE} queries in DB")

    return singles + multis + multihops


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--dia-chinh", choices=["cu", "moi", "cu_moi"], default="cu_moi")
    ap.add_argument("--out", default=OUT)
    args = ap.parse_args()
    tests = build(args.dia_chinh)
    path = config.EVAL / args.out
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tests), encoding="utf-8")
    counts = collections.Counter((t["type"], t["subtype"]) for t in tests)
    print(json.dumps({
        "file": str(path),
        "queries": len(tests),
        "by_type": dict(collections.Counter(t["type"] for t in tests)),
        "by_subtype": {f"{a}/{b}": n for (a, b), n in sorted(counts.items())},
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
