"""Semantic graph served from Neo4j (same interface as graph.store.GraphStore).

Edges are queried live; node id / kind / label are cached at start (about 33k small records)
because the multi-hop planner scans member and place nodes when it is built and labels every
path step. The cache is refreshed by POST /admin/reload, which update.sh calls after
graph.neo4j_load has replaced the Neo4j copy.

Lookups are cached per store (bounded LRU, IMGSEARCH_NEO4J_CACHE entries, 0 = off). The graph
does not change while a store is open: a reload builds a new store with an empty cache.
Measured 2026-11-22 (22,840 images, concurrency 10): without the cache multi-hop p90 was
398 ms against 211 ms in memory; see plan doc section 8.13.
"""
from __future__ import annotations

import os
import threading
from collections import OrderedDict

from .neo4j_load import NAME, driver, files_hash
from .store import USE_ARTICLE_EDGES, USE_CONFIDENT_ARTICLE_EDGES

CACHE_SIZE = int(os.environ.get("IMGSEARCH_NEO4J_CACHE", "20000"))
_EDGE_FILTER = ("r.tenant_id = $tenant AND ($article OR r.evidence_source <> 'article' "
                "OR ($confident AND r.confident = true))")


def _edge(src: str, predicate: str, dst: str, props: dict) -> dict:
    return {"src": src, "predicate": predicate, "dst": dst, **props}


class Neo4jGraphStore:
    backend = "neo4j"

    def __init__(self):
        self.driver = driver()
        self.driver.verify_connectivity()
        with self.driver.session() as s:
            meta = s.run("MATCH (m:Meta) RETURN m.files_sha1 AS h, m.loaded_at AS t").single()
            if meta is None:
                raise RuntimeError("Neo4j has no graph loaded; run imgsearch.graph.neo4j_load")
            self.loaded_at = meta["t"]
            # The JSONL files changed after the last load: still served, but reported in /healthz.
            self.stale = meta["h"] != files_hash()
            self.nodes = {r["n"]["id"]: dict(r["n"]) for r in s.run("MATCH (n:Node) RETURN n")}
        self._cache: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self.cache_hits = self.cache_misses = 0

    def _cached(self, key: tuple, fetch):
        if CACHE_SIZE <= 0:
            return fetch()
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                self.cache_hits += 1
                return self._cache[key]
        value = fetch()
        with self._lock:
            self.cache_misses += 1
            self._cache[key] = value
            if len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        return value

    def close(self) -> None:
        self.driver.close()

    def _query(self, cypher: str, **params) -> list:
        records, _, _ = self.driver.execute_query(cypher, params, database_="neo4j", routing_="r")
        return records

    @staticmethod
    def _pred(predicate: str) -> str:
        if not NAME.match(predicate):
            raise ValueError(f"bad predicate {predicate!r}")
        return predicate

    def _outgoing(self, node: str, predicate: str, tenant: str) -> list[dict]:
        p = self._pred(predicate)
        rows = self._query(f"MATCH (a:Node {{id: $id}})-[r:{p}]->(b:Node) WHERE {_EDGE_FILTER} "
                           "RETURN b.id AS dst, properties(r) AS props",
                           id=node, tenant=tenant, article=USE_ARTICLE_EDGES,
                           confident=USE_CONFIDENT_ARTICLE_EDGES)
        return [_edge(node, predicate, r["dst"], r["props"]) for r in rows]

    def _incoming(self, node: str, predicate: str, tenant: str) -> list[dict]:
        p = self._pred(predicate)
        rows = self._query(f"MATCH (a:Node)-[r:{p}]->(b:Node {{id: $id}}) WHERE {_EDGE_FILTER} "
                           "RETURN a.id AS src, properties(r) AS props",
                           id=node, tenant=tenant, article=USE_ARTICLE_EDGES,
                           confident=USE_CONFIDENT_ARTICLE_EDGES)
        return [_edge(r["src"], predicate, node, r["props"]) for r in rows]

    def _two_hop(self, anchor: str, predicate: str, tenant: str) -> list[tuple[str, str]]:
        """(middle, other) for anchor -predicate-> middle <-predicate- other, in one round trip."""
        p = self._pred(predicate)
        f2 = _EDGE_FILTER.replace("r.", "r2.")
        rows = self._query(f"MATCH (a:Node {{id: $id}})-[r:{p}]->(m:Node)<-[r2:{p}]-(o:Node) "
                           f"WHERE {_EDGE_FILTER} AND {f2} RETURN m.id AS mid, o.id AS other",
                           id=anchor, tenant=tenant, article=USE_ARTICLE_EDGES,
                           confident=USE_CONFIDENT_ARTICLE_EDGES)
        return [(r["mid"], r["other"]) for r in rows]

    # Results are shared between callers: treat them as read-only.
    def outgoing(self, node: str, predicate: str, tenant: str) -> list[dict]:
        return self._cached(("out", node, predicate, tenant), lambda: self._outgoing(node, predicate, tenant))

    def incoming(self, node: str, predicate: str, tenant: str) -> list[dict]:
        return self._cached(("in", node, predicate, tenant), lambda: self._incoming(node, predicate, tenant))

    def two_hop(self, anchor: str, predicate: str, tenant: str) -> list[tuple[str, str]]:
        return self._cached(("2hop", anchor, predicate, tenant), lambda: self._two_hop(anchor, predicate, tenant))

    def edges_of(self, predicate: str, tenant: str) -> list[dict]:
        """Every edge of one predicate, one round trip (used once at start by search.facts)."""
        p = self._pred(predicate)
        rows = self._query(f"MATCH (a:Node)-[r:{p}]->(b:Node) WHERE {_EDGE_FILTER} "
                           "RETURN a.id AS src, b.id AS dst, properties(r) AS props",
                           tenant=tenant, article=USE_ARTICLE_EDGES, confident=USE_CONFIDENT_ARTICLE_EDGES)
        return [_edge(r["src"], predicate, r["dst"], r["props"]) for r in rows]

    def label(self, node: str) -> str:
        return self.nodes.get(node, {}).get("label", node)

    def places(self) -> dict[str, str]:
        return {n["label"]: nid for nid, n in self.nodes.items() if n["kind"] == "place"}
