"""Intent test set: single / multi-intent / multi-hop queries in the phrasings users actually type.

Test set v2 covers each query type with one canonical phrasing ("<graph type label> ở <province>"),
which is why multihop scores 1.0 there. This set keeps relevance known by construction but varies
the wording, so it measures how robust query understanding is, per intent type and subtype.

Every record has `type` in {single, multi, multihop} (what summarize() groups by) and a `subtype`.

single
  name_prefixed     "ảnh <main name>", "hình ảnh ...", "tìm ảnh ..."     relevant = images of that main name
  name_plain        "<main name>" lower case, half without accents
  aspect, visual    the hand-written v2 queries (judged labels), images still approved

multi (relevant = union; intent_relevant per part, for intent coverage)
  va_2, hoac_2, semicolon_2, cungvoi_2   two singles of different groups, one connector
  three             "A; B và C"
  comma_3           "A, B và C"            (comma is not a split connector today)
  named_visual      entity name + visual description
  x_multihop        "<noun> ở <province> và <noun> ở <province>"  (graph only runs on whole queries today)

multihop (relevance from the graph, at entity level: any image of a qualifying entity counts)
  in_place          "<noun> ở <province>"            noun = common head of entity names ("chùa", "chợ", "nhà thờ")
  in_place_admin    "<noun> ở tỉnh|thành phố <province>", "<noun> tại <province>"
  in_place_modifier "<noun> ở <province> <view>"      ("... nhìn từ trên cao", "... ban đêm")
  same_diocese      "nhà thờ cùng giáo phận với X", "các nhà thờ cùng giáo phận với X"
  diocese_direct    "nhà thờ thuộc giáo phận <diocese>"   (one hop, from the diocese name)
  same_province     "<noun> cùng tỉnh với X"
  chain_in_place    "cửa hàng <brand> ở <province>"      relevant = brand members ∩ located in province

Caveats: multi-hop relevance comes from the graph the search also uses (tests understanding and
ranking, not graph completeness); <noun> relevance is by name prefix, so a church not named
"Nhà thờ ..." is not counted. Every third generated query is typed without accents.

Run:  PYTHONPATH=be/src python3 -m imgsearch.eval.build_intent_testset
Writes db/eval/testset_intents_v1.jsonl; --dia-chinh cu|moi --out NAME for one admin system (28/11).
"""
from __future__ import annotations

import collections
import json
import random

from .. import config, records
from ..graph.era_view import era_sets, keep
from ..search.entities import fold

SEED = 20261120
OUT = "testset_intents_v1.jsonl"
PER_SUBTYPE = 30
# Common heads of entity names: what a user types instead of the taxonomy label.
NOUNS = ["nhà thờ", "chùa", "chợ", "đền", "đình", "khách sạn", "sân golf", "bến xe", "cầu", "trường mầm non",
         "sân vận động", "công viên", "bệnh viện", "trường", "tòa nhà", "cảng", "nhà máy", "khu đô thị", "bến cảng",
         "trung tâm thương mại", "siêu thị", "cửa hàng", "quảng trường", "tượng", "tháp", "lăng", "bảo tàng"]
VIEWS = ["nhìn từ trên cao", "ban đêm", "mặt tiền", "bên trong", "toàn cảnh"]
BRANDS = ["hasaki", "bibo mart", "kids plaza", "owen", "bao tin minh chau", "baya"]


class Corpus:
    def __init__(self, era: str = "moi"):
        """era: admin system of the labels, as the search's dia_chinh mode (graph/era_view.py)."""
        graph = config.DATA / "graph"
        self.nodes = {n["id"]: n for n in map(json.loads, (graph / "nodes.jsonl").read_text(encoding="utf-8").splitlines())}
        self.images_of = collections.defaultdict(set, records.images_of_entities())
        self.out = collections.defaultdict(lambda: collections.defaultdict(set))
        self.inc = collections.defaultdict(lambda: collections.defaultdict(set))
        edges = [e for e in map(json.loads, (graph / "edges.jsonl").read_text(encoding="utf-8").splitlines())
                 if e.get("evidence_source") != "article"]  # search ignores these by default (graph/store.py)
        new_places, has_new = era_sets([e for e in edges if e["predicate"] == "LOCATED_IN"])
        for e in edges:
            if keep(e, era, new_places, has_new, "out"):
                self.out[e["src"]][e["predicate"]].add(e["dst"])
            if keep(e, era, new_places, has_new, "in"):
                self.inc[e["dst"]][e["predicate"]].add(e["src"])
        self.approved = {r["image_id"]: r for r in records.load_images()}
        self.by_main = collections.defaultdict(set)   # folded main name -> image ids
        self.main_of: dict[str, str] = {}             # entity node -> main name
        self.group_of: dict[str, str] = {}            # entity node -> leaf label
        for r in self.approved.values():
            for link in r["links"]:
                main = records.main_name(link["entity_name"])
                self.by_main[fold(main)].add(r["image_id"])
                self.main_of[f"entity:{link['entity_id']}"] = main
                self.group_of[f"entity:{link['entity_id']}"] = link["leaf_label"]

    def imgs(self, entities) -> list[str]:
        return sorted({i for e in entities for i in self.images_of[e] if i in self.approved})

    def noun_of(self, entity: str) -> str | None:
        """Longest NOUNS entry the entity's main name starts with."""
        name = self.main_of.get(entity, "").lower()  # accents kept: folded, "Làng chài ..." read as "lăng"
        heads = [n for n in NOUNS if name == n or name.startswith(n + " ")]
        return max(heads, key=len) if heads else None

    def located(self, place: str) -> set[str]:
        return {e for e in self.inc[place]["LOCATED_IN"] if e.startswith("entity:")}


