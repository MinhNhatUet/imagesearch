"""Type-ahead for the search box: place names that have approved photos, matched without accents.

Names that start with what was typed come first, then names with a word starting with it, then any
other match; inside each group the most photographed place wins.

Retrieval uses a compressed trie (radix tree) over the folded names (user request 29/11): every name is
inserted from its start and from the start of each later word, and every node keeps the TOP best names
below it, separately for "from the name's start" and "from a later word". A lookup walks the typed text
down the tree and reads those two lists: O(length of the text + TOP), whatever the number of names.
Matches inside a word (rare) are a linear fallback, only when the tree gives fewer than `limit`.
A plain one-character-per-node trie cost ~120 MB here; the compressed one keeps chains on one edge.
"""
from __future__ import annotations

from collections import Counter

from .records import main_name, strip_accents

TOP = 10  # best names kept per node, per kind; suggest() asks for at most this many


def fold(text: str) -> str:
    return " ".join(strip_accents(text).lower().split())


class _Node:
    __slots__ = ("edges", "from_name", "from_word")

    def __init__(self, from_name=None, from_word=None):
        self.edges: dict[str, tuple[str, _Node]] = {}  # first char -> (edge label, child)
        self.from_name: list[int] = from_name or []  # best entries whose name starts with this prefix
        self.from_word: list[int] = from_word or []  # best entries with a later word starting with it


def _keep(lst: list[int], i: int) -> None:
    # entries arrive best first (most photos), so the first TOP to reach a node are its best
    if len(lst) < TOP and (not lst or lst[-1] != i):
        lst.append(i)


class Index:
    """The names, most photographed first, and the trie over their folded forms."""

    def __init__(self, entries: list[tuple[str, str, int]]):
        self.entries = entries
        self.root = _Node()
        for i, (_, folded, _) in enumerate(entries):
            starts = [0] + [j + 1 for j, c in enumerate(folded) if c == " "]
            for s in starts:
                self._insert(folded[s:], i, s == 0)

    def _insert(self, key: str, i: int, from_start: bool) -> None:
        node = self.root
        while True:
            _keep(node.from_name if from_start else node.from_word, i)
            if not key:
                return
            edge = node.edges.get(key[0])
            if edge is None:
                leaf = _Node()
                _keep(leaf.from_name if from_start else leaf.from_word, i)
                node.edges[key[0]] = (key, leaf)
                return
            label, child = edge
            common = 0
            while common < min(len(label), len(key)) and label[common] == key[common]:
                common += 1
            if common < len(label):  # split the edge: a new node takes the shared part, with the child's lists
                mid = _Node(list(child.from_name), list(child.from_word))
                mid.edges[label[common]] = (label[common:], child)
                node.edges[key[0]] = (label[:common], mid)
                child = mid
            node, key = child, key[common:]

    def lookup(self, f: str) -> _Node | None:
        """The node holding every key that starts with the folded text f, or None."""
        node, rest = self.root, f
        while rest:
            edge = node.edges.get(rest[0])
            if edge is None:
                return None
            label, child = edge
            if rest.startswith(label):
                node, rest = child, rest[len(label):]
            elif label.startswith(rest):
                return child  # the text ends inside this edge: everything below the child matches
            else:
                return None
        return node

    def __len__(self) -> int:
        return len(self.entries)


def build(images: list[dict]) -> Index:
    """Every place name with photos (one per main name), most photographed first, indexed in the trie."""
    count = Counter(main_name(k["entity_name"]) for r in images for k in r.get("links", []) if k.get("entity_name"))
    return Index([(name, fold(name), n) for name, n in count.most_common()])


def suggest(index: Index, q: str, limit: int = 8) -> list[dict]:
    f = fold(q)
    if len(f) < 2:
        return []
    limit = min(limit, TOP)
    picked: list[int] = []
    node = index.lookup(f)
    if node is not None:
        for i in node.from_name + node.from_word:  # names starting with it first, then a word starting with it
            if i not in picked:
                picked.append(i)
            if len(picked) == limit:
                break
    if len(picked) < limit:  # rare: the text inside a word ("ong" in "Hồng"); a scan, best names first
        seen = set(picked)
        for i, (_, folded, _) in enumerate(index.entries):
            if i not in seen and f in folded and not (folded.startswith(f) or f" {f}" in f" {folded}"):
                picked.append(i)
                if len(picked) == limit:
                    break
    return [{"name": index.entries[i][0], "images": index.entries[i][2]} for i in picked]
