"""Part 5 of app.py (split under 300 lines, 30/11); import from app, not from here."""
from __future__ import annotations

from .. import auth
from .. import db
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Query
from fastapi import Request
from .app_p1 import _ip, app, require_admin
from .app_p4 import UserChange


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
