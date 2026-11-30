"""Each user's own search history (table search_history, created by db.init) (text searches), for the search box: recent searches and suggestions.

Only the user can see or delete it (API /api/me/history). The service token account keeps none."""
from __future__ import annotations

from . import db
from .suggest import fold

KEEP = 200  # searches kept per user; older ones are dropped



def clean(q: str) -> str:
    return " ".join((q or "").split())[:300]


def record(username: str, q: str) -> None:
    q = clean(q)
    if not q or not username:
        return
    with db.tx() as conn:
        # the same search typed with other capitals counts once: keep the latest spelling and its count
        prev = conn.execute("DELETE FROM search_history WHERE username = %s AND lower(query) = lower(%s) AND query <> %s "
                            "RETURNING times", (username, q, q)).fetchall()
        conn.execute("INSERT INTO search_history (username, query, times) VALUES (%s, %s, %s) ON CONFLICT (username, query) "
                     "DO UPDATE SET times = search_history.times + 1, last_at = now()",
                     (username, q, 1 + sum(r["times"] for r in prev)))
        conn.execute("DELETE FROM search_history WHERE username = %s AND query NOT IN (SELECT query FROM search_history "
                     "WHERE username = %s ORDER BY last_at DESC LIMIT %s)", (username, username, KEEP))


def recent(username: str, q: str = "", limit: int = 8) -> list[str]:
    """Latest searches first; with `q`, only those containing it (accents and case ignored), prefix matches first."""
    with db.tx() as conn:
        rows = [r["query"] for r in conn.execute("SELECT query FROM search_history WHERE username = %s ORDER BY last_at DESC",
                                                 (username,)).fetchall()]
    f = fold(q)
    if not f:
        return rows[:limit]
    hits = [r for r in rows if f in fold(r) and fold(r) != f]
    return sorted(hits, key=lambda r: not fold(r).startswith(f))[:limit]  # stable: keeps recency inside each group


def delete(username: str, q: str | None = None) -> int:
    """Delete one search (q) or the whole history (q=None). Returns how many were deleted."""
    with db.tx() as conn:
        if q is None:
            return conn.execute("DELETE FROM search_history WHERE username = %s", (username,)).rowcount
        return conn.execute("DELETE FROM search_history WHERE username = %s AND query = %s", (username, clean(q))).rowcount
