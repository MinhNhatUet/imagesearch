"""More multi-hop cases (user 29/11: "nhiều bước hơi ít case"): the graph relations testset_chot does not cover yet,
labelled from the served graph like build_intent_testset (it measures query understanding and traversal, not
whether the graph is complete). Subtypes, at most PER_SUBTYPE each, every 3rd typed without accents:

  by_year       "<noun> xây năm 1890" / "<noun> xây trước năm 1900"     year_built on the entity node
  by_org        "<noun> do <org> xây"                                    BUILT_BY
  near          "<noun> gần <anchor>"                                    same / neighbouring H3 cell (CO_LOCATED_IN)
  kin_child     "<head> con vua <person>"                                CHILD_OF + the child's own places
  kin_desc      "<head> con cháu <person>"                               any later generation
  kin_parent    "<head> bố <person>"                                     the father's own places
  dynasty       "<head> thời nhà <dynasty>"                              places of the dynasty's emperors
  class_place   "<class> ở <province>"                                   HAS_HERITAGE_RANK / HAS_CLASS + LOCATED_IN

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.build_multihop_extra
      -> db/eval/testset_multihop_extra.jsonl
"""
from __future__ import annotations

import collections
import json
import re

from .. import config
from ..search.entities import fold
from ..search.multihop import DYNASTIES, DYNASTY_LABEL
from .build_intent_testset import Builder, Corpus

OUT = config.EVAL / "testset_multihop_extra.jsonl"
OWN_ROLES = ("thờ", "nơi ở", "mộ", "lăng", "an táng", "quê", "sinh ra")  # search.multihop.MultiHop.OWN_ROLES


