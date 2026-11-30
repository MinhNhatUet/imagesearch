"""Last steps of the graph build (user, 2026-11-25):

  merge_orgs   "Vingroup" and "tập đoàn Vingroup" are one organisation: org nodes whose names are equal
               once generic prefixes ("tập đoàn", "công ty cổ phần", "TTTM", "khu đô thị" ...) are dropped
               become one node (the label of the best-connected one). Only equality is merged, never
               "contains", so "Vinhomes Golden River" stays apart from "Vinhomes".
  org_parents  db/attributes/manual/org_parent.json {"vinhomes": "vingroup"}: child -PART_OF-> parent,
               evidence "user" ("Vinhomes là con của Vingroup").
  prune        nodes with no entity behind them go: a node stays only when an entity (or an image) reaches it
               by following edges outward; a group's LISTS edges do not count (they list items no entity has).
"""
from __future__ import annotations

import collections
import json
import re

from .. import config
from ..search.entities import fold

PARENTS = config.DATA / "attributes" / "manual" / "org_parent.json"
PREFIX = re.compile(r"^(?:(?:tap doan|tong cong ty|cong ty (?:co phan|cp|tnhh(?: mtv| mot thanh vien)?|trach nhiem huu han)|cong ty|"
                    r"tttm|trung tam thuong mai|khu do thi|cong vien|thuong hieu|nhan hang)\s+)+")


def org_key(label: str) -> str:
    return PREFIX.sub("", fold(label)).strip()


def merge_orgs(nodes: dict, edges: list[dict]) -> dict:
    degree = collections.Counter()
    for e in edges:
        degree[e["src"]] += 1
        degree[e["dst"]] += 1
    groups = collections.defaultdict(list)
    for nid, n in nodes.items():
        if n["kind"] == "org":
            key = org_key(n["label"])
            if key:
                groups[key].append(nid)
    remap = {}
    for key, ids in groups.items():
        if len(ids) > 1:
            best = max(ids, key=lambda i: (degree[i], -len(nodes[i]["label"])))
            for i in ids:
                if i != best:
                    remap[i] = best
    for e in edges:
        e["src"], e["dst"] = remap.get(e["src"], e["src"]), remap.get(e["dst"], e["dst"])
    for i in remap:
        del nodes[i]
    seen, keep = set(), []
    for e in edges:
        k = (e["src"], e["predicate"], e["dst"])
        if e["src"] != e["dst"] and k not in seen:
            seen.add(k)
            keep.append(e)
    edges[:] = keep
    return {"orgs_merged": len(remap)}


def org_parents(nodes: dict, edges: list[dict]) -> int:
    if not PARENTS.exists():
        return 0
    added = 0
    for child, parent in json.loads(PARENTS.read_text(encoding="utf-8")).items():
        c = next((i for i, n in nodes.items() if n["kind"] == "org" and org_key(n["label"]) == fold(child)), None)
        p = next((i for i, n in nodes.items() if n["kind"] == "org" and org_key(n["label"]) == fold(parent)), None)
        if c and p and c != p:
            edges.append({"src": c, "predicate": "PART_OF", "dst": p, "tenant_id": config.DEFAULT_TENANT,
                          "evidence_source": "user", "evidence_text": f"{nodes[c]['label']} thuộc {nodes[p]['label']}"})
            added += 1
    return added


def prune(nodes: dict, edges: list[dict]) -> dict:
    out = collections.defaultdict(list)
    for e in edges:
        if e["predicate"] != "LISTS":
            out[e["src"]].append(e["dst"])
    keep = {n for n, v in nodes.items() if v["kind"] in ("entity", "image")}
    todo = list(keep)
    while todo:
        for dst in out.get(todo.pop(), ()):
            if dst in nodes and dst not in keep:
                keep.add(dst)
                todo.append(dst)
    dropped = collections.Counter(v["kind"] for n, v in nodes.items() if n not in keep)
    for n in [n for n in nodes if n not in keep]:
        del nodes[n]
    edges[:] = [e for e in edges if e["src"] in nodes and e["dst"] in nodes]
    return {"pruned": dict(dropped)}


GROUPS = config.DATA / "attributes" / "manual" / "entity_groups.json"


