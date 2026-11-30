"""Rule-based multi-hop query understanding over the semantic graph (no LLM).

Recognised forms (accent-insensitive):

  <what> cùng <relation> với|như <entity>     relation: giáo phận, chuỗi, thương hiệu, hệ thống,
                                               nhóm, loại, tỉnh, thành phố, địa phương
  <what> ở|tại|thuộc [tỉnh|thành phố|tp] <province or city> [<modifier>]
  <what> thuộc|của|trong <giáo phận|gp|tgp|chuỗi|thương hiệu|hệ thống> <name> [<modifier>]
  <what> [ở|tại] <region> [<modifier>]          region: miền Bắc / Bắc Bộ, miền Trung, Tây Nguyên,
                                               miền Nam / Nam Bộ, miền Tây, đồng bằng sông Hồng
                                               (gazetteer.REGIONS: region -> provinces)

  <what> [của] con cháu|hậu duệ|dòng dõi|cháu|chắt|con [của] [vua|chúa|hoàng đế] <person>
                                               person -> descendants (CHILD_OF, Wikidata P22) ->
                                               places named for them (COMMEMORATES, Wikipedia)

"<adjective> nhất" in <what> ("to nhất", "lớn nhất", "cao nhất") does not restrict: the entities
of the set whose own page title calls them that (graph SUPERLATIVE edges) are ranked first.

"ở / tại / thuộc / của / trong" are found as words of the typed query: with accents only
the accented spelling counts ("ô tô" is not "ở"); a word typed without accents ("o", "tai")
counts as a candidate, and the candidate followed by a known place or group name wins.
Words after the place or group name ("ban đêm", "nhìn từ trên cao") stay in the text that
ranks the images. When <what> contains the full name of an entity the graph does not place
there, the query falls back to plain search: a typed name is trusted over a missing edge.

Each form resolves to a set of entities plus the evidence path that justifies
each one. The search then restricts retrieval to images of those entities and
ranks them with <what>. A form whose anchor cannot be resolved returns None and
the query falls back to plain search, so nothing is invented.

Relations and the predicates they follow:
  giáo phận / chuỗi / thương hiệu / hệ thống  entity -MEMBER_OF-> m <-MEMBER_OF- other
  nhóm / loại                                 entity -INSTANCE_OF-> g <-INSTANCE_OF- other
  tỉnh / thành phố / địa phương               entity -LOCATED_IN-> p <-LOCATED_IN- other
  ở / tại / thuộc <place>                     place <-LOCATED_IN- entity
  thuộc <giáo phận|chuỗi ...> <name>          member <-MEMBER_OF- entity            (one hop)
"""
from __future__ import annotations

import os
import collections
import json
import re
import unicodedata
from dataclasses import dataclass, field

from .. import config
from ..graph import gazetteer
from ..graph.store import GraphStore  # or graph.neo4j_store.Neo4jGraphStore (same interface)
from .entities import EntityLinker, fold

RELATIONS = {
    "giao xu": "PART_OF", "giao hat": "PART_OF",  # church tree (graph.church_tree)
    "giao phan": "MEMBER_OF", "chuoi": "MEMBER_OF", "thuong hieu": "MEMBER_OF", "he thong": "MEMBER_OF",
    "nhom": "INSTANCE_OF", "loai": "INSTANCE_OF",
    "tinh": "LOCATED_IN", "thanh pho": "LOCATED_IN", "dia phuong": "LOCATED_IN",
    "huyen": "LOCATED_IN", "quan": "LOCATED_IN", "thi xa": "LOCATED_IN",
    "xa": "LOCATED_IN", "phuong": "LOCATED_IN", "thi tran": "LOCATED_IN",
}
# Which administrative level a LOCATED_IN relation word means (2026-11-25): the middle node of the
# two hops must be of that level, so "cùng xã" is not answered with the whole province.
LEVEL = {"giao xu": "parish", "giao hat": "deanery", "tinh": "province", "thanh pho": "province", "dia phuong": "any",
         "huyen": "district", "quan": "district", "thi xa": "district",
         "xa": "commune", "phuong": "commune", "thi tran": "commune"}
