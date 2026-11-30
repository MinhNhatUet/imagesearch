"""New images pushed by the offline flow wait here until an admin approves them on /admin (tab Duyệt ảnh).

Three ways in, all making a batch ("lô") of pending images in PostgreSQL:
  API     POST /api/admin/incoming  (service token or admin), JSON items
  upload  a CSV on /admin (same columns as general_10m_part_*.csv; an approve column is ignored)
  folder  CSV files dropped in LOC_ANH_DATA/incoming/; `scan-folder` (run by update.sh, or the button on /admin)
          takes each one in and moves it to incoming/done/ (or incoming/loi/ with the reason)

The same (entity_id, image_url) is taken once. Admins answer yes / no (one by one, per place, or with
an edited CSV export). Approved images join the review CSVs' approved images in ingest.sync, so they
reach search at the next pipeline run; the reviewers' CSV files are never written.

Run:  PYTHONPATH=be/src python3 -m imgsearch.image_review scan-folder | stats
"""
from __future__ import annotations

import csv
import io
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

from . import config, db
from .review import _cell, _uncell
from .suggest import fold

INBOX = config.LOC_ANH_DATA / "incoming"
MAX_BATCH = 5000
FIELDS = ["entity_id", "entity_name", "leaf_label", "image_url", "image_width", "image_height",
          "page_url", "page_title", "image_domain", "mo_ta"]
STATUSES = ("pending", "yes", "no", "all")

SCHEMA = """
CREATE TABLE IF NOT EXISTS incoming_batches (
    id serial PRIMARY KEY, name text NOT NULL, via text NOT NULL, created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(), added int NOT NULL, skipped int NOT NULL);
CREATE TABLE IF NOT EXISTS incoming_images (
    id bigserial PRIMARY KEY, batch_id int NOT NULL REFERENCES incoming_batches(id),
    entity_id text NOT NULL, entity_name text NOT NULL, name_fold text NOT NULL, leaf_label text NOT NULL,
    image_url text NOT NULL, width int, height int, page_url text NOT NULL, page_title text NOT NULL,
    image_domain text NOT NULL, mo_ta text NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'yes', 'no')),
    decided_by text, decided_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (entity_id, image_url));
CREATE INDEX IF NOT EXISTS incoming_images_status ON incoming_images (status, entity_id);
CREATE TABLE IF NOT EXISTS incoming_decision_log (
    id bigserial PRIMARY KEY, image_id bigint NOT NULL, status text NOT NULL, decided_by text NOT NULL,
    decided_at timestamptz NOT NULL DEFAULT now(), via text NOT NULL);
"""
_STATUS_SQL = {"pending": "status = 'pending'", "yes": "status = 'yes'", "no": "status = 'no'", "all": "true"}


def init() -> None:
    with db.tx() as conn:
        conn.execute(SCHEMA)


def _int(v) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def clean_item(raw: dict) -> tuple[dict | None, str]:
    """One pushed image -> (row, "") or (None, reason)."""
    item = {f: str(raw.get(f) or "").strip() for f in FIELDS}
    if not item["entity_id"] or not item["entity_name"]:
        return None, "thiếu entity_id hoặc entity_name"
    if not item["image_url"].startswith(("http://", "https://")):
        return None, "image_url phải là link http(s)"
    if len(item["image_url"]) > 2000 or len(item["entity_id"]) > 100 or any(len(v) > 5000 for v in item.values()):
        return None, "giá trị quá dài"
    return item, ""


def add_batch(items: list[dict], name: str, via: str, actor: str) -> dict:
    """Queue pushed images as one batch. Images already queued (same entity and URL) are skipped."""
    if not items:
        return {"batch_id": None, "added": 0, "skipped": 0, "errors": [{"line": 0, "reason": "không có ảnh nào"}], "error_count": 1}
    if len(items) > MAX_BATCH:
        raise ValueError(f"một lô tối đa {MAX_BATCH} ảnh, đang có {len(items)}")
    rows, errors = [], []
    for n, raw in enumerate(items, start=1):
        item, why = clean_item(raw)
        if item:
            rows.append(item)
        else:
            errors.append({"line": n, "reason": why})
    with db.tx() as conn:
        conn.execute(SCHEMA)
        batch = conn.execute("INSERT INTO incoming_batches (name, via, created_by, added, skipped) VALUES (%s, %s, %s, 0, 0) "
                             "RETURNING id", ((name or via)[:200], via, actor)).fetchone()["id"]
        added = 0
        for r in rows:
            added += conn.execute(
                "INSERT INTO incoming_images (batch_id, entity_id, entity_name, name_fold, leaf_label, image_url, width, height, "
                "page_url, page_title, image_domain, mo_ta) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (entity_id, image_url) DO NOTHING",
                (batch, r["entity_id"], r["entity_name"], fold(r["entity_name"]), r["leaf_label"], r["image_url"],
                 _int(r["image_width"]), _int(r["image_height"]), r["page_url"], r["page_title"], r["image_domain"],
                 r["mo_ta"])).rowcount
        skipped = len(rows) - added
        conn.execute("UPDATE incoming_batches SET added = %s, skipped = %s WHERE id = %s", (added, skipped + len(errors), batch))
        db.audit(actor, "incoming_batch", {"batch": batch, "via": via, "added": added, "skipped": skipped,
                                           "errors": len(errors)}, conn=conn)
    return {"batch_id": batch, "added": added, "skipped": skipped, "errors": errors[:50], "error_count": len(errors)}


