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


_pool = None


@contextmanager
def tx():
    """One transaction: committed on success, rolled back on error. Connections come from a pool: a new one
    to Neon costs ~750 ms (TLS + auth), which every signed-in request would otherwise pay."""
    global _pool
    if _pool is None:
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
        # prepare_threshold=None: no server-side prepared statements, which a pooled (PgBouncer) DSN may not keep;
        # check: a dead idle connection (Neon scaled to zero, pooler timeout) is replaced, not handed out
        _pool = ConnectionPool(config.postgres_dsn(), min_size=1, max_size=10, max_idle=240, open=True,
                               kwargs={"row_factory": dict_row, "autocommit": False, "prepare_threshold": None},
                               check=ConnectionPool.check_connection)
    with _pool.connection() as conn:
        yield conn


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


def _sync_table(conn, table: str, key: str, rows: list[dict]) -> dict:
    """Make `table` equal the rows by writing only what changed: the file goes into a TEMP table (no WAL),
    then delete / update / insert the difference. A full TRUNCATE + COPY every 30 minutes rewrote ~110k rows
    and filled Neon's history storage (30/11–01/12)."""
    conn.execute(f"CREATE TEMP TABLE _new ({key} text PRIMARY KEY, data jsonb NOT NULL) ON COMMIT DROP")
    with conn.cursor().copy(f"COPY _new ({key}, data) FROM STDIN") as cp:
        for r in rows:
            cp.write_row((r[key], json.dumps(r, ensure_ascii=False)))
    out = {"rows": len(rows)}
    out["deleted"] = conn.execute(f"DELETE FROM {table} t WHERE NOT EXISTS (SELECT 1 FROM _new n WHERE n.{key} = t.{key})").rowcount
    out["updated"] = conn.execute(f"UPDATE {table} t SET data = n.data FROM _new n "
                                  f"WHERE t.{key} = n.{key} AND t.data IS DISTINCT FROM n.data").rowcount
    out["inserted"] = conn.execute(f"INSERT INTO {table} ({key}, data) SELECT {key}, data FROM _new n "
                                   f"WHERE NOT EXISTS (SELECT 1 FROM {table} t WHERE t.{key} = n.{key})").rowcount
    conn.execute("DROP TABLE _new")
    return out


def load_data() -> dict:
    """Bring the serving tables in line with the pipeline's files, in one transaction (readers see the
    old copy until commit), writing only the rows that changed. Corrections are imported from the JSON
    file only when the table is empty: after that the database is where they are edited."""
    counts = {}
    with tx() as conn:
        for table, (path, key) in SERVING.items():
            counts[table] = _sync_table(conn, table, key, _jsonl(path))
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