class Builder:
    def __init__(self, corpus: Corpus):
        self.c = corpus
        self.rng = random.Random(SEED)
        self.tests: list[dict] = []
        self.seen: set[str] = set()

    def add(self, type_: str, subtype: str, query: str, relevant, accents_off: bool | None = None, **extra) -> bool:
        relevant = sorted(set(relevant))
        n = sum(1 for t in self.tests if t["subtype"] == subtype)
        if not relevant or n >= PER_SUBTYPE:
            return False
        if accents_off if accents_off is not None else n % 3 == 2:
            query = records.strip_accents(query).lower()
        query = " ".join(query.split())
        if fold(query) in self.seen:
            return False
        self.seen.add(fold(query))
        self.tests.append({"qid": f"{type_}-{subtype}-{n:03d}", "type": type_, "subtype": subtype,
                           "query": query, "relevant": relevant, **extra})
        return True

    # ---- single -------------------------------------------------------------------------
    def single(self, v2: list[dict]) -> list[dict]:
        names = sorted(self.c.by_main)
        self.rng.shuffle(names)
        display = {}
        for e, main in self.c.main_of.items():
            display.setdefault(fold(main), main)
        prefixes = ["ảnh", "hình ảnh", "tìm ảnh", "cho tôi xem ảnh"]
        pool = []
        for name in names:
            main = display[name]
            if len(name.split()) < 2:
                continue
            if self.add("single", "name_prefixed", f"{self.rng.choice(prefixes)} {main}", self.c.by_main[name]) or self.add("single", "name_plain", main.lower(), self.c.by_main[name],
                          accents_off=sum(t["subtype"] == "name_plain" for t in self.tests) % 2 == 1):
                pool.append(self.tests[-1])
        for t in v2:
            if t["type"] in ("aspect", "visual") and all(i in self.c.approved for i in t["relevant"]):
                self.add("single", t["type"], t["query"], t["relevant"], accents_off=False, source_qid=t["qid"])
        return pool + [t for t in self.tests if t["subtype"] in ("aspect", "visual")]

    # ---- multi-hop ----------------------------------------------------------------------
    def multihop(self) -> dict[str, list[dict]]:
        c, rng = self.c, self.rng
        places = sorted(p for p in c.nodes if c.nodes[p]["kind"] == "place")
        by_place_noun: dict[tuple[str, str], set[str]] = {}
        for place in places:
            groups = collections.defaultdict(set)
            for e in c.located(place):
                noun = c.noun_of(e)
                if noun:
                    groups[noun].add(e)
            for noun, ents in groups.items():
                by_place_noun[(place, noun)] = ents
        keys = sorted(by_place_noun)
        rng.shuffle(keys)
        in_place_pairs = []
        for place, noun in keys:
            label, ents = c.nodes[place]["label"], by_place_noun[(place, noun)]
            if len(ents) < 2:
                continue
            if self.add("multihop", "in_place", f"{noun} ở {label}", c.imgs(ents)):
                in_place_pairs.append((noun, label, ents))
            city = label in ("Hà Nội", "Hải Phòng", "Đà Nẵng", "Cần Thơ", "TP Hồ Chí Minh")
            admin = rng.choice(["tại", "ở thành phố"] if city else ["tại", "ở tỉnh", "thuộc tỉnh"])
            self.add("multihop", "in_place_admin", f"{noun} {admin} {label}", c.imgs(ents))
            self.add("multihop", "in_place_modifier", f"{noun} ở {label} {rng.choice(VIEWS)}", c.imgs(ents))

        dioceses = sorted(m for m in c.nodes if m.startswith("member:diocese:"))
        for diocese in dioceses:
            members = sorted(e for e in c.inc[diocese]["MEMBER_OF"] if e in c.main_of)
            if len(members) < 2:
                continue
            for anchor in rng.sample(members, min(4, len(members))):
                head = rng.choice(["nhà thờ", "các nhà thờ", "những nhà thờ", "ảnh nhà thờ"])
                self.add("multihop", "same_diocese", f"{head} cùng giáo phận với {c.main_of[anchor]}",
                         c.imgs(m for m in members if m != anchor), anchor=c.main_of[anchor])
            label = c.nodes[diocese]["label"]
            name = label if fold(label).startswith(("gp ", "tgp ", "giao phan", "tong giao phan")) else f"giáo phận {label}"
            self.add("multihop", "diocese_direct", f"nhà thờ thuộc {name}", c.imgs(members))

        for place in places:
            groups = collections.defaultdict(list)
            for e in sorted(c.located(place)):
                if c.noun_of(e) and place in c.out[e]["LOCATED_IN"]:  # X's own province in this era
                    groups[c.noun_of(e)].append(e)
            for noun, ents in sorted(groups.items()):
                if len(ents) >= 3:
                    anchor = rng.choice(ents)
                    self.add("multihop", "same_province", f"{noun} cùng tỉnh với {c.main_of[anchor]}",
                             c.imgs(e for e in ents if e != anchor), anchor=c.main_of[anchor])

        for member in sorted(m for m in c.nodes if m.startswith("member:")):
            brand = member.split(":")[-1]
            if brand not in BRANDS:
                continue
            stores = c.inc[member]["MEMBER_OF"]
            for place in places:
                both = stores & c.located(place)
                if both:
                    self.add("multihop", "chain_in_place", f"cửa hàng {c.nodes[member]['label']} ở {c.nodes[place]['label']}",
                             c.imgs(both))
        return {"in_place_pairs": in_place_pairs}

    # ---- multi-intent -------------------------------------------------------------------
    def multi(self, singles: list[dict], in_place_pairs: list) -> None:
        rng = self.rng

        def groups(t: dict) -> set[str]:
            return {l["leaf_label"] for i in t["relevant"] for l in self.c.approved[i]["links"]}

        def pick(n: int, pool: list[dict]) -> list[dict] | None:
            for _ in range(200):
                chosen = rng.sample(pool, n)
                gs = [groups(t) for t in chosen]
                if all(not (gs[a] & gs[b]) for a in range(n) for b in range(a + 1, n)):
                    return chosen
            return None

        def add(subtype: str, parts: list[dict], query: str) -> None:
            self.add("multi", subtype, query, [i for p in parts for i in p["relevant"]], accents_off=False,
                     intent_relevant=[p["relevant"] for p in parts], parts=[p["qid"] for p in parts])

        # Parts are bare queries: "... và cho tôi xem ảnh X" is not how people chain requests.
        named = [t for t in singles if t["subtype"] == "name_plain"]
        visual = [t for t in singles if t["subtype"] == "visual"]
        both = named + visual + [t for t in singles if t["subtype"] == "aspect"]
        joiners = {"va_2": " và ", "hoac_2": " hoặc ", "semicolon_2": "; ", "cungvoi_2": " cùng với "}
        for _ in range(PER_SUBTYPE * 3):
            for subtype, j in joiners.items():
                parts = pick(2, both)
                if parts:
                    add(subtype, parts, parts[0]["query"] + j + parts[1]["query"])
            parts = pick(3, both)
            if parts:
                add("three", parts, f"{parts[0]['query']}; {parts[1]['query']} và {parts[2]['query']}")
                add("comma_3", parts, f"{parts[0]['query']}, {parts[1]['query']} và {parts[2]['query']}")
            if named and visual:
                parts = pick(2, [rng.choice(named), rng.choice(visual)])
                if parts:
                    add("named_visual", parts, parts[0]["query"] + " và " + parts[1]["query"])
        for _ in range(PER_SUBTYPE * 3):
            if len(in_place_pairs) < 2:
                break
            (n1, p1, e1), (n2, p2, e2) = rng.sample(in_place_pairs, 2)
            if n1 == n2 or p1 == p2:
                continue
            r1, r2 = self.c.imgs(e1), self.c.imgs(e2)
            self.add("multi", "x_multihop", f"{n1} ở {p1} và {n2} ở {p2}", r1 + r2, accents_off=False,
                     intent_relevant=[r1, r2])


def build(era: str = "moi", desc: str = "testset_v2.jsonl") -> list[dict]:
    """desc: the file whose "aspect" / "visual" queries become the descriptive singles (and multi parts)."""
    corpus = Corpus(era)
    v2_path = config.EVAL / desc
    v2 = [json.loads(line) for line in v2_path.read_text(encoding="utf-8").splitlines()] if v2_path.exists() else []
    b = Builder(corpus)
    singles = b.single(v2)
    extra = b.multihop()
    b.multi(singles, extra["in_place_pairs"])
    return b.tests


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--dia-chinh", choices=["cu", "moi"], default="moi", help="admin system of the labels")
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--desc", default="testset_v2.jsonl", help="descriptive queries (aspect / visual) with labels")
    args = ap.parse_args()
    tests = build(args.dia_chinh, args.desc)
    path = config.EVAL / args.out
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tests), encoding="utf-8")
    counts = collections.Counter((t["type"], t["subtype"]) for t in tests)
    print(json.dumps({"file": str(path), "queries": len(tests),
                      "by_type": dict(collections.Counter(t["type"] for t in tests)),
                      "by_subtype": {f"{a}/{b}": n for (a, b), n in sorted(counts.items())}}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
