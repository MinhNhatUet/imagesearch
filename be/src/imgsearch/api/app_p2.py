"""Part 2 of app.py (split under 300 lines, 30/11); import from app, not from here."""
from __future__ import annotations

from .. import auth
from .. import config
from .. import db
from fastapi import BackgroundTasks
from fastapi import Depends
from fastapi import File
from fastapi import HTTPException
from fastapi import Query
from fastapi import Request
from fastapi import Response
from fastapi import UploadFile
from fastapi.responses import RedirectResponse
from pathlib import Path
from pydantic import BaseModel
from pydantic import Field
import re
import tempfile
import time
from .app_p1 import COOKIE_SECURE, SIGNUP_MAX_PER_IP, SIGNUP_WINDOW_S, Signup, _check_origin, _image_card, _ip, _signup_attempts, app, require_user, state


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
    if config.SUPABASE_URL:  # the account lives at Supabase, made here so no confirmation email is needed
        if "@" not in body.username and not re.fullmatch(r"[a-z0-9_.-]{3,40}", body.username):
            raise HTTPException(400, "tên đăng nhập cần 3–40 ký tự: chữ không dấu, số, dấu . _ -")
        try:
            result = auth.supabase_signup(body.username, body.password, ip)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if result is None:
            raise HTTPException(502, "không tạo được tài khoản, thử lại sau")
        tries.append(now)
        token, user = result
        response.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True,
                            samesite="strict", secure=COOKIE_SECURE, path="/")
        return user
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
@app.get("/api/search")  # pages call /api/...: "/search" is the page itself on the frontend host
def search(q: str = Query(min_length=1, max_length=300), k: int = Query(10, ge=1, le=50),
           branches: str = Query("cap,img,bm25", pattern=r"^(cap|img|bm25)(,(cap|img|bm25))*$"),
           split: bool = True, graph: bool = True, rerank: bool = True,
           dia_chinh: str = Query("", pattern=r"^(|cu|moi|cu_moi)$"), background: BackgroundTasks = None,
           _user: dict = Depends(require_user)) -> dict:
    """`branches`, `split`, `graph` and `rerank` exist for evaluation: they switch retrieval
    branches, intent splitting, graph (multi-hop) planning and the reranker. `dia_chinh`: place words in the
    old (cu, 63 provinces) or new (moi, 34) admin system, or old first then new (cu_moi); empty = server
    default (IMGSEARCH_DIA_CHINH)."""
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
@app.get("/api/search/agent")
def search_agent(q: str = Query(min_length=1, max_length=300), k: int = Query(10, ge=1, le=50),
                 dia_chinh: str = Query("", pattern=r"^(|cu|moi|cu_moi)$"), background: BackgroundTasks = None,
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
@app.post("/api/search/image")
def search_image(file: UploadFile = File(...), k: int = Query(10, ge=1, le=50),
                 _user: dict = Depends(require_user)) -> dict:
    data = file.file.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "image larger than 10 MB")
    with tempfile.NamedTemporaryFile(suffix=".img") as tmp:
        tmp.write(data)
        tmp.flush()
        from PIL import UnidentifiedImageError
        try:
            return state["service"].search_image(Path(tmp.name), k)
        except UnidentifiedImageError as exc:  # not an image
            raise HTTPException(400, "cannot read image: not a supported image file") from exc
        except Exception as exc:  # encoder missing or failing: a server problem, not the user's file (02/12)
            import logging
            logging.getLogger(__name__).exception("image search failed")
            raise HTTPException(503, f"image search unavailable: {type(exc).__name__}") from exc


@app.get("/search/similar")
@app.get("/api/search/similar")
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
