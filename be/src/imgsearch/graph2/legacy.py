"""Write db/graph2 in the schema search/multihop.py and graph/store.py read (db/graph/*.jsonl), so the
existing router, the Neo4j loader and the evaluators run on the PA1 graph unchanged.

graph2 -> served schema:
  entity            entity:<id>                 (year_built kept as int when it is one)
  tinh              place:<fold(gazetteer name)> kind place (gazetteer.REGIONS address provinces this way)
  huyen / xa        admin:<code>                kind admin, label with its type word, province = gazetteer name
  giao_xu / giao_hat / giao_phan   parish: / deanery: / member:diocese:  (diocese label "GP X" / "TGP X")
  type              group:<fold(leaf)> per leaf, SUBCLASS_OF type:<fold(short type)> and its parent types
  WORSHIPS / COMMEMORATES / NAMED_AFTER  -> COMMEMORATES;  DEVELOPED_BY -> BUILT_BY
  BRAND             MEMBER_OF member:item:<brand> + PART_OF org:<brand>;  PASSES_THROUGH -> LOCATED_IN place
  SAME_AS (pairs)   both records -> SAME_PLACE same_place:pair:<id>;  street address -> ADDRESS text:<...>
Every edge keeps tier, reviewed and the evidence (evidence_source, evidence_text) and gets tenant_id.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.graph2.legacy
"""
from __future__ import annotations

import collections
import json
import shutil

from .. import config
from ..graph import gazetteer
from ..search.entities import fold
from .build import ARTICLE_PROPS, OUT as SRC, strip_level

DST = config.DATA / "graph"
T = config.DEFAULT_TENANT
ARCH = {"ha noi", "hue", "thanh pho ho chi minh", "tp ho chi minh"}


