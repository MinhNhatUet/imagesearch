"""Dictionary entity linking: find approved entities whose name appears in a query.

Matching is on accent-folded, lower-cased word sequences, so "nha tho lon ha noi"
finds "Nhà thờ Lớn Hà Nội". Only names of at least two words are used, to avoid
generic one-word hits. Longest matches win; overlapping shorter matches are dropped.

Partial names: users shorten names ("beauty box", "vinhomes central park", "sao mai").
A run of 2-5 consecutive words of a name becomes an alias when the phrase is specific:
it appears (in names or approved captions) for at most ALIAS_MAX_ENTITIES entities.
Generic phrases such as "nhiều tầng" or "ven biển" occur across many entities' captions
and are rejected. Full names are matched before aliases. Aliases are matched with
diacritics when the query has them, so "chùa mái" does not hit "Chùa Mai"; queries
typed without accents use the folded table.
"""
from __future__ import annotations

import functools
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass

from .. import corrections
from ..records import main_name, strip_accents

_WORDS = re.compile(r"[a-z0-9]+")


# Upper-case letters only (the range "À-Ỹ" also holds lower-case ones), and a capitalised word that is not ALL CAPS.
UPPER = "".join(c for c in map(chr, range(0x41, 0x1EFA)) if c.isupper())
CAP_WORD = rf"[{UPPER}](?![{UPPER}])[\w']*"


@functools.lru_cache(maxsize=1 << 18)  # the graph router folds the same entity labels on every query
def fold(text: str) -> str:
    return " ".join(_WORDS.findall(strip_accents(text).lower()))


def norm(text: str) -> str:
    """Lower-case words that keep diacritics ("chùa mái" stays distinct from "Chùa Mai")."""
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFC", text.lower())))


def has_accents(text: str) -> bool:
    return fold(text) != " ".join(re.findall(r"\w+", text.lower()))


ALIAS_MAX_ENTITIES = 5
ALIAS_MIN_CHARS = 6
ALIAS_MAX_WORDS = 5


@dataclass(frozen=True)
class Link:
    entity_ids: tuple[str, ...]
    name: str
    start: int
    end: int
    kind: str = "name"  # "name" (full name) or "alias" (distinctive part of a name)


