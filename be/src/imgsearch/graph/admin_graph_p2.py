"""Part 2 of admin_graph.py (split under 300 lines, 30/11); import from admin_graph, not from here."""
from __future__ import annotations

from . import admin_tree
from .. import config
from .. import records
from .build import GRAPH_DIR
from .build import find_places
import collections
import csv
import json
import shutil
import sys
from .admin_graph_p1 import ADDRESSES, ASK, FLOWS, REVIEW, SOURCE, UNSURE, add_shortcuts, build, inbox, same_place_records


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