DISTRICT_WORDS = ("huyen ", "quan ", "q. ", "thi xa ", "thanh pho ", "tp ")
COMMUNE_WORDS = ("xa ", "phuong ", "thi tran ")
SAME_AS = re.compile(r"^(?P<what>.*?)\s*\bch?ung (?P<rel>" + "|".join(sorted(RELATIONS, key=len, reverse=True))
                     + r")\s+(?:voi|nhu)\s+(?P<anchor>.+)$")
# Connector words, as typed (lower case, NFC) -> the accent-free spelling also accepted.
PLACE_WORDS = {"ở": "o", "tại": "tai", "thuộc": "thuoc", "trong": "trong"}
MEMBER_WORDS = {"thuộc": "thuoc", "của": "cua", "trong": "trong"}
NEAR_WORDS = {"gần": "gan"}  # "<what> gần <anchor>": same or neighbouring H3 cell (graph2 CO_LOCATED_IN, 2026-11-28)
ADMIN_WORDS = [("thanh", "pho"), ("tinh",), ("tp",), ("thi", "xa"),
               ("noi", "thanh"), ("noi", "do"), ("trung", "tam"), ("khu", "vuc")]  # "trong nội thành Hà Nội" -> Hà Nội  # skipped before a place name
# Words naming a kind of group, folded -> member node prefix.
MEMBER_KINDS = {("tong", "giao", "phan"): "member:diocese:", ("giao", "phan"): "member:diocese:",
                ("tgp",): "member:diocese:", ("gp",): "member:diocese:",
                ("chuoi",): "member:item:", ("thuong", "hieu"): "member:item:", ("he", "thong"): "member:item:"}


# Year built / builder / address forms (2026-11-25); "0" turns them off for an A/B or a rollback.
RELATION_FORMS = os.environ.get("IMGSEARCH_RELATION_FORMS", "1") == "1"
ORG_PREDICATES = ("BUILT_BY", "PART_OF")
# rank / class values (catalogs T1, leaf rules, newspapers): "di tích quốc gia đặc biệt ở Quảng Ninh" asks for that class
CLASS_PREDICATES = ("HAS_HERITAGE_RANK", "HAS_CLASS")
ADDRESS_NOT_NEEDLE = {"viet nam", "xa hoi", "trung quoc", "hoa ky", "nhat ban", "han quoc"}
KIND_MIN_WORDS = 3
# <what> that names no kind ("nơi thờ thời nhà Đinh", "công trình thời nhà Lý"): the whole set, no kind narrowing (29/11)
GENERIC_WHAT = {"noi tho", "cong trinh", "cac cong trinh", "nhung cong trinh", "di tich", "cac di tich", "dia diem",
                "cac dia diem", "noi", "nhung noi", "anh", "hinh anh"}
BURIAL = re.compile(r"(?i)^\s*(?:(?:nơi|chỗ|noi|cho)\s+(?:chôn\s+cất|chôn|an\s+táng|an\s+nghỉ|yên\s+nghỉ|chon\s+cat|chon|an\s+tang|an\s+nghi|yen\s+nghi)"
                    r"|phần\s+mộ|mộ\s+phần|phan\s+mo|mo\s+phan)(?!\w)")
KIND_LEAD = {"cac", "nhung", "anh", "hinh", "tim", "mot", "may"}  # "ảnh các nhà thờ ..." -> "nhà thờ ..."
# One-word kinds, as typed with accents (without accents a word like "lang" is both lăng and làng).
KIND_WORDS = {"trường", "chùa", "đền", "đình", "miếu", "chợ", "cầu", "tháp", "lăng", "mộ", "đảo", "núi", "hồ", "ga", "cảng",
              "chua", "den", "cau", "thap"}
ANCHOR_RECORDS_MAX = 60  # a typed anchor found in more names than this is a generic phrase, not a place
ORG_LEADS = {"do": "do", "của": "cua", "bởi": "boi"}  # typed spelling -> plain; "đỏ" is not "do"
ORG_FILLERS = {("chu", "dau", "tu"), ("tap", "doan"), ("cong", "ty"), ("co", "phan"), ("ctcp",), ("tong",),
               ("nha", "dau", "tu"), ("huyen", "thoai"), ("sir",), ("tnhh",)}
