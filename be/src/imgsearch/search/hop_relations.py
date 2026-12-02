"""Plans by year, builder, address, "cùng <relation> với X" and "gần X" (MultiHop mixin)."""
from __future__ import annotations

from .entities import fold
from .hop_common import ADDRESS_LEADS, ADDRESS_NOT_NEEDLE, ANCHOR_RECORDS_MAX, COMMUNE_WORDS, DISTRICT_WORDS, NEAR_WORDS, ORG_FILLERS, ORG_LEADS, ORG_VERBS, Plan, YEAR_RE, _PROVINCE_RE, _strip_tail, _year_range, place_core


class _Relations:
    # ---- relations added 2026-11-25: year built, builder / owner, street address ----
    def _by_year(self, query: str) -> Plan | None:
        """"<what> xây [năm] 2010", "… trước 1900", "… sau năm 2015", "… thập niên 1990",
        "… thế kỷ 19": entities whose year built (Wikidata, else confident article facts) fits."""
        text = fold(query)
        m = YEAR_RE.search(text)
        if m is None or not m.start():
            return None
        lo, hi, label = _year_range(m)
        ids = {eid for eid, y in self.years.items() if lo <= y <= hi}
        if not ids:
            return None
        paths = {eid: [label, "YEAR_BUILT⁻¹", self.store.label(f"entity:{eid}"), f"năm {self.years[eid]}"] for eid in ids}
        plan = Plan("by_year", _strip_tail(text[:m.start()]), ids, paths, anchor=label)
        plan.modifier = text[m.end():].strip()
        return plan

    def _by_org(self, query: str, tenant: str) -> Plan | None:
        """"<what> do|của|bởi [chủ đầu tư|tập đoàn|công ty] <org> [xây|đầu tư|phát triển|thiết kế]"."""
        words = self._words(query)
        folded = [f for _, f in words]
        leads = set(self._connectors(words, ORG_LEADS)) | {i for i in range(len(folded)) if tuple(folded[i:i + 3]) == ("chu", "dau", "tu")}
        for i in sorted(leads):
            if i == 0:
                continue
            # The fullest name first ("cong ty co phan vinhomes", 3 places), then with each filler dropped
            # ("vinhomes", 26). One pass over the fillers in set order kept or dropped "co phan" by
            # PYTHONHASHSEED, so the answer changed from one API start to the next (30/11).
            starts = [i + 1]
            while filler := next((f for f in ORG_FILLERS if tuple(folded[starts[-1]:starts[-1] + len(f)]) == f), None):
                starts.append(starts[-1] + len(filler))
            start, found = next(((s, f) for s in starts if (f := self._longest(folded, s, self.org_entities))), (0, None))
            if found is None:
                continue
            words, end = found
            key = tuple(folded[start:end])
            ids = self.org_entities[key]
            label = self.org_label[key]
            paths = {eid: [label, "BUILT_BY⁻¹ / PART_OF⁻¹", self.store.label(f"entity:{eid}")] for eid in ids}
            plan = Plan("by_org", _strip_tail(" ".join(folded[:i])), set(ids), paths, anchor=label)
            plan.modifier = " ".join(w for w in folded[end:] if w not in ORG_VERBS)
            return plan
        return None

    def _by_address(self, query: str, tenant: str) -> Plan | None:
        """"<what> ở|tại|trên [số] [đường|phố] <street words>": entities whose address text
        contains those words (at least two of them, e.g. "144 bui huu nghia", "nguyen trai")."""
        if not self.addresses:
            return None
        words = self._words(query)
        folded = [f for _, f in words]
        for i in self._connectors(words, ADDRESS_LEADS):
            if i == 0:
                continue
            start = i + 1
            while start < len(folded) and folded[start] in ("so", "duong", "pho", "dai", "lo"):
                start += 1
            for end in range(len(folded), start + 1, -1):
                needle = " " + " ".join(folded[start:end]) + " "
                if needle.strip() in ADDRESS_NOT_NEEDLE or (folded[start:end] and tuple(folded[start:end]) in self.place_words):
                    continue  # a country / province / "xã hội" is no street
                ids = {eid for text, eid in self.addresses if needle in text}
                if ids:
                    label = " ".join(folded[start:end])
                    paths = {eid: [label, "ADDRESS⁻¹", self.store.label(f"entity:{eid}")] for eid in ids}
                    plan = Plan("by_address", _strip_tail(" ".join(folded[:i])), ids, paths, anchor=label)
                    plan.modifier = " ".join(folded[end:])
                    return plan
        return None


    def _records_of(self, text: str, linked: list[str], tenant: str) -> list[str]:
        """Every record of the typed anchor place: entities whose name holds all its identifying
        words (place_core: "chùa bái đính" -> "Vườn tháp chùa Bái Đính", "Nhà thờ Phát Diệm" ->
        "Nhà thờ Chính tòa Phát Diệm"), kept to the province typed, else to the linked anchor's."""
        core = place_core(text)
        if len(core) < 2:
            return []
        found = [nid for c, nid in self.entity_cores if core <= c]
        typed = {self.place_nodes.get(m.group(0)) for m in _PROVINCE_RE.finditer(fold(text))} - {None}
        scope = typed or {p for a in linked for p in self._provinces(a, tenant)}
        if scope:
            found = [nid for nid in found if self._provinces(nid, tenant) & scope or not self._provinces(nid, tenant)]
        return found if len(found) <= ANCHOR_RECORDS_MAX else []

    def _level_of(self, node: str) -> str:
        if node.startswith("place:"):
            return "province"
        label = fold(self.store.label(node)) + " "
        if label.startswith(COMMUNE_WORDS):
            return "commune"
        if label.startswith(DISTRICT_WORDS):
            return "district"
        return "other"

    def _provinces(self, node: str, tenant: str) -> set[str]:
        out = self.store.outgoing(node, "LOCATED_IN", tenant)
        direct = {e["dst"] for e in out if e["dst"].startswith("place:")}
        return direct or {self.admin_province[e["dst"]] for e in out if e["dst"] in self.admin_province}

    def _same_as(self, what: str, predicate: str, anchor_text: str, tenant: str, level: str = "any") -> Plan | None:
        links = self.linker.link(anchor_text)
        anchors = [f"entity:{eid}" for eid in links[0].entity_ids] if links else []
        # All records of the anchor's place count as the anchor: the linked ones, those whose name
        # contains what was typed, and the graph's SAME_PLACE group ("Đền Thánh Phú Nhai" for
        # "Nhà thờ Phú Nhai"). They are the same building, not "another church in the same province".
        records = self._records_of(anchor_text, anchors, tenant)
        anchors += [a for a in records if a not in anchors]
        named = bool(records) or bool(links and links[0].kind == "name")  # a place, not just a kind word
        if not anchors:
            return None
        for group in {e["dst"] for a in list(anchors) for e in self.store.outgoing(a, "SAME_PLACE", tenant)}:
            anchors += [e["src"] for e in self.store.incoming(group, "SAME_PLACE", tenant) if e["src"] not in anchors]
        entity_ids, paths = set(), {}
        if level in ("parish", "deanery"):  # nhà thờ -> giáo xứ -> giáo hạt: everything under the same unit
            for anchor in anchors:
                unit, seen = anchor, 0
                while unit and seen < 4 and self.store.nodes.get(unit, {}).get("kind") != level:
                    up = [e["dst"] for e in self.store.outgoing(unit, "PART_OF", tenant)
                          if self.store.nodes.get(e["dst"], {}).get("kind") in ("parish", "deanery", "diocese")]
                    unit, seen = (up[0] if up else None), seen + 1
                if not unit or self.store.nodes.get(unit, {}).get("kind") != level:
                    continue
                todo = [unit]
                while todo:
                    node_ = todo.pop()
                    for e in self.store.incoming(node_, "PART_OF", tenant):
                        if e["src"].startswith("entity:"):
                            if e["src"] not in anchors:
                                eid = e["src"].split(":", 1)[1]
                                entity_ids.add(eid)
                                paths.setdefault(eid, [self.store.label(anchor), "PART_OF", self.store.label(unit),
                                                       "PART_OF⁻¹", self.store.label(e["src"])])
                        else:
                            todo.append(e["src"])
            exclude = {a.split(":", 1)[1] for a in anchors}
            if not entity_ids:
                return Plan("same_as_unknown", what.strip(), set(), {}, anchor=self.store.label(anchors[0]), exclude=exclude)
            return Plan("same_as", what.strip(), entity_ids, paths, anchor=self.store.label(anchors[0]), exclude=exclude)
        anchor_provinces = {p for a in anchors for p in self._provinces(a, tenant)} if level in ("district", "commune") else set()
        if predicate == "LOCATED_IN" and level == "province":
            # The anchor's provinces, also through its district / commune (inferred), then every
            # entity of those provinces, also those placed only in one of their districts.
            for province in sorted({p for a in anchors for p in self._provinces(a, tenant)}):
                found = self._in_place("", province, tenant)
                for eid, path in (found.paths.items() if found else ()):
                    if f"entity:{eid}" not in anchors:
                        entity_ids.add(eid)
                        paths.setdefault(eid, [self.store.label(anchors[0]), "LOCATED_IN", *path])
            anchors_for_hops: list[str] = []
        else:
            anchors_for_hops = anchors
        for anchor in anchors_for_hops:
            for middle, other in self.store.two_hop(anchor, predicate, tenant):
                if other in anchors:
                    continue
                if level != "any" and self._level_of(middle) != level:
                    continue
                # District and commune nodes are named without their province ("phường 1" exists in
                # many): the other entity must also lie in one of the anchor's provinces.
                if anchor_provinces and not (self._provinces(other, tenant) & anchor_provinces):
                    continue
                eid = other.split(":", 1)[1]
                entity_ids.add(eid)
                paths.setdefault(eid, [self.store.label(anchor), predicate, self.store.label(middle),
                                       f"{predicate}⁻¹", self.store.label(other)])
        exclude = {a.split(":", 1)[1] for a in anchors}
        if not entity_ids and not named:
            return None
        if not entity_ids:
            # The graph lacks the anchor's relation (e.g. no diocese edge for Nhà thờ Lớn Hà Nội):
            # plain search, but never the anchor itself, which the user asked to look beyond.
            return Plan("same_as_unknown", what.strip(), set(), {}, anchor=self.store.label(anchors[0]), exclude=exclude)
        return Plan("same_as", what.strip(), entity_ids, paths, anchor=self.store.label(anchors[0]), exclude=exclude)

    def _near(self, query: str, tenant: str) -> Plan | None:
        """"<what> gần <anchor>": entities in the anchor's H3 cell or one of its 6 neighbours (two hops:
        anchor -CO_LOCATED_IN-> cell <-CO_LOCATED_IN- other; the ring is a property of the cell). Most
        coordinates are commune centroids, so "near" means the same or a bordering commune area."""
        words = self._words(query)
        for i in self._connectors(words, NEAR_WORDS):
            if i == 0 or i == len(words) - 1:
                continue
            anchor_text = " ".join(raw for raw, _ in words[i + 1:])
            links = self.linker.link(anchor_text)
            anchors = [f"entity:{eid}" for eid in links[0].entity_ids] if links and links[0].kind == "name" else []
            anchors += [a for a in self._records_of(anchor_text, anchors, tenant) if a not in anchors]
            cells = {c for a in anchors for c in self.cell_of.get(a, ())}
            if not cells:
                continue
            around = {c: c for c in cells}
            for c in cells:
                for r in self.cell_ring.get(c, ()):
                    around.setdefault(r, c)
            entity_ids, paths = set(), {}
            for cell, home in around.items():
                for other in self.cell_members.get(cell, ()):
                    if other in anchors:
                        continue
                    eid = other.split(":", 1)[1]
                    entity_ids.add(eid)
                    paths.setdefault(eid, [self.store.label(anchors[0]), "CO_LOCATED_IN", home if cell == home else f"{home} ~ {cell}",
                                           "CO_LOCATED_IN⁻¹", self.store.label(other)])
            exclude = {a.split(":", 1)[1] for a in anchors}
            what = " ".join(f for _, f in words[:i])
            if not entity_ids:
                return Plan("same_as_unknown", what, set(), {}, anchor=self.store.label(anchors[0]), exclude=exclude)
            return Plan("near", what, entity_ids, paths, anchor=self.store.label(anchors[0]), exclude=exclude)
        return None

    def _in_place(self, what: str, place: str, tenant: str) -> Plan | None:
        entity_ids, paths = set(), {}
        for e in self.store.incoming(place, "LOCATED_IN", tenant):
            eid = e["src"].split(":", 1)[1]
            entity_ids.add(eid)
            paths[eid] = [self.store.label(place), "LOCATED_IN⁻¹", self.store.label(e["src"])]
        for ent in self.via_admin.get(place, ()):  # placed only in a district / commune of the province
            eid = ent.split(":", 1)[1]
            if eid not in entity_ids:
                entity_ids.add(eid)
                admin = next((a["dst"] for a in self.store.outgoing(ent, "LOCATED_IN", tenant)
                              if self.admin_province.get(a["dst"]) == place), None)
                if admin is None:  # the graph was reloaded under us (pipeline): via_admin is out of date
                    entity_ids.discard(eid)
                    continue
                paths[eid] = [self.store.label(place), "gồm", self.store.label(admin), "LOCATED_IN⁻¹", self.store.label(ent)]
        if not entity_ids:
            return None
        return Plan("in_place", what.strip(), entity_ids, paths, anchor=self.store.label(place))
