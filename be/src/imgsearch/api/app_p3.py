"""Part 3 of app.py (split under 300 lines, 30/11); import from app, not from here."""
from __future__ import annotations

from .. import config
from .. import db
from .. import review
from fastapi import Depends
from fastapi import File
from fastapi import HTTPException
from fastapi import Query
from fastapi import Request
from fastapi import Response
from fastapi import UploadFile
from pydantic import BaseModel
from pydantic import Field
import json
import time
from .app_p1 import _image_urls, _ip, app, require_admin, require_user, state
from .app_p2 import SavedImage


@app.post("/api/me/saved/delete")
def my_saved_delete(body: SavedImage, user: dict = Depends(require_user)) -> dict:
    with db.tx() as conn:
        conn.execute("DELETE FROM saved_images WHERE username = %s AND image_id = %s", (user["username"], body.image_id))
    return {"saved": False}


@app.post("/admin/reload")
def reload_metadata(request: Request, user: dict = Depends(require_admin)) -> dict:
    """Pick up new names, attributes, wiki pages and graph after offline/update.sh."""
    out = state["service"].reload_metadata()
    state["urls"] = _image_urls()
    from .. import serving, suggest
    state["suggest"] = suggest.build(serving.images())  # rebuilt now, so no keystroke waits for it
    state.pop("cards", None)
    db.audit(user["username"], "reload", {}, _ip(request))
    return out


@app.get("/api/admin/review")
def admin_review_summary(_user: dict = Depends(require_admin)) -> dict:
    counts = review.summary()
    return {"queues": [{"queue": q, "title": spec["title"], "choices": spec["choices"],
                        "free": bool(spec.get("free")), "text": bool(spec.get("text")), "pending": counts.get(q, 0)}
                       for q, spec in review.QUEUES.items()]}


@app.get("/api/admin/review/{queue}")
def admin_review_items(queue: str, offset: int = Query(0, ge=0), answered: bool = False,
                       _user: dict = Depends(require_admin)) -> dict:
    if queue not in review.QUEUES:
        raise HTTPException(404)
    if answered:
        return {"items": review.answered(queue, 100)}
    total, items = review.pending(queue, 50, offset)
    return {"total": total, "items": items}


