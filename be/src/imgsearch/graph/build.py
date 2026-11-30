"""Build the semantic graph from the synced records.

Every edge comes from text in the data (or the gazetteer) and carries its
evidence. Nothing is inferred beyond the rules below.

Nodes: image, entity, group (leaf_label), type (part of a label before " — "),
scope (part after " — "), member (item of a label's parenthesised list), place (province).

Edges:
  DEPICTS      image  -> entity   approved CSV row
  INSTANCE_OF  entity -> group    CSV leaf_label
  SUBCLASS_OF  group  -> type     label text before " — " (em dash only: en dashes appear inside names)
  HAS_SCOPE    group  -> scope    label text after " — "
  LISTS        group  -> member|place   items of the label's parenthesised list
  MEMBER_OF    entity -> member|place   the entity name or note contains an item its own group lists
  LOCATED_IN   entity -> place    a province (or gazetteer city) in the entity name or note;
                                  skipped when the same words are a listed member of a group whose
                                  list is not about places (e.g. a diocese named after a province)
  ALIAS        entity -> text     note that is neither a place nor a listed member (stored as text)

From source articles (db/external/articles/facts.jsonl, offline NER + cue words), with
evidence_source "article", the sentence as evidence_text and the page in evidence_url:
  LOCATED_IN   entity -> place (a province) or admin (xã/phường/quận/huyện …); a province that
               disagrees with the one in the entity name is not added (counted as a conflict)
  PART_OF      entity -> org       ("thuộc giáo phận Bùi Chu", "của Novaland")
  BUILT_BY     entity -> org
  ALIAS        entity -> text      ("còn gọi là …")
  ADDRESS      entity -> text
  YEAR_BUILT   entity -> year
Search ignores article edges unless IMGSEARCH_GRAPH_ARTICLE=1 (see graph.store), until
their precision has been checked by a person.

Output: db/graph/{nodes,edges}.jsonl and stats.json.
Run:  PYTHONPATH=be/src python3 -m imgsearch.graph.build
"""
from __future__ import annotations

import collections
import hashlib
import json
import re
import unicodedata

from .. import config, records
from ..search.entities import fold
from . import gazetteer

VERSION = 1
GRAPH_DIR = config.DATA / "graph"
# Lists that name something other than places, even when an item equals a province name.
NON_PLACE_LISTS = [("giao tinh", "diocese")]


def norm(text: str) -> str:
    """Lower-case word sequence that KEEPS diacritics. Entity names are written with accents,
    and folding them merges different places ("Vĩnh" / "Vinh", "Huệ" / "Huế")."""
    text = unicodedata.normalize("NFC", text.lower())
    return " ".join(re.findall(r"\w+", text))


def _place_index() -> dict[str, tuple[str, str]]:
    """normalised spelling -> (province, evidence kind)."""
    index = {}
    for province in gazetteer.PROVINCES:
        index[norm(province)] = (province, "literal")
        for spelling in gazetteer.SPELLINGS.get(province, []):
            index[norm(spelling)] = (province, "literal")
    for city, province in gazetteer.CITIES.items():
        index.setdefault(norm(city), (province, "gazetteer"))
    return index


PLACES = _place_index()


def find_places(text: str) -> list[tuple[str, str, str, int]]:
    """(province, matched spelling, evidence kind, position) for each place in text, left to right."""
    padded = f" {norm(text)} "
    found, taken = [], []
    for phrase in gazetteer.NOT_PLACES:  # block these spans before matching
        start = padded.find(f" {norm(phrase)} ")
        while start != -1:
            taken.append((start, start + len(norm(phrase)) + 1))
            start = padded.find(f" {norm(phrase)} ", start + 1)
    for spelling in sorted(PLACES, key=len, reverse=True):
        start = padded.find(f" {spelling} ")
        while start != -1:
            # "đường Hạ Long" (Vũng Tàu), "phố Huế" (Hà Nội): a street named after a place is no location.
            street = re.search(r"(?:^| )(?:đường|duong|phố|pho|đại lộ|dai lo)$", padded[:start])
            if not street and not any(a <= start < b for a, b in taken):
                taken.append((start, start + len(spelling) + 1))
                province, evidence = PLACES[spelling]
                found.append((province, spelling, evidence, start))
            start = padded.find(f" {spelling} ", start + 1)
    return sorted(found, key=lambda f: f[3])


