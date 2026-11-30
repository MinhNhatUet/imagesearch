"""The graph seen in one admin system (user 28/11: two modes, the old 63 provinces or the new 34).

LOCATED_IN edges of the 2025 system carry era="2025", edges of both systems era="both" (graph2.legacy):
each new province shares the place node of the same-named old one, so the systems differ only in edges.
  cu   the 2025 edges are hidden.
  moi  a place that exists in the 2025 system keeps only its 2025 edges. An abolished province
       ("Hải Dương") is still found by its name (incoming edges), but an entity placed in the 2025
       system no longer points to it, so "cùng tỉnh với X" means X's new province.
Edges to districts and old communes are kept in both modes (no 2025 counterpart).
"""
from __future__ import annotations

import threading

from .. import config

MODES = ("cu", "moi")
NEW, BOTH = "2025", "both"


def era_sets(edges) -> tuple[set[str], set[str]]:
    """(places of the 2025 system, entities placed in it) from LOCATED_IN edges."""
    new = [e for e in edges if e.get("era") in (NEW, BOTH) and e["dst"].startswith("place:")]
    return {e["dst"] for e in new}, {e["src"] for e in new}


def keep(e: dict, mode: str, new_places: set[str], has_new: set[str], side: str) -> bool:
    """side: "out" when listed from the entity, "in" when listed from the place."""
    if e.get("predicate", "LOCATED_IN") != "LOCATED_IN":
        return True
    if mode == "cu":
        return e.get("era") != NEW
    if e.get("era") in (NEW, BOTH) or not e["dst"].startswith("place:"):
        return True
    if e["dst"] in new_places:
        return False
    return side == "in" or e["src"] not in has_new


class EraView:
    """A graph store (memory or Neo4j) with the LOCATED_IN edges of one mode; the rest passes through.

    Edges of the default tenant are read once per predicate (store.edges_of, the same filter as its
    lookups) and then served from memory (28/11): a Neo4j round trip per node was most of the graph
    plans' time at 10 concurrent requests. A reload builds a new view, as it builds a new store.
    shortcut: default tenant only, like MultiHop's other indexes; other tenants go to the store.
    """

    def __init__(self, store, mode: str):
        assert mode in MODES, mode
        self._store, self.mode = store, mode
        self.new_places, self.has_new = era_sets(store.edges_of("LOCATED_IN", config.DEFAULT_TENANT))
        self._index: dict[str, tuple[dict, dict]] = {}  # predicate -> (out by src, in by dst)
        self._lock = threading.Lock()

    def warm(self) -> int:
        """Read every predicate now (at reload), so no user request pays for the first read (28/11: the
        first searches after a restart took ~500 ms). Returns the number of predicates."""
        query = getattr(self._store, "_query", None)
        if query is not None:  # Neo4j
            preds = [r["t"] for r in query("CALL db.relationshipTypes() YIELD relationshipType AS t RETURN t")]
        else:  # memory store: (node, predicate) keys
            preds = sorted({p for (_, p) in getattr(self._store, "out", {})})
        for p in preds:
            self._of(p)
        return len(preds)

    def __getattr__(self, name):
        return getattr(self._store, name)

    def _f(self, edges: list[dict], side: str) -> list[dict]:
        return [e for e in edges if keep(e, self.mode, self.new_places, self.has_new, side)]

    def _of(self, predicate: str) -> tuple[dict, dict]:
        idx = self._index.get(predicate)
        if idx is None:
            out: dict[str, list[dict]] = {}
            into: dict[str, list[dict]] = {}
            for e in self._store.edges_of(predicate, config.DEFAULT_TENANT):
                e = {**e, "predicate": predicate}
                if keep(e, self.mode, self.new_places, self.has_new, "out"):
                    out.setdefault(e["src"], []).append(e)
                if keep(e, self.mode, self.new_places, self.has_new, "in"):
                    into.setdefault(e["dst"], []).append(e)
            with self._lock:
                idx = self._index.setdefault(predicate, (out, into))
        return idx

    def outgoing(self, node: str, predicate: str, tenant: str) -> list[dict]:
        if tenant == config.DEFAULT_TENANT:
            return self._of(predicate)[0].get(node, [])
        return self._f(self._store.outgoing(node, predicate, tenant), "out")

    def incoming(self, node: str, predicate: str, tenant: str) -> list[dict]:
        if tenant == config.DEFAULT_TENANT:
            return self._of(predicate)[1].get(node, [])
        return self._f(self._store.incoming(node, predicate, tenant), "in")

    def edges_of(self, predicate: str, tenant: str) -> list[dict]:
        if tenant == config.DEFAULT_TENANT:
            return [e for es in self._of(predicate)[0].values() for e in es]
        return self._f(self._store.edges_of(predicate, tenant), "out")

    def two_hop(self, anchor: str, predicate: str, tenant: str) -> list[tuple[str, str]]:
        return [(h1["dst"], h2["src"]) for h1 in self.outgoing(anchor, predicate, tenant)
                for h2 in self.incoming(h1["dst"], predicate, tenant)]