def parse_csv(data: bytes) -> list[dict]:
    """CSV in the general_10m columns -> items (raises ValueError with a reason to show)."""
    try:
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    except UnicodeDecodeError as exc:
        raise ValueError("file không phải UTF-8 (lưu lại bằng 'CSV UTF-8')") from exc
    missing = {"entity_id", "entity_name", "image_url"} - set(reader.fieldnames or [])
    if missing:
        raise ValueError(f"thiếu cột: {', '.join(sorted(missing))}")
    return list(reader)


def scan_folder(actor: str = "folder", inbox: Path = INBOX) -> list[dict]:
    """Take in every CSV dropped in the inbox folder; each file is moved out once handled (nothing deleted)."""
    if not inbox.exists():
        return []
    out = []
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for path in sorted(inbox.glob("*.csv")):
        try:
            result = add_batch(parse_csv(path.read_bytes()), path.name, "folder", actor)
            dest = inbox / "done"
        except ValueError as exc:
            result = {"error": str(exc)}
            dest = inbox / "loi"
        dest.mkdir(exist_ok=True)
        target = dest / f"{stamp}_{path.name}"
        shutil.move(str(path), target)
        if "error" in result:
            target.with_suffix(".loi.txt").write_text(result["error"] + "\n", encoding="utf-8")
        out.append({"file": path.name, **result})
    return out


def stats(last_sync: str | None = None) -> dict:
    with db.tx() as conn:
        conn.execute(SCHEMA)
        c = conn.execute("SELECT count(*) FILTER (WHERE status = 'pending') AS pending, count(*) FILTER (WHERE status = 'yes') AS yes, "
                         "count(*) FILTER (WHERE status = 'no') AS no FROM incoming_images").fetchone()
        waiting = conn.execute("SELECT count(*) AS n FROM incoming_images WHERE status = 'yes' AND "
                               "(%s::timestamptz IS NULL OR decided_at > %s::timestamptz)", (last_sync, last_sync)).fetchone()["n"]
        batches = conn.execute("SELECT b.*, count(i.id) FILTER (WHERE i.status = 'pending') AS pending FROM incoming_batches b "
                               "LEFT JOIN incoming_images i ON i.batch_id = b.id GROUP BY b.id ORDER BY b.id DESC LIMIT 50").fetchall()
    return {**c, "waiting_for_pipeline": waiting, "last_sync": last_sync, "batches": batches, "inbox": str(INBOX)}


def _filters(status: str, q: str, batch: int | None) -> tuple[str, dict]:
    where = [_STATUS_SQL[status], "(%(q)s = '' OR name_fold LIKE %(like)s)", "(%(b)s::int IS NULL OR batch_id = %(b)s::int)"]
    return " AND ".join(where), {"q": fold(q), "like": f"%{fold(q)}%", "b": batch}


def entities(status: str = "pending", q: str = "", batch: int | None = None, offset: int = 0, limit: int = 50) -> list[dict]:
    where, args = _filters(status, q, batch)
    with db.tx() as conn:
        conn.execute(SCHEMA)
        return conn.execute(
            f"SELECT entity_id, max(entity_name) AS entity_name, max(leaf_label) AS leaf_label, count(*) AS total, "
            f"count(*) FILTER (WHERE status = 'pending') AS pending, count(*) FILTER (WHERE status = 'yes') AS yes, "
            f"count(*) FILTER (WHERE status = 'no') AS no FROM incoming_images WHERE {where} GROUP BY entity_id "
            f"ORDER BY count(*) DESC, max(entity_name) LIMIT %(limit)s OFFSET %(offset)s",
            {**args, "limit": limit, "offset": offset}).fetchall()


def images(entity_id: str, status: str = "all", batch: int | None = None) -> list[dict]:
    where, args = _filters(status, "", batch)
    with db.tx() as conn:
        return conn.execute(f"SELECT * FROM incoming_images WHERE entity_id = %(e)s AND {where} "
                            "ORDER BY status = 'pending' DESC, id LIMIT 500", {**args, "e": entity_id}).fetchall()