def entity_groups(nodes: dict, edges: list[dict]) -> dict:
    """Named groups of entities the user made (manual/entity_groups.json, "Hồ Tây (Hà Nội)", "Hệ thống
    Logistics Tân Cảng Sài Gòn (SNP)"): a "cluster" node with the group's name, entity -PART_OF-> group, and
    group -PART_OF-> the smallest unit all its members share (their xã, else huyện, else the province).
    Members keep their own edges to their units: an entity may lie in two."""
    if not GROUPS.exists():
        return {}
    parent = {e["src"]: e["dst"] for e in edges if e["predicate"] == "PART_OF" and e["src"].startswith("admin:")}
    made = linked = 0
    for name, g in json.loads(GROUPS.read_text(encoding="utf-8")).items():
        ents = ["entity:" + m for m in g["members"] if "entity:" + m in nodes]
        if len(ents) < 2:
            continue
        gid = "cluster:" + fold(name)
        nodes[gid] = {"id": gid, "kind": "cluster", "label": name, "tenant_id": config.DEFAULT_TENANT, "level": "cluster"}
        made += 1
        chains = []
        for e in ents:
            units = [x["dst"] for x in edges if x["src"] == e and x["predicate"] == "LOCATED_IN"
                     and x["dst"].startswith("admin:") and nodes.get(x["dst"], {}).get("level") in ("district", "commune")
                     and (x["evidence_source"] != "article" or x.get("confident"))]
            for u in units:
                chain, cur = [u], u
                while cur in parent:
                    cur = parent[cur]
                    chain.append(cur)
                chains.append(chain)
            if not units:
                chains.append([x["dst"] for x in edges if x["src"] == e and x["predicate"] == "LOCATED_IN" and x["dst"].startswith("place:")][:1])
        common = None
        if chains and all(chains):
            shared = set(chains[0]).intersection(*map(set, chains[1:]))
            common = next((n for n in chains[0] if n in shared), None)
        if common is None:  # members in different places: the province they have in common
            provs = [{n for n in c if n.startswith("place:")} for c in chains if c]
            common = next(iter(set.intersection(*provs)), None) if provs and all(provs) else None
        if common:
            edges.append({"src": gid, "predicate": "PART_OF", "dst": common, "tenant_id": config.DEFAULT_TENANT,
                          "evidence_source": "user", "evidence_text": name})
            linked += 1
        for e in ents:
            edges.append({"src": e, "predicate": "PART_OF", "dst": gid, "tenant_id": config.DEFAULT_TENANT,
                          "evidence_source": "user", "evidence_text": name})
    return {"entity_groups": made, "entity_groups_placed": linked}


CLUSTER_ANSWERS = config.DATA / "attributes" / "manual" / "place_cluster_answers.json"


def place_clusters(nodes: dict, edges: list[dict]) -> dict:
    """The user's answers on the same-place groups (manual/place_cluster_answers.json, 2026-11-25):
      name   the group's proper name (was the most common record name)
      split  one group was really several places: its records go to the part whose words they contain most
      big    the big cluster ("Hệ thống AEON Mall", "Khu đô thị Phú Mỹ Hưng") the group belongs to:
             group -PART_OF-> cluster node of that name."""
    if not CLUSTER_ANSWERS.exists():
        return {}
    answers = json.loads(CLUSTER_ANSWERS.read_text(encoding="utf-8"))
    stats = collections.Counter()
    for ma, a in answers.items():
        gid = "same_place:" + ma
        if gid not in nodes:
            continue
        members = [e for e in edges if e["predicate"] == "SAME_PLACE" and e["dst"] == gid]
        if "name" in a:
            nodes[gid]["label"] = a["name"]
            stats["renamed"] += 1
        targets = [gid]
        if "split" in a and len(a["split"]) > 1:
            parts = a["split"]
            ids = []
            for i, part in enumerate(parts):
                pid = f"same_place:{ma}|{fold(part)}"
                nodes[pid] = {"id": pid, "kind": "place_group", "label": part, "tenant_id": config.DEFAULT_TENANT}
                ids.append(pid)
            for e in members:
                words = set(fold(nodes[e["src"]]["label"]).split())
                score = [len(set(fold(p).split()) & words) / max(1, len(fold(p).split())) for p in parts]
                best = max(range(len(parts)), key=lambda i: score[i])
                if score[best] > 0:
                    e["dst"] = ids[best]
                else:
                    e["dst"] = None  # matches none of the parts: leaves the group
            edges[:] = [e for e in edges if e["dst"] is not None]
            del nodes[gid]
            targets = [i for i in ids if any(e["dst"] == i for e in edges)]
            stats["split"] += 1
        if "big" in a:
            bid = "cluster:" + fold(a["big"])
            if bid not in nodes:
                nodes[bid] = {"id": bid, "kind": "cluster", "label": a["big"], "tenant_id": config.DEFAULT_TENANT, "level": "cluster"}
            for t in targets:
                edges.append({"src": t, "predicate": "PART_OF", "dst": bid, "tenant_id": config.DEFAULT_TENANT,
                              "evidence_source": "user", "evidence_text": a["big"]})
                stats["in_big_cluster"] += 1
    return {"place_cluster_" + k: v for k, v in stats.items()}