@app.get("/api/admin/review/{queue}/export.csv")
def admin_review_export(queue: str, request: Request, user: dict = Depends(require_admin)) -> Response:
    """All items of a queue (open and answered) as CSV."""
    if queue not in review.QUEUES:
        raise HTTPException(404)
    rows = review.export_rows(queue)
    db.audit(user["username"], "review_export", {"queue": queue, "rows": len(rows)}, _ip(request))
    name = f"duyet_{queue}_{time.strftime('%Y%m%d-%H%M')}.csv"
    return Response(review.to_csv(queue, rows), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


MAX_CSV_UPLOAD = 100 * 1024 * 1024  # an export of both review files is about 60 MB


def _read_upload(file: UploadFile) -> bytes:
    data = file.file.read(MAX_CSV_UPLOAD + 1)
    if len(data) > MAX_CSV_UPLOAD:
        raise HTTPException(413, "file CSV quá lớn (tối đa 100 MB)")
    return data


@app.post("/api/admin/review/{queue}/import")
def admin_review_import(queue: str, request: Request, file: UploadFile = File(...), apply: bool = False,
                        user: dict = Depends(require_admin)) -> dict:
    """Upload an edited export: checked first (apply=false), recorded with apply=true when it has no error."""
    if queue not in review.QUEUES:
        raise HTTPException(404)
    out = review.import_csv(queue, _read_upload(file), user["username"], _ip(request), apply)
    if apply:
        db.audit(user["username"], "review_import", {"queue": queue, "applied": out["applied"]}, _ip(request))
    return out


class Answer(BaseModel):
    key: str = Field(min_length=1, max_length=500)
    answer: str = Field(max_length=200)


@app.post("/api/admin/review/{queue}")
def admin_review_answer(queue: str, body: Answer, request: Request, user: dict = Depends(require_admin)) -> dict:
    if queue not in review.QUEUES:
        raise HTTPException(404)
    try:
        return {"answer": review.set_answer(queue, body.key, body.answer, user["username"], _ip(request))}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(404, "no such item") from exc


def _last_sync() -> str | None:
    """Time of the last real sync run (images approved after it are not in search yet)."""
    from datetime import datetime
    path = config.DATA / "state" / "sync_history.jsonl"
    if not path.exists():
        return None
    for line in reversed(path.read_text(encoding="utf-8").splitlines()):
        run = json.loads(line)
        if not run.get("dry_run"):
            return datetime.strptime(run["run"], "%Y%m%d-%H%M%S").astimezone().isoformat()
    return None


_STATUS = "^(pending|yes|no|all)$"


@app.get("/api/admin/images/stats")
def admin_images_stats(_user: dict = Depends(require_admin)) -> dict:
    from .. import image_review
    return image_review.stats(_last_sync())


@app.get("/api/admin/images/entities")
def admin_images_entities(status: str = Query("pending", pattern=_STATUS), q: str = Query("", max_length=100),
                          batch: int | None = Query(None, ge=1), offset: int = Query(0, ge=0, le=1_000_000),
                          _user: dict = Depends(require_admin)) -> dict:
    from .. import image_review
    return {"items": image_review.entities(status, q, batch, offset)}


@app.get("/api/admin/images/entity")
def admin_images_entity(id: str = Query(min_length=1, max_length=100), status: str = Query("all", pattern=_STATUS),
                        batch: int | None = Query(None, ge=1), _user: dict = Depends(require_admin)) -> dict:
    from .. import image_review
    return {"items": image_review.images(id, status, batch)}


class ImageDecision(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    approve: str = Field(pattern="^(yes|no)$")


@app.post("/api/admin/images/decide")
def admin_images_decide(body: ImageDecision, request: Request, user: dict = Depends(require_admin)) -> dict:
    from .. import image_review
    n = image_review.decide(body.ids, body.approve, user["username"])
    db.audit(user["username"], "image_decide", {"approve": body.approve, "count": n}, _ip(request))
    return {"decided": n}


@app.get("/api/admin/images/history")
def admin_images_history(limit: int = Query(100, ge=1, le=500), _user: dict = Depends(require_admin)) -> dict:
    from .. import image_review
    return {"items": image_review.history(limit)}


@app.get("/api/admin/images/export.csv")
def admin_images_export(request: Request, status: str = Query("all", pattern=_STATUS), q: str = Query("", max_length=100),
                        batch: int | None = Query(None, ge=1), user: dict = Depends(require_admin)) -> Response:
    from .. import image_review
    text = image_review.export_csv(status, q, batch)
    db.audit(user["username"], "image_export", {"status": status, "q": q, "batch": batch}, _ip(request))
    name = f"duyet_anh_moi_{status}_{time.strftime('%Y%m%d-%H%M')}.csv"
    return Response(text, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@app.post("/api/admin/images/import")
def admin_images_import(request: Request, file: UploadFile = File(...), apply: bool = False,
                        user: dict = Depends(require_admin)) -> dict:
    """An edited export (approve column filled with yes / no): checked first, recorded with apply=true when error-free."""
    from .. import image_review
    out = image_review.import_csv(_read_upload(file), user["username"], apply)
    if apply:
        db.audit(user["username"], "image_import", {"applied": out["applied"]}, _ip(request))
    return out


class IncomingBatch(BaseModel):
    name: str = Field("", max_length=200)
    items: list[dict] = Field(min_length=1, max_length=5000)


@app.post("/api/admin/incoming")
def admin_incoming_push(body: IncomingBatch, user: dict = Depends(require_admin)) -> dict:
    """The offline flow pushes new images (service token): each item has entity_id, entity_name, image_url and,
    optionally, leaf_label, image_width, image_height, page_url, page_title, image_domain, mo_ta. They wait
    for an admin in the tab Duyệt ảnh; the same (entity_id, image_url) is taken once."""
    from .. import image_review
    try:
        return image_review.add_batch(body.items, body.name, "api", user["username"])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/admin/incoming/upload")
def admin_incoming_upload(file: UploadFile = File(...), user: dict = Depends(require_admin)) -> dict:
    """A CSV of new images (general_10m columns) uploaded on /admin becomes a batch waiting for review."""
    from .. import image_review
    try:
        return image_review.add_batch(image_review.parse_csv(_read_upload(file)), file.filename or "upload", "upload",
                                      user["username"])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/admin/incoming/scan")
def admin_incoming_scan(user: dict = Depends(require_admin)) -> dict:
    """Take in the CSV files waiting in LOC_ANH_DATA/incoming/ now (the pipeline also does it every run)."""
    from .. import image_review
    return {"files": image_review.scan_folder(user["username"])}


_neo = {}


def _graph_session():
    from ..graph.neo4j_load import driver
    if "driver" not in _neo:
        _neo["driver"] = driver()
    return _neo["driver"].session()


def _node_out(n) -> dict:
    props = dict(n)
    return {"id": props.get("id"), "kind": props.get("kind"), "label": props.get("label"), "props": props}