ORG_VERBS = {"xay", "dung", "dau", "tu", "phat", "trien", "thiet", "ke", "khai", "thac", "lam", "chu", "duoc"}
ORG_PREFIXES = [("tong", "cong", "ty"), ("cong", "ty", "co", "phan"), ("cong", "ty", "tnhh"), ("cong", "ty"),
                ("tap", "doan"), ("ctcp",), ("chu", "dau", "tu")]
ADDRESS_LEADS = {"ở": "o", "tại": "tai", "trên": "tren", "số": "so"}
VERBS_BEFORE_YEAR = r"(?:xay dung|xay|hoan thanh|khanh thanh|khoi cong|thanh lap|dung|co tu|ra doi|mo cua)"
YEAR_RE = re.compile(  # a building verb is required: "trận đánh năm 1972" is an event, not a build year
    r"\b(?:duoc\s+)?" + VERBS_BEFORE_YEAR + r"\s+(?:(?:vao|tu)\s+)?"
    r"(?:(?P<op>truoc|sau|tu)\s+(?:nam\s+)?(?P<y1>\d{4})"
    r"|(?:thap nien|nhung nam)\s+(?P<dec>\d{2,4})"
    r"|the ky\s+(?P<cent>\d{2}|[xvi]+)"
    r"|(?:nam\s+)?(?P<y2>\d{4})(?=\s|$))"
)
YEAR_TAIL = {"vao", "nam", "khoi", "cong", "hoan", "thanh", "khanh", "tu", "co", "ra", "doi", "mo", "cua", "lap"}
_ROMAN = {"xv": 15, "xvi": 16, "xvii": 17, "xviii": 18, "xix": 19, "xx": 20, "xxi": 21}


def _capital_runs(text: str) -> list[str]:
    """Runs of 2-4 words that each start with a capital letter ("Vinhomes Ocean Park")."""
    runs, cur = [], []
    for w in re.findall(r"\w+", text):
        if w[:1].isupper():
            cur.append(w)
            continue
        if len(cur) >= 2:
            runs.append(" ".join(cur[:4]))
        cur = []
    if len(cur) >= 2:
        runs.append(" ".join(cur[:4]))
    return runs


def _year_range(m: re.Match) -> tuple[int, int, str]:
    if m.group("y1"):
        y = int(m.group("y1"))
        return {"truoc": (0, y - 1, f"trước {y}"), "sau": (y + 1, 9999, f"sau {y}"), "tu": (y, 9999, f"từ {y}")}[m.group("op")]
    if m.group("dec"):
        d = int(m.group("dec"))
        d = d + 1900 if d < 100 else d
        return d, d + 9, f"thập niên {d}"
    if m.group("cent"):
        c = m.group("cent")
        c = int(c) if c.isdigit() else _ROMAN.get(c, 0)
        return (c - 1) * 100, c * 100 - 1, f"thế kỷ {c}"
    y = int(m.group("y2"))
    return y, y, f"năm {y}"


def _org_spellings(label: str) -> set[tuple]:
    """An org's folded name, without "công ty / tập đoàn ..." in front and "group" at the end."""
    words = tuple(fold(label).split())
    out = {words}
    for prefix in ORG_PREFIXES:
        if words[:len(prefix)] == prefix:
            out.add(words[len(prefix):])
    out |= {w[:-1] for w in list(out) if w[-1:] == ("group",)}
    # Too short to trust as a name in free text ("Vin", "SG"): a typed word would match by accident.
    return {w for w in out if w and (len(w) >= 2 or len(w[0]) >= 3)}


def _strip_tail(text: str) -> str:
    """<what> without the verb words that lead into the relation ("tòa nhà được xây" -> "tòa nhà")."""
    words = text.split()
    while words and words[-1] in ORG_VERBS | YEAR_TAIL:
        words.pop()
    return " ".join(words)