def build() -> list[dict]:
    c = Corpus("moi")
    b = Builder(c)
    rng = b.rng
    ents = [e for e in c.main_of if e in c.nodes]
    by_noun = collections.defaultdict(set)
    for e in ents:
        if c.noun_of(e):
            by_noun[c.noun_of(e)].add(e)

    # ---- by_year
    years = {e: c.nodes[e].get("year_built") for e in ents if isinstance(c.nodes[e].get("year_built"), int)}
    for noun, group in sorted(by_noun.items()):
        dated = {e: years[e] for e in group if e in years}
        for y in sorted(set(dated.values())):
            same = [e for e, v in dated.items() if v == y]
            b.add("multihop", "by_year", f"{noun} xây năm {y}", c.imgs(same))
        for cut in (1900, 1950, 2000):
            old = [e for e, v in dated.items() if v < cut]
            if 2 <= len(old) <= 30:
                b.add("multihop", "by_year", f"{noun} xây trước năm {cut}", c.imgs(old))

    # ---- by_org
    for org in sorted(n for n in c.nodes if c.nodes[n]["kind"] == "org"):
        built = [e for e in c.inc[org]["BUILT_BY"] if e in c.main_of]
        nouns = collections.Counter(c.noun_of(e) for e in built if c.noun_of(e))
        if nouns and len(c.nodes[org]["label"].split()) <= 5:  # "Ban Quản lý dự án đầu tư xây dựng ..." is no query
            noun = nouns.most_common(1)[0][0]
            b.add("multihop", "by_org", f"{noun} do {c.nodes[org]['label']} xây",
                  c.imgs(e for e in built if c.noun_of(e) == noun))

    # ---- near
    cell_of = {e: next(iter(c.out[e]["CO_LOCATED_IN"])) for e in ents if c.out[e]["CO_LOCATED_IN"]}
    in_cell = collections.defaultdict(set)
    for e, cell in cell_of.items():
        in_cell[cell].add(e)
    anchors = sorted(cell_of)
    rng.shuffle(anchors)
    for a in anchors:
        cells = {cell_of[a]} | {"h3:" + r for r in c.nodes.get(cell_of[a], {}).get("ring1") or []}
        around = {e for cell in cells for e in in_cell[cell]} - {a} - c.out[a]["SAME_PLACE"]
        mates = {e for e in around if not c.out[e]["SAME_PLACE"] & c.out[a]["SAME_PLACE"]}
        nouns = collections.Counter(c.noun_of(e) for e in mates if c.noun_of(e))
        for noun, n in nouns.items():
            if n >= 2 and c.noun_of(a) != noun and c.main_of[a] and len(c.main_of[a].split()) >= 3:
                b.add("multihop", "near", f"{noun} gần {c.main_of[a]}", c.imgs(e for e in mates if c.noun_of(e) == noun),
                      anchor=c.main_of[a])
                break

    # ---- kin: a person's own places, as the search walks them (search.multihop _descendants / _own_place)
    def own(person):
        out = {e for e in c.inc[person]["COMMEMORATES"] if e in c.main_of}
        return out
    children = collections.defaultdict(set)
    for p in (n for n in c.nodes if c.nodes[n]["kind"] == "person"):
        for parent in c.out[p]["CHILD_OF"]:
            children[parent].add(p)
    kings = {fold(k) for ks in DYNASTIES.values() for k in ks}

    def head(places):
        tombs = all(re.match(r"(?i)(lăng|mộ|khu mộ|khu lăng)", c.main_of[e]) for e in places)
        return "lăng mộ" if tombs else "nơi thờ"

    def descendants(p, depth):
        out, level = set(), {p}
        for _ in range(depth):
            level = {ch for x in level for ch in children[x]}
            out |= level
        return out
    for p in sorted(children):
        name = c.nodes[p]["label"]
        title = "vua " if fold(name) in kings else ""
        for sub, depth, kin in (("kin_child", 1, "con"), ("kin_desc", 99, "con cháu")):
            places = {e for d in descendants(p, depth) for e in own(d)}
            if places:
                b.add("multihop", sub, f"{head(places)} {kin} {title}{name}", c.imgs(places), anchor=name)
        for father in c.out[p]["CHILD_OF"]:
            places = own(father)
            if places and fold(c.nodes[father]["label"]) != fold(name):
                b.add("multihop", "kin_parent", f"{head(places)} bố {name}", c.imgs(places), anchor=name)

    # ---- dynasty: places of its emperors (person node commemorated, or the emperor's name in the place name)
    person_of = {fold(c.nodes[n]["label"]): n for n in c.nodes if c.nodes[n]["kind"] == "person"}
    for key, kings_ in sorted(DYNASTIES.items()):
        places = set()
        for k in kings_:
            if fold(k) in person_of:
                places |= own(person_of[fold(k)])
            places |= {e for e in ents if re.search(rf"(?<!\w){re.escape(fold(k))}(?!\w)", fold(c.main_of[e]))}
        if places:
            label = DYNASTY_LABEL[key].lower()
            for h in ("lăng mộ", "công trình", "nơi thờ"):
                hit = {e for e in places if h != "lăng mộ" or re.match(r"(?i)(lăng|mộ|khu mộ|khu lăng)", c.main_of[e])}
                if hit:
                    b.add("multihop", "dynasty", f"{h} thời {label}", c.imgs(hit))

    # ---- class value in a province
    places = sorted(p for p in c.nodes if c.nodes[p]["kind"] == "place")
    for v in sorted(n for n in c.nodes if c.nodes[n]["kind"] == "value"):
        members = {e for pred in ("HAS_HERITAGE_RANK", "HAS_CLASS") for e in c.inc[v][pred] if e in c.main_of}
        label = c.nodes[v]["label"]
        # classes a person asks for by name; "Cao cấp" alone is too vague, an airport class needs the kind
        if len(members) < 2 or not fold(label).startswith(("di tich quoc gia", "van phong hang", "cap 4")):
            continue
        label = "sân bay " + label if fold(label).startswith("cap 4") else label
        for place in places:
            hit = members & c.located(place)
            if len(hit) >= 2:
                b.add("multihop", "class_place", f"{label[0].lower() + label[1:]} ở {c.nodes[place]['label']}", c.imgs(hit))
    return b.tests


def main() -> None:
    tests = build()
    OUT.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tests), encoding="utf-8")
    print(json.dumps(dict(collections.Counter(t["subtype"] for t in tests)), ensure_ascii=False))
    for t in tests[::max(1, len(tests) // 25)]:
        print(t["subtype"], "|", t["query"], "|", len(t["relevant"]))


if __name__ == "__main__":
    main()