def parse_label(label: str) -> dict:
    head = re.sub(r"\s*\(.*$", "", label).strip()
    parts = [p.strip() for p in head.split(" — ")]
    items = []
    for inner in re.findall(r"\(([^)]*)\)", label):
        for item in re.split(r"[,;]", inner):
            item = item.replace("...", "").replace("…", "").strip()
            if 2 <= len(item) <= 40:
                items.append(item)
    return {"type": parts[0], "scope": parts[1] if len(parts) > 1 else None, "items": items}


def note_has_province(note: str) -> bool:
    return any(find_places(p) for p in re.split(r"\s*(?:,|;|—)\s*", note) if p)


def entity_note(name: str) -> str | None:
    m = re.search(r"\(([^)]*)\)\s*$", name)
    return m.group(1).strip() if m else None


ARTICLE_FACTS = config.DATA / "external" / "articles" / "facts.jsonl"
ARTICLE_TARGET = {"PART_OF": "org", "BUILT_BY": "org", "ALIAS": "text", "ADDRESS": "text", "YEAR_BUILT": "year"}


# Kinds of article fact ("strata") search trusts. Defaults: judged on the 2026-11-20 sample (plan
# doc 8.12): year built 12/13, built by 14/15, district/commune named in 2+ articles 12/12. Any other
# kind becomes trusted once a person has judged >= TRUST_MIN_JUDGED samples of it in
# the review queue "article_fact" (PostgreSQL, /admin) with precision >= TRUST_MIN_PRECISION (human in the loop).
# ADDRESS: the user, 2026-11-25 ("chuỗi địa chỉ là đáng tin"); addresses that put the entity in
# another district are dropped by graph.admin_tree.link_addresses.
TRUSTED_DEFAULT = {"YEAR_BUILT", "BUILT_BY", "LOCATED_IN quận/xã, 2+ bài", "ADDRESS"}
TRUST_MIN_JUDGED, TRUST_MIN_PRECISION, SAMPLE_PER_STRATUM = 20, 0.9, 25


def article_judgments() -> dict[str, dict]:
    """id -> {loai, dung}: answers to the review queue "article_fact"."""
    from .. import review
    return {k: {"id": k, "loai": a["payload"].get("loai", ""), "dung": a["answer"]}
            for k, a in review.answers("article_fact").items()}


def trusted_strata(judged: dict[str, dict]) -> set[str]:
    by = collections.defaultdict(list)
    for r in judged.values():
        by[r["loai"]].append(r["dung"] == "1")
    return TRUSTED_DEFAULT | {k for k, v in by.items()
                              if len(v) >= TRUST_MIN_JUDGED and sum(v) / len(v) >= TRUST_MIN_PRECISION}


