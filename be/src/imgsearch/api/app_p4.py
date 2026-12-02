"""Part 4 of app.py (split under 300 lines, 30/11); import from app, not from here."""
from __future__ import annotations

from .. import auth
from .. import db
from .. import takedown
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Path as Path_
from fastapi import Query
from fastapi import Request
from pydantic import BaseModel
from pydantic import Field
from .app_p1 import _ip, app, require_admin, state
from .app_p3 import _graph_session, _node_out


@app.get("/api/admin/graph/search")
def admin_graph_search(q: str = Query("", max_length=100), kind: str = Query("", max_length=40),
                       skip: int = Query(0, ge=0, le=100_000), _user: dict = Depends(require_admin)) -> dict:
    """Name search, or with only `kind` a browsable list of that kind, most connected first (pages of 50)."""
    q = q.strip()
    if not q and not kind:
        raise HTTPException(400, "nhập tên hoặc chọn loại node")
    order = "size(n.label), n.label" if q else "degree DESC, n.label"  # fixed strings, not user input
    with _graph_session() as s:
        rows = s.run("MATCH (n:Node) WHERE ($q = '' OR toLower(n.label) CONTAINS toLower($q)) AND ($kind = '' OR n.kind = $kind) "
                     "WITH n, size([(n)--(m) WHERE coalesce(m.kind, '') <> 'image' | 1]) AS degree "
                     f"RETURN n, degree ORDER BY {order} SKIP $skip LIMIT 50", q=q, kind=kind, skip=skip).values()
    return {"items": [{**_node_out(r[0]), "degree": r[1]} for r in rows]}


@app.get("/api/admin/graph/node")
def admin_graph_node(id: str = Query(min_length=1, max_length=300), _user: dict = Depends(require_admin)) -> dict:
    with _graph_session() as s:
        node = s.run("MATCH (n:Node {id: $id}) RETURN n", id=id).single()
        if node is None:
            raise HTTPException(404, "không có node này")
        rels = s.run("MATCH (n:Node {id: $id})-[r]-(m:Node) WHERE coalesce(r.via_chain, false) = false AND coalesce(m.kind, '') <> 'image' RETURN type(r) AS p, startNode(r) = n AS out, "
                     "m.id AS id, m.label AS label, m.kind AS kind, r.evidence_source AS src, r.evidence_text AS ev "
                     "LIMIT 300", id=id).data()
    return {"node": _node_out(node[0]), "edges": rels}


@app.get("/api/admin/graph/neighborhood")
# Image nodes (DEPICTS) are left out of the admin node view: hundreds of hash ids per entity (user 28/11)
def admin_graph_neighborhood(id: str = Query(min_length=1, max_length=300), depth: int = Query(2, ge=1, le=3),
                             per_node: int = Query(40, ge=1, le=200), _user: dict = Depends(require_admin)) -> dict:
    """Every node within `depth` hops (at most `per_node` relations followed per node, 600 nodes in all)."""
    nodes, links, frontier = {}, {}, [id]
    with _graph_session() as s:
        start = s.run("MATCH (n:Node {id: $id}) RETURN n.id AS id, n.label AS label, n.kind AS kind", id=id).single()
        if start is None:
            raise HTTPException(404, "không có node này")
        nodes[id] = dict(start)
        for _ in range(depth):
            rows = s.run("UNWIND $ids AS i MATCH (n:Node {id: i}) CALL { WITH n MATCH (n)-[r]-(m:Node) "
                         "WHERE coalesce(r.via_chain, false) = false AND coalesce(m.kind, '') <> 'image' RETURN r, m LIMIT $per } RETURN n.id AS n, type(r) AS p, startNode(r) = n AS out, "
                         "m.id AS id, m.label AS label, m.kind AS kind", ids=frontier, per=per_node).data()
            frontier = []
            for r in rows:
                if r["id"] not in nodes:
                    if len(nodes) >= 600:
                        continue
                    nodes[r["id"]] = {"id": r["id"], "label": r["label"], "kind": r["kind"]}
                    frontier.append(r["id"])
                src, dst = (r["n"], r["id"]) if r["out"] else (r["id"], r["n"])
                links[(src, r["p"], dst)] = {"source": src, "target": dst, "p": r["p"]}
            if not frontier:
                break
    return {"nodes": list(nodes.values()), "links": list(links.values()), "truncated": len(nodes) >= 600}


class NodeEdit(BaseModel):
    props: dict = Field(default_factory=dict)


@app.patch("/api/admin/graph/node")
def admin_graph_edit(body: NodeEdit, request: Request, id: str = Query(min_length=1, max_length=300),
                     user: dict = Depends(require_admin)) -> dict:
    from ..graph import edits
    try:
        props = edits.clean_props(body.props)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    with _graph_session() as s:
        if s.run("MATCH (n:Node {id: $id}) RETURN n.id", id=id).single() is None:
            raise HTTPException(404, "không có node này")
        s.run("MATCH (n:Node {id: $id}) SET n += $props", id=id, props=props).consume()
    edits.set_node(id, props)
    db.audit(user["username"], "graph.edit", {"id": id, "props": props}, _ip(request))
    return {"ok": True}


@app.delete("/api/admin/graph/node")
def admin_graph_delete(request: Request, id: str = Query(min_length=1, max_length=300),
                       user: dict = Depends(require_admin)) -> dict:
    from ..graph import edits
    with _graph_session() as s:
        if s.run("MATCH (n:Node {id: $id}) DETACH DELETE n RETURN count(*) AS c", id=id).single()["c"] == 0:
            raise HTTPException(404, "không có node này")
    edits.delete_node(id)
    db.audit(user["username"], "graph.delete_node", {"id": id}, _ip(request))
    return {"ok": True}


