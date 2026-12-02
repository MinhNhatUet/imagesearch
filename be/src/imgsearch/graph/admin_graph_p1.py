"""Part 1 of admin_graph.py (split under 300 lines, 30/11); import from admin_graph, not from here."""
from __future__ import annotations

from . import admin_tree
from . import group_a
from .. import config
from ..search.entities import fold
from ..search.entities import norm
from .build import find_places
import collections
import json
import re
import sys


UNSURE = config.DATA / "review" / "graph_chua_chac.json"


ASK = {"dia_chi", "giao_xu", "ton_giao", "hang_muc_con", "trung_noi", "quan_the"}


QUEUES = ("dia_chi", "giao_xu", "nam_xay", "nam_hoan_thanh", "ai_xay", "ton_giao", "hang_muc_con", "trung_noi",
          "quan_the", "su_kien", "thoi_ky", "nguoi_tuong_niem", "tac_gia")


SOURCE = config.DATA / "external" / "admin_units" / "dvhcvn_20240501.json"


ADDRESSES = config.INPUTS / "entity_dia_chi_day_du.csv"


REVIEW = config.DATA / "review" / "group_a_review.json"


EVIDENCE = "Danh mục đơn vị hành chính (dvhcvn, 01/05/2024)"


def _key(text: str) -> str:
    return re.sub(r"\b0+(?=\d)", "", norm(text))


def match(units: list[dict], name: str, any_type: bool = False) -> dict | None:
    """The one unit called `name`, or None. With accents first, then without; a name without its
    type word (any_type: also with a changed one, "Thành phố" for "Thị xã") only when unique."""
    typ, core = admin_tree.split(name)
    for same in (lambda u: _key(u["label"]) == _key(name),
                 lambda u: (u["type"], u["core"]) == (typ, core),
                 lambda u: (any_type or not typ) and u["core"] == core):
        found = [u for u in units if same(u)]
        if found:
            return found[0] if len(found) == 1 else None
    return None


def split_prefix(label: str) -> tuple[str, str]:
    """"Huyện Xuân Trường" -> ("Huyện", "Xuân Trường"); a numbered unit keeps its word ("Quận 1")."""
    m = re.match(r"(Tỉnh|Thành phố|Thị xã|Thị trấn|Huyện|Quận|Phường|Xã)\s+(.+)", label)
    if not m:
        return "", label
    return m.group(1), label if m.group(2).isdigit() else m.group(2)


def _parts(value: str) -> list[str]:
    return [p.strip() for p in (value or "").split(";") if p.strip()]


def build(units: list[dict], rows: list[dict], regions: bool = True) -> tuple[dict, list[dict], dict]:
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    stats = collections.Counter()

    def node(nid: str, kind: str, label: str, **extra) -> str:
        nodes.setdefault(nid, {"id": nid, "kind": kind, "label": label, "tenant_id": config.DEFAULT_TENANT, **extra})
        return nid

    def edge(src: str, pred: str, dst: str, source: str, text: str, **extra) -> None:
        edges.append({"src": src, "predicate": pred, "dst": dst, "tenant_id": config.DEFAULT_TENANT,
                      "evidence_source": source, "evidence_text": text, **extra})

    districts, communes = collections.defaultdict(list), collections.defaultdict(list)
    for u in units:
        short = split_prefix(u["province_name"])[1]
        pnode = node("place:" + fold(u["province"]), "tinh", short, type=u["province_type"], full_name=u["province_name"])
        district = u["id"] == u["district"]
        node(u["id"], "huyen" if district else "xa", split_prefix(u["label"])[1], type=u["unit_type"],
             full_name=u["label"], code=u["id"].split(":", 1)[1], province=u["province"])
        edge(u["id"], "PART_OF", u["parent"], "admin_list", EVIDENCE)
        (districts[pnode] if district else communes[u["district"]]).append(u)
    if regions:
        admin_tree.link_regions(nodes, edges, node)

    for r in rows:
        enode = node("entity:" + r["entity_id"], "entity", r["entity_name"])
        unmatched, found_d, found_c, provinces = [], [], [], []
        for name in _parts(r["tinh_thanh"]):
            # "phố Hà Nội" reads as a street, so the type word goes first
            place = find_places(re.sub(r"^(?:Thành phố|Tỉnh)\s+(?!Hồ Chí Minh)", "", name))
            pnode = "place:" + fold(place[-1][0]) if place else ""
            provinces.append(pnode) if pnode in nodes else unmatched.append(name)
        for name in _parts(r["huyen_quan"]):
            hits = [u for u in (match(districts[p], name, any_type=True) for p in provinces) if u]
            found_d.append(hits[0]) if len(hits) == 1 else unmatched.append(name)
        for raw in _parts(r["xa_phuong"]):
            name = re.sub(r"\s*\([^)]*\)$", "", raw)
            hit = match([c for d in found_d for c in communes[d["id"]]], name)
            found_c.append(hit) if hit else unmatched.append(raw)
        used_d = {c["district"] for c in found_c}
        targets = [u["id"] for u in found_c] + [d["id"] for d in found_d if d["id"] not in used_d]
        used_p = {fold(u["province"]) for u in found_c + found_d}
        targets += [p for p in provinces if p.split(":", 1)[1] not in used_p]
        text = ", ".join(x for x in (r.get("so_nha_duong"), r["xa_phuong"], r["huyen_quan"], r["tinh_thanh"]) if x)
        for dst in dict.fromkeys(targets):
            extra = {"street": r["so_nha_duong"]} if r.get("so_nha_duong") else {}
            edge(enode, "LOCATED_IN", dst, "address_csv", text, **extra)
        if unmatched:
            nodes[enode]["unmatched"] = unmatched
            stats["entities_with_unmatched"] += 1
        level = "xa" if found_c else "huyen" if found_d else "tinh" if provinces else "khong_co"
        stats["entity_" + level] += 1
    return nodes, edges, dict(stats)