def add_article_facts(entities: dict, node, edge, edges: list[dict]) -> dict:
    """Edges from article facts; skipped silently when the facts file does not exist."""
    stats = collections.Counter()
    if not ARTICLE_FACTS.exists():
        return {}
    judged = article_judgments()
    trusted = trusted_strata(judged)
    pools = collections.defaultdict(list)  # untrusted stratum -> facts a person could judge
    name_province = {e["src"]: e["dst"] for e in edges
                     if e["predicate"] == "LOCATED_IN" and e["evidence_source"] != "article"}
    for line in ARTICLE_FACTS.open(encoding="utf-8"):
        f = json.loads(line)
        if f["entity_id"] not in entities:
            continue
        enode = "entity:" + f["entity_id"]
        extra = {"evidence_url": f["url"], "n_articles": f.get("n_articles", 1)}
        pred, value = f["predicate"], f["value"]
        if pred == "LOCATED_IN":
            places = find_places(value)
            if places and norm(value).endswith(places[-1][1]) and len(norm(value).split()) - len(places[-1][1].split()) <= 2:
                target = "place:" + fold(places[-1][0])
                if enode in name_province and name_province[enode] != target:
                    stats["conflict_province"] += 1
                    continue
                dst = node(target, "place", places[-1][0])
            else:
                dst = node("admin:" + fold(value), "admin", value)
        else:
            kind = ARTICLE_TARGET.get(pred)
            if kind is None:
                continue
            dst = node(f"{kind}:" + fold(value), kind, value)
        if pred == "LOCATED_IN":
            stratum = "LOCATED_IN tỉnh" if dst.startswith("place:") else \
                f"LOCATED_IN quận/xã, {'2+ bài' if f.get('n_articles', 1) >= 2 else '1 bài'}"
        else:
            stratum = pred
        # Search uses only trusted kinds unless IMGSEARCH_GRAPH_ARTICLE=1 (graph.store).
        confident = stratum in trusted
        edge(enode, pred, dst, "article", f["sentence"], confident=confident, **extra)
        stats[pred] += 1
        stats["confident"] += confident
        if not confident:
            fid = hashlib.sha1(f"{f['entity_id']}|{pred}|{value}|{f['url']}".encode()).hexdigest()[:12]
            if fid not in judged:
                pools[stratum].append({"id": fid, "loai": stratum, "dia_diem": f["entity_name"], "gia_tri": value,
                                       "cau": f["sentence"][:400], "url": f["url"]})
    _write_article_sample(pools, judged)
    stats["trusted_kinds"] = sorted(trusted)
    return dict(stats)


def _write_article_sample(pools: dict[str, list], judged: dict[str, dict]) -> None:
    """Up to SAMPLE_PER_STRATUM unjudged facts per untrusted kind still short of TRUST_MIN_JUDGED,
    picked by id hash so the sample stays stable between runs -> review queue "article_fact"."""
    from .. import review
    done = collections.Counter(r["loai"] for r in judged.values())
    items = {}
    for stratum, pool in sorted(pools.items()):
        need = max(0, TRUST_MIN_JUDGED + 5 - done[stratum])
        for r in sorted(pool, key=lambda r: r["id"])[:min(need, SAMPLE_PER_STRATUM)]:
            items[r["id"]] = {k: v for k, v in r.items() if k != "id"}
    review.put("article_fact", items)


_SUPERLATIVE = re.compile(r"\b(" + "|".join(sorted(gazetteer.SUPERLATIVE_WORDS, key=len, reverse=True))
                          + r") nhất\b((?: [\w-]+){0,3})")


def add_superlatives(images, entities, node, edge) -> dict:
    """entity -SUPERLATIVE-> "<word> nhất" when the page title of the entity's own image calls it
    that ("Nhà thờ Phú Nhai – Tiểu Vương cung Thánh đường lớn nhất Đông Dương"). The text must
    also contain the last two words of the entity's main name ("Phú Nhai"), so a page title about
    something else on the same page is not taken. Search uses these only to rank, not to filter."""
    counts = collections.Counter()
    for r in images:
        for link in r["links"]:
            eid = link["entity_id"]
            core = norm(records.main_name(entities[eid][0])).split()[-2:]
            if len(core) < 2:
                continue
            # Captions are left out: "biển hiệu trên tầng cao nhất" is a position, not a record.
            for source in ("page_title",):
                text = unicodedata.normalize("NFC", (link.get(source) or "").lower())
                if f" {' '.join(core)} " not in f" {norm(text)} ":
                    continue
                for m in _SUPERLATIVE.finditer(text):
                    key = gazetteer.SUPERLATIVE_WORDS[m.group(1)]
                    target = node("superlative:" + fold(key), "superlative", f"{key} nhất")
                    edge("entity:" + eid, "SUPERLATIVE", target, source, link.get(source), scope=m.group(2).strip())
                    counts[key] += 1
    return dict(counts)