def decide(ids: list[int], status: str, actor: str, via: str = "web", conn=None) -> int:
    if status not in ("yes", "no"):
        raise ValueError("approve must be yes or no")

    def run(c) -> int:
        done = c.execute("UPDATE incoming_images SET status = %s, decided_by = %s, decided_at = now() "
                         "WHERE id = ANY(%s) RETURNING id", (status, actor, list(ids))).fetchall()
        for r in done:
            c.execute("INSERT INTO incoming_decision_log (image_id, status, decided_by, via) VALUES (%s, %s, %s, %s)",
                      (r["id"], status, actor, via))
        return len(done)

    if conn is not None:
        return run(conn)
    with db.tx() as c:
        return run(c)


def history(limit: int = 100) -> list[dict]:
    with db.tx() as conn:
        conn.execute(SCHEMA)
        return conn.execute("SELECT l.*, i.entity_name, i.image_url FROM incoming_decision_log l "
                            "JOIN incoming_images i ON i.id = l.image_id ORDER BY l.id DESC LIMIT %s", (limit,)).fetchall()


def approved_rows() -> list[dict]:
    """Approved images as rows in the review CSV columns, for ingest.sync."""
    with db.tx() as conn:
        conn.execute(SCHEMA)
        rows = conn.execute("SELECT * FROM incoming_images WHERE status = 'yes' ORDER BY id").fetchall()
    return [{"entity_id": r["entity_id"], "entity_name": r["entity_name"], "leaf_label": r["leaf_label"],
             "image_url": r["image_url"], "image_width": str(r["width"] or ""), "image_height": str(r["height"] or ""),
             "page_url": r["page_url"], "page_title": r["page_title"], "image_domain": r["image_domain"],
             "mo_ta": r["mo_ta"], "approve": "yes"} for r in rows]


# ---- CSV round trip of decisions: download, fill the approve column, upload

EXPORT_COLUMNS = ["id", "batch_id", "entity_id", "entity_name", "image_url", "page_url", "mo_ta", "approve", "decided_by", "decided_at"]


def export_csv(status: str = "all", q: str = "", batch: int | None = None) -> str:
    where, args = _filters(status, q, batch)
    with db.tx() as conn:
        conn.execute(SCHEMA)
        rows = conn.execute(f"SELECT * FROM incoming_images WHERE {where} ORDER BY id", args).fetchall()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(EXPORT_COLUMNS)
    for r in rows:
        r = {**r, "approve": "" if r["status"] == "pending" else r["status"]}
        w.writerow([_cell(r.get(c)) for c in EXPORT_COLUMNS])
    return "﻿" + out.getvalue()


def import_csv(data: bytes, actor: str, apply: bool = False) -> dict:
    """Edited export: rows whose approve is yes / no and differs from now. Checked first; applied only without errors."""
    def fail(reason):
        return {"rows": 0, "to_yes": 0, "to_no": 0, "unchanged": 0, "errors": [{"line": 0, "reason": reason}],
                "error_count": 1, "applied": 0}
    try:
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    except UnicodeDecodeError:
        return fail("file không phải UTF-8 (lưu lại bằng 'CSV UTF-8')")
    if not {"id", "approve"} <= set(reader.fieldnames or []):
        return fail("thiếu cột id hoặc approve")
    wanted, errors = [], []
    for line, r in enumerate(reader, start=2):
        a = _uncell(r.get("approve")).lower()
        if not a:
            continue
        if a not in ("yes", "no") or not _uncell(r.get("id")).isdigit():
            errors.append({"line": line, "reason": f"approve phải là yes/no và id là số (đang là “{a[:20]}”)"})
            continue
        wanted.append((line, int(_uncell(r["id"])), a))
    with db.tx() as conn:
        now = {r["id"]: r["status"] for r in conn.execute("SELECT id, status FROM incoming_images WHERE id = ANY(%s)",
                                                           ([w[1] for w in wanted],)).fetchall()} if wanted else {}
        changes = {"yes": [], "no": []}
        unchanged = 0
        for line, i, a in wanted:
            if i not in now:
                errors.append({"line": line, "reason": f"không có ảnh id {i}"})
            elif now[i] == a:
                unchanged += 1
            else:
                changes[a].append(i)
        applied = 0
        if apply and not errors:
            applied = sum(decide(ids, a, actor, "csv", conn) for a, ids in changes.items() if ids)
    return {"rows": len(wanted), "to_yes": len(changes["yes"]), "to_no": len(changes["no"]), "unchanged": unchanged,
            "errors": errors[:50], "error_count": len(errors), "applied": applied}


def main() -> int:
    cmd = sys.argv[1:2]
    if cmd == ["scan-folder"]:
        print(json.dumps(scan_folder(), default=str, ensure_ascii=False))
        return 0
    if cmd == ["stats"]:
        print(json.dumps(stats(), default=str, ensure_ascii=False, indent=1))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
