"""HTTP API and web pages, behind a login (imgsearch.auth).

  public        GET /healthz, GET /login, /static/* (css, js, fonts; no data), POST /api/login, POST /api/register (open sign-up, normal users only)
  user, admin   GET / (search page), /search, /search/image, /search/similar, /images/<id>.jpg,
                GET /api/me, POST /api/me/password, POST /api/logout
  admin         GET /admin (review + accounts page), /api/admin/*, POST /admin/reload,
                POST / DELETE /api/admin/images/<id>/hide (take an image down / restore it)
  service       X-Imgsearch-Token header (project tools): everything a user or admin can do

Every response carries a strict Content-Security-Policy and no-referrer. A state-changing request
made with a session must send X-CSRF-Token and come from this origin.

Run:  PYTHONPATH=be/src be/.venv/bin/uvicorn imgsearch.api.app:app --host 127.0.0.1 --port 8100
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi import Path as Path_
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .. import auth, config, db, review, takedown
from ..search.service import SearchService

state: dict = {}
WEB_DIR = config.PROJECT_ROOT / "fe" / "web"  # pages and the fe build the API serves
COOKIE_SECURE = os.environ.get("IMGSEARCH_COOKIE_SECURE", "0") == "1"  # set to 1 behind HTTPS
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; "
       "img-src 'self' https: http: data: blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
       "object-src 'none'")
LOGIN_WINDOW_S, LOGIN_MAX_PER_IP = 600, 20
_login_attempts: dict[str, deque] = defaultdict(deque)
SIGNUP_WINDOW_S, SIGNUP_MAX_PER_IP = 3600, 5
_signup_attempts: dict[str, deque] = defaultdict(deque)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init()
    state["service"] = SearchService()
    state["urls"] = _image_urls()
    from .. import serving, suggest
    state["suggest"] = suggest.build(serving.images())  # the type-ahead trie, ~2 s: built here, not on a keystroke
    state["hidden"] = takedown.hidden_ids()
    state["service"].set_hidden(state["hidden"])
    yield


def _image_urls() -> dict[str, str]:
    from .. import serving
    return {r["image_id"]: r["image_url"] for r in serving.images()}


def _image_card(image_id: str) -> dict | None:
    """An approved, not hidden image in the shape search hits have (for the saved list)."""
    if "cards" not in state:  # built on first use, dropped on /admin/reload
        from .. import serving
        state["cards"] = {r["image_id"]: {
            "image_id": r["image_id"], "image_url": r["image_url"], "width": r.get("width"), "height": r.get("height"),
            "entity_names": list(dict.fromkeys(l["entity_name"] for l in r["links"])),
            "leaf_labels": list(dict.fromkeys(l["leaf_label"] for l in r["links"])),
            "captions": [l["mo_ta"] for l in r["links"] if l.get("mo_ta")]} for r in serving.images()}
    return None if image_id in state.get("hidden", set()) else state["cards"].get(image_id)


app = FastAPI(title="imgsearch", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    h = response.headers
    h.setdefault("Content-Security-Policy", CSP)
    h["X-Content-Type-Options"] = "nosniff"
    h["X-Frame-Options"] = "DENY"
    h["Referrer-Policy"] = "no-referrer"
    h["Cross-Origin-Opener-Policy"] = "same-origin"
    if not request.url.path.startswith("/static/"):
        h["Cache-Control"] = "no-store"
    return response


# ---------------------------------------------------------------- who is calling

def _ip(request: Request) -> str:
    return request.client.host if request.client else ""


def principal(request: Request) -> dict | None:
    token = request.headers.get("x-imgsearch-token")
    if token:
        return {"username": "service", "role": "admin", "csrf": None, "service": True} if auth.service_token_ok(token) else None
    try:
        user = auth.session_user(request.cookies.get(auth.COOKIE))
    except Exception as exc:  # noqa: BLE001 - database down: nobody can be checked
        raise HTTPException(503, "account database unavailable") from exc
    return user


def _check_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin and origin != f"{request.url.scheme}://{request.headers.get('host', '')}":
        raise HTTPException(403, "cross-origin request refused")


def require_user(request: Request) -> dict:
    user = principal(request)
    if user is None:
        raise HTTPException(401, "đăng nhập để tiếp tục")
    if request.method not in SAFE_METHODS and not user.get("service"):
        _check_origin(request)
        if request.headers.get("x-csrf-token") != user["csrf"]:
            raise HTTPException(403, "CSRF token missing or wrong")
    return user


def require_admin(user: dict = Depends(require_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "chỉ admin")
    return user


# ---------------------------------------------------------------- pages

def _page(name: str) -> FileResponse:
    return FileResponse(WEB_DIR / name, media_type="text/html")


@app.get("/", include_in_schema=False)
def home(request: Request):
    return _page("index.html") if principal(request) else RedirectResponse("/login")


@app.get("/login", include_in_schema=False)
def login_page():
    return _page("login.html")


@app.get("/admin", include_in_schema=False)
def admin_page(request: Request):
    user = principal(request)
    if user is None:
        return RedirectResponse("/login")
    if user["role"] != "admin":
        raise HTTPException(403, "chỉ admin")
    return _page("admin.html")


@app.get("/ui/", include_in_schema=False)
def old_ui():
    return RedirectResponse("/")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


# ---------------------------------------------------------------- login

class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=200)


@app.post("/api/login")
def api_login(body: Credentials, request: Request, response: Response) -> dict:
    _check_origin(request)
    ip, now = _ip(request), time.monotonic()
    tries = _login_attempts[ip]
    while tries and now - tries[0] > LOGIN_WINDOW_S:
        tries.popleft()
    if len(tries) >= LOGIN_MAX_PER_IP:
        raise HTTPException(429, "thử đăng nhập quá nhiều lần, đợi 10 phút")
    tries.append(now)
    result = auth.login(body.username, body.password, ip)
    if result is None:
        raise HTTPException(401, "sai tên đăng nhập hoặc mật khẩu (hoặc tài khoản đang bị khoá)")
    token, user = result
    response.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True,
                        samesite="strict", secure=COOKIE_SECURE, path="/")
    return user


class Signup(BaseModel):
    username: str = Field(max_length=100)  # checked in api_register, to answer in plain words
    password: str = Field(min_length=1, max_length=200)


@app.post("/api/register")
def api_register(body: Signup, request: Request, response: Response) -> dict:
    """Open sign-up (user's decision 29/11): anyone may create a normal (never admin) account and use it
    at once. At most SIGNUP_MAX_PER_IP new accounts per IP per hour; admins can lock accounts in /admin."""
    _check_origin(request)
    ip, now = _ip(request), time.monotonic()
    tries = _signup_attempts[ip]
    while tries and now - tries[0] > SIGNUP_WINDOW_S:
        tries.popleft()
    if len(tries) >= SIGNUP_MAX_PER_IP:
        raise HTTPException(429, "tạo quá nhiều tài khoản từ máy này, thử lại sau 1 giờ")
    body.username = body.username.strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]{3,40}", body.username):
        raise HTTPException(400, "tên đăng nhập cần 3–40 ký tự: chữ không dấu, số, dấu . _ -")
    try:
        auth.create_user(body.username, body.password, "user", "self-signup", ip)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - duplicate name
        raise HTTPException(409, "tên đăng nhập đã có người dùng") from exc
    tries.append(now)
    token, user = auth.login(body.username, body.password, ip)
    response.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True,
                        samesite="strict", secure=COOKIE_SECURE, path="/")
    return user


@app.post("/api/logout")
def api_logout(request: Request, response: Response, user: dict = Depends(require_user)) -> dict:
    auth.logout(request.cookies.get(auth.COOKIE), _ip(request))
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


@app.get("/api/me")
def api_me(user: dict = Depends(require_user)) -> dict:
    return {"username": user["username"], "role": user["role"], "csrf": user["csrf"]}


class PasswordChange(BaseModel):
    old: str = Field(max_length=200)
    new: str = Field(max_length=200)


@app.post("/api/me/password")
def api_password(body: PasswordChange, request: Request, response: Response, user: dict = Depends(require_user)) -> dict:
    if user.get("service") or auth.login(user["username"], body.old, _ip(request)) is None:
        raise HTTPException(403, "mật khẩu cũ không đúng")
    try:
        auth.update_user(user["username"], user["username"], _ip(request), password=body.new)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    response.delete_cookie(auth.COOKIE, path="/")  # every session ended: sign in again
    return {"ok": True}


# ---------------------------------------------------------------- search

@app.get("/healthz")
def healthz() -> dict:
    from .. import serving
    service = state.get("service")
    return {"status": "ok", "collection": config.COLLECTION,
            "caption_model": config.CAPTION_MODEL, "image_model": config.IMAGE_MODEL,
            "graph_enabled": bool(service and service.multihop is not None),
            "graph_backend": getattr(service, "graph_backend", ""),
            "graph_fallback": getattr(service, "graph_fallback", ""),
            "graph_stale": bool(getattr(getattr(service, "graph_store", None), "stale", False)),
            "data_source": serving.source()}


@app.get("/search")
def search(q: str = Query(min_length=1, max_length=300), k: int = Query(10, ge=1, le=50),
           branches: str = Query("cap,img,bm25", pattern=r"^(cap|img|bm25)(,(cap|img|bm25))*$"),
           split: bool = True, graph: bool = True, rerank: bool = True,
           dia_chinh: str = Query("", pattern=r"^(|cu|moi)$"), background: BackgroundTasks = None,
           _user: dict = Depends(require_user)) -> dict:
    """`branches`, `split`, `graph` and `rerank` exist for evaluation: they switch retrieval
    branches, intent splitting, graph (multi-hop) planning and the reranker. `dia_chinh`: place words in the
    old (cu, 63 provinces) or new (moi, 34) admin system; empty = server default (IMGSEARCH_DIA_CHINH)."""
    background.add_task(_remember, _user, q)  # after the answer is sent: no added latency
    return state["service"].search_text(q, k, branches=tuple(dict.fromkeys(branches.split(","))),
                                        split_intents=split, use_graph=graph, rerank=rerank,
                                        **({"era": dia_chinh} if dia_chinh else {}))


def _remember(user: dict, q: str) -> None:
    """Keep a person's text search in their history; a failure never stops the search."""
    if user.get("service"):
        return
    try:
        from .. import history
        history.record(user["username"], q)
    except Exception as exc:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning("search history not saved: %s", exc)


@app.get("/api/suggest")
def api_suggest(q: str = Query("", max_length=100), _user: dict = Depends(require_user)) -> dict:
    """For the search box: the user's own matching past searches (`history`; with an empty q, the latest
    ones) and place names with photos (`items`; trie built at startup and on /admin/reload)."""
    from .. import history, serving, suggest
    if "suggest" not in state:
        state["suggest"] = suggest.build(serving.images())
    past = [] if _user.get("service") else history.recent(_user["username"], q, 5 if q.strip() else 8)
    return {"history": past, "items": suggest.suggest(state["suggest"], q) if q.strip() else []}


@app.get("/api/me/history")
def my_history(user: dict = Depends(require_user)) -> dict:
    from .. import history
    return {"items": [] if user.get("service") else history.recent(user["username"], limit=200)}


class HistoryDelete(BaseModel):
    query: str | None = Field(default=None, max_length=300)  # none = the whole history


@app.post("/api/me/history/delete")
def my_history_delete(body: HistoryDelete, user: dict = Depends(require_user)) -> dict:
    from .. import history
    return {"deleted": 0 if user.get("service") else history.delete(user["username"], body.query)}


@app.get("/search/agent")
def search_agent(q: str = Query(min_length=1, max_length=300), k: int = Query(10, ge=1, le=50),
                 dia_chinh: str = Query("", pattern=r"^(|cu|moi)$"), background: BackgroundTasks = None,
                 _user: dict = Depends(require_user)) -> dict:
    """Agentic mode (search/agent.py): one LLM call splits and rewrites the query, the basic search runs each
    part; on any LLM failure, timeout or used-up budget the basic search answers (`agent.used` false)."""
    background.add_task(_remember, _user, q)  # after the answer is sent: no added latency
    if state.get("agent") is None:
        from ..search.agent import Agent
        try:
            state["agent"] = Agent(state["service"])
        except Exception as e:  # no key / no SDK: basic search, and say why
            out = state["service"].search_text(q, k, **({"era": dia_chinh} if dia_chinh else {}))
            return {**out, "agent": {"used": False, "reason": type(e).__name__ + ": " + str(e)[:120]}}
    return state["agent"].search(q, k, **({"era": dia_chinh} if dia_chinh else {}))


@app.post("/search/image")
def search_image(file: UploadFile = File(...), k: int = Query(10, ge=1, le=50),
                 _user: dict = Depends(require_user)) -> dict:
    data = file.file.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "image larger than 10 MB")
    with tempfile.NamedTemporaryFile(suffix=".img") as tmp:
        tmp.write(data)
        tmp.flush()
        try:
            return state["service"].search_image(Path(tmp.name), k)
        except Exception as exc:  # unreadable or non-image upload
            raise HTTPException(400, f"cannot read image: {type(exc).__name__}") from exc


