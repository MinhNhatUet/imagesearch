"""Part 1 of app.py (split under 300 lines, 30/11); import from app, not from here."""
from __future__ import annotations

from .. import auth
from .. import config
from .. import db
from .. import takedown
from ..search.service import SearchService
from collections import defaultdict
from collections import deque
from contextlib import asynccontextmanager
from fastapi import Depends
from fastapi import FastAPI
from fastapi import HTTPException
from fastapi import Request
from fastapi import Response
from fastapi.responses import FileResponse
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from pydantic import Field
import os
import time


state: dict = {}


WEB_DIR = config.PROJECT_ROOT / "fe" / "web"  # pages and the fe build the API serves


COOKIE_SECURE = os.environ.get("IMGSEARCH_COOKIE_SECURE", "0") == "1"  # set to 1 behind HTTPS


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; "
       f"connect-src 'self'{' ' + config.SUPABASE_URL if config.SUPABASE_URL else ''}; "
       "img-src 'self' https: http: data: blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
       "object-src 'none'")


LOGIN_WINDOW_S, LOGIN_MAX_PER_IP = 600, 20


_login_attempts: dict[str, deque] = defaultdict(deque)


SIGNUP_WINDOW_S, SIGNUP_MAX_PER_IP = 3600, 5


_signup_attempts: dict[str, deque] = defaultdict(deque)


def _load() -> None:
    db.init()
    state["service"] = SearchService()
    state["urls"] = _image_urls()
    from .. import serving, suggest
    state["suggest"] = suggest.build(serving.images())  # the type-ahead trie, ~2 s: built here, not on a keystroke
    state["hidden"] = takedown.hidden_ids()
    state["service"].set_hidden(state["hidden"])
    state["ready"] = True


# IMGSEARCH_BACKGROUND_START=1 (Heroku image): bind the port at once and load in the background, answering 503
# meanwhile. Heroku kills a dyno that has not bound $PORT within 60 s; loading took 107 s in the image (01/12).
BACKGROUND_START = os.environ.get("IMGSEARCH_BACKGROUND_START") == "1"
_WARMING_PATHS = ("/api/", "/search", "/images/", "/healthz", "/admin/reload")


async def _load_in_background() -> None:
    import asyncio
    try:
        await asyncio.to_thread(_load)
    except BaseException:  # a half-loaded API must not serve: exit, the platform restarts the dyno
        import traceback
        traceback.print_exc()
        os._exit(1)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if BACKGROUND_START:
        import asyncio
        task = asyncio.create_task(_load_in_background())  # noqa: F841  kept alive by the loop until done
        yield
    else:
        _load()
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
    if not state.get("ready") and request.url.path.startswith(_WARMING_PATHS):
        from fastapi.responses import JSONResponse
        response = JSONResponse({"detail": "Máy chủ đang khởi động, thử lại sau ít phút."}, status_code=503,
                                headers={"Retry-After": "30"})
    else:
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
    if origin and origin != f"{request.url.scheme}://{request.headers.get('host', '')}"             and origin not in config.ALLOWED_ORIGINS:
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


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=200)


@app.post("/api/login")
def api_login(body: Credentials, request: Request, response: Response) -> dict:
    _check_origin(request)
    if config.SUPABASE_URL:
        raise HTTPException(410, "đăng nhập qua Supabase")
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


class SupabaseToken(BaseModel):
    access_token: str = Field(min_length=20, max_length=4096)


@app.post("/api/login/supabase")
def api_login_supabase(body: SupabaseToken, request: Request, response: Response) -> dict:
    """Sign-in happens at Supabase (frontend); its access token is traded here for the API's own session."""
    _check_origin(request)
    if not config.SUPABASE_URL:
        raise HTTPException(404, "Supabase không bật")
    ip, now = _ip(request), time.monotonic()
    tries = _login_attempts[ip]
    while tries and now - tries[0] > LOGIN_WINDOW_S:
        tries.popleft()
    if len(tries) >= LOGIN_MAX_PER_IP:
        raise HTTPException(429, "thử đăng nhập quá nhiều lần, đợi 10 phút")
    tries.append(now)
    result = auth.supabase_login(body.access_token, ip)
    if result is None:
        raise HTTPException(401, "phiên Supabase không hợp lệ hoặc tài khoản đang bị khoá")
    token, user = result
    response.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True,
                        samesite="strict", secure=COOKIE_SECURE, path="/")
    return user


class Signup(BaseModel):
    username: str = Field(max_length=100)  # checked in api_register, to answer in plain words
    password: str = Field(min_length=1, max_length=200)
