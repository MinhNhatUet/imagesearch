"""Vocabulary, small helpers, ranking helpers and the Plan record of the graph plans (search.multihop)."""
from __future__ import annotations

import collections
import json
import os
import re
import unicodedata
from dataclasses import dataclass, field
from .. import config, kinds
from ..graph import gazetteer
from .entities import fold


_KINDS = sorted({fold(k) for k in kinds.KINDS}, key=len, reverse=True)
_GROUP = {fold(k): fold(kinds.group(k)) for k in kinds.KINDS}
_SAME = {fold(k): tuple(sorted({fold(m) for m in kinds.same_kind(k)})) for k in kinds.KINDS}
_TALL = {fold(g) for g in kinds.TALL_KINDS}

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
