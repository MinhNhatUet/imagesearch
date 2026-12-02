"""Part 3 of build.py (split under 300 lines, 30/11); import from build, not from here."""
from __future__ import annotations

from . import gazetteer
from .. import config
from .. import records
from ..search.entities import fold
import collections
import json
import re
from .build_p1 import GRAPH_DIR, NON_PLACE_LISTS, VERSION, add_article_facts, add_superlatives, add_wiki_people, entity_note, find_places, norm, note_has_province, parse_label
from .build_p2 import add_wiki_facts, share_within_places


def build() -> dict:
    images = records.load_images()
    entities = {}
    for r in images:
        for link in r["links"]:
            entities[link["entity_id"]] = (link["entity_name"], link["leaf_label"])

    nodes: dict[str, dict] = {}
    edges: list[dict] = []

    def node(nid: str, kind: str, label: str) -> str:
        nodes.setdefault(nid, {"id": nid, "kind": kind, "label": label, "tenant_id": config.DEFAULT_TENANT})
        return nid

    seen_edges: set = set()

    def edge(src: str, pred: str, dst: str, source: str, text: str, **extra) -> None:
        if (src, pred, dst) in seen_edges:
            return
        seen_edges.add((src, pred, dst))
        edges.append({"src": src, "predicate": pred, "dst": dst, "tenant_id": config.DEFAULT_TENANT,
                      "evidence_source": source, "evidence_text": text, **extra})

    from . import admin_tree as _at0
    note_cores = _at0.unit_cores(lambda n: (find_places(n) or [(None,)])[-1][0])
    street_names = frozenset(_at0.known_streets())
    _ao = config.DATA / "attributes" / "manual" / "alias_overrides.json"
    alias_override = json.loads(_ao.read_text(encoding="utf-8")) if _ao.exists() else {}
    groups = {}
    for label in sorted({lab for _, lab in entities.values()}):
        gid = node("group:" + fold(label)[:120], "group", label)
        parsed = parse_label(label)
        kind = next((k for key, k in NON_PLACE_LISTS if key in fold(label)), None)
        tid = node("type:" + fold(parsed["type"]), "type", parsed["type"])
        edge(gid, "SUBCLASS_OF", tid, "leaf_label", label)
        if parsed["scope"]:
            edge(gid, "HAS_SCOPE", node("scope:" + fold(parsed["scope"]), "scope", parsed["scope"]), "leaf_label", label)
        listed = {}
        for item in parsed["items"]:
            places = find_places(item) if kind is None else []
            if places and norm(item) == places[0][1]:
                target = node("place:" + fold(places[0][0]), "place", places[0][0])
            else:
                target = node(f"member:{kind or 'item'}:" + fold(item), "member", item)
            edge(gid, "LISTS", target, "leaf_label", label)
            listed[norm(item)] = target
        groups[label] = (gid, listed, kind)

    for eid, (name, label) in sorted(entities.items()):
        enode = node("entity:" + eid, "entity", name)
        gid, listed, kind = groups[label]
        edge(enode, "INSTANCE_OF", gid, "entity_name+leaf_label", f"{name} | {label}")
        padded = f" {norm(name)} "
        member_spellings, member_spans = set(), []
        for item_norm, target in listed.items():
            start = padded.find(f" {item_norm} ") if len(item_norm) >= 3 else -1
            if start != -1:
                edge(enode, "MEMBER_OF", target, "entity_name", name)
                member_spellings.add(item_norm)
                member_spans.append((start, start + len(item_norm) + 1))
        # Addresses run from small to large ("Ngụy Như Kon Tum, Hà Nội"): earlier place words are
        # often streets named after provinces, so only the right-most place counts.
        # A place word inside a matched non-place member ("TGP Hà Nội" is a diocese) is not a location.
        places = [p for p in find_places(name)
                  if not (kind is not None and (p[1] in member_spellings
                                                or any(a <= p[3] < b for a, b in member_spans)))]
        if places:
            province, _, evidence, _ = places[-1]
            edge(enode, "LOCATED_IN", node("place:" + fold(province), "place", province),
                 "entity_name" if evidence == "literal" else "entity_name+gazetteer", name)
        note = entity_note(name)
        if note and norm(note) not in member_spellings and \
                not any(f" {s} " in f" {norm(note)} " for s in member_spellings):
            from . import admin_tree
            own = places[-1][0] if places else None
            address, rest = [], []
            for part in re.split(r"\s*(?:,|;|—)\s*", note):
                if not part or find_places(part):  # a province: the location rule above has it
                    continue
                kind_ = admin_tree.classify_note(part, own, note_cores, street_names)
                if kind_ == "skip":
                    continue
                kind_ = {"dia_chi": "address", "dac_diem": "feature", "ten_khac": "alias"}.get(
                    alias_override.get(f"{eid}|{fold(part)}"), kind_)  # the user's own call wins
                (address if kind_ == "address" else rest).append((kind_, part))
            if any(find_places(p_) for p_ in re.split(r"\s*(?:,|;|—)\s*", note) if p_) or own:
                # a bracket that names its province ("Cửa Bắc, Hà Nội") is a location phrase: capitalised
                # parts that are not abbreviations ("HĐND") are place names
                address += [(k, p) for k, p in rest if k == "alias" and not p.isupper() and not re.search(r"\d", p)
                            and len(p.split()) <= 3 and p[:1].isupper() and note_has_province(note)]
                rest = [(k, p) for k, p in rest if (k, p) not in address]
            if address:  # names beside a known unit are place names too ("Thái Lão" next to "Hưng Nguyên")
                address += [(k, p) for k, p in rest if k == "alias" and not p.isupper()]
                rest = [(k, p) for k, p in rest if not (k == "alias" and not p.isupper())]
            if address:  # "(Thái Lão, Hưng Nguyên)": an address, lifted to its xã / huyện by link_addresses
                text = ", ".join(p for _, p in address)
                edge(enode, "ADDRESS", node("text:" + fold(text), "text", text), "entity_name", name)
            for kind_, part in rest:
                if find_places(part):  # a province: the location rule above handles it
                    continue
                if kind_ == "alias":
                    edge(enode, "ALIAS", node("text:" + fold(part), "text", part), "entity_name", name)
                else:  # "(cao 72m)", "(giày)": what it is or makes, not another name
                    edge(enode, "HAS_FEATURE", node("text:" + fold(part), "text", part), "entity_name", name)

    # User-confirmed names (db/attributes/manual/entity_corrections.json).
    from .. import corrections
    for c in corrections.load():
        if c["entity_id"] in entities:
            if c.get("display_name"):  # paths show the corrected name; the CSV name stays as source_name
                nodes["entity:" + c["entity_id"]].update(label=c["display_name"], source_name=entities[c["entity_id"]][0])
            for extra in c.get("names", []):
                edge("entity:" + c["entity_id"], "ALIAS", node("text:" + fold(extra), "text", extra),
                     "user_correction", f"{c['note']} ({c['source']})")

    # Provinces filled in for entities whose name has none (attributes.province_fill, 2026-11-25):
    # the user's answers from the judging page, then the suggestions accepted by rule.
    placed = {e["src"] for e in edges if e["predicate"] == "LOCATED_IN" and e["dst"].startswith("place:")}
    for path, source in ((config.DATA / "attributes" / "manual" / "admin_answers.json", "user"),
                         (config.DATA / "attributes" / "manual" / "province_answers.json", "user"),
                         (config.DATA / "attributes" / "province" / "auto.json", "province_auto")):
        if not path.exists():
            continue
        for eid, a in json.loads(path.read_text(encoding="utf-8")).items():
            enode = "entity:" + eid
            # A person's province replaces one read from the name ("Quảng trường Hồ Chí Minh (Vĩnh Yên)"
            # is in Vĩnh Phúc, not TP Hồ Chí Minh).
            target = "place:" + fold(a.get("province") or "")
            if source == "user" and a.get("province") in gazetteer.PROVINCES and enode in placed and \
                    any(e["src"] == enode and e["predicate"] == "LOCATED_IN" and e["dst"].startswith("place:")
                        and e["dst"] != target for e in edges):
                edges[:] = [e for e in edges if not (e["src"] == enode and e["predicate"] == "LOCATED_IN"
                                                     and e["dst"].startswith("place:"))]
                seen_edges.difference_update({k for k in seen_edges if k[0] == enode and k[1] == "LOCATED_IN"})
                placed.discard(enode)
            if eid in entities and enode not in placed and a.get("province") in gazetteer.PROVINCES:
                edge(enode, "LOCATED_IN", node("place:" + fold(a["province"]), "place", a["province"]),
                     source if source == "user" else f"{source}:{a.get('rule', '')}", a.get("evidence", "")[:300])
                placed.add(enode)

    superlatives = add_superlatives(images, entities, node, edge)
    wiki_stats = add_wiki_people(entities, node, edge)

    article_stats = add_article_facts(entities, node, edge, edges)
    # "Tên khác" that are really a xã / huyện / tỉnh (user, 2026-11-25: many unit names stuck in the
    # alias list): the edge becomes an address, which link_addresses then places in the official list.
    from . import admin_tree as _unit
    prov_of = collections.defaultdict(set)
    for e_ in edges:
        if e_["predicate"] == "LOCATED_IN" and e_["src"].startswith("entity:") and e_["dst"].startswith("place:") \
                and (e_["evidence_source"] != "article" or e_.get("confident")):
            prov_of[e_["src"]].add(nodes[e_["dst"]]["label"])
    moved = dropped_alias = 0
    for e_ in list(edges):
        if e_["predicate"] != "ALIAS" or not e_["src"].startswith("entity:"):
            continue
        text = nodes[e_["dst"]]["label"]
        if find_places(text) and norm(text) == find_places(text)[-1][1]:  # the alias is just a province / city name
            edges.remove(e_)
            dropped_alias += 1
        elif _unit.is_unit_name(text, prov_of.get(e_["src"], set()), note_cores):
            e_["predicate"] = "ADDRESS"
            moved += 1
    admin_stats_alias = {"alias_to_address": moved, "alias_province_dropped": dropped_alias}

    for r in images:
        inode = node("image:" + r["image_id"], "image", r["image_url"])
        for eid in sorted({l["entity_id"] for l in r["links"]}):
            edge(inode, "DEPICTS", "entity:" + eid, "approved_csv_row", r["image_url"])

    same_place_stats = share_within_places(entities, nodes, node, edge, edges)
    wiki_stats["facts"] = add_wiki_facts(entities, nodes, node, edge, edges)
    # Commune -> district -> province chain (2026-11-25). Entity edges to a unit above its smallest
    # known one are kept for search but marked "via_chain"; the viewer hides them and shows the chain.
    from . import admin_tree
    admin_stats = admin_tree.link(nodes, edges, node,
                                  lambda name: (find_places(name) or [(None,)])[-1][0])
    admin_stats["region_edges"] = admin_tree.link_regions(nodes, edges, node)
    # Addresses a person filled in for buildings (manual/address_answers.json): a trusted ADDRESS edge,
    # which link_addresses then lifts to its phường / quận.
    apath = config.DATA / "attributes" / "manual" / "address_answers.json"
    if apath.exists():
        for eid, text in json.loads(apath.read_text(encoding="utf-8")).items():
            if "entity:" + eid in nodes:
                edge("entity:" + eid, "ADDRESS", node("text:" + fold(text), "text", text), "user", text)
    from . import church_tree
    admin_stats.update(church_tree.link(nodes, edges, node))
    admin_stats.update(admin_tree.link_addresses(nodes, edges, node, lambda name: (find_places(name) or [(None,)])[-1][0]))
    admin_stats["chain_repaired"] = admin_tree.ensure_chain(nodes, edges, node, lambda name: (find_places(name) or [(None,)])[-1][0])
    # Chain upward: address -> xã -> huyện -> tỉnh (entity edges to anything above its address or
    # smallest unit are shortcuts).
    up = {e["src"]: e["dst"] for e in edges if e["predicate"] == "PART_OF"
          and (e["src"].startswith("admin:") or nodes.get(e["src"], {}).get("kind") in ("address", "street"))}

    def ancestors(unit):
        out = set()
        for _ in range(5):
            if unit not in up:
                break
            unit = up[unit]
            out.add(unit)
        return out
    # An entity hangs from its smallest known unit (user: "xã nối thực thể, không có xã thì thực
    # thể nối với huyện"); its edges to that unit's huyện / tỉnh are shortcuts.
    above = collections.defaultdict(set)
    for e in edges:
        # Only trusted edges make others shortcuts: an unjudged article address must not hide them.
        if e["predicate"] in ("LOCATED_IN", "ADDRESS") and e["src"].startswith("entity:") and e["dst"] in up \
                and (e["evidence_source"] != "article" or e.get("confident")):
            full, u_ = [], e["dst"]
            for _ in range(7):
                full.append(u_)
                if u_ not in up:
                    break
                u_ = up[u_]
            adm = [n for n in full if n.startswith("admin:")]
            # An entity keeps its own edge to its smallest xã / huyện (it may lie in two); only the
            # units above it are shortcuts. Address and street nodes are below it, never shortcuts.
            above[e["src"]] |= set(full[full.index(adm[0]) + 1:]) if adm else set()
    for e in edges:
        if e["predicate"] == "LOCATED_IN" and e["dst"] in above.get(e["src"], ()):
            e["via_chain"] = True
            admin_stats["edges_via_chain"] = admin_stats.get("edges_via_chain", 0) + 1

    # An entity whose xã / huyện is unknown links straight to its province (user, 2026-11-25: "những cái
    # nằm trong node chưa rõ cho link thẳng với tỉnh cũng được"; the 5-cluster proposal was dropped).

    from . import clean
    admin_stats.update(clean.entity_groups(nodes, edges))
    admin_stats.update(clean.place_clusters(nodes, edges))
    admin_stats.update(admin_stats_alias)
    admin_stats.update(clean.merge_orgs(nodes, edges))
    admin_stats["org_parent_edges"] = clean.org_parents(nodes, edges)
    admin_stats.update(clean.prune(nodes, edges))

    GRAPH_DIR.mkdir(parents=True, exist_ok=True)
    (GRAPH_DIR / "nodes.jsonl").write_text("".join(json.dumps(n, ensure_ascii=False) + "\n" for n in nodes.values()),
                                           encoding="utf-8")
    (GRAPH_DIR / "edges.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in edges),
                                           encoding="utf-8")
    entity_preds = collections.defaultdict(set)
    for e in edges:
        if e["src"].startswith("entity:"):
            entity_preds[e["predicate"]].add(e["src"])
    stats = {"version": VERSION, "gazetteer": gazetteer.VERSION,
             "nodes": dict(collections.Counter(n["kind"] for n in nodes.values())),
             "edges": dict(collections.Counter(e["predicate"] for e in edges)),
             "entities_with": {p: len(s) for p, s in entity_preds.items()}, "entities": len(entities),
             "article": article_stats, "superlatives": superlatives, "same_place": same_place_stats, "wiki": wiki_stats,
             "admin_tree": admin_stats}
    (GRAPH_DIR / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    return stats
