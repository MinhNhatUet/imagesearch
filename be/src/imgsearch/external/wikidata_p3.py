"""Part 3 of wikidata.py (split under 300 lines, 30/11); import from wikidata, not from here."""
from __future__ import annotations

from .. import records
from ..search.entities import fold
import argparse
import collections
import json
from .wikidata_p1 import OUT, entities, fetch, label
from .wikidata_p2 import _choose, _facts, _pass1, _pass2, fetch2, name_province


def match(pass2: bool = True) -> dict:
    """Pass 1 for every entity; pass 2 (when its downloads exist) for the ones pass 1 left unmatched.
    Match kinds: "name+province", "name_only" (pass 1); "p2_same:<kind>", "p2_part_of:<kind>" (pass 2)."""
    cache = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (OUT / "items").glob("*.json")}
    names = entities()
    stats = collections.Counter()
    matches, facts = [], []
    for eid, name in sorted(names.items()):
        prov = name_province(name)
        q, kind, ok = _choose(_pass1(name, cache), prov, cache)
        relation = "same"
        if q is None and pass2:
            cands = _pass2(name, cache)
            q2, kind2, ok2 = _choose(cands, prov, cache)
            if q2 is not None:
                relation = cands[q2]
                q, kind = q2, f"p2_{relation}:{kind2}"
            elif ok2 and not ok:
                kind, ok = kind2, ok2
        if q is None:
            stats[kind] += 1
            matches.append({"entity_id": eid, "entity_name": name, "qid": None, "reason": kind, "candidates": ok[:5]})
            continue
        it = cache[q]
        stats[kind] += 1
        matches.append({"entity_id": eid, "entity_name": name, "qid": q, "match": kind, "relation": relation,
                        "label": label(it), "description": it.get("descriptions", {}).get("vi", {}).get("value", ""),
                        "wikidata_url": f"https://www.wikidata.org/wiki/{q}",
                        "wikipedia_vi": it.get("sitelinks", {}).get("viwiki"),
                        "wikipedia_en": it.get("sitelinks", {}).get("enwiki")})
        base = {"entity_id": eid, "entity_name": name, "qid": q, "match": kind, "relation": relation}
        facts.extend(_facts(base, it, cache, relation, {fold(records.main_name(name)), fold(name)}))
    # One item matched by entities whose names put them in different provinces is a shared generic
    # name ("Chùa Ông", "Miếu Quan Đế" -> one Hội quán): weak matches to it are dropped.
    provs_by_q = collections.defaultdict(set)
    for m in matches:
        if m["qid"] and name_province(m["entity_name"]):
            provs_by_q[m["qid"]].add(name_province(m["entity_name"]))
    shared = {q for q, ps in provs_by_q.items() if len(ps) > 1}
    weak = ("name_only", "name+province_unchecked")
    dropped = {m["entity_id"] for m in matches if m["qid"] in shared and m["match"].endswith(weak)}
    for m in matches:
        if m["entity_id"] in dropped:
            stats[m["match"]] -= 1
            stats["shared_generic_name"] += 1
            m.clear()
    matches = [m for m in matches if m] + [{"entity_id": eid, "entity_name": names[eid], "qid": None,
                                            "reason": "shared_generic_name", "candidates": []} for eid in sorted(dropped)]
    facts = [f for f in facts if f["entity_id"] not in dropped]
    matches, facts = _apply_answers(matches, facts, cache, stats)
    _write_review(matches, cache)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "matches.jsonl").write_text("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in matches), encoding="utf-8")
    (OUT / "facts.jsonl").write_text("".join(json.dumps(f, ensure_ascii=False) + "\n" for f in facts), encoding="utf-8")
    write_link_table(matches)
    entities_with = collections.defaultdict(set)
    for f in facts:
        entities_with[f["predicate"] + ("/" + f["level"] if "level" in f else "")].add(f["entity_id"])
    with_vi = sum(1 for m in matches if m.get("wikipedia_vi"))
    summary = {"entities": len(names), "matched": sum(1 for m in matches if m["qid"]), "with_wikipedia_vi": with_vi,
               "by_kind": dict(stats), "facts": len(facts),
               "entities_with": {k: len(v) for k, v in sorted(entities_with.items())}}
    (OUT / "stats.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


# ---------------------------------------------------------------- human in the loop (2026-11-24)
# Unsure matches go to the review queue "wikidata" (PostgreSQL; answered on /admin): the right QID
# or "khong". Answers win over the rules on every run.
UNSURE_REASONS = ("ambiguous", "province_mismatch")


UNSURE_KINDS = ("name_only", "name+province_unchecked")


def human_answers() -> dict[str, str]:
    from .. import review
    return {e: a["answer"] for e, a in review.answers("wikidata").items()}


def _apply_answers(matches: list[dict], facts: list[dict], cache: dict, stats) -> tuple[list[dict], list[dict]]:
    answers = human_answers()
    if not answers:
        return matches, facts
    wanted = [q for q in answers.values() if q != "khong" and q not in cache]
    cache.update(items(wanted))  # a QID typed by a person may not be cached yet
    out = []
    for m in matches:
        a = answers.get(m["entity_id"])
        if not a or a == m.get("qid"):
            out.append(m)
            continue
        facts = [f for f in facts if f["entity_id"] != m["entity_id"]]
        stats["human_" + ("rejected" if a == "khong" else "chosen")] += 1
        if a == "khong" or a not in cache:
            out.append({"entity_id": m["entity_id"], "entity_name": m["entity_name"], "qid": None,
                        "reason": "human_rejected" if a == "khong" else "human_qid_missing", "candidates": []})
            continue
        it = cache[a]
        out.append({"entity_id": m["entity_id"], "entity_name": m["entity_name"], "qid": a, "match": "human",
                    "relation": "same", "label": label(it),
                    "description": it.get("descriptions", {}).get("vi", {}).get("value", ""),
                    "wikidata_url": f"https://www.wikidata.org/wiki/{a}",
                    "wikipedia_vi": it.get("sitelinks", {}).get("viwiki"),
                    "wikipedia_en": it.get("sitelinks", {}).get("enwiki")})
        base = {"entity_id": m["entity_id"], "entity_name": m["entity_name"], "qid": a, "match": "human", "relation": "same"}
        name = m["entity_name"]
        facts.extend(_facts(base, it, cache, "same", {fold(records.main_name(name)), fold(name)}))
    return out, facts


def _write_review(matches: list[dict], cache: dict) -> None:
    """Unsure, unanswered matches -> review queue "wikidata"."""
    from .. import review
    answered = human_answers()

    def show(q: str) -> str:
        it = cache.get(q, {})
        desc = it.get("descriptions", {}).get("vi", {}).get("value", "")
        return f"{q}: {label(it)}" + (f" — {desc}" if desc else "")

    items = {}
    for m in matches:
        if m["entity_id"] in answered:
            continue
        if m["qid"] is None and m.get("reason") in UNSURE_REASONS:
            items[m["entity_id"]] = {"entity_name": m["entity_name"], "ly_do": REASONS.get(m["reason"], m["reason"]),
                                     "dang_chon": "", "ung_vien": [show(q) for q in m["candidates"]]}
        elif m["qid"] and m.get("match", "").endswith(UNSURE_KINDS):
            items[m["entity_id"]] = {"entity_name": m["entity_name"],
                                     "ly_do": "ghép được nhưng chưa chắc: " + kind_vi(m["match"]),
                                     "dang_chon": show(m["qid"]), "ung_vien": []}
    review.put("wikidata", items)


NONE = "không có"


REASONS = {"no_candidate": "không tìm thấy trên Wikidata/Wikipedia", "province_mismatch": "có tên trùng nhưng khác tỉnh",
           "ambiguous": "nhiều mục trùng tên, không chọn được",
           "shared_generic_name": "tên chung chung, một mục wiki bị nhiều tỉnh dùng",
           "human_rejected": "người duyệt nói không có", "human_qid_missing": "QID người duyệt gõ không tải được"}


KIND_VI = {"human": "người duyệt chọn", "name+province": "trùng tên và tỉnh", "name+province_text": "trùng tên, tỉnh theo mô tả wiki",
           "name+province_unchecked": "trùng tên, wiki không ghi tỉnh", "name_only": "trùng tên (tên không có tỉnh)"}


def kind_vi(kind: str) -> str:
    if kind.startswith("p2_"):
        rel, base = kind[3:].split(":", 1)
        return ("lượt 2, là một phần của mục wiki, " if rel == "part_of" else "lượt 2, ") + KIND_VI.get(base, base)
    return KIND_VI.get(kind, kind)


def write_link_table(matches: list[dict]) -> None:
    """entities_wiki.csv: one row per approved entity with its wiki links, "không có" when none.
    Opens in Excel (UTF-8 with BOM)."""
    import csv
    images = collections.Counter(l["entity_id"] for r in records.load_images() for l in r["links"])
    group = {l["entity_id"]: l["leaf_label"] for r in records.load_images() for l in r["links"]}
    with (OUT / "entities_wiki.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["entity_id", "entity_name", "leaf_label", "so_anh", "link_wikipedia_vi", "link_wikipedia_en",
                    "link_wikidata", "ten_tren_wiki", "cach_ghep", "ghi_chu"])
        for m in sorted(matches, key=lambda m: m["entity_name"]):
            found = m.get("qid") is not None
            w.writerow([m["entity_id"], m["entity_name"], group.get(m["entity_id"], ""), images[m["entity_id"]],
                        m.get("wikipedia_vi") or NONE, m.get("wikipedia_en") or NONE,
                        m.get("wikidata_url") or NONE, m.get("label", ""), kind_vi(m["match"]) if found else "",
                        "" if found else REASONS.get(m.get("reason"), m.get("reason", ""))])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["fetch", "fetch2", "all", "match"],
                        help="fetch = pass 1 downloads; fetch2 = pass 2 downloads; all = both, then match")
    args = parser.parse_args()
    if args.step in ("fetch", "all"):
        fetch()
    if args.step in ("fetch2", "all"):
        fetch2()
    if args.step in ("match", "all"):
        print(json.dumps(match(), ensure_ascii=False, indent=1))
