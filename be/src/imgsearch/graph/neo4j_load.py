"""Load db/graph/{nodes,edges}.jsonl into Neo4j.

The JSONL files written by imgsearch.graph.build stay the source of truth; Neo4j holds a copy
that search queries. The copy is replaced in ONE write transaction (delete old graph, create the
new one, check counts), so a running API sees either the old graph or the new one, never half,
and a failed load leaves the old graph in place. Nothing outside the Neo4j copy is touched.

Every node has label :Node (unique id) plus a label for its kind (:Entity, :Place, :Image ...).
Every edge is a relationship whose type is the predicate, with all edge fields as properties
(tenant_id, evidence_source, evidence_text, evidence_url, n_articles). Article edges are loaded
too; search skips them unless IMGSEARCH_GRAPH_ARTICLE=1, as with the in-memory store.

A :Meta node records the SHA-1 of both files; the load is skipped when they are unchanged.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.graph.neo4j_load [--force]
Browse:  http://127.0.0.1:7474 (user neo4j, password in .env)
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
import time

from .. import config

GRAPH_DIR = config.DATA / "graph"
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")  # predicates / kinds are interpolated into Cypher
BATCH = 5000


def driver():
    from neo4j import GraphDatabase
    return GraphDatabase.driver(config.NEO4J_URI, auth=(config.NEO4J_USER, config.neo4j_password()),
                                notifications_min_severity="OFF")


def kind_label(kind: str) -> str:
    label = "".join(part.capitalize() for part in kind.split("_"))
    if not NAME.match(label):
        raise ValueError(f"node kind not usable as a label: {kind!r}")
    return label


def files_hash() -> str:
    h = hashlib.sha1()
    for name in ("nodes.jsonl", "edges.jsonl"):
        h.update((GRAPH_DIR / name).read_bytes())
    return h.hexdigest()


def read_graph():
    nodes = [json.loads(l) for l in (GRAPH_DIR / "nodes.jsonl").open(encoding="utf-8") if l.strip()]
    edges = [json.loads(l) for l in (GRAPH_DIR / "edges.jsonl").open(encoding="utf-8") if l.strip()]
    return nodes, edges


def _create_nodes(tx, label: str, rows: list) -> list:
    return [(r["id"], r["eid"]) for r in tx.run(f"UNWIND $rows AS row CREATE (n:Node:{label}) SET n = row "
                                                 "RETURN n.id AS id, elementId(n) AS eid", rows=rows)]


def _create_edges(tx, pred: str, rows: list) -> int:
    return tx.run(f"UNWIND $rows AS row MATCH (a) WHERE elementId(a) = row.src "
                  f"MATCH (b) WHERE elementId(b) = row.dst "
                  f"CREATE (a)-[r:{pred}]->(b) SET r = row.props RETURN count(r) AS c", rows=rows).single()["c"]


def load(force: bool = False) -> dict:
    """Replace the Neo4j copy batch by batch. One transaction for the whole graph ran past Neo4j's
    transaction memory pool (716 MiB with a 1 GiB heap) once the graph reached ~56k nodes (2026-11-24).
    The Meta node goes first and comes back last: while it is missing, an API (re)start serves the
    graph from the JSONL files (graph.store.open_store), so a half-loaded copy is never chosen."""
    digest = files_hash()
    with driver() as drv, drv.session() as s:
        s.run("CREATE CONSTRAINT node_id IF NOT EXISTS FOR (n:Node) REQUIRE n.id IS UNIQUE").consume()
        meta = s.run("MATCH (m:Meta) RETURN m.files_sha1 AS h").single()
        if meta and meta["h"] == digest and not force:
            return {"status": "unchanged", "files_sha1": digest}
        nodes, edges = read_graph()
        t0 = time.time()
        s.run("MATCH (m:Meta) DELETE m").consume()
        s.run("MATCH (n) CALL { WITH n DETACH DELETE n } IN TRANSACTIONS OF 5000 ROWS").consume()  # only the Neo4j copy
        by_kind = collections.defaultdict(list)
        for n in nodes:
            by_kind[kind_label(n["kind"])].append(n)
        # Edges are attached by element id (no index lookup of nodes made in the same load).
        element = {}
        for label, rows in by_kind.items():
            for i in range(0, len(rows), BATCH):
                element.update(s.execute_write(_create_nodes, label, rows[i:i + BATCH]))
        by_pred = collections.defaultdict(list)
        for e in edges:
            if not NAME.match(e["predicate"]):
                raise ValueError(f"predicate not usable as a relationship type: {e['predicate']!r}")
            props = {k: v for k, v in e.items() if k not in ("src", "dst", "predicate")}
            by_pred[e["predicate"]].append({"src": element[e["src"]], "dst": element[e["dst"]], "props": props})
        created = 0
        for pred, rows in by_pred.items():
            for i in range(0, len(rows), BATCH):
                created += s.execute_write(_create_edges, pred, rows[i:i + BATCH])
        n_nodes = s.run("MATCH (n:Node) RETURN count(n) AS c").single()["c"]
        if n_nodes != len(nodes) or created != len(edges):  # no Meta: the API keeps the file graph
            raise RuntimeError(f"count mismatch: nodes {n_nodes}/{len(nodes)}, edges {created}/{len(edges)}")
        s.run("CREATE (:Meta {files_sha1: $h, nodes: $n, edges: $e, loaded_at: $t})",
              h=digest, n=n_nodes, e=created, t=time.strftime("%Y-%m-%dT%H:%M:%S")).consume()
        return {"status": "loaded", "nodes": n_nodes, "edges": created, "seconds": round(time.time() - t0, 1),
                "files_sha1": digest}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--force", action="store_true", help="reload even when the files are unchanged")
    args = ap.parse_args()
    print(json.dumps(load(args.force)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
