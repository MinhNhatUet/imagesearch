"""Admin takedown of images (user request 2026-11-25: "admin có quyền gỡ ảnh").

A taken-down image is hidden, not deleted: its row in hidden_images keeps it out of every search
(text, image, similar) and out of /images/<id>.jpg, while the data files, the index and the review
CSVs stay as they were. Restoring deletes the row. Both are written to the audit log. The table
lives only in PostgreSQL, so a pipeline rebuild or a re-index keeps the takedowns.
"""
from __future__ import annotations

from . import db


def hidden_ids() -> set[str]:
    with db.tx() as conn:
        return {r["image_id"] for r in conn.execute("SELECT image_id FROM hidden_images")}


def list_hidden() -> list[dict]:
    with db.tx() as conn:
        rows = conn.execute("SELECT image_id, reason, hidden_by, hidden_at FROM hidden_images ORDER BY hidden_at DESC")
        return [{**r, "hidden_at": r["hidden_at"].isoformat()} for r in rows]


def hide(image_id: str, reason: str, actor: str, ip: str | None = None) -> None:
    with db.tx() as conn:
        conn.execute("INSERT INTO hidden_images (image_id, reason, hidden_by) VALUES (%s, %s, %s) "
                     "ON CONFLICT (image_id) DO UPDATE SET reason = EXCLUDED.reason", (image_id, reason, actor))
        db.audit(actor, "image_hide", {"image_id": image_id, "reason": reason}, ip, conn=conn)


def unhide(image_id: str, actor: str, ip: str | None = None) -> bool:
    with db.tx() as conn:
        gone = conn.execute("DELETE FROM hidden_images WHERE image_id = %s", (image_id,)).rowcount
        if gone:
            db.audit(actor, "image_unhide", {"image_id": image_id}, ip, conn=conn)
        return bool(gone)