def inbox() -> dict[str, dict]:
    """Answers given on /admin, per queue; {} when the database cannot be reached."""
    try:
        from .. import review
        return {q: review.answers(q) for q in QUEUES}
    except Exception as exc:  # noqa: BLE001 - the graph is still built from the files
        print(f"review inbox unavailable: {exc}", file=sys.stderr)
        return {}


def group_a_answers(inbox_: dict, chains: dict) -> dict:
    """The answers file plus /admin answers (the file wins) and the parish chains."""
    path = group_a.ANSWERS
    out = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    religion, parts, same = out.setdefault("religion", {}), out.setdefault("part_of", {}), out.setdefault("same_place", [])
    for eid, a in inbox_.get("ton_giao", {}).items():
        value = a["payload"].get("goi_y", "") if a["answer"] == "dong_y" else a["answer"]
        if value and value != "bo":
            religion.setdefault(eid, [value, ""])
    for eid, a in inbox_.get("hang_muc_con", {}).items():
        choices = a["payload"].get("ung_vien_id", {})
        name = a["payload"].get("goi_y", "") if a["answer"] == "dong_y" else a["answer"]
        if name in choices:
            parts.setdefault(eid, choices[name])
    same += [key.split(",") for key, a in inbox_.get("trung_noi", {}).items() if a["answer"] == "yes"]
    out.setdefault("church", chains)
    return out


def group_a_questions(review_: dict, answered: dict) -> dict[str, dict]:
    done = {",".join(sorted(k.split(","))) for k in answered.get("trung_noi", {})}
    same = {",".join(sorted(m["id"] for m in g["members"])): {"dia_diem": g["unit"], "ban_ghi": [m["name"] for m in g["members"]]}
            for g in review_["same_place"]}
    return {
        "ton_giao": {x["id"]: {"dia_diem": x["name"], "goi_y": x["guess"]} for x in review_["religion"]},
        "hang_muc_con": {x["id"]: {"dia_diem": x["name"], "goi_y": (x["candidates"] or [{"name": ""}])[0]["name"],
                                   "ung_vien": [c["name"] for c in x["candidates"]],
                                   "ung_vien_id": {c["name"]: c["id"] for c in x["candidates"]}}
                         for x in review_["part_of"]},
        "trung_noi": {k: v for k, v in same.items() if k not in done},
    }


def add_shortcuts(nodes: dict, edges: list[dict]) -> int:
    """entity -LOCATED_IN-> every unit above its own: huyện, tỉnh, vùng, miền (via_chain=True), so "in X" is
    1 hop and "same X as Y" 2 hops at any level, inside the 2-hop default (user, 27/11). The xã -> huyện ->
    tỉnh -> vùng -> miền chain stays for display."""
    up = {e["src"]: e["dst"] for e in edges if e["predicate"] == "PART_OF" and nodes.get(e["src"], {}).get("kind") in ("xa", "huyen", "tinh", "region")}
    have = {(e["src"], e["dst"]) for e in edges if e["predicate"] == "LOCATED_IN"}
    added = []
    for e in edges:
        if e["predicate"] != "LOCATED_IN" or not e["src"].startswith("entity:") or e.get("via_chain"):
            continue
        unit = e["dst"]
        while unit in up:
            unit = up[unit]
            if (e["src"], unit) not in have:
                have.add((e["src"], unit))
                added.append({"src": e["src"], "predicate": "LOCATED_IN", "dst": unit, "tenant_id": config.DEFAULT_TENANT,
                              "evidence_source": "admin_chain", "evidence_text": e["evidence_text"], "via_chain": True})
    edges.extend(added)
    return len(added)


def same_place_records() -> dict[str, list[str]]:
    """entity -> the other records of the same place (db/attributes/entities.jsonl, groups a rule or
    a person decided)."""
    path = config.DATA / "attributes" / "entities.jsonl"
    if not path.exists():
        return {}
    groups = collections.defaultdict(list)
    for line in path.open(encoding="utf-8"):
        a = json.loads(line)
        if a.get("place_confidence") in ("same", "confirmed"):
            groups[a["place_id"]].append(a["entity_id"])
    return {e: [o for o in g if o != e] for g in groups.values() if len(g) > 1 for e in g}


def flow_religion(nodes, edges, entities, ids, evidence, answered) -> tuple[dict, dict, dict]:
    """Group A: religion, parish -> diocese, "Nhà thờ ABC", worship, years and builder."""
    from . import enrich
    chains = group_a.church_answers(group_a.PARISHES)
    found, asked_parish = enrich.parishes(entities, chains, evidence, answered.get("giao_xu", {}))
    stats, review_ = group_a.add(nodes, edges, {e: v[1] for e, v in entities.items()},
                                 answers=group_a_answers(answered, {**found, **chains}))
    facts, asked = enrich.add_facts(nodes, edges, ids, evidence, enrich.wikidata_years(ids), answered)
    return ({"nhom_a": stats, "facts": facts},
            {"giao_xu": asked_parish, **group_a_questions(review_, answered), **asked}, review_)


# (does a leaf_label belong to the group, its attribute flow). A new group adds one line here.
def flow_memorial(*args) -> tuple[dict, dict, dict]:
    """Group B: complexes, events, eras, people and collectives, years, builder and sculptor."""
    from . import group_b
    return group_b.flow(*args)


def is_memorial(leaf: str) -> bool:
    from . import group_b
    return group_b.member(leaf)


FLOWS = ((group_a.label_info, flow_religion), (is_memorial, flow_memorial))