# Words that name a part or view of a place, not the place: dropped before comparing names.
PART_WORDS = set("khuon vien thap chuong noi that quang truong san mat tien toan canh goc trong ngoai "
                 "hn hcm tphcm tp sg gothic".split())  # not "phat", "ben", "ho": Phát Diệm, Bến Thành, Hồ Gươm
_PROVINCE_RE = re.compile(r"\b(?:" + "|".join(sorted({re.escape(fold(p)) for p in gazetteer.PROVINCES}
                                                     | {re.escape(fold(s)) for v in gazetteer.SPELLINGS.values() for s in v},
                                                     key=len, reverse=True)) + r")\b")


def place_core(name: str) -> frozenset:
    """The words that identify a place in an entity name, without part / view words and province
    words: "Tháp chuông Nhà thờ Lớn Hà Nội" and "Nhà thờ Lớn HN" both give {nha, tho, lon}."""
    words = _PROVINCE_RE.sub(" ", fold(re.sub(r"\([^)]*\)", " ", name))).split()  # whole province names only
    core = frozenset(w for w in words if w not in PART_WORDS)
    return core or frozenset(words)


def _same_place(a: frozenset, b: frozenset) -> bool:
    return a == b or (min(len(a), len(b)) >= 2 and (a <= b or b <= a))


# Emperors of each dynasty (general history, user 28/11 "lăng mộ triều đại nhà Đinh"), shared with graph2.build.
_DYN_FILE = json.loads((config.DATA / "attributes" / "manual" / "dynasties.json").read_text(encoding="utf-8"))
DYNASTIES = {k: d["kings"] for k, d in _DYN_FILE.items() if not k.startswith("_")}
DYNASTY_LABEL = {k: d["label"] for k, d in _DYN_FILE.items() if not k.startswith("_")}
DYNASTY_ALIAS = {"le so": "hau le", "le": "hau le", "nguyen": "nguyen"}
DYNASTY_RE = re.compile(r"\b(?:cac vua |vua |trieu dai |trieu |thoi )?(?:nha|trieu|thoi) (tien le|hau le|le so|tay son|dinh|ly|tran|ho|mac|nguyen|le)\b")


def spread(ranking: list, key_of, cap: int, k: int) -> list:
    """No key (a province, ...) more than `cap` times in the first k; the rest keep their order after them."""
    seen, top, later = collections.Counter(), [], []
    for pid in ranking:
        key = key_of(pid)
        if len(top) < k and (key is None or seen[key] < cap):
            seen[key] += 1
            top.append(pid)
        else:
            later.append(pid)
    return top + later


def head_first(ranking: list, names_of: dict, what: str) -> list:
    """Images of places whose name starts with the typed kind go first ("nhà máy ở Bắc Ninh": "Nhà máy X"
    before "Nhà xưởng Samsung"), each side in its order. Typed with accents, compared with accents."""
    w = unicodedata.normalize("NFC", what.strip().lower())
    if not w or len(w.split()) > 3:
        return ranking
    key = fold if w == fold(w) else (lambda x: x)
    w = key(w)

    def head(pid) -> bool:
        return any((n := key(unicodedata.normalize("NFC", name.lower()))) == w or n.startswith(w + " ")
                   for name in names_of.get(pid, []))
    first = [p for p in ranking if head(p)]
    return first + [p for p in ranking if not head(p)] if first else ranking


def diversify(ranking: list, names_of: dict, cap: int, k: int, brands: frozenset = frozenset()) -> list:
    """Reorder so that no place has more than `cap` images in the first k; the rest keep their order
    after them. Places are compared by place_core, so different records of one place count together.
    With `brands`, records sharing a brand word count as one ("cửa hàng mẹ và bé": Concung's many
    shops would otherwise fill the page and hide Bibo Mart, Kids Plaza; user, 2026-11-25)."""
    taken: list[list] = []  # [core, count]
    top, later = [], []
    for pid in ranking:
        if len(top) >= k:
            later.append(pid)
            continue
        cores = [place_core(n) for n in names_of.get(pid, [])]
        cores = [frozenset({"brand:" + next(iter(c & brands))}) if c & brands else c for c in cores]
        group = next((g for g in taken for c in cores if _same_place(g[0], c) or g[0] == c), None)
        if group is None:
            if cores:
                taken.append([cores[0], 1])
            top.append(pid)
        elif group[1] < cap:
            group[1] += 1
            top.append(pid)
        else:
            later.append(pid)
    return top + later