def add_wiki_people(entities, node, edge) -> dict:
    """From db/external/wiki/knowledge.jsonl (external.knowledge): entity -COMMEMORATES-> person
    (the person a tomb, temple or memorial is named for, confirmed human on Wikidata) and
    person -CHILD_OF-> father along the Wikidata P22 chain. Evidence: the Wikipedia / Wikidata page."""
    path = config.DATA / "external" / "wiki" / "knowledge.jsonl"
    counts = collections.Counter()
    if not path.exists():
        return {}
    for line in path.read_text(encoding="utf-8").splitlines():
        k = json.loads(line)
        if k["entity_id"] not in entities:
            continue
        for sub in k["subjects"]:
            person = node("person:" + sub["qid"], "person", sub["title"])
            edge("entity:" + k["entity_id"], "COMMEMORATES", person, "entity_name+wikipedia",
                 f"{k['entity_name']} | {sub['url']}")
            counts["COMMEMORATES"] += 1
            child = person
            for anc in sub["ancestors"]:
                father = node("person:" + anc["qid"], "person", anc["label"])
                edge(child, "CHILD_OF", father, "wikidata", f"https://www.wikidata.org/wiki/{child.split(':', 1)[1]} P22")
                child = father
    return dict(counts)


WIKI_YEAR_PROPS = ("P571", "P1619")  # inception, official opening
WIKI_NUMBER_PROPS = {"P2048": "height_m", "P2043": "length_m", "P2049": "width_m", "P2046": "area", "P1083": "capacity"}


def add_wiki_facts(entities, nodes, node, edge, edges) -> dict:
    """Layer 1 of the knowledge plan, from db/external/wiki/wiki_facts.jsonl (external.knowledge):
    holder -HAS_FACT {pid, prop}-> value, where holder is the entity (its own Wikipedia page) or the
    person it is for (person:<qid>), and value a Wikidata item (label + Vietnamese aliases).
    "instance of" (P31) is left out: types come from the data. Years and sizes go on the entity
    node (year_built, height_m ...) with their source; an entity without a Wikidata year takes the
    year from its articles (YEAR_BUILT, the one most articles give), marked year_built_source=article."""
    wiki = config.DATA / "external" / "wiki"
    counts = collections.Counter()
    if not (wiki / "wiki_facts.jsonl").exists():
        return {}
    place_of, person_of = collections.defaultdict(set), {}
    for line in (wiki / "knowledge.jsonl").open(encoding="utf-8"):
        k = json.loads(line)
        if k["entity_id"] not in entities:
            continue
        if k.get("place") and k["place"].get("qid"):
            place_of[k["place"]["qid"]].add("entity:" + k["entity_id"])
        for sub in k["subjects"]:
            person_of[sub["qid"]] = "person:" + sub["qid"]
    for line in (wiki / "wiki_facts.jsonl").open(encoding="utf-8"):
        row = json.loads(line)
        holders = sorted(place_of.get(row["qid"], set())) + ([person_of[row["qid"]]] if row["qid"] in person_of else [])
        for holder in holders:
            if holder not in nodes:
                continue
            for f in row["facts"]:
                if f["pid"] == "P31":
                    continue
                dst = node("wdv:" + f["qid"], "value", f["label"])
                if f.get("aliases"):
                    nodes[dst]["aliases"] = f["aliases"]
                edge(holder, "HAS_FACT", dst, "wikidata", f"https://www.wikidata.org/wiki/{row['qid']}#{f['pid']} | {row['title']}",
                     pid=f["pid"], prop=f["prop"])
                counts["HAS_FACT"] += 1
            for pid, v in row["values"].items():
                if pid in WIKI_YEAR_PROPS and "year_built" not in nodes[holder]:
                    nodes[holder].update(year_built=int(v["value"]), year_built_source=f"wikidata {pid} {row['title']}")
                    counts["year_wikidata"] += 1
                elif pid in WIKI_NUMBER_PROPS:
                    nodes[holder][WIKI_NUMBER_PROPS[pid]] = v["value"]
                    counts[WIKI_NUMBER_PROPS[pid]] += 1
    # Neighbours (external.knowledge build_neighbours): the values' own statements, one more step.
    # Only from value nodes already in the graph; the neighbour values get nodes of their own.
    if (wiki / "wiki_neighbours.jsonl").exists():
        for line in (wiki / "wiki_neighbours.jsonl").open(encoding="utf-8"):
            row = json.loads(line)
            src = "wdv:" + row["qid"]
            if src not in nodes:
                continue
            for f in row["facts"]:
                dst = node("wdv:" + f["qid"], "value", f["label"])
                if f.get("aliases") and not nodes[dst].get("aliases"):
                    nodes[dst]["aliases"] = f["aliases"]
                edge(src, "HAS_FACT", dst, "wikidata", f"https://www.wikidata.org/wiki/{row['qid']}#{f['pid']} | {row['label']}",
                     pid=f["pid"], prop=f["prop"], hop=2)
                counts["HAS_FACT_hop2"] += 1
            for pid, v in row["values"].items():
                nodes[src][{"P569": "year_born", "P570": "year_died"}.get(pid, "year")] = int(v["value"])
    best: dict[str, dict] = {}
    for e in edges:
        if e["predicate"] == "YEAR_BUILT" and e["evidence_source"] == "article":
            if e["src"] not in best or e.get("n_articles", 1) > best[e["src"]].get("n_articles", 1):
                best[e["src"]] = e
    for src, e in best.items():
        if src in nodes and "year_built" not in nodes[src]:
            try:
                year = int(nodes[e["dst"]]["label"])
            except (KeyError, ValueError):
                continue
            nodes[src].update(year_built=year, year_built_source=f"article {e.get('evidence_url', '')}")
            counts["year_article"] += 1
    return dict(counts)


