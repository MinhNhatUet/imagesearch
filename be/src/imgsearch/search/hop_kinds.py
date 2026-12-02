"""Plans by kind, brand, person, dynasty and descendants (MultiHop mixin)."""
from __future__ import annotations

import re
from .entities import fold
from .hop_common import DYNASTIES, DYNASTY_ALIAS, DYNASTY_LABEL, DYNASTY_RE, GENERIC_WHAT, KIND_LEAD, KIND_MIN_WORDS, Plan


class _Kinds:
    def _descendants(self, query: str, tenant: str) -> Plan | None:
        """"<what> [của] con cháu|hậu duệ|cháu|chắt|con [vua] <person>": places named for any
        descendant of <person> (not <person> himself), through the Wikidata father chain."""
        folded = [f for _, f in self._words(query)]
        for i in range(1, len(folded)):
            kin = max((k for k in self.KIN_WORDS if tuple(folded[i:i + len(k)]) == k), key=len, default=None)
            depth = self.KIN_WORDS.get(kin, 0)
            if kin is None:
                continue
            start = i + len(kin)
            if folded[start:start + 1] == ["cua"]:
                start += 1
            for title in self.KIN_TITLES:
                if tuple(folded[start:start + len(title)]) == title and \
                        self._longest(folded, start, self.person_words) is None:
                    start += len(title)
                    break
            found = self._longest(folded, start, self.person_words)
            if found is None:
                continue
            anchor = found[0]
            head = folded[:i]
            if head[-1:] == ["cua"]:
                head = head[:-1]
            def walk(limit):
                ids, found_paths, chain = set(), {}, {anchor: [self.store.label(anchor)]}
                todo = [(anchor, 0)]
                while todo:  # walk down the generations, keeping the path
                    parent, gen = todo.pop()
                    if gen >= limit:
                        continue
                    for child in sorted(self.children.get(parent, ())):
                        if child in chain:
                            continue
                        chain[child] = chain[parent] + ["CHILD_OF⁻¹", self.store.label(child)]
                        todo.append((child, gen + 1))
                        for pred in ("COMMEMORATES", "RELATED_TO"):  # tomb / temple / statue, or residence (28/11)
                            for e in self.store.incoming(child, pred, tenant):
                                if not self._own_place(e):
                                    continue
                                eid = e["src"].split(":", 1)[1]
                                ids.add(eid)
                                found_paths.setdefault(eid, chain[child] + [pred + "⁻¹", self.store.label(e["src"])])
                return ids, found_paths
            if depth < 0:  # "lăng bố Bác Hồ": the father (or grandfather) of the person, his places
                level, paths = [anchor], {}
                chain = {anchor: [self.store.label(anchor)]}
                for _ in range(-depth):
                    up = []
                    for node in level:
                        for e in self.store.outgoing(node, "CHILD_OF", tenant):
                            chain[e["dst"]] = chain[node] + ["CHILD_OF", self.store.label(e["dst"])]
                            up.append(e["dst"])
                    level = up
                entity_ids = set()
                for parent in level:
                    for pred in ("COMMEMORATES", "RELATED_TO"):
                        for e in self.store.incoming(parent, pred, tenant):
                            if not self._own_place(e):
                                continue
                            eid = e["src"].split(":", 1)[1]
                            entity_ids.add(eid)
                            paths.setdefault(eid, chain[parent] + [pred + "⁻¹", self.store.label(e["src"])])
                if not level:
                    return None
                plan = Plan("ancestors" if entity_ids else "ancestors_none", " ".join(head), entity_ids or {"__none__"},
                            paths, anchor=self.store.label(anchor))
                plan.modifier = " ".join(folded[found[1]:])
                return plan
            kind = "descendants"
            entity_ids, paths = walk(depth)
            if not entity_ids and depth < max(self.KIN_WORDS.values()):
                # "lăng mộ con vua Minh Mạng" (user 28/11): no child has a place here, so the later generations,
                # said so in the plan, rather than the plain search answering with Minh Mạng's own tomb
                entity_ids, paths = walk(max(self.KIN_WORDS.values()))
                kind = "descendants_wider"
            if not entity_ids:  # the person is known, nobody of the line has a place here: no images, not his own
                entity_ids, kind = {"__none__"}, "descendants_none"
            plan = Plan(kind, " ".join(head), entity_ids, paths, anchor=self.store.label(anchor))
            plan.modifier = " ".join(folded[found[1]:])
            return plan
        return None

    def _by_brand(self, query: str) -> Plan | None:
        """"vinhome có biển hồ" (2026-11-25): a query that opens with a brand ("Vinhomes", "Vincom",
        "Masteri") is searched among the places whose name carries it. A brand word is one that is
        not a Vietnamese syllable (so "khach" / "nguyen" never are), occurs in 3+ entity names, and
        may be typed short ("vinhome" for "vinhomes")."""
        words = [f for _, f in self._words(query)]
        while words and words[0] in KIND_LEAD:
            words = words[1:]
        if not words or len(words[0]) < 5 or words[0] in self.syllables:
            return None
        brand = words[0]
        ids = {eid for eid, ws in self.name_words.items() if any(w.startswith(brand) and len(w) - len(brand) <= 2 for w in ws)}
        if len(ids) < 3:
            return None
        paths = {eid: [brand, "trong tên", self.store.label(f"entity:{eid}")] for eid in ids}
        return Plan("by_brand", " ".join(words), ids, paths, anchor=brand)

    def _by_kind(self, query: str, tenant: str) -> Plan | None:
        """"nhà thờ công giáo có phương đình" (2026-11-25): a query that opens with 3+ words that
        begin a group label ("Nhà thờ Công giáo — Giáo tỉnh Hà Nội") is searched among that group's
        entities only, so an ancestral "nhà thờ" (đền thờ Nguyễn Bỉnh Khiêm) stays out. Two words
        ("nhà thờ") are too broad to restrict."""
        if any(l.kind == "name" or len(l.name.split()) >= 3 for l in self.linker.link(query)):
            # a named place ("Nhà máy Điện gió La Gàn"): its own name decides, not the group
            return None
        words = [f for _, f in self._words(query)]
        while words and words[0] in KIND_LEAD:
            words = words[1:]
        for n in range(min(5, len(words)), KIND_MIN_WORDS - 1, -1):
            prefix = " ".join(words[:n])
            groups = self.groups_by_prefix.get(prefix)
            if not groups:
                continue
            ids = {e["src"].split(":", 1)[1] for g in groups for e in self.store.incoming(g, "INSTANCE_OF", tenant)}
            if not ids:
                continue
            label = self.store.label(sorted(groups)[0]).split(" — ")[0]
            paths = {eid: [label, "INSTANCE_OF⁻¹", self.store.label(f"entity:{eid}")] for eid in ids}
            plan = Plan("by_kind", " ".join(words), ids, paths, anchor=label)
            plan.type_label = label
            return plan
        return None

    KING_RE = re.compile(r"\b(?:vi )?vua (cuoi cung|dau tien) (?:cua )?(?:trieu dai |trieu |nha |thoi )?"
                         r"(tien le|hau le|le so|tay son|dinh|ly|tran|ho|mac|nguyen|le)\b")

    OWN_ROLES = ("thờ", "nơi ở", "mộ", "lăng", "an táng", "quê", "sinh ra")

    def _own_place(self, e: dict) -> bool:
        """A person's own place for kin walks: commemorated / worshipped there, or a "related" edge whose role says
        residence, worship or burial (28/11: "vua Thiệu Trị đến thăm đền Quán Thánh" is not Thiệu Trị's place)."""
        if not e["src"].startswith("entity:"):
            return False
        if e["predicate"] != "RELATED_TO":
            return True
        role = (e.get("role") or "").lower()
        return any(r in role for r in self.OWN_ROLES)

    def _name_the_king(self, query: str) -> str:
        """"biệt thự của vị vua cuối cùng triều Nguyễn" -> "biệt thự của Bảo Đại" (user 28/11): first or last
        emperor of a dynasty, in dynasties.json order. Any other query comes back unchanged."""
        words = self._words(query)
        folded = " ".join(f for _, f in words)
        m = self.KING_RE.search(folded)
        if not m:
            return query
        kings = DYNASTIES[DYNASTY_ALIAS.get(m.group(2), m.group(2))]
        king = kings[-1] if m.group(1) == "cuoi cung" else kings[0]
        a, b = folded[:m.start()].count(" "), folded[:m.end()].count(" ") + 1  # token span of the match
        raw = [r for r, _ in words]
        return " ".join(raw[:a] + [king] + raw[b:])

    def _of_person(self, query: str, tenant: str) -> Plan | None:
        """"<what> của <person>" (user 28/11 "biệt thự của Bảo Đại"): places tied to the person in the graph
        (commemorates / worships, founded, created, related) or bearing the person's name; <what> narrows by kind."""
        folded = [f for _, f in self._words(query)]
        for i in range(1, len(folded) - 1):
            if folded[i] != "cua":
                continue
            start = i + 1
            for title in self.KIN_TITLES:
                if tuple(folded[start:start + len(title)]) == title and self._longest(folded, start, self.person_words) is None:
                    start += len(title)
                    break
            found = self._longest(folded, start, self.person_words)
            if found is None:
                continue
            person = found[0]
            label = self.store.label(person)
            entity_ids, paths = set(), {}
            for pred in ("COMMEMORATES", "FOUNDED_BY", "CREATED_BY", "RELATED_TO"):
                for e in self.store.incoming(person, pred, tenant):
                    if e["src"].startswith("entity:"):
                        eid = e["src"].split(":", 1)[1]
                        entity_ids.add(eid)
                        paths.setdefault(eid, [label, pred + "⁻¹", self.store.label(e["src"])])
            names = {fold(label)} | {fold(a) for a in (self.store.nodes.get(person, {}).get("aliases") or [])
                                     if len(a.split()) >= 2}
            for eid in self.all_entities:
                n = self.store.label(f"entity:{eid}")
                text = " " + fold(n) + " "
                if any(f" {x} " in text for x in names):
                    entity_ids.add(eid)
                    paths.setdefault(eid, [label, "tên", n])
            if not entity_ids:
                return None
            plan = Plan("of_person", " ".join(folded[:i]), entity_ids, paths, anchor=label)
            plan.modifier = " ".join(folded[found[1]:])
            return plan
        return None

    def _dynasty(self, query: str, tenant: str) -> Plan | None:
        """"<what> [triều đại|các vua] nhà|triều|thời <dynasty>": places named for one of its emperors (a person
        node they commemorate / worship, or the emperor's name in the place name: "Lăng Tự Đức" has no person
        node), or naming the dynasty ("Khu mộ vua nhà Đinh Lê"); <what> narrows by kind afterwards."""
        text = fold(query)
        m = DYNASTY_RE.search(text)
        if not m or m.start() == 0:
            return None
        key = DYNASTY_ALIAS.get(m.group(1), m.group(1))
        kings = DYNASTIES[key]
        label = DYNASTY_LABEL[key]
        names = [fold(k) for k in kings]
        dyn_words = " nha " + m.group(1) + " "
        entity_ids, paths = set(), {}
        for nid, n in self.store.nodes.items():
            if not nid.startswith("entity:"):
                continue
            name = " " + fold(n.get("label", "")) + " "
            # only a memorial word before the emperor's name: streets, parks and towers carry kings' names too
            hit = next((k for k, f in zip(kings, names)
                        if re.search(rf"\b(?:lang|mo|den|den tho|mieu|tuong dai|tuong|dien tho|vua) {re.escape(f)} ", name)), None)
            if hit or dyn_words in name:
                eid = nid.split(":", 1)[1]
                entity_ids.add(eid)
                paths[eid] = [label, *(["vua", hit] if hit else []), "tên", n["label"]]
        for king, f in zip(kings, names):
            for pid in self.person_by_folded.get(f, ()):
                for pred in ("COMMEMORATES", "WORSHIPS"):
                    for e in self.store.incoming(pid, pred, tenant):
                        eid = e["src"].split(":", 1)[1]
                        entity_ids.add(eid)
                        paths.setdefault(eid, [label, "vua", king, pred + "⁻¹", self.store.label(e["src"])])
        if not entity_ids:
            return None
        what = re.sub(r"\b(cua|cac vua|vua|trieu dai|cac)\s*$", "", text[:m.start()].strip()).strip()
        plan = Plan("dynasty", what, entity_ids, paths, anchor=label)
        if what and what not in GENERIC_WHAT and not self._narrow_by_kind_word(plan, tenant, query)[0]:
            return None  # "đền thờ vua nhà Trần" and no such temple in the set: the plain search ("Đền Trần") does better
        return plan

    def _kind_has(self, query: str, tenant: str) -> Plan | None:
        """"<kind> có <description>" (user 28/11: "nhà thờ có tháp chuông" also gave pagodas): the places of
        that kind (name or group label opens with it, accents kept: _narrow_by_kind_word); the description
        only ranks. Not for a named place ("Nhà thờ Lớn có ..." is that church)."""
        words = self._words(query)
        folded = [f for _, f in words]
        i = next((j for j in range(1, min(len(folded), 5)) if folded[j] == "co" and words[j][0] in ("có", "co")), None)
        # the kind is the words before "có": no place word among them ("cửa hàng ở 999 Không Có")
        if i is None or set(folded[:i]) & {"o", "tai", "gan", "thuoc", "cung"} \
                or any(l.kind == "name" for l in self.linker.link(query)):
            return None
        head = " ".join(re.split(r"\s+", query.strip())[:i])
        plan = Plan("kind_has", " ".join(folded[:i]), set(self.all_entities))
        # the graph's type of that kind plus places whose name says it (_narrow_by_type): a name filter alone
        # dropped "Fairway sân Sea Links" for "sân golf ... có hàng cọ" (g3 visual 0.664 -> 0.566, 28/11)
        self._narrow_by_type(plan, tenant, head)
        if not plan.type_label or len(plan.entity_ids) * 2 > len(self.all_entities):
            return None
        tid = f"type:{fold(plan.type_label)}"  # the kind word found ("sân golf" in "sân golf ven biển"): its graph type too
        if tid in self.store.nodes:
            groups = {e["src"] for e in self.store.incoming(tid, "SUBCLASS_OF", tenant)}
            plan.entity_ids |= {m.split(":", 1)[1] for g in groups for m in self.group_members.get(g, ())}
        plan.anchor = plan.type_label
        plan.paths = {e: [f"loại: {plan.type_label}", self.store.label(f"entity:{e}")] for e in plan.entity_ids}
        return plan
