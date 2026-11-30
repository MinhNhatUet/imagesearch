"""PostgreSQL: users and sessions, the review inbox, an audit log, and the serving copy of the data
the API keeps in memory (images, entities, attributes, wiki pages, name corrections).

Files under data/ stay the build output of the pipeline; `load-data` copies them in. Human
answers (review_items, entity_corrections) exist only here, so back the database up
(`docker compose exec postgres pg_dump -U imgsearch imgsearch`).

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.db init        (create tables)
      ... db load-data   (copy db/current, db/attributes, wiki knowledge, corrections)
"""
from __future__ import annotations

import json
import sys
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            serial PRIMARY KEY,
    username      text UNIQUE NOT NULL CHECK (username ~ '^[a-z0-9_.-]{3,40}$'),
    password_hash text NOT NULL,
    role          text NOT NULL CHECK (role IN ('user', 'admin')),
    disabled      boolean NOT NULL DEFAULT false,
    failed_logins integer NOT NULL DEFAULT 0,
    locked_until  timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    password_changed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash  text PRIMARY KEY,
    user_id     integer NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    csrf_token  text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL,
    last_seen   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS audit_log (
    id      bigserial PRIMARY KEY,
    at      timestamptz NOT NULL DEFAULT now(),
    actor   text NOT NULL,
    action  text NOT NULL,
    detail  jsonb NOT NULL DEFAULT '{}'::jsonb,
    ip      text
);
CREATE TABLE IF NOT EXISTS review_items (
    queue       text NOT NULL,
    item_key    text NOT NULL,
    payload     jsonb NOT NULL,
    active      boolean NOT NULL DEFAULT true,
    answer      text,
    answered_by text,
    answered_at timestamptz,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (queue, item_key)
);
CREATE INDEX IF NOT EXISTS review_pending ON review_items(queue) WHERE active AND answer IS NULL;
CREATE TABLE IF NOT EXISTS entity_corrections (
    entity_id  text PRIMARY KEY,
    data       jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS hidden_images (
    image_id   text PRIMARY KEY CHECK (image_id ~ '^[0-9a-f]{40}$'),
    reason     text NOT NULL DEFAULT '',
    hidden_by  text NOT NULL,
    hidden_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS search_history (
    username text NOT NULL,
    query    text NOT NULL,
    times    int NOT NULL DEFAULT 1,
    last_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (username, query)
);
CREATE TABLE IF NOT EXISTS saved_images (
    username  text NOT NULL,
    image_id  text NOT NULL CHECK (image_id ~ '^[0-9a-f]{40}$'),
    saved_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (username, image_id)
);
CREATE TABLE IF NOT EXISTS serving_images        (image_id  text PRIMARY KEY, data jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS serving_entities      (entity_id text PRIMARY KEY, data jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS serving_entity_attrs  (entity_id text PRIMARY KEY, data jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS serving_image_attrs   (image_id  text PRIMARY KEY, data jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS serving_wiki          (entity_id text PRIMARY KEY, data jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS serving_meta          (key text PRIMARY KEY, value text NOT NULL);
"""


def connect():
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(config.postgres_dsn(), row_factory=dict_row, autocommit=False)


@contextmanager
def tx():
    """One transaction: committed on success, rolled back on error."""
    conn = connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init() -> None:
    with tx() as conn:
        conn.execute(SCHEMA)


def audit(actor: str, action: str, detail: dict | None = None, ip: str | None = None, conn=None) -> None:
    sql = "INSERT INTO audit_log (actor, action, detail, ip) VALUES (%s, %s, %s, %s)"
    args = (actor, action, json.dumps(detail or {}, ensure_ascii=False), ip)
    if conn is not None:
        conn.execute(sql, args)
    else:
        with tx() as c:
            c.execute(sql, args)


# ---------------------------------------------------------------- serving copy of the data

def _jsonl(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


SERVING = {  # table -> (file, key field)
    "serving_images": (config.CURRENT / "images.jsonl", "image_id"),
    "serving_entities": (config.CURRENT / "entities.jsonl", "entity_id"),
    "serving_entity_attrs": (config.DATA / "attributes" / "entities.jsonl", "entity_id"),
    "serving_image_attrs": (config.DATA / "attributes" / "images.jsonl", "image_id"),
    "serving_wiki": (config.DATA / "external" / "wiki" / "knowledge.jsonl", "entity_id"),
}


def load_data() -> dict:
    """Replace the serving tables with the pipeline's files, in one transaction (readers see the
    old copy until commit). Corrections are imported from the JSON file only when the table is
    empty: after that the database is where they are edited."""
    counts = {}
    with tx() as conn:
        for table, (path, key) in SERVING.items():
            rows = _jsonl(path)
            conn.execute(f"TRUNCATE {table}")
            with conn.cursor().copy(f"COPY {table} ({'image_id' if key == 'image_id' else 'entity_id'}, data) FROM STDIN") as cp:
                for r in rows:
                    cp.write_row((r[key], json.dumps(r, ensure_ascii=False)))
            counts[table] = len(rows)
        if conn.execute("SELECT count(*) AS n FROM entity_corrections").fetchone()["n"] == 0:
            from . import corrections
            for c in corrections.load_file():
                conn.execute("INSERT INTO entity_corrections (entity_id, data) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                             (c["entity_id"], json.dumps(c, ensure_ascii=False)))
        conn.execute("INSERT INTO serving_meta VALUES ('loaded_at', now()::text) "
                     "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value")
    return counts


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "init"
    init()
    if cmd == "load-data":
        print(json.dumps(load_data()))
    else:
        print("schema ready")
