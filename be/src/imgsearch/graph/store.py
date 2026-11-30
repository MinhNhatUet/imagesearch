"""Semantic graph behind a small interface: neighbours / reverse by predicate, tenant-checked.

Two implementations:
  GraphStore       in-memory, read from db/graph/*.jsonl.
  Neo4jGraphStore  (graph.neo4j_store) the Neo4j copy loaded by graph.neo4j_load; the default
                   since 2026-11-22 (config.GRAPH_BACKEND).
open_store() picks the configured one and falls back to memory when Neo4j cannot be reached.
"""
from __future__ import annotations

import json
import os
from collections import defaultdict

from .. import config

GRAPH_DIR = config.DATA / "graph"
# Edges extracted from source articles are kept in the graph files (for checking in viewer.html)
# but only used by search when this is set, after a person has measured their precision.
# Article edges (graph.build add_article_facts): "1" all, "confident" (default) only the subsets
# judged precise (edge attribute confident; plan doc 8.12 / 8.16), "0" none.
ARTICLE_MODE = os.environ.get("IMGSEARCH_GRAPH_ARTICLE", "confident")
USE_ARTICLE_EDGES = ARTICLE_MODE == "1"
USE_CONFIDENT_ARTICLE_EDGES = ARTICLE_MODE in ("1", "confident")


class GraphStore:
    def __init__(self):
        self.nodes: dict[str, dict] = {}
        self.out: dict[tuple[str, str], list[dict]] = defaultdict(list)
        self.into: dict[tuple[str, str], list[dict]] = defaultdict(list)
        if not (GRAPH_DIR / "edges.jsonl").exists():
            return
        with (GRAPH_DIR / "nodes.jsonl").open(encoding="utf-8") as fh:
            for line in fh:
                n = json.loads(line)
                self.nodes[n["id"]] = n
        with (GRAPH_DIR / "edges.jsonl").open(encoding="utf-8") as fh:
            for line in fh:
                e = json.loads(line)
                if e.get("evidence_source") == "article" and not USE_ARTICLE_EDGES and \
                        not (USE_CONFIDENT_ARTICLE_EDGES and e.get("confident")):
                    continue
                self.out[(e["src"], e["predicate"])].append(e)
                self.into[(e["dst"], e["predicate"])].append(e)

    def outgoing(self, node: str, predicate: str, tenant: str) -> list[dict]:
        return [e for e in self.out.get((node, predicate), []) if e["tenant_id"] == tenant]

    def incoming(self, node: str, predicate: str, tenant: str) -> list[dict]:
        return [e for e in self.into.get((node, predicate), []) if e["tenant_id"] == tenant]

    def two_hop(self, anchor: str, predicate: str, tenant: str) -> list[tuple[str, str]]:
        """(middle, other) for anchor -predicate-> middle <-predicate- other."""
        return [(h1["dst"], h2["src"]) for h1 in self.outgoing(anchor, predicate, tenant)
                for h2 in self.incoming(h1["dst"], predicate, tenant)]

    def edges_of(self, predicate: str, tenant: str) -> list[dict]:
        """Every edge of one predicate (used once at start by search.facts)."""
        return [e for (_, p), es in self.out.items() if p == predicate for e in es if e["tenant_id"] == tenant]

    def label(self, node: str) -> str:
        return self.nodes.get(node, {}).get("label", node)

    def places(self) -> dict[str, str]:
        return {n["label"]: nid for nid, n in self.nodes.items() if n["kind"] == "place"}


def open_store():
    """The configured store, its backend name and, after a fallback, the reason."""
    if config.GRAPH_BACKEND == "neo4j":
        try:
            from .neo4j_store import Neo4jGraphStore
            return Neo4jGraphStore(), "neo4j", ""
        except Exception as exc:  # service unreachable, wrong password, not loaded yet
            return GraphStore(), "memory", f"neo4j unavailable: {type(exc).__name__}: {exc}"[:300]
    return GraphStore(), "memory", ""
