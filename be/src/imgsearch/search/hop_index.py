"""Lookup tables MultiHop builds once from the graph store (was MultiHop.__init__)."""
from __future__ import annotations

import collections
import re
import unicodedata
from .. import config
from ..graph import gazetteer
from .entities import fold
from .hop_common import CLASS_PREDICATES, KIND_MIN_WORDS, ORG_PREDICATES, _org_spellings, place_core


class _Index:
    def _index_places(self, store) -> None:
        places = {fold(label): nid for label, nid in store.places().items()}
        for spelling_list in (gazetteer.SPELLINGS,):
            for province, spellings in spelling_list.items():
                for s in spellings:
                    if fold(province) in places:
                        places.setdefault(fold(s), places[fold(province)])
        for city, province in gazetteer.CITIES.items():
            if fold(province) in places:
                places.setdefault(fold(city), places[fold(province)])
        self.place_nodes = places
        self.place_words = {tuple(k.split()): v for k, v in places.items() if k}
        self.not_places = [tuple(fold(p).split()) for p in gazetteer.NOT_PLACES]
        # Regions: spelling (folded words) -> (label, place nodes that exist in the graph).
        self.region_words: dict[tuple, tuple[str, list[str]]] = {}
        for label, (spellings, provinces) in gazetteer.REGIONS.items():
            nodes_ = [f"place:{fold(p)}" for p in provinces if f"place:{fold(p)}" in store.nodes]
            for spelling in spellings:
                self.region_words[tuple(fold(spelling).split())] = (label, nodes_)
        # People (from Wikipedia/Wikidata): folded label -> node, and father -> children.
        self.person_words: dict[tuple, str] = {}
        self.children: dict[str, set[str]] = {}
        for nid, node in store.nodes.items():
            if node.get("kind") == "person":
                for name in [node["label"], *(node.get("aliases") or [])]:  # Wikidata aliases ("Nguyễn Dực Tông")
                    self.person_words.setdefault(tuple(fold(name).split()), nid)
                for e in store.outgoing(nid, "CHILD_OF", config.DEFAULT_TENANT):
                    self.children.setdefault(e["dst"], set()).add(nid)
        self.superlative_words = {tuple(fold(w).split()): key for w, key in gazetteer.SUPERLATIVE_WORDS.items()}

    def _index_groups(self, store) -> None:
        # Group names reachable with "thuộc giáo phận X" / "thuộc chuỗi X": prefix -> {words: node}.
        self.member_words: dict[str, dict[tuple, str]] = {}
        for nid, node in store.nodes.items():
            if node.get("kind") != "member":
                continue
            prefix = nid.rsplit(":", 1)[0] + ":"
            words = fold(node["label"]).split()
            table = self.member_words.setdefault(prefix, {})
            table.setdefault(tuple(words), nid)
            if prefix == "member:diocese:" and words and words[0] in ("gp", "tgp"):
                table.setdefault(tuple(words[1:]), nid)  # "GP Bắc Ninh" is also "giáo phận Bắc Ninh"
        # Builders / owners ("do Vingroup xây", "của Novaland"): org name words -> entities, from
        # the BUILT_BY and PART_OF edges the store serves (unjudged article edges are not served).
        self.org_entities: dict[tuple, set[str]] = {}
        self.org_label: dict[tuple, str] = {}
        for predicate in ORG_PREDICATES:
            for e in store.edges_of(predicate, config.DEFAULT_TENANT):
                if not e["src"].startswith("entity:"):
                    continue
                # Only organisations: a parish, a deanery or a user group ("Hồ Tây (Hà Nội)") is no "do ... xây".
                if store.nodes.get(e["dst"], {}).get("kind") not in (None, "org"):
                    continue
                label = store.label(e["dst"])
                for words in _org_spellings(label):
                    self.org_entities.setdefault(words, set()).add(e["src"].split(":", 1)[1])
                    self.org_label.setdefault(words, label)
        # One place under several records ("Nhà thờ Chính tòa Phát Diệm", "Cung thánh Nhà thờ Phát Diệm", ...): the
        # members of its place group / parish / parent record, for the name-only filter (search.service NAME_ONLY)
        groups: dict[str, set[str]] = {}
        for predicate in ("SAME_PLACE", "PART_OF"):
            for e in store.edges_of(predicate, config.DEFAULT_TENANT):
                if e["src"].startswith("entity:") and store.nodes.get(e["dst"], {}).get("kind") in ("place_group", "parish", "entity"):
                    members = groups.setdefault(e["dst"], {e["dst"].split(":", 1)[1]} if e["dst"].startswith("entity:") else set())
                    members.add(e["src"].split(":", 1)[1])
        self.same_place: dict[str, set[str]] = {}
        for members in groups.values():
            for m in members:
                self.same_place.setdefault(m, set()).update(members)
        # landmark and complex names (label + other names): folded name -> its records ("ho guom", "dao phu quoc");
        # a complex's works are not one place, so they stay out of same_place
        complexes: dict[str, set[str]] = {}
        for e in store.edges_of("PART_OF", config.DEFAULT_TENANT):
            if e["src"].startswith("entity:") and store.nodes.get(e["dst"], {}).get("kind") == "complex":
                complexes.setdefault(e["dst"], set()).add(e["src"].split(":", 1)[1])
        self.landmark_names: dict[str, set[str]] = {}
        for gid, members in [*groups.items(), *complexes.items()]:
            n = store.nodes.get(gid, {})
            if gid.startswith(("same_place:lm-", "complex:lm-")):
                for name in [n.get("label", ""), *(n.get("aliases") or [])]:
                    if len(fold(name).split()) >= 2:
                        self.landmark_names.setdefault(fold(name), set()).update(members)
        # Class values of two words or more: folded label -> (label, entities)
        self.class_values: dict[str, tuple[str, set[str]]] = {}
        for predicate in CLASS_PREDICATES:
            for e in store.edges_of(predicate, config.DEFAULT_TENANT):
                label = store.label(e["dst"])
                if e["src"].startswith("entity:") and len(fold(label).split()) >= 2:
                    self.class_values.setdefault(fold(label), (label, set()))[1].add(e["src"].split(":", 1)[1])

    def _index_admin(self, store) -> None:
        # Folded names of every entity, to find all records of an anchor typed as a partial name
        # ("chùa bái đính" -> "Tượng Phật Quan Âm chùa Bái Đính", "Vườn tháp chùa Bái Đính (Ninh Bình)").
        # District / commune nodes carry no province; infer it from the entities that name both
        # (unanimous only), so "lăng ... ở Huế" also finds records placed only in "phường Thủy Xuân".
        prov_of, admins_of = {}, {}
        for e in store.edges_of("LOCATED_IN", config.DEFAULT_TENANT):
            (prov_of if e["dst"].startswith("place:") else admins_of).setdefault(e["src"], set()).add(e["dst"])
        votes: dict[str, set[str]] = {}
        for ent, admins in admins_of.items():
            for a in admins:
                votes.setdefault(a, set()).update(prov_of.get(ent, set()))
        self.admin_province = {a: next(iter(ps)) for a, ps in votes.items() if len(ps) == 1}
        # Units matched to the official list carry their province and a PART_OF chain (admin_tree).
        self.admin_children: dict[str, set[str]] = {}
        for nid, node in store.nodes.items():
            if node.get("kind") == "admin" and node.get("province"):
                self.admin_province[nid] = "place:" + fold(node["province"])
        for e in store.edges_of("PART_OF", config.DEFAULT_TENANT):
            if e["src"].startswith("admin:") and e["dst"].startswith("admin:"):
                self.admin_children.setdefault(e["dst"], set()).add(e["src"])
        self.via_admin: dict[str, set[str]] = {}
        for ent, admins in admins_of.items():
            if ent in prov_of:
                continue
            for a in admins:
                if a in self.admin_province:
                    self.via_admin.setdefault(self.admin_province[a], set()).add(ent)

    def _index_names(self, store) -> None:
        # Words of entity names, and every Vietnamese syllable seen (accented in a name), for _by_brand.
        self.name_words: dict[str, set[str]] = {}
        self.syllables: set[str] = set()
        for nid, node in store.nodes.items():
            if nid.startswith("entity:"):
                raw = re.findall(r"\w+", unicodedata.normalize("NFC", node["label"].lower()))
                self.name_words[nid.split(":", 1)[1]] = {fold(w) for w in raw}
                self.syllables |= {fold(w) for w in raw if fold(w) != w}
        # Group labels by their kind part, the text before " — " ("Nhà thờ Công giáo — Giáo tỉnh Hà
        # Nội" -> "nha tho cong giao"), for _by_kind. A label with a region in the kind part
        # ("Biệt thự cổ Pháp TP.HCM") only matches a query that says all of it.
        self.groups_by_prefix: dict[str, set[str]] = {}
        for nid, node in store.nodes.items():
            if node.get("kind") == "group":
                kind = fold(re.split(r"\s+[—–-]\s+", node["label"])[0])
                if len(kind.split()) >= KIND_MIN_WORDS:
                    self.groups_by_prefix.setdefault(kind, set()).add(nid)
        # District / commune names without their type word ("huyện Gia Lâm" -> "gia lam"), 2+ words
        # or a number ("quận 7"), for "ở Gia Lâm".
        self.admin_words: dict[tuple, set[str]] = {}
        for nid, node in store.nodes.items():
            if node.get("kind") == "admin":
                w = fold(node["label"]).split()
                for lead in (("thi", "xa"), ("thi", "tran"), ("thanh", "pho"), ("huyen",), ("quan",), ("phuong",), ("xa",), ("q.",)):
                    if tuple(w[:len(lead)]) == lead:
                        w = w[len(lead):]
                        break
                if len(w) >= 2 or (w and w[0].isdigit()):
                    self.admin_words.setdefault(tuple(w), set()).add(nid)
        # Brand words (for diversify): not a Vietnamese syllable, 4+ letters, in 3+ entity names.
        counts = collections.Counter(w for ws in self.name_words.values() for w in ws)
        self.brand_words = frozenset(w for w, c in counts.items()
                                     if c >= 3 and len(w) >= 4 and w.isalpha() and w not in self.syllables)
        heads = collections.Counter(unicodedata.normalize("NFC", n["label"].split()[0].lower())
                                    for nid, n in store.nodes.items() if nid.startswith("entity:") and n["label"].split())
        self.head_accent: dict[str, str] = {}
        for word, _ in heads.most_common():
            self.head_accent.setdefault(fold(word), word)
        # First two words of every group label ("nhà thờ", "tòa nhà"): kinds that may follow filler words.
        self.group_heads = {" ".join(unicodedata.normalize("NFC", n["label"].lower()).split()[:2])
                            for nid, n in store.nodes.items() if nid.startswith("group:")}
        self.entity_cores = [(place_core(n["label"]), nid) for nid, n in store.nodes.items() if nid.startswith("entity:")]
        self.all_entities = {nid.split(":", 1)[1] for nid in store.nodes if nid.startswith("entity:")}
        self.person_by_folded: dict[str, list[str]] = {}
        for nid, n in store.nodes.items():
            if n.get("kind") == "person":
                self.person_by_folded.setdefault(fold(n["label"]), []).append(nid)
        self.years = {nid.split(":", 1)[1]: n["year_built"] for nid, n in store.nodes.items()
                      if nid.startswith("entity:") and isinstance(n.get("year_built"), int)}
        # Parts of an address are kept apart by " | " so a phrase never spans a comma ("Thu Xà, Hội quán" is not "xã hội").
        # Groups (INSTANCE_OF), read once (28/11): a Neo4j call per entity of a plan in _narrow_by_kind_word was
        # 40% of the request threads' time at 10 concurrent (in-process stack sampling).
        # shortcut: default tenant only, like the H3 cells below; per tenant when a second tenant has a graph.
        self.group_labels_of: dict[str, list[str]] = {}
        self.group_members: dict[str, set[str]] = {}
        for e in store.edges_of("INSTANCE_OF", config.DEFAULT_TENANT):
            self.group_labels_of.setdefault(e["src"], []).append(store.label(e["dst"]))
            self.group_members.setdefault(e["dst"], set()).add(e["src"])
        # H3 cells (graph2 CO_LOCATED_IN), read once: a Neo4j call per cell made "gần" cost 200-400 ms
        self.cell_of: dict[str, set[str]] = {}
        self.cell_members: dict[str, set[str]] = {}
        for e in store.edges_of("CO_LOCATED_IN", config.DEFAULT_TENANT):
            self.cell_of.setdefault(e["src"], set()).add(e["dst"])
            self.cell_members.setdefault(e["dst"], set()).add(e["src"])
        self.cell_ring = {c: ["h3:" + r for r in store.nodes.get(c, {}).get("ring1") or ()] for c in self.cell_members}
        self.addresses = [(" " + " | ".join(fold(part) for part in store.label(e["dst"]).split(",")) + " ", e["src"].split(":", 1)[1])
                          for e in store.edges_of("ADDRESS", config.DEFAULT_TENANT) if e["src"].startswith("entity:")]
