"""Part 2 of knowledge.py (split under 300 lines, 30/11); import from knowledge, not from here."""
from __future__ import annotations

from collections import Counter
import math
import re
import unicodedata
from .knowledge_p1 import DESC_STOP, LEAD_KINDS, MEMORIAL_LEADS, PASSAGES, PASSAGE_COVERAGE, PERSON_CUES, PERSON_FILLER, SURNAMES, TITLES, TOP_PASSAGES, _group, _nfc_words


class PersonIndex:
    def __init__(self):
        from .. import serving
        from ..external.persons import good_alias, nf
        self.entities: dict[str, set[str]] = {}
        self.aliases: dict[str, set[str]] = {}
        self.categories: dict[str, set[str]] = {}
        self.names: dict[str, str] = {}
        for k in serving.wiki():
            self.names[k["entity_id"]] = k.get("entity_name", "")
            for s in k.get("subjects") or []:
                title = s["title"]
                self.entities.setdefault(title, set()).add(k["entity_id"])
                # aliases only when safe for matching text (28/11: "chiến thắng" is a Wikidata alias of Hồ Chí Minh)
                names = {s.get("name", ""), title, *(a for a in s.get("aliases", []) if good_alias(nf(a), title))}
                self.aliases.setdefault(title, set()).update(
                    " ".join(_nfc_words(n)) for n in names if len(_nfc_words(n)) >= 2)
                # Wikipedia categories name groups of people: "Vua nhà Nguyễn", "Võ tướng nhà Nguyễn".
                self.categories.setdefault(title, set()).update(
                    _group(" ".join(_nfc_words(c))) for c in s.get("categories", []) if len(_nfc_words(c)) >= 2)
        self.passages: dict[str, list[tuple[set, str, str]]] = {}
        if self.entities and PASSAGES.exists():
            import json
            with PASSAGES.open(encoding="utf-8") as fh:
                for line in fh:
                    p = json.loads(line)
                    if p.get("title") in self.entities:
                        words = _nfc_words(p["text"])
                        pairs = {f"{a} {b}" for a, b in zip(words, words[1:])}
                        self.passages.setdefault(p["title"], []).append((set(words), pairs, p["text"]))
        # Rarity of word pairs across all people's passages: "đông du" weighs more than "phong trào".
        df = Counter(pair for plist in self.passages.values() for _, pairs, _ in plist for pair in pairs)
        total = sum(len(plist) for plist in self.passages.values()) or 1
        self.pair_idf = {pair: math.log(1 + total / d) for pair, d in df.items()}

    def _folded(self) -> tuple[dict, dict]:
        """Accent-free copies of names and categories, for queries typed without accents."""
        if not hasattr(self, "_fold_cache"):
            from .entities import fold as _f
            self._fold_cache = ({t: {_f(a) for a in names} for t, names in self.aliases.items()},
                                {t: {_f(c) for c in cats} for t, cats in getattr(self, "categories", {}).items()})
        return self._fold_cache

    @staticmethod
    def description(query: str) -> tuple[bool, list[str], bool]:
        """(the query starts with a memorial word, the words after it and its fillers, a person
        word such as "người" / "ông" stood between them: "lăng mộ NGƯỜI sáng lập ...")."""
        words = _nfc_words(query)
        plain = query.isascii()
        from .entities import fold as _f
        same = (lambda a, b: _f(a) == _f(b)) if plain else (lambda a, b: a == b)
        led = False
        for lead in MEMORIAL_LEADS:
            n = len(lead.split())
            if len(words) >= n and all(same(w, l) for w, l in zip(words[:n], lead.split())):
                words, led = words[n:], lead
                break
        person = False
        while words and any(same(words[0], f) for f in PERSON_FILLER):
            person |= any(same(words[0], c) for c in PERSON_CUES)
            words = words[1:]
        for title in TITLES:  # "lăng của Tả quân Lê Văn Duyệt" -> "lê văn duyệt" (only before a name)
            t = title.split()
            if len(words) > len(t) + 1 and all(same(w, x) for w, x in zip(words, t)):
                words = words[len(t):]
                break
        return led, words, person

    def match(self, query: str) -> list[tuple[str, list[str]]]:
        """(entity_id, evidence path) for the places named for the person the query describes."""
        if not self.entities:
            return []
        led, words, person = self.description(query)
        if not led:  # only "lăng / mộ / tượng đài / khu lưu niệm ... <person>" questions
            return []
        # A name must be the whole description (a place after it is allowed): Wikidata aliases
        # include common words ("Chiến Thắng", "Tân Trào"), so "tượng đài chiến thắng Điện Biên"
        # must not become Hồ Chí Minh.
        plain = query.isascii()
        stops = ("o", "tai") if plain else ("ở", "tại")
        name_part = words[:next((i for i, w in enumerate(words) if w in stops), len(words))]
        whole = " ".join(name_part)
        aliases, categories = self._folded() if plain else (self.aliases, self.categories)
        if plain:
            whole = re.sub(r"\b(?:trieu|vuong trieu)\s", "nha ", whole)
        hits: dict[str, tuple[float, str]] = {}
        for title, names in aliases.items():
            if whole in names:
                hits[title] = (100.0 + len(whole), "tên gọi khác")
        dynasty = ""
        if not hits and len(name_part) >= 2:  # a group: "lăng vua nhà Nguyễn" -> every "Vua nhà Nguyễn"
            group = whole if plain else _group(whole)
            for title, cats in categories.items():
                if group in cats:
                    hits[title] = (50.0, f"danh mục Wikipedia: {group}")
            m = re.search(r"\b(?:nhà|nha)\s+(\w+(?:\s+\w+)?)$", group)
            if m and hits:  # only a real group ("vua nhà Đinh"), not "vị vua sáng lập nhà Đinh"
                dynasty = m.group(1)
        if plain or dynasty:  # passages are matched with accents only
            return self._result(hits, led or "", dynasty)
        content = [w for w in words if w not in DESC_STOP]
        # Described, not named: only with a person word ("lăng mộ NGƯỜI đọc tuyên ngôn"), else
        # "tượng đài chiến thắng Điện Biên Phủ" would become the general of that battle.
        if not hits and person and len(content) >= 2:
            pairs = {f"{a} {b}" for a, b in zip(words, words[1:])}
            need = max(2, math.ceil(PASSAGE_COVERAGE * len(content)))  # "sáng lập" vs "khởi xướng"
            for title, plist in self.passages.items():
                scored = []
                for wset, ppairs, ptext in plist:
                    covered = sum(w in wset for w in content)
                    if covered >= need:
                        shared = pairs & ppairs
                        if len(shared) >= 2:
                            scored.append((covered + sum(self.pair_idf.get(x, 0.0) for x in shared), ptext[:160]))
                if scored:
                    # The best TOP_PASSAGES passages together: a person the page keeps coming back to
                    # this about (Hồ Chí Minh and the Declaration) beats one passing mention.
                    scored.sort(reverse=True)
                    hits[title] = (sum(sc for sc, _ in scored[:TOP_PASSAGES]), scored[0][1])
        return self._result(hits, led or "")

    def _result(self, hits: dict, lead: str = "", dynasty: str = "") -> list[tuple[str, list[str]]]:
        out = []
        if hits:
            top = max(score for score, _ in hits.values())
            for title, (score, why) in sorted(hits.items()):
                if score < top:
                    continue
                for eid in sorted(self.entities[title]):
                    out.append((eid, [title, why, "tưởng niệm tại", self.names.get(eid, eid)]))
        if dynasty:
            # Places named after the dynasty itself: "Khu mộ vua nhà Đinh Lê", "Lăng Lý Bát Đế".
            have = {e for e, _ in out}
            from .entities import fold as _f
            d = _f(dynasty)
            for eid, name in self._all_names().items():
                n = " " + _f(name) + " "
                # "lăng Lý Bát Đế" style only for a dynasty name that is not a common surname, else
                # "mộ Nguyễn Văn Cừ" would join "lăng vua nhà Nguyễn"
                loose = any(f" {w} {d} " in n and (d not in SURNAMES or f" {w} {d} bat de " in n)
                            for w in ("lang", "mo", "den", "dien"))  # "Lăng Lý Bát Đế": the eight Lý kings
                if eid not in have and (f" nha {d} " in n or f" vua {d} " in n or loose):
                    out.append((eid, [f"nhà {dynasty}", "tên địa điểm", name]))
        # Only the kind of memorial asked for ("lăng" -> tombs, not statues), when any is left.
        kinds = LEAD_KINDS.get(lead or "", ())
        if kinds:
            from .entities import fold as _f
            names = self._all_names()
            # none of the asked kind (a "lăng" of someone who only has statues): no plan, the
            # ordinary search answers instead of showing the wrong kind of place
            out = [(e, p) for e, p in out if any(f" {k} " in " " + _f(names.get(e, self.names.get(e, ""))) + " " for k in kinds)]
        return out

    def _all_names(self) -> dict[str, str]:
        if not hasattr(self, "_names_all"):
            try:
                from .. import serving
                self._names_all = {e["entity_id"]: e["entity_name"] for e in serving.entities()}
            except Exception:  # noqa: BLE001 - tests without a database
                self._names_all = dict(self.names)
        return self._names_all