class EdgeRef(BaseModel):
    src: str = Field(min_length=1, max_length=300)
    predicate: str = Field(pattern=r"^[A-Z][A-Z_]{1,39}$")
    dst: str = Field(min_length=1, max_length=300)


class NodeNew(BaseModel):
    kind: str = Field(pattern=r"^[a-z_][a-z0-9_]{0,39}$")
    label: str = Field(min_length=1, max_length=300)


@app.post("/api/admin/graph/node")
def admin_graph_create(body: NodeNew, request: Request, user: dict = Depends(require_admin)) -> dict:
    from ..graph import edits
    from ..graph.neo4j_load import kind_label
    try:
        node = edits.create_node(body.kind, body.label)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    with _graph_session() as s:
        s.run(f"CREATE (n:Node:{kind_label(node['kind'])}) SET n = $props", props=node).consume()
    db.audit(user["username"], "graph.create_node", node, _ip(request))
    return {"node": node}


@app.post("/api/admin/graph/edge")
def admin_graph_add_edge(body: EdgeRef, request: Request, user: dict = Depends(require_admin)) -> dict:
    from ..graph import edits
    with _graph_session() as s:
        found = s.run(f"MATCH (a:Node {{id: $src}}), (b:Node {{id: $dst}}) MERGE (a)-[r:{body.predicate}]->(b) "
                      "SET r.evidence_source = 'admin', r.evidence_text = 'thêm trên /admin', r.tenant_id = 'default' "
                      "RETURN count(r) AS c", src=body.src, dst=body.dst).single()["c"]
    if not found:
        raise HTTPException(404, "không có node đầu hoặc cuối")
    edits.add_edge(body.src, body.predicate, body.dst)
    db.audit(user["username"], "graph.add_edge", body.model_dump(), _ip(request))
    return {"ok": True}


@app.post("/api/admin/graph/edge/delete")
def admin_graph_delete_edge(body: EdgeRef, request: Request, user: dict = Depends(require_admin)) -> dict:
    from ..graph import edits
    with _graph_session() as s:
        s.run(f"MATCH (a:Node {{id: $src}})-[r:{body.predicate}]->(b:Node {{id: $dst}}) DELETE r",
              src=body.src, dst=body.dst).consume()
    edits.delete_edge(body.src, body.predicate, body.dst)
    db.audit(user["username"], "graph.delete_edge", body.model_dump(), _ip(request))
    return {"ok": True}


class Takedown(BaseModel):
    reason: str = Field("", max_length=500)


@app.get("/api/admin/hidden")
def admin_hidden(_user: dict = Depends(require_admin)) -> dict:
    """Images taken down by an admin (imgsearch.takedown), newest first."""
    urls = state.get("urls", {})
    return {"items": [{**r, "image_url": urls.get(r["image_id"])} for r in takedown.list_hidden()]}


@app.post("/api/admin/images/{image_id}/hide")
def admin_hide_image(body: Takedown, request: Request, image_id: str = Path_(pattern=r"^[0-9a-f]{40}$"),
                     user: dict = Depends(require_admin)) -> dict:
    """Take an image down: it leaves every search at once. Nothing is deleted; restore undoes it."""
    if image_id not in state.get("urls", {}):
        raise HTTPException(404, "không có ảnh này")
    takedown.hide(image_id, body.reason.strip(), user["username"], _ip(request))
    state["hidden"] = state.get("hidden", set()) | {image_id}
    state["service"].set_hidden(state["hidden"])
    return {"ok": True, "hidden": len(state["hidden"])}


@app.delete("/api/admin/images/{image_id}/hide")
def admin_unhide_image(request: Request, image_id: str = Path_(pattern=r"^[0-9a-f]{40}$"),
                       user: dict = Depends(require_admin)) -> dict:
    if not takedown.unhide(image_id, user["username"], _ip(request)):
        raise HTTPException(404, "ảnh này không bị gỡ")
    state["hidden"] = state.get("hidden", set()) - {image_id}
    state["service"].set_hidden(state["hidden"])
    return {"ok": True, "hidden": len(state["hidden"])}


class NewUser(BaseModel):
    username: str = Field(pattern=r"^[a-z0-9_.-]{3,40}$")
    password: str = Field(max_length=200)
    role: str = Field(pattern=r"^(user|admin)$")


class UserChange(BaseModel):
    role: str | None = Field(None, pattern=r"^(user|admin)$")
    disabled: bool | None = None
    password: str | None = Field(None, max_length=200)


@app.get("/api/admin/users")
def admin_users(_user: dict = Depends(require_admin)) -> dict:
    return {"users": auth.list_users()}


@app.post("/api/admin/users")
def admin_create_user(body: NewUser, request: Request, user: dict = Depends(require_admin)) -> dict:
    try:
        auth.create_user(body.username, body.password, body.role, user["username"], _ip(request))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - duplicate name
        raise HTTPException(409, "tên đăng nhập đã có") from exc
    return {"ok": True}


@app.delete("/api/admin/users/{username}")
def admin_delete_user(username: str, request: Request, user: dict = Depends(require_admin)) -> dict:
    try:
        auth.delete_user(username, user["username"], _ip(request))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(404, "không có tài khoản này") from exc
    return {"ok": True}
