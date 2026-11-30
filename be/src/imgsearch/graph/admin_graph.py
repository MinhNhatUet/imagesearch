"""Core graph: the pre-merger administrative tree with every entity hung on its node (user, 2026-11-27).

Nodes tinh / huyen / xa carry the short name as label plus the list's own "type" ("Nam Định" Tỉnh
and "Nam Định" Thành phố stay apart); edges are
xã -PART_OF-> huyện -PART_OF-> tỉnh. Search still expects the node kinds admin / place: adapt it
before enabling the graph.

Units: db/external/admin_units/dvhcvn_20240501.json (github.com/daohoangson/dvhcvn, 63 provinces,
before the 2023-2025 commune merges). Addresses: entity_dia_chi_day_du.csv at the project root.
An entity hangs on its smallest matched unit (xã, else huyện, else tỉnh). A name the list does not
have is kept in the node's "unmatched" and the entity goes one level up; nothing is guessed.

Attributes (graph.enrich) and group A (graph.group_a) are added on top; what is unclear becomes a
question on /admin. Output: db/graph/{nodes,edges}.jsonl and stats.json (previous in graph.prev).
Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.graph.admin_graph [--units-only] [--images] [--dry-run]
Default: units, vùng / miền and entities. --units-only: the official list alone (tỉnh, huyện, xã).
--images adds image -DEPICTS-> entity.
"""
from __future__ import annotations

import collections
import csv
import json
import re
import shutil
import sys

from .. import config, records
from ..search.entities import fold, norm
from . import admin_tree, group_a
from .build import GRAPH_DIR, find_places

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


def main() -> int:
    args = sys.argv[1:]
    units_only = "--units-only" in args
    admin_tree.SOURCE = SOURCE
    units = admin_tree.load(lambda n: (find_places(n) or [(None,)])[-1][0])
    if not units:
        raise SystemExit(f"no admin list: {SOURCE}")
    images = [] if units_only else records.load_images()
    entities = {l["entity_id"]: (l["entity_name"], l["leaf_label"]) for im in images for l in im["links"]}
    rows = []
    if not units_only:
        with ADDRESSES.open(encoding="utf-8-sig", newline="") as fh:
            rows = [r for r in csv.DictReader(fh) if r["entity_id"] in entities]
        listed = {r["entity_id"] for r in rows}  # a new entity the file does not list yet still gets a node
        rows += [{"entity_id": e, "entity_name": entities[e][0], "so_nha_duong": "", "xa_phuong": "", "huyen_quan": "",
                  "tinh_thanh": ""} for e in sorted(set(entities) - listed)]
    nodes, edges, stats = build(units, rows, regions=not units_only)  # vùng and miền are part of the address
    questions = {}
    if not units_only:
        from . import enrich
        answered = inbox()
        # 1. address: one flow for every entity
        unplaced = {r["entity_id"] for r in rows if not r["xa_phuong"]}
        flows = [(flow, {e for e, (_, leaf) in entities.items() if member(leaf)}) for member, flow in FLOWS]
        evidence = enrich.evidence_by_entity(unplaced.union(*(ids for _, ids in flows)))
        from . import address_file
        stats["address"], questions["dia_chi"] = enrich.add_addresses(nodes, edges, enrich.Index(units), evidence,
                                                                      answered.get("dia_chi", {}), address_file.load(),
                                                                      same_place_records())
        # 2. attributes: each group has its own flow, run after the addresses it may rely on
        for flow, ids in flows:
            got, asked, review_ = flow(nodes, edges, entities, ids, evidence, answered)
            stats.update(got)
            for queue, items in asked.items():  # groups share queues (years, builder)
                questions.setdefault(queue, {}).update(items)
        REVIEW.parent.mkdir(parents=True, exist_ok=True)
        REVIEW.write_text(json.dumps(review_, ensure_ascii=False, indent=1), encoding="utf-8")
    for image in images if "--images" in args else []:
        iid = "image:" + image["image_id"]
        for eid in sorted({l["entity_id"] for l in image["links"]}):
            nodes.setdefault(iid, {"id": iid, "kind": "image", "label": image["image_url"], "tenant_id": config.DEFAULT_TENANT})
            edges.append({"src": iid, "predicate": "DEPICTS", "dst": "entity:" + eid, "tenant_id": config.DEFAULT_TENANT,
                          "evidence_source": "approved_csv_row", "evidence_text": image["image_url"]})
    from . import edits
    stats["admin_edits"] = edits.apply(nodes, edges)
    stats["shortcuts"] = add_shortcuts(nodes, edges)  # what an admin changed on /admin survives rebuilds
    assert all(e["src"] in nodes and e["dst"] in nodes for e in edges)
    summary = {"nodes": dict(collections.Counter(n["kind"] for n in nodes.values())),
               "edges": dict(collections.Counter(e["predicate"] for e in edges)), **stats,
               "questions": {q: len(v) for q, v in questions.items()}}
    dry = "--dry-run" in args
    if not dry and not swap_in(nodes, edges, summary, check=not units_only):
        return 3
    # Only what changes the structure goes to /admin (user, 27/11: under 10 of 100 entities asked).
    # Unsure years, eras, events, people and sculptors stay out of the graph and are kept in a file.
    later = {q: v for q, v in questions.items() if q not in ASK}
    summary["not_asked"] = {q: len(v) for q, v in later.items()}
    if not dry:
        UNSURE.write_text(json.dumps(later, ensure_ascii=False, indent=1), encoding="utf-8")
    if not dry and questions:
        try:
            from .. import review
            for queue, items in questions.items():
                review.put(queue, items if queue in ASK else {})
        except Exception as exc:  # noqa: BLE001
            print(f"review questions not saved: {exc}", file=sys.stderr)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


def shrunk(old: int, new: int) -> bool:
    return new < old * 0.9


def swap_in(nodes: dict, edges: list[dict], summary: dict, check: bool = True) -> bool:
    """Write next to the graph, then swap (the previous one stays in graph.prev). A graph with over
    10% fewer edges is not swapped in until a person accepts it (gate "graph_drop")."""
    old_file = GRAPH_DIR / "edges.jsonl"
    if check and old_file.exists():
        with old_file.open(encoding="utf-8") as fh:
            old = sum(1 for _ in fh)
        if shrunk(old, len(edges)):
            from .. import review
            if review.answer("graph_drop") != "dong_y":
                review.gate("graph_drop", f"Số liên kết graph giảm từ {old} xuống {len(edges)}. dong_y = dùng bản mới, "
                                          "tu_choi = giữ bản cũ")
                print(f"graph NOT replaced: edges {old} -> {len(edges)}", file=sys.stderr)
                return False
            review.clear("graph_drop")
    fresh = GRAPH_DIR.with_name(GRAPH_DIR.name + ".new")
    shutil.rmtree(fresh, ignore_errors=True)
    fresh.mkdir(parents=True)
    for name, items in (("nodes", nodes.values()), ("edges", edges)):
        (fresh / f"{name}.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items),
                                             encoding="utf-8")
    (fresh / "stats.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    if GRAPH_DIR.exists():
        previous = GRAPH_DIR.with_name(GRAPH_DIR.name + ".prev")
        shutil.rmtree(previous, ignore_errors=True)
        GRAPH_DIR.rename(previous)
    fresh.rename(GRAPH_DIR)
    return True


if __name__ == "__main__":
    raise SystemExit(main())