NEAR_WORDS = 12


MEASURE_WORDS = {"dài", "cao", "rộng", "sâu", "nặng", "lớn", "nhỏ", "khoảng", "gần", "hơn", "có", "với", "gồm", "ngọn"}


UNITS = ("tầng", "mét", "m", "bậc", "gian", "mái", "cột", "km", "ha", "tấn", "pho", "bức", "cửa", "nhịp", "làn", "tuổi")


_NUMBER = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(" + "|".join(UNITS) + r")\b")


class NumberIndex:
    def __init__(self):
        from .. import serving
        import json
        self.entities: dict[str, set[str]] = {}
        self.names: dict[str, str] = {}
        for k in serving.wiki():
            self.names[k["entity_id"]] = k.get("entity_name", "")
            for page in ([k["place"]] if k.get("place") else []) + (k.get("institutions") or []):
                self.entities.setdefault(page["title"], set()).add(k["entity_id"])
        self.by_number: dict[str, list[tuple[str, set, str]]] = {}
        if not PASSAGES.exists():
            return
        with PASSAGES.open(encoding="utf-8") as fh:
            for line in fh:
                p = json.loads(line)
                if p.get("title") not in self.entities:
                    continue
                text = unicodedata.normalize("NFC", p["text"].lower())
                for m in _NUMBER.finditer(text):
                    key = f"{m.group(1).replace(',', '.')} {m.group(2)}"
                    # Only the words near the number: "cầu dài 5 km" must not match "cách thác 5 km".
                    before = _nfc_words(text[:m.start()])[-NEAR_WORDS:]
                    after = _nfc_words(text[m.end():])[:NEAR_WORDS]
                    self.by_number.setdefault(key, []).append((p["title"], set(before + after), p["text"]))

    def match(self, query: str) -> list[tuple[str, list[str]]]:
        text = unicodedata.normalize("NFC", query.lower())
        keys = [f"{m.group(1).replace(',', '.')} {m.group(2)}" for m in _NUMBER.finditer(text)]
        if not keys:
            return []
        rest = [w for w in _nfc_words(_NUMBER.sub(" ", text))
                if w not in DESC_STOP and w not in MEASURE_WORDS and not w.isdigit()]
        best: dict[str, tuple[int, str]] = {}
        for key in keys:
            for title, words, ptext in self.by_number.get(key, []):
                shared = sum(w in words for w in rest)
                if shared >= 1 and shared > best.get(title, (0, ""))[0]:
                    i = ptext.lower().find(key.split()[0])
                    best[title] = (shared, ptext[max(0, i - 80):i + 80])
        if not best:
            return []
        top = max(score for score, _ in best.values())
        return [(eid, [title, f"Wikipedia: …{snip}…", "tại", self.names.get(eid, eid)])
                for title, (score, snip) in sorted(best.items()) if score == top
                for eid in sorted(self.entities[title])]
