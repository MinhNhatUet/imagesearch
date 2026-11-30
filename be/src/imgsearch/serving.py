"""The data the API keeps in memory, read from PostgreSQL (serving_* tables, filled by
`python -m imgsearch.db load-data` in the pipeline); the pipeline's files when the database
cannot be reached. One snapshot per API start / reload, shared by the search indexes.
"""
from __future__ import annotations

import logging

from . import db

log = logging.getLogger("imgsearch.serving")
_snapshot: dict | None = None


def refresh() -> dict:
    """Read every serving table once; returns the new snapshot (source = "postgres" or "files")."""
    global _snapshot
    snap = {"source": "postgres"}
    try:
        with db.tx() as conn:
            for table in db.SERVING:
                snap[table] = [r["data"] for r in conn.execute(f"SELECT data FROM {table}")]
        if not snap["serving_images"]:
            raise RuntimeError("serving tables are empty (run: python -m imgsearch.db load-data)")
    except Exception as exc:  # noqa: BLE001 - database down or not loaded: the files are the fallback
        log.warning("serving data from files: %s", exc)
        snap = {"source": "files", "error": f"{type(exc).__name__}: {exc}"[:200]}
        for table, (path, _) in db.SERVING.items():
            snap[table] = db._jsonl(path)
    _snapshot = snap
    return snap


def _get(table: str) -> list[dict]:
    return (_snapshot or refresh())[table]


def images() -> list[dict]:
    return _get("serving_images")


def entities() -> list[dict]:
    return _get("serving_entities")


def image_attributes() -> list[dict]:
    return _get("serving_image_attrs")


def wiki() -> list[dict]:
    return _get("serving_wiki")


def source() -> str:
    return (_snapshot or {}).get("source", "")