@dataclass
class Plan:
    kind: str                       # "same_as", "near", "in_place" or "in_member"
    what: str                       # text that ranks images inside the entity set
    entity_ids: set[str]
    paths: dict[str, list[str]] = field(default_factory=dict)  # entity_id -> readable evidence path
    anchor: str = ""
    type_label: str = ""            # set when <what> named a graph type or group and narrowed the set
    modifier: str = ""              # folded words after the place / group name ("ban dem")
    prefer: set[str] = field(default_factory=set)  # entities ranked first ("lớn nhất" in their page title)
    superlative: str = ""           # the "<word> nhất" that chose `prefer`
    exclude: set[str] = field(default_factory=set)  # records of the anchor itself ("cùng tỉnh với X" is not X)


class MultiHop:
    def __init__(self, store: GraphStore, linker: EntityLinker):
        self.store = store
        self.linker = linker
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

    def plan(self, query: str, tenant: str) -> Plan | None:
        # leading tokens with a digit name no kind ("3 nhà thờ ở ...", a benchmark's cold-string token)
        query = re.sub(r"^(?:\S*\d\S*\s+)+", "", query.strip())
        query = self._name_the_king(query)
        query = BURIAL.sub("lăng mộ", query)  # "nơi chôn cất cháu vua Gia Long" asks for tombs, not residences (29/11)
        text = fold(query)
        m = SAME_AS.match(text)
        plan = None
        if m:
            plan = self._same_as(m.group("what"), RELATIONS[m.group("rel")], m.group("anchor"), tenant,
                                 LEVEL.get(m.group("rel"), "any"))
        else:
            plan = self._near(query, tenant) or self._descendants(query, tenant) or self._dynasty(query, tenant) \
                or self._of_person(query, tenant) \
                or self._in_member(query, tenant) \
                or self._in_place_query(query, tenant) or self._in_region(query, tenant)
            if plan is None and RELATION_FORMS:
                plan = self._by_year(query) or self._by_org(query, tenant) or self._by_address(query, tenant)
            if plan is None:
                plan = self._by_kind(query, tenant) or self._by_brand(query) or self._kind_has(query, tenant)
            if plan is None and text in self.class_values:  # the query is the class ("di tích quốc gia đặc biệt")
                plan = Plan("by_class", text, set(self.all_entities))
            if plan is not None and self._names_elsewhere(plan):
                plan = None
        if m and plan is not None and plan.anchor:
            typed = self._original_words(query, m.group("what"))
            head = " ".join(plan.anchor.split()[:len(typed.split())])
            if typed and typed == fold(typed) and fold(head) == typed and head.lower() != typed:
                # unaccented "tuong cung tinh voi tuong dai X": the anchor's own name gives the accents (tượng, not tường)
                query = query.replace(typed, head.lower(), 1)
        if plan is not None:
            self._prefer_superlative(plan, tenant)
            if not self._by_class_value(plan):
                self._narrow_by_type(plan, tenant, query)
            plan.what = self._original_words(query, plan.what)
        return plan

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
        for j in range(1, len(folded)):
            found = self._longest(folded, j, self.place_words)
            if found and found[1] == len(folded) and found[1] - j >= 2 \
                    and not any(tuple(folded[j:j + len(n)]) == n for n in self.not_places):
                typed = [w for w in (r.strip(".,;:!?()\"'") for r in query.split()) if fold(w)]
                if len(typed) != len(folded) or any(w[:1].isupper() for w in typed[1:j]):
                    return None  # _words lower-cases: the capitals come from the typed words
                return self._in_place(" ".join(folded[:j]), found[0], tenant)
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
            start = i + 1
            for filler in sorted(ORG_FILLERS, key=len, reverse=True):
                while tuple(folded[start:start + len(filler)]) == filler:
                    start += len(filler)
            found = self._longest(folded, start, self.org_entities)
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
                    if not plan.prefer and key in self.ORDER_ATTR:
                        self._prefer_by_value(plan, *self.ORDER_ATTR[key])
                    return

    # "cổ nhất" with no page title saying it: the oldest by year built (Wikidata, else articles);
    # "cao nhất": the tallest by Wikidata height. Ranking only, the evidence names the source.
    ORDER_ATTR = {"cổ": ("year_built", 1), "cao": ("height_m", -1)}
    ORDER_TOP = 3

    def _prefer_by_value(self, plan: Plan, attr: str, sign: int) -> None:
        values = [(eid, self.store.nodes.get(f"entity:{eid}", {}).get(attr)) for eid in plan.entity_ids]
        values = sorted(((sign * v, eid, v) for eid, v in values if isinstance(v, (int, float))))
        for _, eid, v in values[:self.ORDER_TOP]:
            plan.prefer.add(eid)
            src = self.store.nodes[f"entity:{eid}"].get(f"{attr}_source", "Wikidata")
            plan.paths[eid] = plan.paths.get(eid, []) + [f"{attr} = {v:g}", f"nguồn: {src}"]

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
        if not plan.prefer:
            plan.prefer = kept
            for e in kept:
                plan.paths[e] = plan.paths.get(e, [self.store.label(f"entity:{e}")]) + path
        return False

    def _names_elsewhere(self, plan: Plan) -> bool:
        """<what> names a specific entity (full name) that is not in the qualifying set."""
        for link in self.linker.link(plan.what, aliases=False):
            if link.kind == "name" and not set(link.entity_ids) & plan.entity_ids:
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