def run() -> dict:
    nodes = {json.loads(l)["id"]: json.loads(l) for l in open(SRC / "nodes.jsonl", encoding="utf-8")}
    edges = [json.loads(l) for l in open(SRC / "edges.jsonl", encoding="utf-8")]
    gaz = {strip_level(p.replace("TP ", "")): p for p in gazetteer.PROVINCES}
    province_of = {}  # graph2 huyen/xa id -> gazetteer province name
    parent = {e["src"]: e["dst"] for e in edges if e["predicate"] == "PART_OF" and nodes[e["src"]]["kind"] in ("xa", "huyen")}
    for nid, n in nodes.items():
        if n["kind"] in ("xa", "huyen"):
            t = parent.get(nid) if n["kind"] == "huyen" else parent.get(parent.get(nid, ""), "")
            province_of[nid] = gaz.get(strip_level(nodes.get(t, {}).get("label", "")))
    new_parent = {e["src"]: e["dst"] for e in edges if e["predicate"] == "PART_OF" and nodes[e["src"]]["kind"] == "xa_moi"}
    out_n: dict[str, dict] = {}
    out_e: list[dict] = []
    seen: dict = {}  # (src, predicate, dst) -> edge

    def node(nid, kind, label, **props):
        out_n.setdefault(nid, {"id": nid, "kind": kind, "label": label, "tenant_id": T, **{k: v for k, v in props.items() if v is not None}})
        return nid

    def edge(s, p, o, e=None, **extra):
        if (s, p, o) in seen:
            # a new province shares the old one's place node: an entity in both is one edge of both eras
            if seen[(s, p, o)].get("era", "") != extra.get("era", ""):
                seen[(s, p, o)]["era"] = "both"
            return
        d = seen[(s, p, o)] = {"src": s, "predicate": p, "dst": o, "tenant_id": T,
             "evidence_source": (e or {}).get("source", "graph2"), "evidence_text": (e or {}).get("evidence", "")}
        for k in ("tier", "reviewed", "derived", "review_source"):
            if e and k in e:
                d[k] = e[k]
        d.update(extra)
        out_e.append(d)

    def diocese_label(label):
        core = label
        for pre in ("Tổng Giáo phận ", "Tổng giáo phận ", "Giáo phận ", "TGP ", "GP "):
            if core.startswith(pre):
                core = core[len(pre):]
                break
        return ("TGP " if fold(core) in ARCH or label.lower().startswith(("tổng", "tgp")) else "GP ") + core

    def mapped(nid):
        n = nodes[nid]
        k = n["kind"]
        if k == "entity":
            props = {key: n[key] for key in ("so_nha_duong", "lat", "lon", "coord_precision", "coord_source", "h3_r7", "h3_r9",
                                             "group", "leaf", "aliases", *ARTICLE_PROPS.values())
                     if key in n}
            y = n.get("year_built")
            if isinstance(y, str) and y.isdigit():
                y = int(y)
            if isinstance(y, int):
                props["year_built"], props["year_built_source"] = y, n.get("year_built_source")
            return node("entity:" + nid, "entity", n["label"], **props)
        if k == "tinh":
            p = gaz.get(strip_level(n["label"]))
            return p and node("place:" + fold(p), "place", p, full_name=n["label"])
        if k in ("huyen", "xa"):
            return node("admin:" + nid.split(":", 1)[1], "admin", n["label"], level=k, province=province_of.get(nid))
        if k == "tinh_moi":  # the 34 new provinces all keep an old province's name: one place node for both eras
            old = n.get("old_same")
            return mapped(old) if old else node("place:" + fold(strip_level(n["label"])), "place", n["label"], era="2025")
        if k == "xa_moi":
            prov = mapped(new_parent[nid])
            return node("admin:2025-" + nid.split(":", 1)[1], "admin", n["label"], level="xa", era="2025",
                        province=out_n[prov]["label"] if prov else None, lat=n.get("lat"), lon=n.get("lon"))
        if k == "h3_cell":
            return node(nid, "cell", n["label"], res=n.get("res"), ring1=n.get("ring1"))
        if k == "giao_phan":
            lab = diocese_label(n["label"])
            return node("member:diocese:" + fold(lab), "member", lab)
        if k == "giao_hat":
            return node("deanery:" + nid.split(":", 1)[1], "deanery", n["label"])
        if k == "giao_xu":
            return node("parish:" + nid.split(":", 1)[1], "parish", n["label"])
        if k == "person":
            return node(nid, "person", n["label"], qid=n.get("qid"),
                        **{x: n[x] for x in ("aliases", "birth_year", "death_year", "occupations", "positions") if n.get(x)})
        if k == "dynasty":
            return node(nid, "dynasty", n["label"])
        if k == "org":
            return node("org:" + fold(n["label"]), "org", n["label"])
        if k == "complex":
            return node(nid, "complex", n["label"], aliases=n.get("aliases"))
        if k == "place_group":
            return node("same_place:" + nid.split(":", 1)[1], "place_group", n["label"], aliases=n.get("aliases"))
        if k == "type":
            return node("type:" + fold(n["label"]), "type", n["label"])
        if k == "value":
            return node(nid, "value", n["label"], value_kind=n.get("value_kind"))
        return None  # vung / mien / nhom: regions come from gazetteer.REGIONS over place nodes

    # the type tree of each graph2 type (no group node), for group -SUBCLASS_OF-> type and its parents
    type_parent = {e["src"]: e["dst"] for e in edges if e["predicate"] == "SUBCLASS_OF" and nodes[e["src"]]["kind"] == "type"
                   and nodes[e["dst"]]["kind"] == "type"}
    for e in edges:
        s, o, p = e["src"], e["dst"], e["predicate"]
        ks, ko = nodes[s]["kind"], nodes[o]["kind"]
        if ks == "entity" and p == "INSTANCE_OF" and ko == "type" and not e["derived"]:
            ent = mapped(s)
            leaf = nodes[s]["leaf"]
            grp = node("group:" + fold(leaf)[:120], "group", leaf)
            edge(ent, "INSTANCE_OF", grp, e)
            t, hops = o, 0
            while t and hops < 6:
                edge(grp, "SUBCLASS_OF", mapped(t), e)
                t, hops = type_parent.get(t), hops + 1
            continue
        if ks == "entity" and p in ("LOCATED_IN", "PASSES_THROUGH") and ko in ("tinh", "huyen", "xa", "tinh_moi", "xa_moi"):
            dst = mapped(o)
            if dst:
                edge(mapped(s), "LOCATED_IN", dst, e, **({"era": "2025"} if ko.endswith("_moi") else {}))
            continue
        if p in ("MERGED_INTO", "SPLIT_INTO", "CO_LOCATED_IN"):
            a, b = mapped(s), mapped(o)
            if a and b and a != b:  # "Cần Thơ" (old) MERGED_INTO "Cần Thơ" (new) is the same place node
                edge(a, p, b, e)
            continue
        if ks in ("xa", "huyen", "xa_moi") and p == "PART_OF":
            dst = mapped(o)
            if dst:
                edge(mapped(s), "PART_OF", dst, e)
            continue
        if p == "PART_OF" and ks in ("entity", "giao_xu", "giao_hat") and ko in ("giao_xu", "giao_hat", "giao_phan"):
            if ks == "entity" and ko == "giao_phan":
                edge(mapped(s), "MEMBER_OF", mapped(o), e)
            if ks != "entity" or ko == "giao_xu":  # entity -> parish only; parish -> deanery -> diocese
                edge(mapped(s), "PART_OF", mapped(o), e)
            continue
        if ks == "giao_hat" or ks == "giao_xu":
            continue
        if p == "PART_OF" and ks == "entity" and ko in ("entity", "complex"):
            edge(mapped(s), "PART_OF", mapped(o), e)
        elif p == "SAME_PLACE":
            edge(mapped(s), "SAME_PLACE", mapped(o), e)
        elif p == "SAME_AS":
            grp = node(f"same_place:pair:{s}", "place_group", nodes[s]["label"])
            edge(mapped(s), "SAME_PLACE", grp, e)
            edge(mapped(o), "SAME_PLACE", grp, e)
        elif p in ("WORSHIPS", "COMMEMORATES", "NAMED_AFTER"):
            edge(mapped(s), "COMMEMORATES", mapped(o), e, relation=p)
        elif p in ("CHILD_OF", "MEMBER_OF_DYNASTY", "SPOUSE_OF"):
            edge(mapped(s), p, mapped(o), e, **({"role": e["role"]} if e.get("role") else {}))
        elif p in ("DEVELOPED_BY", "CONTRACTED_BY"):  # "do X xây" (search ORG_PREDICATES) covers owner and contractor
            edge(mapped(s), "BUILT_BY", mapped(o), e, relation=p)
        elif p == "BRAND":
            item = node("member:item:" + fold(nodes[o]["label"]), "member", nodes[o]["label"])
            edge(mapped(s), "MEMBER_OF", item, e)
            edge(mapped(s), "PART_OF", mapped(o), e)
        elif p == "SUBSIDIARY_OF":
            edge(mapped(s), "PART_OF", mapped(o), e)
        elif p == "RELATED_TO":
            edge(mapped(s), p, mapped(o), e, role=e.get("role"))
        elif p == "CO_OCCURS_WITH":
            edge(mapped(s), p, mapped(o), e, weight=e.get("weight"))
        elif p.startswith("HAS_") or p in ("OF_ETHNIC", "IN_PERIOD", "RANKED_BY", "PART_OF_PROJECT", "ON_ROUTE", "IN_PORT_GROUP",
                                            "IN_INDUSTRIAL_PARK", "IN_WATERBODY", "DESIGNED_BY", "HOME_OF", "OPERATED_BY",
                                            "CREATED_BY", "FOUNDED_BY"):
            edge(mapped(s), p, mapped(o), e)
        elif p == "SUBCLASS_OF" and ks == ko == "value":
            edge(mapped(s), "PART_OF", mapped(o), e)

    # street address text, as the address forms read it ("144 bui huu nghia")
    located = collections.defaultdict(dict)
    for e in edges:
        if e["predicate"] == "LOCATED_IN" and nodes[e["src"]]["kind"] == "entity":
            located[e["src"]][nodes[e["dst"]]["kind"]] = nodes[e["dst"]]["label"]
    for eid, n in nodes.items():
        if n["kind"] == "entity" and n.get("so_nha_duong"):
            parts = [n["so_nha_duong"]] + [located[eid].get(k) for k in ("xa", "huyen", "tinh") if located[eid].get(k)]
            text = ", ".join(parts)
            edge(mapped(eid), "ADDRESS", node("text:" + fold(text)[:200], "text", text),
                 {"source": "entity_dia_chi_day_du.csv", "evidence": text, "tier": "T0", "reviewed": True})
    for nid in [n for n in nodes if nodes[n]["kind"] == "entity"]:
        mapped(nid)  # every entity, also those with no edge
    # no image nodes since 28/11 (user): image -> entity links live in current/images.jsonl (records.images_of_entities)
    # "<word> nhất" in an entity's own page title ("lớn nhất Đông Dương"): graph2 has no such step and search
    # ranks "to nhất / cổ nhất ..." by these SUPERLATIVE edges (lost with the switch to graph2, put back 30/11)
    from .. import records
    from ..graph.build import add_superlatives
    images = records.load_images()
    ents = {l["entity_id"]: (l["entity_name"], l["leaf_label"]) for r in images for l in r["links"]}
    add_superlatives(images, ents, lambda nid, kind, label: node(nid, kind, label),
                     lambda s, p, o, source, text, **extra: edge(s, p, o, {"source": source, "evidence": text}, **extra))
    # sizes for "cao / to / dài / rộng nhất" (external.sizes: Wikidata, else article attributes)
    sizes_file = config.DATA / "external" / "wikidata" / "sizes.jsonl"
    for line in open(sizes_file, encoding="utf-8") if sizes_file.exists() else []:
        s = json.loads(line)
        n = out_n.get("entity:" + s["entity_id"])
        if n is not None:
            keys = ("height_m", "area_m2", "length_m", "floors", "year_built")
            n.update({k: s[k] for k in keys + tuple("in_" + k for k in keys) if k in s})  # in_*: of what it is part of
            if "year_built" in s:  # Wikidata's year beats the one the articles give
                n["year_built_source"] = f"Wikidata {s['qid']}" + (" (trùng tên)" if s.get("via") else "")
            n["size_source"] = s.get("height_note") or s.get("source", "")
    missing =[e for e in out_e if e["src"] not in out_n or e["dst"] not in out_n]
    if missing:
        raise SystemExit(f"legacy export: {len(missing)} edges to unknown nodes, e.g. {missing[0]}")
    tmp = DST.with_name("graph.tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with open(tmp / "nodes.jsonl", "w", encoding="utf-8") as fh:
        for n in out_n.values():
            fh.write(json.dumps(n, ensure_ascii=False) + "\n")
    with open(tmp / "edges.jsonl", "w", encoding="utf-8") as fh:
        for e in out_e:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    stats = {"source": "graph2", "nodes": dict(collections.Counter(n["kind"] for n in out_n.values())),
             "edges": dict(collections.Counter(e["predicate"] for e in out_e)), "n_nodes": len(out_n), "n_edges": len(out_e)}
    (tmp / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    if DST.exists():
        prev = DST.with_name("graph.prev")
        shutil.rmtree(prev, ignore_errors=True)
        DST.rename(prev)
    tmp.rename(DST)
    return stats


def main() -> int:
    print(json.dumps(run(), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