@app.get("/search/similar")
def search_similar(image_id: str = Query(pattern=r"^[0-9a-f]{40}$"), k: int = Query(10, ge=1, le=50),
                   _user: dict = Depends(require_user)) -> dict:
    """Image-to-image from an indexed image (used by the UI's "find similar")."""
    result = state["service"].search_similar(image_id, k)
    if result.get("error"):
        raise HTTPException(404, result["error"])
    return result


@app.get("/images/{image_id}.jpg")
def image(image_id: str, _user: dict = Depends(require_user)) -> RedirectResponse:
    """No image copies are kept (2026-11-24): an approved image id redirects to its original URL."""
    url = state.get("urls", {}).get(image_id)
    if not url or image_id in state.get("hidden", set()):
        raise HTTPException(404)
    return RedirectResponse(url, status_code=302)


# ---------------------------------------------------------------- saved images (each user's own list, kept in the app only:
# nothing is downloaded or copied; the list holds image ids)

class SavedImage(BaseModel):
    image_id: str = Field(pattern=r"^[0-9a-f]{40}$")


@app.get("/api/me/saved")
def my_saved(user: dict = Depends(require_user)) -> dict:
    """Latest first; images hidden or no longer approved are left out (kept in the list in case they return)."""
    with db.tx() as conn:
        ids = [r["image_id"] for r in conn.execute("SELECT image_id FROM saved_images WHERE username = %s ORDER BY saved_at DESC",
                                                   (user["username"],)).fetchall()]
    return {"items": [c for c in (_image_card(i) for i in ids) if c]}