@dataclass
class Route:
    parts: list[str]                # the intents shown to the user
    texts: list[str]                # texts searched: whole query first, then each part (if split)
    plans: list[Plan | None]        # graph plan per text; None = unrestricted search


def route(query: str, hop: MultiHop | None, tenant: str, protected: tuple[str, ...] = (),
          split_intents: bool = True) -> Route:
    """Decide how a query is searched: split into intents and/or restricted by the graph.

    Order (measured on testset_intents_v1, doc section 8.11):
      1. Split on connectors and plan each part.
      2. Plan the whole query.
      3. A whole-query plan wins when no part has a plan, or only the last part has one: the
         constraint ends the sentence and applies to all of it ("nhà thờ và chùa ở Nam Định").
      4. Otherwise, when some part has a plan, each part keeps its own plan and the whole query
         is searched unrestricted as the usual hedge ("nhà thờ ở Nam Định và chùa ở Thái Bình",
         "nhà thờ cùng giáo phận với Phú Nhai và Chùa Trấn Quốc").
    A whole-query plan is dropped when its <what> names an entity outside the set (MultiHop.plan),
    which sends "Chùa Trấn Quốc và nhà thờ ở Nam Định" to per-part plans.
    """
    from . import intents
    parts = intents.split(query, protected) if split_intents else [query]
    part_plans = [hop.plan(p, tenant) for p in parts] if hop is not None and len(parts) > 1 else [None] * len(parts)
    whole = hop.plan(query, tenant) if hop is not None else None
    planned = [n for n, p in enumerate(part_plans) if p is not None]
    # the last part's place applies to all only when the parts before it are kinds ("nhà thờ và chùa ở Nam Định"),
    # not a description of their own ("mặc niệm bên mộ liệt sĩ hoặc biet thu co so 1 hung vuong", 28/11)
    shared = whole is not None and whole.kind.startswith(("in_place", "in_region", "in_member")) \
        and all(len(p.split()) <= 3 for p in parts[:-1])
    if whole is not None and (not planned or (planned == [len(parts) - 1] and shared)):
        text = whole.what if whole.kind in ("same_as", "near") and whole.what else query
        return Route([query], [text], [whole])
    if planned:
        texts = [query] + [p.what if p is not None and p.kind in ("same_as", "near") and p.what else part
                           for part, p in zip(parts, part_plans)]
        return Route(parts, texts, [None] + part_plans)
    return Route(parts, [query] + (parts if len(parts) > 1 else []), [None] * (1 + (len(parts) if len(parts) > 1 else 0)))