class EntityLinker:
    def __init__(self, entities: list[dict] | None = None, captions: dict[str, list[str]] | None = None):
        """Without arguments, reads the synced entities and approved captions. Tests pass both."""
        if entities is None:
            from .. import serving
            entities = serving.entities()
            captions = self._load_captions()
        self._entity_names = [e["entity_name"] for e in entities]
        self._padded = [(e["entity_id"], f" {fold(e['entity_name'])} ") for e in entities]
        self._kind_heads = {fold(e.get("leaf_label", "").split(" — ")[0].split(" (")[0]) for e in entities} - {""}
        names: dict[str, set[str]] = defaultdict(set)
        # Words of each entity's parenthesised note ("Hà Nội", "Xuân Trường", "Trụ sở VPBank"),
        # used to pick among entities that share a main name.
        self.note_words: dict[str, set[str]] = {}
        for e in entities:
            note = re.search(r"\(([^)]*)\)\s*$", e["entity_name"])
            self.note_words[e["entity_id"]] = set(fold(note.group(1)).split()) if note else set()
        for e in entities:
            for candidate in {main_name(e["entity_name"]), e["entity_name"]}:
                folded = fold(candidate)
                if len(folded.split()) >= 2:
                    names[folded].add(e["entity_id"])
        # User-confirmed names (corrections.py): extra names an entity is known by, and names
        # that must not reach it ("Nhà thờ Bùi Chu" is the cathedral, not Trung Lao).
        known = {e["entity_id"] for e in entities}
        blocked: dict[str, set[str]] = defaultdict(set)
        for c in corrections.load():
            if c["entity_id"] not in known:
                continue
            for extra in c.get("names", []):
                names[fold(extra)].add(c["entity_id"])
            for wrong in c.get("not_names", []):
                blocked[c["entity_id"]].add(fold(wrong))
        for eid, phrases in blocked.items():
            for phrase in phrases:
                names.get(phrase, set()).discard(eid)
        names = defaultdict(set, {k: v for k, v in names.items() if v})
        # Longest first so a full name beats a name it contains.
        self.names = sorted(names.items(), key=lambda kv: -len(kv[0]))
        aliases = self._aliases(entities, names, captions or {})  # with diacritics
        self.aliases = [(phrase, kept) for phrase, ids in aliases
                        if (kept := {i for i in ids if fold(phrase) not in blocked.get(i, ())})]
        self.folded_aliases = self._fold_table(self.aliases, entities, captions or {})  # for queries typed without accents
        self._lookup = {id(t): self._index(t) for t in (self.names, self.aliases, self.folded_aliases)}

    @staticmethod
    def _index(table: list[tuple[str, set[str]]]) -> tuple[dict[str, tuple[int, set[str]]], list[int]]:
        """phrase -> (position in the table, ids), and the word counts that occur in the table.
        Lets link() look up the query's own word runs instead of scanning every phrase."""
        by_phrase = {phrase: (n, ids) for n, (phrase, ids) in enumerate(table)}
        return by_phrase, sorted({len(phrase.split()) for phrase in by_phrase})

    @staticmethod
    def _load_captions() -> dict[str, list[str]]:
        from .. import serving
        captions: dict[str, list[str]] = defaultdict(list)
        for record in serving.images():
            for link in record["links"]:
                captions[link["entity_id"]].append(link["mo_ta"])
        return captions

    @staticmethod
    def _aliases(entities: list[dict], names: dict[str, set[str]],
                 captions: dict[str, list[str]]) -> list[tuple[str, set[str]]]:
        # Which entities mention each phrase anywhere (name or approved caption).
        texts: dict[str, list[str]] = defaultdict(list)
        for e in entities:
            texts[e["entity_id"]].append(e["entity_name"])
            texts[e["entity_id"]].extend(captions.get(e["entity_id"], []))
        mentioned_by: dict[str, set[str]] = defaultdict(set)
        for eid, chunks in texts.items():
            for chunk in chunks:
                words = norm(chunk).split()
                for size in range(2, ALIAS_MAX_WORDS + 1):
                    for start in range(len(words) - size + 1):
                        mentioned_by[" ".join(words[start:start + size])].add(eid)
        aliases: dict[str, set[str]] = defaultdict(set)
        folded_names = set(names)
        for e in entities:
            words = norm(main_name(e["entity_name"])).split()
            for size in range(2, min(len(words) - 1, ALIAS_MAX_WORDS) + 1):
                for start in range(len(words) - size + 1):
                    phrase = " ".join(words[start:start + size])
                    if len(phrase) >= ALIAS_MIN_CHARS and fold(phrase) not in folded_names \
                            and len(mentioned_by.get(phrase, ())) <= ALIAS_MAX_ENTITIES:
                        aliases[phrase].add(e["entity_id"])
        return sorted(aliases.items(), key=lambda kv: -len(kv[0]))

    @staticmethod
    def _fold_table(aliases: list[tuple[str, set[str]]], entities: list[dict] = (),
                    captions: dict[str, list[str]] | None = None) -> list[tuple[str, set[str]]]:
        """Aliases without accents. One that, without accents, is also a common phrase of other
        entities' names or captions is dropped (2026-11-25): "Bản Cống" folds to "ban cong", which
        is "ban công" (balcony) in many captions, so "ban cong nhin ra ruong bac thang" linked to
        Bản Cống Nậm Khao and lost its image branch."""
        folded: dict[str, set[str]] = defaultdict(set)
        for phrase, ids in aliases:
            folded[fold(phrase)] |= ids
        mentioned: dict[str, set[str]] = defaultdict(set)
        if entities:
            sizes = {len(p.split()) for p in folded}
            for e in entities:
                for chunk in [e["entity_name"], *(captions or {}).get(e["entity_id"], [])]:
                    words = fold(chunk).split()
                    for size in sizes:
                        for start in range(len(words) - size + 1):
                            phrase = " ".join(words[start:start + size])
                            if phrase in folded:
                                mentioned[phrase].add(e["entity_id"])
        kept = {p: ids for p, ids in folded.items() if len(ids) <= ALIAS_MAX_ENTITIES
                and len(mentioned.get(p, set()) - ids) <= ALIAS_MAX_ENTITIES}
        return sorted(kept.items(), key=lambda kv: -len(kv[0]))

    def _narrow(self, ids: set[str], folded_text: str, span: tuple[int, int]) -> tuple[str, ...]:
        """Several entities share this name: keep those whose note words appear elsewhere in
        the query ("techcombank tower" + "tp hcm"). No overlap at all keeps every candidate."""
        if len(ids) < 2:
            return tuple(sorted(ids))
        # Spans are measured on the alias/name text; with the folded table they equal folded_text.
        rest = set(folded_text.split()) - set(folded_text[span[0]:span[1]].split()) \
            if folded_text[span[0]:span[1]].strip() else set(folded_text.split())
        overlap = {e: len(self.note_words.get(e, set()) & rest) for e in ids}
        best = max(overlap.values())
        return tuple(sorted(e for e in ids if overlap[e] == best)) if best > 0 else tuple(sorted(ids))

    def named_by(self, text: str) -> set[str]:
        """Entities whose full name holds the whole text ("hồ gươm" -> "Dạo phố đi bộ Hồ Gươm …"): the text names
        that place. Not one word, nor a kind that opens a leaf label ("sân golf" also means "Fairway sân BRG")."""
        q = fold(text).strip()
        if len(q.split()) < 2 or any(h.startswith(q) for h in self._kind_heads):
            return set()
        pad = f" {q} "
        return {eid for eid, name in self._padded if pad in name}

    def heads(self, query: str) -> int:
        """How many entity main names START with the whole query (accent-free), e.g. 6 records named
        "Chợ Bình Tây …": the query is the name of a place even though no single name equals it."""
        if not hasattr(self, "_main_folded"):
            self._main_folded = [f" {fold(main_name(n))} " for n in getattr(self, "_entity_names", [])]
        q = " " + fold(query).strip() + " "
        return sum(1 for n in self._main_folded if n.startswith(q)) if len(q.split()) >= 2 else 0

    def link(self, query: str, aliases: bool = True) -> list[Link]:
        folded_text = f" {fold(query)} "
        accented = has_accents(query)
        accent_text = f" {norm(query)} "
        taken: list[tuple[int, int]] = []
        links: list[Link] = []
        tables = [(self.names, "name", folded_text)]
        if aliases:
            tables.append((self.aliases, "alias", accent_text) if accented else (self.folded_aliases, "alias", folded_text))
        for table, kind, text in tables:
            by_phrase, sizes = self._lookup[id(table)]
            words = text.split()
            offsets, position = [], 1  # character offset of each word in the padded text
            for word in words:
                offsets.append(position)
                position += len(word) + 1
            found = []
            for size in sizes:
                if size > len(words):
                    break
                for first in range(len(words) - size + 1):
                    phrase = " ".join(words[first:first + size])
                    entry = by_phrase.get(phrase)
                    if entry is not None:
                        found.append((entry[0], offsets[first], phrase, entry[1]))
            # Table order (longest phrase first), then left to right: the order a scan of the
            # whole table would visit them in, so overlaps resolve the same way.
            for _, start, name, ids in sorted(found, key=lambda f: (f[0], f[1])):
                span = (start, start + len(name))
                if not any(span[0] < b and a < span[1] for a, b in taken):
                    taken.append(span)
                    links.append(Link(self._narrow(ids, folded_text, span), name, *span, kind))
        return sorted(links, key=lambda l: l.start)