SHARED_PREDICATES = ("LOCATED_IN", "MEMBER_OF", "SUPERLATIVE", "COMMEMORATES")


def share_within_places(entities, nodes, node, edge, edges) -> dict:
    """Records that are one place (db/attributes: place_confidence "confirmed" by the user or
    "same") share their LOCATED_IN, MEMBER_OF and SUPERLATIVE edges: "Đền Thánh Phú Nhai" gets the
    "Nam Định" and "Bùi Chu" its sibling names carry. Article edges are not shared (unchecked).
    LOCATED_IN / MEMBER_OF are shared only when the group agrees on a single target and only to
    members without one. Every member also gets SAME_PLACE -> place group, so "cùng tỉnh với X"
    can leave X's other records out. Evidence names the sibling the edge came from."""
    path = config.DATA / "attributes" / "entities.jsonl"
    if not path.exists():
        return {}
    groups = collections.defaultdict(list)
    for line in path.read_text(encoding="utf-8").splitlines():
        a = json.loads(line)
        if a["entity_id"] in entities and a.get("place_confidence") in ("confirmed", "same"):
            groups[a["place_id"]].append(a["entity_id"])
    out = collections.defaultdict(lambda: collections.defaultdict(list))  # entity -> pred -> edges
    for e in edges:
        if e["predicate"] in SHARED_PREDICATES and e["evidence_source"] != "article" and e["src"].startswith("entity:"):
            out[e["src"]][e["predicate"]].append(e)
    counts = collections.Counter()
    for pid, members in groups.items():
        if len(members) < 2:
            continue
        # Readable label (was the accent-free id, "chua kos thum"): the main name most records of the place use.
        names = collections.Counter(records.main_name(entities[m][0]) for m in members if m in entities)
        label = min(names, key=lambda n: (-names[n], len(n))) if names else pid.split(":", 1)[1]
        gnode = node("same_place:" + pid.split(":", 1)[1], "place_group", label)
        ids = ["entity:" + m for m in members]
        for m in ids:
            edge(m, "SAME_PLACE", gnode, "attributes.place_id", pid)
        for pred in SHARED_PREDICATES:
            found = [e for m in ids for e in out[m][pred]]
            targets = {e["dst"] for e in found}
            if not targets or (pred != "SUPERLATIVE" and len(targets) > 1):
                counts[f"{pred}_conflict" if targets else "none"] += 1
                continue
            for m in ids:
                have = {e["dst"] for e in out[m][pred]}
                if pred != "SUPERLATIVE" and have:
                    continue
                for e in found:
                    if e["dst"] not in have and e["src"] != m:
                        edge(m, pred, e["dst"], "same_place+" + e["evidence_source"],
                             f"{entities[e['src'].split(':', 1)[1]][0]} | {e['evidence_text']}", **(
                                 {"scope": e["scope"]} if "scope" in e else {}))
                        have.add(e["dst"])
                        counts[pred] += 1
    return dict(counts)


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


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=1))
