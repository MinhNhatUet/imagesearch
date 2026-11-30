"""Accounts, passwords and sessions (PostgreSQL tables users, sessions, audit_log).

Roles: "user" searches; "admin" also answers the review inbox and manages accounts. Project tools
(pipeline, MCP server, benchmarks) send X-Imgsearch-Token (.env IMGSEARCH_SERVICE_TOKEN)
and act as the built-in "service" account, with admin rights.

Security choices:
  passwords   scrypt (n=2^15, r=8, p=1, 16-byte salt), at least 10 characters
  sessions    random 32-byte token in an HttpOnly, SameSite=Strict cookie; only its SHA-256 is
              stored; 7 days, ended by logout, by a password change and by disabling the account
  CSRF        every state-changing request with a session carries the session's CSRF token
              (X-CSRF-Token); the API also refuses a foreign Origin
  brute force 5 wrong passwords lock the account for 15 minutes; unknown names cost the same time
  audit       logins (good and bad), logouts, account changes and review answers -> audit_log

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.auth create-user <name> --role admin
      ... auth passwd <name>        ... auth list
(the password is asked on the terminal, never passed as an argument or printed)
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import secrets
import sys

from . import config, db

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


# ---------------------------------------------------------------- accounts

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
        db.audit(actor, "user.delete", {"username": username, "role": row["role"]}, ip, conn)


def list_users() -> list[dict]:
    with db.tx() as conn:
        return conn.execute("SELECT username, role, disabled, locked_until, created_at, password_changed_at "
                            "FROM users ORDER BY username").fetchall()


# ---------------------------------------------------------------- sessions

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
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        conn.execute("UPDATE users SET failed_logins = 0, locked_until = NULL WHERE id = %s", (u["id"],))
        conn.execute("INSERT INTO sessions (token_hash, user_id, csrf_token, expires_at) "
                     "VALUES (%s, %s, %s, now() + make_interval(days => %s))",
                     (_token_hash(token), u["id"], csrf, SESSION_DAYS))
        conn.execute("DELETE FROM sessions WHERE expires_at < now()")
        db.audit(username, "login.ok", {}, ip, conn)
    return token, {"username": u["username"], "role": u["role"], "csrf": csrf}


def session_user(token: str | None) -> dict | None:
    """{username, role, csrf} for a live session token, else None."""
    if not token:
        return None
    with db.tx() as conn:
        r = conn.execute("SELECT u.username, u.role, s.csrf_token FROM sessions s JOIN users u ON u.id = s.user_id "
                         "WHERE s.token_hash = %s AND s.expires_at > now() AND NOT u.disabled",
                         (_token_hash(token),)).fetchone()
        if r:
            conn.execute("UPDATE sessions SET last_seen = now() WHERE token_hash = %s "
                         "AND last_seen < now() - interval '5 minutes'", (_token_hash(token),))
    return {"username": r["username"], "role": r["role"], "csrf": r["csrf_token"]} if r else None


def logout(token: str | None, ip: str | None = None) -> None:
    if not token:
        return
    with db.tx() as conn:
        r = conn.execute("DELETE FROM sessions s USING users u WHERE s.token_hash = %s AND u.id = s.user_id "
                         "RETURNING u.username", (_token_hash(token),)).fetchone()
        if r:
            db.audit(r["username"], "logout", {}, ip, conn)


def service_token_ok(token: str | None) -> bool:
    want = config.secret("IMGSEARCH_SERVICE_TOKEN")
    return bool(want and token) and hmac.compare_digest(token.encode(), want.encode())


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-user")
    c.add_argument("username")
    c.add_argument("--role", choices=["user", "admin"], default="user")
    sub.add_parser("passwd").add_argument("username")
    sub.add_parser("list")
    args = p.parse_args()
    db.init()
    if args.cmd == "list":
        for u in list_users():
            print(f"{u['username']:20} {u['role']:6} {'disabled' if u['disabled'] else ''}")
        return 0
    pw = getpass.getpass("Mật khẩu: ")
    if pw != getpass.getpass("Nhập lại: "):
        print("hai lần nhập không khớp", file=sys.stderr)
        return 1
    try:
        if args.cmd == "create-user":
            create_user(args.username, pw, args.role)
        else:
            update_user(args.username.lower(), "cli", password=pw)
    except (ValueError, KeyError) as exc:
        print(f"lỗi: {exc}", file=sys.stderr)
        return 1
    print("đã lưu")
    return 0


if __name__ == "__main__":
    sys.exit(main())
