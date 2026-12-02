"""Part 2 of auth.py (split under 300 lines, 30/11); import from auth, not from here."""
from __future__ import annotations

from . import config
from . import db
import argparse
import getpass
import hmac
import sys
import time
from .auth_p1 import SESSION_CACHE_S, _session_cache, _token_hash, create_user, list_users, update_user


def session_user(token: str | None) -> dict | None:
    """{username, role, csrf} for a live session token, else None."""
    if not token:
        return None
    hit = _session_cache.get(_token_hash(token))
    if hit and hit[0] > time.monotonic():
        return hit[1]
    with db.tx() as conn:
        r = conn.execute("SELECT u.username, u.role, s.csrf_token FROM sessions s JOIN users u ON u.id = s.user_id "
                         "WHERE s.token_hash = %s AND s.expires_at > now() AND NOT u.disabled",
                         (_token_hash(token),)).fetchone()
        if r:
            conn.execute("UPDATE sessions SET last_seen = now() WHERE token_hash = %s "
                         "AND last_seen < now() - interval '5 minutes'", (_token_hash(token),))
    if not r:
        return None
    user = {"username": r["username"], "role": r["role"], "csrf": r["csrf_token"]}
    if len(_session_cache) > 10_000:  # expired entries are never read again: drop them all now and then
        _session_cache.clear()
    _session_cache[_token_hash(token)] = (time.monotonic() + SESSION_CACHE_S, user)
    return user


def logout(token: str | None, ip: str | None = None) -> None:
    if not token:
        return
    _session_cache.pop(_token_hash(token), None)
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
