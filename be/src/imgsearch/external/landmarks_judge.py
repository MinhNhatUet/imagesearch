"""Claude's review of the landmark groups by the user's definition (28/11: "quần thể là nhiều loại trong 1 địa điểm
cùng huyện tỉnh, còn địa điểm là 1 loại trong 1 địa điểm ... tự duyệt đi"):
  records = Gemini's members of the group, kept only in the group's main district (old era; else main province);
  several kinds = records in several leaves AND with several kind words before the shared name ("Phố đi bộ | Hồ
  Gươm", "Cầu Thê Húc đỏ | Hồ Gươm"): d=2 (complex, PART_OF); otherwise d=1 (one place, SAME_PLACE): one building
  sits in 3 leaves, a bell tower is part of its church, and groups of one leaf are one kind by construction; fewer than 2 records, or Gemini says no one place -> d=0. Writes db/attributes/graph_review/landmarks.json for graph2.build.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.external.landmarks_judge
"""
from __future__ import annotations

import collections
import json

from .. import config
import unicodedata

from ..graph2.build import nf
from .landmarks import CANDS, GEMINI, KIND_LEAD

KINDS = sorted(KIND_LEAD | {"kho", "xưởng", "bồn", "đê", "nhà thi đấu", "khách sạn"}, key=lambda k: -len(k))


def kind_of(label: str, run: str) -> str | None:
    """The kind word opening the text before the shared name, accents kept ("đèn" is no "đền"):
    "Cột mốc Km0 phố đi bộ Hồ Gươm" -> "cột", "Hồ Gươm Opera (Hà Nội)" -> None."""
    text, name = unicodedata.normalize("NFC", label.lower()), unicodedata.normalize("NFC", run.lower())
    prefix = text[:text.find(name)].strip() if name in text else ""
    return next((k for k in KINDS if (prefix + " ").startswith(k + " ")), None)


D = config.DATA
OUT = D / "attributes/graph_review/landmarks.json"


def judge(group: dict, gemini: dict, district: dict) -> dict:
    if not gemini.get("one_landmark") or not gemini.get("name"):
        return {"d": 0, "reason": "Gemini: không phải một nơi"}
    leaf = {m["entity_id"]: m["leaf"] for m in group["members"]}
    tinh = {m["entity_id"]: m["tinh"] for m in group["members"]}
    ids = [i for i in gemini.get("members", []) if i in leaf]
    where = {i: district.get(i) or tinh.get(i) for i in ids}
    main = collections.Counter(w for w in where.values() if w).most_common(1)
    if main:
        ids = [i for i in ids if where[i] == main[0][0]]
    if len(ids) < 2:
        return {"d": 0, "reason": "dưới 2 bản ghi cùng một chỗ"}
    # several kinds = several leaves AND several kind words (a bell tower is part of its church; one building may sit in 3 leaves)
    label = {m["entity_id"]: m["label"] for m in group["members"]}
    kinds = {k for i in ids if (k := kind_of(label[i], group["name"]))} if " | " not in group["key"] else set()
    several = len({leaf[i] for i in ids}) > 1 and len(kinds) > 1
    return {"d": 2 if several else 1, "name": gemini["name"], "aliases": gemini.get("aliases", []), "members": ids,
            "reason": f"{len(ids)} bản ghi cùng {'huyện' if main and main[0][0] in district.values() else 'tỉnh'}, "
                      f"{len(kinds) if several else 1} loại"}


def run() -> dict:
    groups = json.loads(CANDS.read_text(encoding="utf-8"))
    gem = json.loads(GEMINI.read_text(encoding="utf-8"))
    nodes = {}
    for l in open(D / "graph2/nodes.jsonl", encoding="utf-8"):
        n = json.loads(l)
        if n["kind"] == "huyen":
            nodes[n["id"]] = n["label"]
    district = {}
    for l in open(D / "graph2/edges.jsonl", encoding="utf-8"):
        e = json.loads(l)
        if e["predicate"] == "LOCATED_IN" and e["dst"] in nodes:
            district.setdefault(e["src"], e["dst"])
    out = {}
    for g in groups:
        if g["key"] in gem:
            out[g["key"]] = {**judge(g, gem[g["key"]], district), "by": "claude-rule"}
    # groups the graph merges (same usual name, graph2.build node id) whose records span several leaves and open with
    # several kind words are one complex ("Khu di tích Ngã ba Đồng Lộc": memorial, statues, cemetery)
    leaf = {m["entity_id"]: m["leaf"] for g in groups for m in g["members"]}
    label = {m["entity_id"]: m["label"] for g in groups for m in g["members"]}
    same = collections.defaultdict(list)
    for k, v in out.items():
        if v["d"]:
            same[min(nf(x) for x in [v["name"], *v.get("aliases", [])])].append(k)
    for keys in same.values():
        ids = [i for k in keys for i in out[k]["members"]]
        starts = {k for i in ids if (k := next((w for w in KINDS if (unicodedata.normalize("NFC", label[i].lower()) + " ")
                                                 .startswith(w + " ")), None))}
        if len(keys) > 1 and len({leaf[i] for i in ids}) > 1 and len(starts) > 1:
            for k in keys:
                out[k]["d"], out[k]["reason"] = 2, out[k]["reason"] + "; gộp với nhóm cùng tên khác loại"
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return dict(collections.Counter(v["d"] for v in out.values()))


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False))
