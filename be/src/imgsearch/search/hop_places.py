"""Plans "<what> ở / tại / thuộc <place | admin unit | region | member group>" (MultiHop mixin)."""
from __future__ import annotations

import re
import unicodedata
from .entities import fold
from .hop_common import ADMIN_WORDS, MEMBER_KINDS, MEMBER_WORDS, PLACE_WORDS, Plan, _PROVINCE_RE, _capital_runs


class _Places:
    # ---- "<what> ở <place> [modifier]" and "<what> thuộc giáo phận <name> [modifier]" ----
    @staticmethod
    def _words(query: str) -> list[tuple[str, str]]:
        """(typed word lower-cased, folded word) for each word that has letters or digits."""
        out = []
        for raw in re.split(r"\s+", unicodedata.normalize("NFC", query.lower().strip())):
            raw = raw.strip(".,;:!?()\"'")
            folded = fold(raw)
            if folded:
                for part in folded.split():  # "tp.hcm" folds to two words
                    out.append((raw if len(folded.split()) == 1 else part, part))
        return out

    @staticmethod
    def _connectors(words: list[tuple[str, str]], table: dict[str, str]) -> list[int]:
        """Positions of connector words: the accented spelling, or the plain one typed without accents."""
        plain = set(table.values())
        return [i for i, (raw, folded) in enumerate(words)
                if raw in table or (raw.isascii() and raw in plain)]

    @staticmethod
    def _longest(folded: list[str], start: int, table: dict[tuple, str]) -> tuple[str, int] | None:
        """Longest key of `table` (a word tuple) starting at `start`: (value, end position)."""
        for end in range(len(folded), start, -1):
            hit = table.get(tuple(folded[start:end]))
            if hit is not None:
                return hit, end
        return None

    def _in_place_query(self, query: str, tenant: str) -> Plan | None:
        words = self._words(query)
        folded = [f for _, f in words]
        for i in self._connectors(words, PLACE_WORDS):
            if i == 0:
                continue
            start = i + 1
            for admin in ADMIN_WORDS:
                if tuple(folded[start:start + len(admin)]) == admin and self._longest(folded, start, self.place_words) is None:
                    start += len(admin)
                    break
            found = self._longest(folded, start, self.place_words)
            if found is None:
                plan = self._in_admin(folded, i, start, tenant)  # "ở Gia Lâm, Hà Nội", "tại quận 7"
                if plan is not None:
                    return plan
                continue
            if any(tuple(folded[start:start + len(n)]) == n for n in self.not_places):
                continue
            plan = self._in_place(" ".join(folded[:i]), found[0], tenant)
            if plan is not None:
                plan.modifier = " ".join(folded[found[1]:])
                return plan
        # "nhà thờ đá cổ ninh bình" (user 28/11): a province of 2+ words closing the query, no "ở", is the place
        # too; not after a proper name ("nhà máy xi măng Fico Tây Ninh", a capital past the first word, or a
        # linked name: "Cầu Rồng Đà Nẵng") nor a street ("42 Nguyễn Huệ" is no Huế)
        if any(l.kind == "name" for l in self.linker.link(query)):
            return None
        # 01/12: a district / town closing the query works the same way ("sân golf Chí Linh")
        for table in (self.place_words, self.admin_words):
            for j in range(1, len(folded)):
                found = self._longest(folded, j, table)
                if found and found[1] == len(folded) and found[1] - j >= 2 \
                        and not any(tuple(folded[j:j + len(n)]) == n for n in self.not_places):
                    typed = [w for w in (r.strip(".,;:!?()\"'") for r in query.split()) if fold(w)]
                    if len(typed) != len(folded) or any(w[:1].isupper() for w in typed[1:j]):
                        return None  # _words lower-cases: the capitals come from the typed words
                    if table is self.place_words:
                        return self._in_place(" ".join(folded[:j]), found[0], tenant)
                    return self._in_admin(folded, j, j, tenant)
        return None

    def _in_admin(self, folded: list[str], i: int, start: int, tenant: str) -> Plan | None:
        """A district or commune after "ở / tại" (2026-11-25, "tòa nhà văn phòng ở Gia Lâm Hà Nội"):
        entities placed in it; a province right after it picks among same-named units."""
        typed = ""
        while tuple(folded[start:start + 1]) in {("huyen",), ("quan",), ("phuong",), ("xa",)} | set(ADMIN_WORDS):
            typed = typed or folded[start]
            start += 1
        found = self._longest(folded, start, self.admin_words)
        if found is None:
            return None
        region = self._longest(folded, start, self.region_words)
        if region is not None and region[1] >= found[1]:
            return None  # "ở Đông Nam Bộ" is the zone, not "xã Đông Nam"
        units, end = found
        if typed in ("huyen", "quan", "phuong", "xa"):  # "quận 7" is not "phường 7"
            units = {u for u in units if fold(self.store.label(u)).startswith(typed + " ")} or units
        province = self._longest(folded, end, self.place_words)
        if province is not None:
            units = {u for u in units if self.admin_province.get(u) in (None, province[0])} or units
        entity_ids, paths = set(), {}
        units = set(units) | {c for u in units for c in self.admin_children.get(u, ())}  # huyện -> its xã
        for unit in units:
            for e in self.store.incoming(unit, "LOCATED_IN", tenant):
                eid = e["src"].split(":", 1)[1]
                if province is not None and self.admin_province.get(unit) is None:
                    if province[0] not in self._provinces(e["src"], tenant):
                        continue
                entity_ids.add(eid)
                paths[eid] = [self.store.label(unit), "LOCATED_IN⁻¹", self.store.label(e["src"])]
        if not entity_ids:
            return None
        self._add_subareas(entity_ids, paths, tenant)
        label = " / ".join(sorted({self.store.label(u) for u in units}))
        plan = Plan("in_place", " ".join(folded[:i]), entity_ids, paths, anchor=label)
        plan.modifier = " ".join(folded[(province[1] if province else end):])
        return plan

    def _add_subareas(self, entity_ids: set[str], paths: dict, tenant: str) -> None:
        """Places named after an area already in the set join it: "Khu chung cư Vinhomes Ocean Park"
        is in Gia Lâm, so "TechnoPark Tower (Vinhomes Ocean Park, Hà Nội)" is too. Area = a run of
        2+ capitalised words of a member's main name, not a province name, found in the other
        entity's name; the other entity must have a known province, one of the set's."""
        provinces = {p for e in entity_ids for p in self._provinces(f"entity:{e}", tenant)}
        areas = set()
        for eid in list(entity_ids):
            name = self.store.label(f"entity:{eid}")
            for run in _capital_runs(re.sub(r"\([^)]*\)", " ", name)):  # the range À-Ỹ also holds lower case
                key = fold(run).strip()
                if len(key) >= 8 and key not in self.place_nodes and not _PROVINCE_RE.fullmatch(key):
                    areas.add(key)
        if not areas:
            return
        for core_words, nid in self.entity_cores:
            eid = nid.split(":", 1)[1]
            if eid in entity_ids:
                continue
            text = " " + fold(self.store.label(nid)) + " "
            hit = next((a for a in areas if f" {a} " in text), None)
            # a known province, the same as the set's ("Tượng Phật Quan Âm" alone names no area)
            if hit and provinces and self._provinces(nid, tenant) and not (self._provinces(nid, tenant) - provinces):
                entity_ids.add(eid)
                paths[eid] = [hit, "khu thuộc", self.store.label(nid)]

    def _in_member(self, query: str, tenant: str) -> Plan | None:
        words = self._words(query)
        folded = [f for _, f in words]
        for i in self._connectors(words, MEMBER_WORDS):
            if i == 0:
                continue
            for kind, prefix in MEMBER_KINDS.items():
                if tuple(folded[i + 1:i + 1 + len(kind)]) != kind:
                    continue
                start = i + 1 + len(kind)
                table = self.member_words.get(prefix, {})
                # "GP Bắc Ninh": the kind word is also the first word of the label.
                found = self._longest(folded, start, table) or self._longest(folded, i + 1, table)
                if found is None:
                    continue
                member = found[0]
                entity_ids, paths = set(), {}
                for e in self.store.incoming(member, "MEMBER_OF", tenant):
                    eid = e["src"].split(":", 1)[1]
                    entity_ids.add(eid)
                    paths[eid] = [self.store.label(member), "MEMBER_OF⁻¹", self.store.label(e["src"])]
                if entity_ids:
                    plan = Plan("in_member", " ".join(folded[:i]), entity_ids, paths, anchor=self.store.label(member))
                    plan.modifier = " ".join(folded[found[1]:])
                    return plan
        return None

    REGION_LEAD = {("o",), ("tai",), ("khu", "vuc"), ("vung",), ("o", "khu", "vuc"), ("tai", "khu", "vuc")}

    def _in_region(self, query: str, tenant: str) -> Plan | None:
        """"<what> [ở|tại] <region> [modifier]": entities located in any province of the region."""
        folded = [f for _, f in self._words(query)]
        for i in range(1, len(folded)):
            found = self._longest(folded, i, {k: k for k in self.region_words})
            if found is None:
                continue
            label, places = self.region_words[found[0]]
            head = folded[:i]
            for lead in sorted(self.REGION_LEAD, key=len, reverse=True):
                if len(head) > len(lead) and tuple(head[-len(lead):]) == lead:
                    head = head[:-len(lead)]
                    break
            entity_ids, paths = set(), {}
            for place in places:
                for e in self.store.incoming(place, "LOCATED_IN", tenant):
                    eid = e["src"].split(":", 1)[1]
                    entity_ids.add(eid)
                    paths.setdefault(eid, [label, "gồm", self.store.label(place), "LOCATED_IN⁻¹", self.store.label(e["src"])])
            if not entity_ids:
                return None
            plan = Plan("in_region", " ".join(head), entity_ids, paths, anchor=label)
            plan.modifier = " ".join(folded[found[1]:])
            return plan
        return None

    # Kin word -> how many generations down it reaches. "cháu" is used loosely for any later
    # generation (user, 2026-11-23: "Minh Mạng, Tự Đức là cháu Gia Long"); "con" is one generation.
    KIN_WORDS = {("con", "chau"): 99, ("hau", "due"): 99, ("dong", "doi"): 99, ("chau",): 99,
                 ("chat",): 99, ("con",): 1, ("con", "trai"): 1, ("con", "gai"): 1,
                 # going up (user 28/11 "lăng bố bác Hồ"): negative = generations above the person
                 ("bo",): -1, ("cha",): -1, ("than", "phu"): -1, ("cha", "de"): -1, ("ong", "noi"): -2}
    KIN_TITLES = [("vua",), ("chua",), ("hoang", "de"), ("dong", "ho"), ("ho",), ("cu",)]
