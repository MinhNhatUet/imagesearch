"""Graph edits made by an admin on /admin (user, 27/11: "admin có quyền sửa xóa node xem node").

The graph is rebuilt from its sources every pipeline run, so an edit is kept in
db/attributes/manual/graph_edits.json and applied at the end of every build (graph.admin_graph);
it is also applied to the running Neo4j copy at once. Format:
  {"nodes": {node_id: {"deleted": true} | {"set": {prop: value}} | {"created": {kind, label, ...}}},
   "edges": {"src|PREDICATE|dst": {"deleted": true} | {"added": true}}}
"""
from __future__ import annotations

import json
import os
import re
import threading
import uuid

from .. import config

PATH = config.DATA / "attributes" / "manual" / "graph_edits.json"
FIXED = {"id", "kind", "tenant_id"}  # never edited
PROP = re.compile(r"^[a-z_][a-z0-9_]{0,39}$")
PREDICATE = re.compile(r"^[A-Z][A-Z_]{1,39}$")
_lock = threading.Lock()


def load() -> dict:
    data = json.loads(PATH.read_text(encoding="utf-8")) if PATH.exists() else {}
    return {"nodes": data.get("nodes", {}), "edges": data.get("edges", {})}


def _save(data: dict) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, PATH)


def clean_props(props: dict) -> dict:
    """Only simple, named, editable properties; raises ValueError otherwise."""
    out = {}
    for k, v in props.items():
        if k in FIXED or not PROP.match(k):
            raise ValueError(f"thuộc tính không sửa được: {k}")
        if v is not None and not isinstance(v, (str, int, float, bool)):
            raise ValueError(f"giá trị không hợp lệ: {k}")
        if isinstance(v, str) and len(v) > 500:
            raise ValueError(f"giá trị quá dài: {k}")
        out[k] = v
    if "label" in out and not str(out["label"] or "").strip():
        raise ValueError("label không được trống")
    return out


def set_node(node_id: str, props: dict) -> dict:
    props = clean_props(props)
    with _lock:
        data = load()
        entry = data["nodes"].setdefault(node_id, {})
        entry.pop("deleted", None)
        entry.setdefault("set", {}).update(props)
        _save(data)
    return props


def delete_node(node_id: str) -> None:
    with _lock:
        data = load()
        data["nodes"][node_id] = {"deleted": True}
        _save(data)


def create_node(kind: str, label: str) -> dict:
    """A node made by hand; its id starts with "admin_edit:" so it never clashes with a built one."""
    if not PROP.match(kind):
        raise ValueError("loại node không hợp lệ")
    props = clean_props({"label": label})
    node = {"id": f"admin_edit:{kind}:{uuid.uuid4().hex[:10]}", "kind": kind, "label": props["label"],
            "tenant_id": config.DEFAULT_TENANT}
    with _lock:
        data = load()
        data["nodes"][node["id"]] = {"created": node}
        _save(data)
    return node


def add_edge(src: str, predicate: str, dst: str) -> None:
    if not PREDICATE.match(predicate):
        raise ValueError("tên quan hệ chỉ gồm chữ in hoa và _")
    with _lock:
        data = load()
        data["edges"][f"{src}|{predicate}|{dst}"] = {"added": True}
        _save(data)


def delete_edge(src: str, predicate: str, dst: str) -> None:
    with _lock:
        data = load()
        data["edges"][f"{src}|{predicate}|{dst}"] = {"deleted": True}
        _save(data)


def apply(nodes: dict, edges: list[dict], data: dict | None = None) -> dict:
    """Apply the saved edits to a built graph (in place). A None value removes a property."""
    data = load() if data is None else data
    for nid, e in data["nodes"].items():
        if e.get("created"):
            nodes.setdefault(nid, dict(e["created"]))
    gone = {n for n, e in data["nodes"].items() if e.get("deleted") and n in nodes}
    for nid in gone:
        del nodes[nid]
    changed = 0
    for nid, e in data["nodes"].items():
        if nid in nodes and e.get("set"):
            for k, v in e["set"].items():
                if v is None:
                    nodes[nid].pop(k, None)
                else:
                    nodes[nid][k] = v
            changed += 1
    dead = {k for k, e in data["edges"].items() if e.get("deleted")}
    have = {f"{e['src']}|{e['predicate']}|{e['dst']}" for e in edges}
    for key, e in data["edges"].items():
        # node ids may hold "|": split on the predicate, the only all-caps part
        m = re.match(r"^(.*)\|([A-Z][A-Z_]+)\|(.*)$", key)
        src, pred, dst = m.groups() if m else ("", "", "")
        if e.get("added") and key not in have and src in nodes and dst in nodes:
            edges.append({"src": src, "predicate": pred, "dst": dst, "tenant_id": config.DEFAULT_TENANT,
                          "evidence_source": "admin", "evidence_text": "thêm trên /admin"})
            have.add(key)
    before = len(edges)
    edges[:] = [e for e in edges if e["src"] in nodes and e["dst"] in nodes
                and f"{e['src']}|{e['predicate']}|{e['dst']}" not in dead]
    return {"nodes_deleted": len(gone), "nodes_changed": changed, "edges_removed": before - len(edges)}
