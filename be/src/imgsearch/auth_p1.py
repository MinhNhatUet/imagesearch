"""Part 1 of auth.py (split under 300 lines, 30/11); import from auth, not from here."""
from __future__ import annotations

from . import config
from . import db
import hashlib
import hmac
import json
import re
import secrets
import urllib.request


SESSION_DAYS = 7


MIN_PASSWORD = 10


MAX_FAILED, LOCK_MINUTES = 5, 15


COOKIE = "imgsearch_session"


_N, _R, _P = 2 ** 15, 8, 1


_DUMMY = None  # hash checked when the user does not exist, so both cases take the same time


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=64 * 1024 * 1024, dklen=32)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, want = stored.split("$")
        dk = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                            maxmem=64 * 1024 * 1024, dklen=32)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk.hex(), want)


def check_password_policy(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"mật khẩu phải có ít nhất {MIN_PASSWORD} ký tự")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_user(username: str, password: str, role: str, actor: str = "cli", ip: str | None = None) -> None:
    check_password_policy(password)
    if role not in ("user", "admin"):
        raise ValueError("role must be user or admin")
    with db.tx() as conn:
        conn.execute("INSERT INTO users (username, password_hash, role) VALUES (%s, %s, %s)",
                     (username.lower(), hash_password(password), role))
        db.audit(actor, "user.create", {"username": username.lower(), "role": role}, ip, conn)


def update_user(username: str, actor: str, ip: str | None = None, role: str | None = None,
                disabled: bool | None = None, password: str | None = None) -> None:
    with db.tx() as conn:
        row = conn.execute("SELECT id, role FROM users WHERE username = %s", (username,)).fetchone()
        if not row:
            raise KeyError(username)
        if (role == "user" or disabled) and row["role"] == "admin":
            admins = conn.execute("SELECT count(*) AS n FROM users WHERE role = 'admin' AND NOT disabled").fetchone()["n"]
            if admins <= 1:
                raise ValueError("không thể bỏ quyền hoặc khoá admin cuối cùng")
        if role:
            if role not in ("user", "admin"):
                raise ValueError("role must be user or admin")
            conn.execute("UPDATE users SET role = %s WHERE id = %s", (role, row["id"]))
        if disabled is not None:
            conn.execute("UPDATE users SET disabled = %s WHERE id = %s", (disabled, row["id"]))
        if password is not None:
            check_password_policy(password)
            conn.execute("UPDATE users SET password_hash = %s, password_changed_at = now(), failed_logins = 0, "
                         "locked_until = NULL WHERE id = %s", (hash_password(password), row["id"]))
        if password is not None or disabled or role:
            conn.execute("DELETE FROM sessions WHERE user_id = %s", (row["id"],))  # sign out everywhere
        _session_cache.clear()
        db.audit(actor, "user.update", {"username": username, "role": role, "disabled": disabled,
                                        "password_changed": password is not None}, ip, conn)


def delete_user(username: str, actor: str, ip: str | None = None) -> None:
    """Remove an account with its sessions, search history and saved images. The audit log and the review
    answers it gave stay (who did what). Not oneself, and never the last active admin."""
    username = (username or "").strip().lower()
    if username == actor:
        raise ValueError("không thể tự xoá tài khoản đang đăng nhập")
    with db.tx() as conn:
        row = conn.execute("SELECT id, role, disabled FROM users WHERE username = %s", (username,)).fetchone()
        if not row:
            raise KeyError(username)
        if row["role"] == "admin" and not row["disabled"]:
            admins = conn.execute("SELECT count(*) AS n FROM users WHERE role = 'admin' AND NOT disabled").fetchone()["n"]
            if admins <= 1:
                raise ValueError("không thể xoá admin cuối cùng")
        conn.execute("DELETE FROM search_history WHERE username = %s", (username,))
        conn.execute("DELETE FROM saved_images WHERE username = %s", (username,))
        conn.execute("DELETE FROM users WHERE id = %s", (row["id"],))  # sessions go with it (ON DELETE CASCADE)
        _session_cache.clear()
        db.audit(actor, "user.delete", {"username": username, "role": row["role"]}, ip, conn)


def list_users() -> list[dict]:
    with db.tx() as conn:
        return conn.execute("SELECT username, role, disabled, locked_until, created_at, password_changed_at "
                            "FROM users ORDER BY username").fetchall()


