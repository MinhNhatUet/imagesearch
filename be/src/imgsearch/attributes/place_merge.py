"""Proposals to merge records of one real place (user request 2026-11-25: "gộp bản ghi trùng").

attributes.build groups entities whose main name is identical (place_id). Records of one place
often have descriptive names ("Chợ Bình Tây Quận 6 TP HCM Chợ Lớn", "Chợ Bình Tây mái ngói cong
Chợ Lớn", "Cảnh mua bán chợ Bình Tây"), so they stay apart and search cannot tell they are one
place. This module only PROPOSES groups; a person confirms them, and confirmed groups are written
to db/attributes/manual/place_same.json, which attributes.build already applies. No record is
changed or deleted.

A proposal joins entities when the identifying words of one name (search.multihop.place_core,
minus generic kind words) are all in the other's, and their provinces do not disagree. Schools
and farms are never proposed: several campuses or farms of one owner are different places (user,
2026-11-25). A cluster that would span more than MAX_CLUSTER entities or two provinces is dropped.

  propose   writes db/attributes/merge/proposals.json (+ thumbnails for the judging page)
  apply     reads the answers exported from the judging page and appends confirmed groups

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.attributes.place_merge propose|apply <answers.json>
"""
from __future__ import annotations

import collections
import json
import re
import sys

from .. import config
from ..search.entities import fold
from ..search.multihop import place_core

OUT = config.DATA / "attributes" / "merge"
SAME = config.DATA / "attributes" / "manual" / "place_same.json"
MAX_CLUSTER = 30
# Words that name a kind of place, not a particular one: a shared "nhà thờ" proves nothing.
GENERIC = set("""nha tho chua cho cau khu toa truong cong vien ho den mieu dinh thap tuong lang mo ben ga bao tang cang
quang san bai duong pho trung tam benh vien khach san sieu thi cua hang tram nha may khu do thi chung cu
cao oc van phong tru so lon nho moi cu co dai hoc mam non thanh pho tinh huyen quan xa phuong song nui
dao bien rung vuon tuong dai nghia trang cot mo thi tran""".split())
SCHOOL_FARM = re.compile(r"\b(mam non|nha tre|truong|trang trai|nong trai|farm)\b")


class _Union:
    def __init__(self):
        self.parent = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def join(self, a, b):
        self.parent[self.find(a)] = self.find(b)


def _provinces() -> dict[str, set[str]]:
    """Entity -> provinces: graph LOCATED_IN to a province, or the province read from the name."""
    out = collections.defaultdict(set)
    edges = config.DATA / "graph" / "edges.jsonl"
    nodes = {}
    if edges.exists():
        nodes = {json.loads(l)["id"]: json.loads(l)["label"] for l in (config.DATA / "graph" / "nodes.jsonl").open(encoding="utf-8")}
        for line in edges.open(encoding="utf-8"):
            e = json.loads(line)
            # Only edges search serves: unjudged article edges put Nhà thờ Bùi Chu in TP.HCM because an
            # article about it mentioned the city (user, 2026-11-25).
            served = e.get("evidence_source") != "article" or e.get("confident")
            if served and e["predicate"] == "LOCATED_IN" and e["dst"].startswith("place:") and e["src"].startswith("entity:"):
                out[e["src"].split(":", 1)[1]].add(nodes.get(e["dst"], e["dst"]))
    for line in (config.DATA / "attributes" / "entities.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        if r.get("province"):
            out[r["entity_id"]].add(r["province"])
    return out


def propose() -> dict:
    rows = [json.loads(l) for l in (config.DATA / "attributes" / "entities.jsonl").open(encoding="utf-8")]
    provinces = _provinces()
    core = {r["entity_id"]: place_core(r["entity_name"]) for r in rows}
    name = {r["entity_id"]: r["entity_name"] for r in rows}
    place_id = {r["entity_id"]: r["place_id"] for r in rows}
    skip = {e for e, n in name.items() if SCHOOL_FARM.search(fold(n))}
    # Index by each distinctive word, so containment is tested only among candidates.
    by_word = collections.defaultdict(set)
    for e, c in core.items():
        if e not in skip:
            for w in c - GENERIC:
                by_word[w].add(e)
    union, why = _Union(), {}
    for a, ca in core.items():
        distinct = ca - GENERIC
        if a in skip or len(ca) < 2 or not distinct or sum(len(w) for w in distinct) < 4:
            continue
        candidates = set.intersection(*(by_word[w] for w in distinct))
        for b in candidates - {a}:
            if not ca <= core[b]:
                continue
            # Numbered phases are different places (user, 2026-11-25: Vinhomes Ocean Park 1, 2, 3).
            if {w for w in core[b] if w.isdigit()} != {w for w in ca if w.isdigit()}:
                continue
            pa, pb = provinces.get(a, set()), provinces.get(b, set())
            if pa and pb and not pa & pb:
                continue
            union.join(a, b)
            why.setdefault(frozenset((a, b)), " ".join(sorted(ca)))
    clusters = collections.defaultdict(set)
    for e in list(union.parent):
        clusters[union.find(e)].add(e)
    proposals, dropped = [], collections.Counter()
    for members in clusters.values():
        if len({place_id[e] for e in members}) < 2:
            continue  # already one place
        if len(members) > MAX_CLUSTER:
            dropped["too_large"] += 1
            continue
        provs = {p for e in members for p in provinces.get(e, set())}
        if len(provs) > 1:
            dropped["two_provinces"] += 1
            continue
        shared = frozenset.intersection(*(core[e] for e in members))
        proposals.append({"group": "", "provinces": sorted(provs), "shared_words": sorted(shared),
                          "members": [{"entity_id": e, "entity_name": name[e], "place_id": place_id[e]}
                                      for e in sorted(members, key=lambda x: name[x])]})
    proposals.sort(key=lambda p: (-len(p["members"]), p["members"][0]["entity_name"]))
    for i, p in enumerate(proposals):
        p["group"] = f"m{i:04d}"
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "proposals.json").write_text(json.dumps(proposals, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"proposals": len(proposals), "entities": sum(len(p["members"]) for p in proposals),
            "place_ids_merged": sum(len({m["place_id"] for m in p["members"]}) for p in proposals),
            "dropped": dict(dropped)}


def apply(answers_path: str) -> dict:
    """answers: {group: {"verdict": "yes"|"no"|"partial", "keep": [entity_id, ...]}} from the page."""
    answers = json.loads(open(answers_path, encoding="utf-8").read())
    proposals = {p["group"]: p for p in json.loads((OUT / "proposals.json").read_text(encoding="utf-8"))}
    same = json.loads(SAME.read_text(encoding="utf-8"))
    added = 0
    for group, a in sorted(answers.items()):
        p = proposals.get(group)
        if p is None or a.get("verdict") not in ("yes", "partial"):
            continue
        keep = set(a.get("keep") or [m["entity_id"] for m in p["members"]]) if a["verdict"] == "partial" \
            else {m["entity_id"] for m in p["members"]}
        ids = list(dict.fromkeys(m["place_id"] for m in p["members"] if m["entity_id"] in keep))
        if len(ids) < 2:
            continue
        same["groups"].append({"place_ids": ids, "source": f"user, judging page {group} (place_merge)"})
        added += 1
    SAME.write_text(json.dumps(same, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"groups_added": added, "groups_total": len(same["groups"])}


if __name__ == "__main__":
    cmd = sys.argv[1]
    print(json.dumps(propose() if cmd == "propose" else apply(sys.argv[2]), ensure_ascii=False, indent=1))