@app.post("/api/me/saved")
def my_saved_add(body: SavedImage, user: dict = Depends(require_user)) -> dict:
    if _image_card(body.image_id) is None:
        raise HTTPException(404, "ảnh không có trong kho")
    with db.tx() as conn:
        conn.execute("INSERT INTO saved_images (username, image_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                     (user["username"], body.image_id))
    return {"saved": True}


@app.post("/api/me/saved/delete")
def my_saved_delete(body: SavedImage, user: dict = Depends(require_user)) -> dict:
    with db.tx() as conn:
        conn.execute("DELETE FROM saved_images WHERE username = %s AND image_id = %s", (user["username"], body.image_id))
    return {"saved": False}


# ---------------------------------------------------------------- admin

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


# ---------------------------------------------------------------- new images from the offline flow (admin); see imgsearch.image_review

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


# ---------------------------------------------------------------- graph: view, edit, delete (admin)

_neo = {}


def _graph_session():
    from ..graph.neo4j_load import driver
    if "driver" not in _neo:
        _neo["driver"] = driver()
    return _neo["driver"].session()


def _node_out(n) -> dict:
    props = dict(n)
    return {"id": props.get("id"), "kind": props.get("kind"), "label": props.get("label"), "props": props}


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


@app.patch("/api/admin/users/{username}")
def admin_update_user(username: str, body: UserChange, request: Request, user: dict = Depends(require_admin)) -> dict:
    try:
        auth.update_user(username, user["username"], _ip(request), role=body.role, disabled=body.disabled,
                         password=body.password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(404, "no such user") from exc
    return {"ok": True}


@app.get("/api/admin/audit")
def admin_audit(limit: int = Query(100, ge=1, le=500), _user: dict = Depends(require_admin)) -> dict:
    with db.tx() as conn:
        rows = conn.execute("SELECT at, actor, action, detail, ip FROM audit_log ORDER BY id DESC LIMIT %s",
                            (limit,)).fetchall()
    return {"events": rows}
