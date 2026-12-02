"""Superlatives, class values and type narrowing of a plan (MultiHop mixin)."""
from __future__ import annotations

import re
import unicodedata
from .entities import fold
from .hop_common import KIND_LEAD, KIND_WORDS, Plan, _GROUP, _KINDS, _SAME, _TALL


class _Narrow:
    def _prefer_superlative(self, plan: Plan, tenant: str) -> None:
        """"to nhất" / "lớn nhất" ... in <what>: drop those words from <what> and rank first the
        entities of the set whose own page title says it (graph SUPERLATIVE edges, evidence kept
        in the path). Ranking only: precision of the page-title rule is not measured yet."""
        words = plan.what.split()
        for i in range(len(words)):
            for adj, key in self.superlative_words.items():
                n = len(adj)
                if tuple(words[i:i + n]) == adj and words[i + n:i + n + 1] == ["nhat"]:
                    plan.what = " ".join(words[:i] + words[i + n + 1:])
                    plan.superlative = f"{key} nhất"
                    for e in self.store.incoming(f"superlative:{fold(key)}", "SUPERLATIVE", tenant):
                        eid = e["src"].split(":", 1)[1]
                        if eid in plan.entity_ids:
                            plan.prefer.add(eid)
                            plan.paths[eid] = plan.paths.get(eid, []) + \
                                ["SUPERLATIVE", f"{key} nhất {e.get('scope', '')}".strip()]
                    if not plan.prefer and (order := self.order_attr(key, plan.what)):
                        self._prefer_by_value(plan, *order)
                    return

    # "cổ nhất" with no page title saying it: the oldest by year built (Wikidata, else articles);
    # "cao nhất": the tallest by Wikidata height. Ranking only, the evidence names the source.
    ORDER_ATTR = {"cổ": ("year_built", 1), "cao": ("height_m", -1),
                  # sizes (external.sizes, 30/11): "to / lớn / rộng nhất" by area, "dài nhất" by length
                  "lớn": ("area_m2", -1), "rộng": ("area_m2", -1), "dài": ("length_m", -1)}
    ORDER_TOP = 3
    def order_attr(self, key: str, what: str) -> tuple[str, int] | None:
        """"lớn / to nhất" of a statue, tower or building is its height, not an area (kinds.TALL_KINDS)."""
        if key == "lớn" and _GROUP.get(self.kind_of(fold(what).split())) in _TALL:
            return "height_m", -1
        return self.ORDER_ATTR.get(key)

    @staticmethod
    def kind_of(words: list[str]) -> str | None:
        """The first kind (kinds.KINDS, folded) in the query words before "<adj> nhất", None when they name none."""
        text = f" {' '.join(words)} "
        found = [(text.find(f" {k} "), -len(k), k) for k in _KINDS if f" {k} " in text]
        return min(found)[2] if found else None

    @staticmethod
    def of_kind(node: dict, kind: str) -> bool:
        """The entity's name or its type label (leaf) starts with the kind or one of its group (kinds.same_kind):
        "Tượng & phù điêu ..." for "tuong", Landmark 81 ("Tòa nhà văn phòng ...") for "thap"."""
        return any(f"{fold(node.get(k) or '')} ".startswith(f"{w} ") for k in ("label", "leaf")
                   for w in _SAME.get(kind, (kind,)))

    def measure(self, node: dict, attr: str) -> tuple[int, float | None]:
        """(0, own value), else (1, value of what it is part of: in_<attr>, external.sizes), else (2, None)."""
        for tier, k in ((0, attr), (1, "in_" + attr)):
            if isinstance(v := node.get(k), (int, float)):
                return tier, v
        return 2, None

    def _prefer_by_value(self, plan: Plan, attr: str, sign: int) -> None:
        values = [(eid, *self.measure(self.store.nodes.get(f"entity:{eid}", {}), attr)) for eid in plan.entity_ids]
        values = sorted(((tier, sign * v, eid, v) for eid, tier, v in values if v is not None))
        for tier, _, eid, v in values[:self.ORDER_TOP]:
            plan.prefer.add(eid)
            node = self.store.nodes[f"entity:{eid}"]
            src = node.get(f"{attr}_source") or node.get("size_source") or "Wikidata"
            what = f"{attr} = {v:g}" if tier == 0 else f"nằm trong công trình có {attr} = {v:g}"
            plan.paths[eid] = plan.paths.get(eid, []) + [what, f"nguồn: {src}"]

    def _by_class_value(self, plan: Plan) -> bool:
        """<what> is a class value ("di tích quốc gia đặc biệt"): keep the entities of that class (True, no type
        narrowing after). A class inside a longer <what> ("khu đô thị cao cấp") only ranks its entities first."""
        what = plan.what.strip()
        found = [k for k in self.class_values if re.search(rf"(?<!\w){re.escape(k)}(?!\w)", what)]
        if not found:
            return False
        key = max(found, key=len)
        label, members = self.class_values[key]
        kept = plan.entity_ids & members
        if not kept:
            return False
        path = ["HAS_CLASS", label]
        if key == what:
            plan.entity_ids, plan.type_label = kept, label
            plan.prefer &= kept
            plan.paths = {e: plan.paths.get(e, [self.store.label(f"entity:{e}")]) + path for e in kept}
            return True
        rest = what.replace(key, " ").split()
        if 1 <= len(rest) <= 3:
            # "<kind> <class>" ("sân bay cấp 4D"): the class is the set and the kind only narrows it, by the name
            # or a type label that holds the kind anywhere ("Cảng hàng không & sân bay" is a "sân bay"). The kind
            # alone kept "Kho ngoại quan sân bay" and lost "Sân đỗ tàu bay Liên Khương" (class_place, 30/11).
            kind = f" {' '.join(rest)} "
            of_kind = {e for e in kept if kind in f" {fold(self.store.label(f'entity:{e}'))} "
                       or any(kind in f" {fold(g)} " for g in self.group_labels_of.get(f"entity:{e}", ()))}
            kept = of_kind or kept
            plan.entity_ids, plan.type_label = kept, label
            plan.prefer &= kept
            plan.paths = {e: plan.paths.get(e, [self.store.label(f"entity:{e}")]) + path for e in kept}
            return True
        if not plan.prefer:
            plan.prefer = kept
            for e in kept:
                plan.paths[e] = plan.paths.get(e, [self.store.label(f"entity:{e}")]) + path
        return False

    SHOP_WORDS = ("cua hang", "chi nhanh", "showroom", "sieu thi", "nha thuoc", "shop")

    def _narrow_to_brand(self, plan: Plan) -> None:
        """"cửa hàng Bảo Tín Minh Châu ở Hà Nội" (01/12): the words after the shop word are a brand, so only the
        places whose name carries it stay; when none does the plan is left as it was. Fewer than k results is
        fine (user 28/11), another brand's shop is not an answer."""
        what = fold(plan.what).strip()
        shop = next((w for w in self.SHOP_WORDS if what.startswith(w + " ")), None)
        brand = what[len(shop):].strip() if shop else ""
        if len(brand) < 3:
            return
        kept = {e for e in plan.entity_ids if f" {brand} " in f" {fold(self.store.label('entity:' + e))} "}
        if kept:
            plan.entity_ids = kept
            plan.prefer &= kept

    def _names_elsewhere(self, plan: Plan, query: str = "") -> bool:
        """<what> names a specific entity (full name) that is not in the qualifying set. So does the whole
        query when a full name or a 3+ word alias sits in it (01/12): "bến xe Miền Đông mới" is one station,
        not bus stations in the Miền Đông region; "Thái miếu nhà Lê Lam Sơn" one temple, not a dynasty."""
        for link in self.linker.link(plan.what, aliases=False):
            if link.kind == "name" and not set(link.entity_ids) & plan.entity_ids:
                return True
        # A name that sits wholly after <what> is the plan's own anchor ("trường mầm non gần <Landmark 81>",
        # "nhà máy do <Asiapetro> xây", "nơi thờ con <vua Gia Long>"), not a competing entity (01/12: this check
        # dropped every "gần" plan, near 0.96 -> 0.01, and some by_org / kin plans).
        text, what = f" {fold(query)} ", f" {plan.what.strip()} "
        rest = text.split(what, 1)[1] if plan.what.strip() and what in text else ""
        for link in self.linker.link(query) if query else ():
            if rest and f" {link.name} " in f" {rest} ":
                continue
            if (link.kind == "name" or len(link.name.split()) >= 3) and not set(link.entity_ids) & plan.entity_ids:
                return True
        return False

    def _narrow_by_type(self, plan: Plan, tenant: str, query: str = "") -> None:
        """When <what> is exactly the name of a type or group in the graph ("bến cảng biển ở
        Khánh Hòa"), keep only the qualifying entities of that type: entity -INSTANCE_OF-> group
        (-SUBCLASS_OF-> type). Ranking by text alone left such queries at the mercy of the
        caption vector (0.10 for the example when typed without accents). Any other <what>, or a
        type with no entity in the set, leaves the plan as it was: nothing is guessed."""
        what = plan.what.strip()
        if not what:
            return
        groups, label = set(), ""
        if f"type:{what}" in self.store.nodes:
            label = self.store.label(f"type:{what}")
            groups = {e["src"] for e in self.store.incoming(f"type:{what}", "SUBCLASS_OF", tenant)}
        if f"group:{what[:120]}" in self.store.nodes:
            label = label or self.store.label(f"group:{what[:120]}")
            groups.add(f"group:{what[:120]}")
        typed = unicodedata.normalize("NFC", self._original_words(query, what).lower()) if query else ""
        if label and typed != fold(typed) and typed != unicodedata.normalize("NFC", label.lower()):
            groups, label = set(), ""  # "lăng" typed with accents is not the type "Làng" (same folded id)
        of_type = {src.split(":", 1)[1] for g in groups for src in self.group_members.get(g, ())}
        kept = plan.entity_ids & of_type
        if kept and len(what.split()) <= 3:
            # a type label does not hold every place of that kind ("Tòa nhà FLC Sea Tower" sits in another leaf):
            # places whose own name says the kind join (2026-11-27, graph2 types come from leaf review)
            kept |= self._narrow_by_kind_word(plan, tenant, query)[0]
        if not kept:
            kept, label = self._narrow_by_kind_word(plan, tenant, query)
        if kept:
            plan.entity_ids = kept
            plan.prefer &= kept
            plan.paths = {e: p for e, p in plan.paths.items() if e in kept}
            plan.type_label = label

    def _narrow_by_kind_word(self, plan: Plan, tenant: str, query: str) -> tuple[set[str], str]:
        """Fallback when <what> is not an exact type label (2026-11-25): its kind word ("nhà thờ" in
        "mấy nhà thờ công giáo", "lăng" in "lăng mộ vua nguyễn") must appear in the entity's name or its
        group label. Compared WITH accents ("lăng" is not "làng"), shortest kind first (one word
        from KIND_WORDS, else the first two words), so the rest of <what> only ranks. Words before the
        kind are skipped when the kind is in KIND_WORDS or opens a group label."""
        typed = unicodedata.normalize("NFC", self._original_words(query, plan.what).lower()) if query else plan.what
        words = [w.strip(".,;:!?") for w in typed.split()]
        while words and fold(words[0]) in KIND_LEAD:
            words = words[1:]
        accented = bool(query) and fold(" ".join(words)) != " ".join(words)
        # "cho o ha noi": one kind word typed without accents is read as the word entity names most often
        # open with ("cho" -> "chợ", "truong" -> "trường"), so the set can still be narrowed.
        if not accented and len(words) == 1 and self.head_accent.get(fold(words[0])) in KIND_WORDS:
            words, accented = [self.head_accent[fold(words[0])]], True
        candidates = []
        if 1 <= len(words) <= 3 and not any(fold(w) in ("va", "hoac") for w in words):
            candidates.append(words)  # a short <what> is the kind itself ("tượng", "tòa nhà"), 2026-11-27
        for i in range(len(words)):
            if fold(words[i]) in ("va", "hoac"):  # a later kind belongs to the other request
                break
            if words[i] in KIND_WORDS:
                candidates.append(words[i:i + 1])
            pair = words[i:i + 2]
            if len(pair) == 2 and (i == 0 or " ".join(pair).lower() in self.group_heads):
                candidates.append(pair)
        for phrase_words in candidates:
            phrase = " " + " ".join(phrase_words) + " "
            norm = (lambda t: " " + unicodedata.normalize("NFC", t.lower()) + " ") if accented else (lambda t: " " + fold(t) + " ")
            if not accented:
                phrase = " " + fold(phrase) + " "
            kept = set()
            # The entity's own name first ("Nhà thờ Cửa Bắc"); its group label only when no name has
            # the word, since labels mix kinds ("Từ đường & nhà thờ Tổ").
            by_name, by_group = set(), set()
            for eid in plan.entity_ids:
                nid = f"entity:{eid}"
                if phrase in norm(self.store.label(nid)):
                    by_name.add(eid)
                # a group whose label OPENS with the kind ("Cửa hàng mẹ & bé" for "cửa hàng"), not one
                # that merely mentions it ("Từ đường & nhà thờ Tổ" for "nhà thờ")
                elif any(norm(label).startswith(phrase) for label in self.group_labels_of.get(nid, ())):
                    by_group.add(eid)
            kept = by_name | by_group
            if kept:
                return kept, phrase.strip()
        return set(), ""

    @staticmethod
    def _original_words(query: str, folded_prefix: str) -> str:
        """The leading words of the user's query that correspond to a folded prefix, keeping the
        user's accents: "nhà thờ cùng giáo phận với ..." -> "nhà thờ", not "nha tho"."""
        target = folded_prefix.split()
        count = len(target)
        words = [w for w in re.split(r"\s+", query.strip()) if fold(w)]
        # where the words are, not the first ones: "cho tôi xem nhà máy ở ..." or a bench's prefix token
        for i in range(len(words) - count + 1):
            if [fold(w) for w in words[i:i + count]] == target:
                return " ".join(words[i:i + count])
        return " ".join(words[:count]) if count else ""