def login(username: str, password: str, ip: str | None = None) -> tuple[str, dict] | None:
    """(session token, user) on success; None otherwise (same answer whatever the reason)."""
    global _DUMMY
    username = (username or "").strip().lower()
    with db.tx() as conn:
        u = conn.execute("SELECT id, username, role, password_hash, disabled, failed_logins, "
                         "locked_until > now() AS locked FROM users WHERE username = %s", (username,)).fetchone()
        if u is None:
            _DUMMY = _DUMMY or hash_password(secrets.token_hex(8))
            verify_password(password, _DUMMY)
            db.audit(username or "?", "login.fail", {"reason": "unknown"}, ip, conn)
            return None
        ok = verify_password(password, u["password_hash"])
        if u["disabled"] or u["locked"] or not ok:
            if not u["locked"] and not u["disabled"]:
                conn.execute("UPDATE users SET failed_logins = failed_logins + 1, locked_until = CASE "
                             "WHEN failed_logins + 1 >= %s THEN now() + make_interval(mins => %s) END WHERE id = %s",
                             (MAX_FAILED, LOCK_MINUTES, u["id"]))
            reason = "disabled" if u["disabled"] else "locked" if u["locked"] else "password"
            db.audit(username, "login.fail", {"reason": reason}, ip, conn)
            return None
        conn.execute("UPDATE users SET failed_logins = 0, locked_until = NULL WHERE id = %s", (u["id"],))
        return _new_session(conn, u, ip)


def _new_session(conn, u: dict, ip: str | None) -> tuple[str, dict]:
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    conn.execute("INSERT INTO sessions (token_hash, user_id, csrf_token, expires_at) "
                 "VALUES (%s, %s, %s, now() + make_interval(days => %s))",
                 (_token_hash(token), u["id"], csrf, SESSION_DAYS))
    conn.execute("DELETE FROM sessions WHERE expires_at < now()")
    db.audit(u["username"], "login.ok", {}, ip, conn)
    return token, {"username": u["username"], "role": u["role"], "csrf": csrf}


def supabase_username(email: str, uid: str) -> str:
    """A stable account name for a Supabase user: the email's local part plus 6 hex of its id (unique)."""
    local = re.sub(r"[^a-z0-9_.-]", "", email.split("@")[0].lower())[:30] or "user"
    return f"{local}-{hashlib.sha256(uid.encode()).hexdigest()[:6]}"


PLACEHOLDER_DOMAIN = "users.imgsearch.invalid"  # a sign-up by name gets <name>@this: Supabase needs an email


def _supabase(path: str, body: dict, key: str) -> dict:
    req = urllib.request.Request(f"{config.SUPABASE_URL}{path}", data=json.dumps(body).encode(), method="POST",
                                 headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r)
    except urllib.error.HTTPError as exc:
        detail = json.loads(exc.read() or b"{}")
        raise ValueError(detail.get("msg") or detail.get("message") or detail.get("error_description") or str(exc)) from exc


def supabase_signup(name_or_email: str, password: str, ip: str | None = None) -> tuple[str, dict] | None:
    """Make a Supabase account already confirmed (admin API, no email sent) and sign it in.
    Raises ValueError with a message for the user (name taken, weak password)."""
    check_password_policy(password)
    email = name_or_email if "@" in name_or_email else f"{name_or_email}@{PLACEHOLDER_DOMAIN}"
    try:
        _supabase("/auth/v1/admin/users", {"email": email, "password": password, "email_confirm": True},
                  config.SUPABASE_SECRET_KEY)
    except ValueError as exc:
        if "already" in str(exc).lower() or "exists" in str(exc).lower():
            raise ValueError("tên đăng nhập đã có người dùng") from exc
        raise
    token = _supabase("/auth/v1/token?grant_type=password", {"email": email, "password": password},
                      config.SUPABASE_ANON_KEY)["access_token"]
    return supabase_login(token, ip)


def supabase_login(access_token: str, ip: str | None = None) -> tuple[str, dict] | None:
    """Session for the Supabase user holding access_token (checked by Supabase itself, so a signed-out or
    deleted user fails); the account row is made on the first sign-in. None when refused."""
    req = urllib.request.Request(f"{config.SUPABASE_URL}/auth/v1/user", headers={
        "Authorization": f"Bearer {access_token}", "apikey": config.SUPABASE_ANON_KEY})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            sb = json.load(r)
    except (urllib.error.URLError, ValueError):
        return None
    email, uid = (sb.get("email") or "").lower(), sb.get("id") or ""
    if not email or not uid:
        return None
    username = supabase_username(email, uid)
    role = "admin" if email in config.ADMIN_EMAILS else "user"
    with db.tx() as conn:
        # "!supabase" is no scrypt hash: the password login can never match it
        conn.execute("INSERT INTO users (username, password_hash, role) VALUES (%s, '!supabase', %s) "
                     "ON CONFLICT (username) DO NOTHING", (username, role))
        u = conn.execute("SELECT id, username, role, disabled FROM users WHERE username = %s", (username,)).fetchone()
        if u["disabled"]:
            db.audit(username, "login.fail", {"reason": "disabled"}, ip, conn)
            return None
        return _new_session(conn, u, ip)


# token hash -> (time.monotonic() deadline, user): a session check is a round trip to Neon (~300 ms from the
# server), paid on every signed-in request without this. Logout drops the token; account changes clear it all.
# ponytail: per-process cache, so with several API processes a disabled account keeps access up to SESSION_CACHE_S
SESSION_CACHE_S = 60


_session_cache: dict[str, tuple[float, dict]] = {}
