"""User-confirmed corrections to entity names (PostgreSQL entity_corrections; the original list in
db/attributes/manual/entity_corrections.json is imported once and kept as fallback).

The review CSV belongs to the user and is never edited; a name that misleads search is
corrected here instead. Each entry: entity_id, extra `names` the entity is known by,
`not_names` that must not link to it, a note and the source (who confirmed it, when).
"""
from __future__ import annotations

import json

from . import config

PATH = config.DATA / "attributes" / "manual" / "entity_corrections.json"


def load_file() -> list[dict]:
    if not PATH.exists():
        return []
    return json.loads(PATH.read_text(encoding="utf-8")).get("corrections", [])


def load() -> list[dict]:
    """Corrections from PostgreSQL (table entity_corrections, where they are edited since
    2026-11-24); the JSON file when the database cannot be reached or is still empty."""
    try:
        from . import db
        with db.tx() as conn:
            rows = [r["data"] for r in conn.execute("SELECT data FROM entity_corrections ORDER BY entity_id")]
        return rows or load_file()
    except Exception:  # noqa: BLE001 - database down: the file is the fallback
        return load_file()
