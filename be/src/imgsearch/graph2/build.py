"""Build the PA1 graph into db/graph2/{nodes,edges}.jsonl + stats.json (design: docs/graph-pa1-thiet-ke-chuan-20261127.md).

Sources (tier): T0 the user's files and manual answers, T1 catalogs, T2 leaf mapping + name rules, T3 Wikidata
(unique QID, relation "same" only), T4 PA2 values judged correct. Leaf / pair / PA2 answers come from
db/attributes/graph_review/{leaves,pairs,pa2}.json, each answer with `source` ("user" beats "gemini").
Hierarchies (admin, type, church, org, value) are flattened: an entity gets `derived: true` edges to every
ancestor, so they never count as a hop. The build is checked (validate) before anything is written; a failed
check or an edge count that drops by more than 10% leaves the previous graph in place.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.graph2.build [--force]
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import re
import shutil
import sys
import unicodedata

import h3

from .. import config
from ..graph import gazetteer
from ..external.articles import page_entities
from . import era2025

D = config.DATA
R = config.INPUTS
OUT = D / "graph2"
REVIEW = D / "attributes" / "graph_review"
RULE = "graph2@2026-11-27"

VALUE_PRED = {"ton_giao": "HAS_RELIGION", "he_phai": "HAS_SECT", "dan_toc": "OF_ETHNIC", "phan_hang": "HAS_CLASS",
              "cap_hoc": "HAS_LEVEL", "nganh": "HAS_INDUSTRY", "doi_tuong": "HAS_SUBJECT_KIND", "thoi_ky": "IN_PERIOD",
              "phong_cach": "HAS_STYLE", "xep_hang": "HAS_HERITAGE_RANK"}
PERSON_PRED = {"A": "WORSHIPS", "B": "COMMEMORATES"}
# newspaper keys (external.article_attrs) -> (predicate, value kind) / org predicate / node property
ARTICLE_VALUE = {k: (p, k) for p, keys in {
    "HAS_RELIGION": ["ton_giao"], "HAS_SECT": ["he_phai"], "HAS_STYLE": ["phong_cach"], "HAS_SUBJECT_KIND": ["doi_tuong"],
    "IN_PERIOD": ["thoi_ky"], "HAS_LEVEL": ["cap_hoc"], "HAS_INDUSTRY": ["nganh", "nganh_hang"], "OF_ETHNIC": ["dan_toc"],
    "HAS_CLASS": ["phan_hang", "phan_loai", "hang_chung_cu", "hang_van_phong", "hang_cho", "hang_tttm", "loai_san_bay", "loai_ben_xe", "loai_cang"],
    "HAS_KIND": ["loai_hinh", "loai_cong_trinh", "loai_ha_tang", "loai_nha", "loai_cho", "hinh_thuc_nuoi"],
    "HAS_HERITAGE_TYPE": ["loai_di_tich"], "HAS_LAYOUT": ["mat_bang"], "HAS_COMPONENT": ["hang_muc"], "HAS_FESTIVAL": ["le_hoi"],
    "HAS_CERTIFICATE": ["chung_nhan_xanh", "chung_nhan"], "HAS_OWNERSHIP": ["loai_truong"], "HAS_STANDARD": ["chuan_quoc_gia", "kiem_dinh"],
    "HAS_STATUS": ["trang_thai"], "HAS_TECHNOLOGY": ["cong_nghe"], "HAS_MATERIAL": ["vat_lieu", "vat_lieu_long"],
    "HAS_LANDSCAPE": ["canh_quan"], "HAS_CRAFT": ["lang_nghe"], "HAS_PRODUCT": ["san_pham", "dac_san", "doi_tuong_nuoi"],
    "WORSHIPS": ["tho_ai"], "COMMEMORATES": ["tuong_niem_ai", "su_kien"], "RANKED_BY": ["so_quyet_dinh"],
    "PART_OF_PROJECT": ["khu_do_thi_me"], "ON_ROUTE": ["ma_tuyen"], "IN_PORT_GROUP": ["cang_bien_me"],
    "IN_INDUSTRIAL_PARK": ["khu_cong_nghiep"], "IN_WATERBODY": ["vung_nuoc"]}.items() for k in keys}
ARTICLE_VALUE["cap_di_tich"] = ("HAS_HERITAGE_RANK", "xep_hang")
ARTICLE_ORG = {"chu_dau_tu": "DEVELOPED_BY", "thuong_hieu": "BRAND", "kien_truc_su": "DESIGNED_BY", "nha_thiet_ke": "DESIGNED_BY",
               "don_vi_thiet_ke": "DESIGNED_BY", "doi_chu_nha": "HOME_OF", "nha_thau": "CONTRACTED_BY", "don_vi_quan_ly": "OPERATED_BY"}
ARTICLE_PERSON = {"tac_gia": "CREATED_BY", "nguoi_xay": "FOUNDED_BY", "nguoi_lien_quan": "RELATED_TO"}
def llm(v: dict) -> str:
    """Which model read the article value (external.article_attrs MODELS)."""
    return "gpt-oss" if v.get("model", "").startswith("gpt-oss") else "gemini"


TITLE = re.compile(r"(?i)^(?:(?:vua|chúa|hoàng đế|đức|thánh|danh tướng|anh hùng dân tộc|anh hùng|chủ tịch|bác)\s+)+")

YEAR = re.compile(r"\b(1\d{3}|20[0-3]\d)\b")
ARTICLE_PROPS = {k: k for k in ("so_tang", "so_tang_ham", "quy_mo", "suc_chua", "chieu_dai", "cong_suat", "cong_suat_dien", "so_lan",
                                "so_lo_golf", "dien_tich_san", "von_dau_tu", "gio_mo_cua", "kich_thuoc", "nam_trung_tu", "nam_cong_nhan",
                                "ma_san_bay", "so_nha_duong")} | {"nam_xay_dung": "year_built", "nam_hoan_thanh": "year_completed",
                                                      "nam_khanh_thanh": "year_opened", "ten_khac": "aliases"}
NER_KEYS = {"YEAR_BUILT": "nam_xay_dung", "BUILT_BY": "chu_dau_tu"}  # article_facts predicate -> article key
CO_MAX = 5  # a page with more entities is a list page: no co-occurrence edges
REFORM = "2025-07-01"
PA2_PRED = {"A_tho": "WORSHIPS", "C_chu_dau_tu": "DEVELOPED_BY", "F_di_qua": "PASSES_THROUGH"}
# (predicate, source kind, target kind) allowed; anything else fails the build
ALLOWED = {
    ("INSTANCE_OF", "entity", "type"), ("INSTANCE_OF", "entity", "nhom"), ("SUBCLASS_OF", "type", "type"), ("SUBCLASS_OF", "type", "nhom"),
    ("LOCATED_IN", "entity", "xa"), ("LOCATED_IN", "entity", "huyen"), ("LOCATED_IN", "entity", "tinh"), ("LOCATED_IN", "entity", "vung"),
    ("LOCATED_IN", "entity", "mien"), ("PASSES_THROUGH", "entity", "tinh"),
    ("PART_OF", "xa", "huyen"), ("PART_OF", "huyen", "tinh"), ("PART_OF", "tinh", "vung"), ("PART_OF", "vung", "mien"),
    ("PART_OF", "giao_xu", "giao_hat"), ("PART_OF", "giao_hat", "giao_phan"),
    ("PART_OF", "entity", "giao_xu"), ("PART_OF", "entity", "giao_hat"), ("PART_OF", "entity", "giao_phan"), ("PART_OF", "entity", "entity"),
    ("SAME_PLACE", "entity", "place_group"), ("PART_OF", "entity", "complex"), ("SAME_AS", "entity", "entity"),
    ("WORSHIPS", "entity", "person"), ("COMMEMORATES", "entity", "person"), ("NAMED_AFTER", "entity", "person"),
    ("BRAND", "entity", "org"), ("DEVELOPED_BY", "entity", "org"), ("SUBSIDIARY_OF", "org", "org"), ("SUBCLASS_OF", "value", "value"),
    ("CHILD_OF", "person", "person"), ("MEMBER_OF_DYNASTY", "person", "dynasty"), ("SPOUSE_OF", "person", "person"),
    # second admin era (era2025): new units, old -> new, entity -> new (derived), H3 cell of the coordinate
    ("PART_OF", "xa_moi", "tinh_moi"), ("MERGED_INTO", "tinh", "tinh_moi"), ("MERGED_INTO", "xa", "xa_moi"),
    ("SPLIT_INTO", "xa", "xa_moi"), ("LOCATED_IN", "entity", "xa_moi"), ("LOCATED_IN", "entity", "tinh_moi"),
    ("CO_LOCATED_IN", "entity", "h3_cell"), ("CO_OCCURS_WITH", "entity", "entity"), ("DESIGNED_BY", "entity", "org"), ("HOME_OF", "entity", "org"),
    ("CONTRACTED_BY", "entity", "org"), ("OPERATED_BY", "entity", "org"),
    ("CREATED_BY", "entity", "person"), ("FOUNDED_BY", "entity", "person"), ("RELATED_TO", "entity", "person"),
} | {(p, "entity", "value") for p in VALUE_PRED.values()} | {(p, "entity", "value") for p, _ in ARTICLE_VALUE.values()}
H3_RES = 7  # ~5 km²: coordinates are mostly commune centroids, a finer cell would only split one commune
TREES = {("SUBCLASS_OF", "type"), ("PART_OF", "xa"), ("PART_OF", "huyen"), ("PART_OF", "tinh"), ("PART_OF", "vung"), ("PART_OF", "xa_moi"),
         ("PART_OF", "giao_xu"), ("PART_OF", "giao_hat"), ("SUBSIDIARY_OF", "org"), ("SUBCLASS_OF", "value")}
GENERIC = {"khu", "tòa", "nhà", "số", "đường", "phố"}  # single words only: "cửa hàng" split would cut "Cửa Nam" to "Nam"
MEMORIAL = set("tượng đài lăng mộ đền thờ bia khu lưu niệm tưởng và & di tích tẩm quần thể cụm phù điêu vua chủ tịch nước "
               "đại tướng nhà thơ thủ khoa tổng bí thư danh y tả quân cụ".split())
STREET = re.compile(r"(?i)(số|\d|đường|phố|ngõ|ngách|hẻm|kiệt|thôn|ấp|tổ|khu|khóm|quốc lộ|tỉnh lộ|km|lô|đại lộ|xóm|bản|làng)")
SECT_PARENT = [(r"(?i)tông|khất sĩ|thiền|tịnh độ|hòa hảo", "Phật giáo")]


_TONE_PAIRS = {"oà": "òa", "oá": "óa", "oả": "ỏa", "oã": "õa", "oạ": "ọa", "oè": "òe", "oé": "óe", "oẻ": "ỏe", "oẽ": "õe",
               "oẹ": "ọe", "uỳ": "ùy", "uý": "úy", "uỷ": "ủy", "uỹ": "ũy", "uỵ": "ụy"}


def nf(s: str) -> str:
    """Lower case, NFC, one tone-mark placement ("Hoà" = "Hòa", "Thuỷ" = "Thủy"), dots as spaces."""
    s = unicodedata.normalize("NFC", s or "").lower().replace(".", " ")
    for new, old in _TONE_PAIRS.items():
        s = s.replace(new, old)
    return " ".join(s.split())


def slug(s: str) -> str:
    return re.sub(r"[^\wà-ỹđ]+", "-", nf(s)).strip("-")


def strip_level(s: str) -> str:
    return re.sub(r"^(thành phố|tỉnh|tp|quận|huyện|thị xã|thị trấn|phường|xã) (?=\S)", "", nf(s))


def leaf_head(leaf: str) -> str:
    return leaf.split(" — ")[0].split(" (")[0].strip()


def leaf_members(leaf: str) -> list[str]:
    m = re.search(r"\(([^()]*)\)\s*$", leaf)
    return [x.strip(" .…") for x in re.split(r"[,/;]| – ", m.group(1)) if len(x.strip(" .…")) >= 2] if m else []


def proper(name: str, leaf: str, group: str) -> str:
    """The entity's proper name: before '(' / ' - ', leading type words dropped (memorial words too for A/B)."""
    main = re.split(r" \(| - | – ", name)[0].strip()
    typ = set(re.findall(r"[a-zà-ỹđ]+", leaf_head(leaf).lower())) | GENERIC | (MEMORIAL if group in ("A", "B") else set())
    toks = main.split()
    i = 0
    while i < len(toks) - 1 and toks[i].lower() in typ:
        i += 1
    return " ".join(toks[i:])


def person_in_name(name: str, leaf: str, group: str, aliases: list[str]) -> bool:
    """A person read from an entity name counts only when it follows the type words directly
    ("Khu tưởng niệm Nguyễn Du" yes; "Quảng trường Lăng Bác Hồ", "Nghi môn Lăng Minh Mạng" no)."""
    pr = nf(proper(name, leaf, group))
    return any(a and pr.startswith(nf(a)) for a in aliases)


def diocese_core(s: str) -> str:
    return re.sub(r"^(tổng giáo phận|giáo phận|tgp|gp) ", "", nf(s)).strip()


def word_in(item: str, text: str) -> bool:
    return re.search(rf"(?i)(?<!\w){re.escape(item)}(?!\w)", text) is not None


class Graph:
    def __init__(self):
        self.nodes: dict[str, dict] = {}
        self.edges: list[dict] = []
        self._seen = set()
        self._parent = collections.defaultdict(dict)  # pred -> child -> parent, non-entity nodes only (first parent wins)

    def node(self, nid: str, kind: str, label: str, **props) -> str:
        if nid not in self.nodes:
            self.nodes[nid] = {"id": nid, "kind": kind, "label": label, **{k: v for k, v in props.items() if v is not None}}
        return nid

    def edge(self, s, p, o, tier, source, evidence, *, derived=False, module="core", reviewed=True, review_source=None):
        key = (s, p, o)
        if key in self._seen:
            return
        self._seen.add(key)
        e = {"src": s, "dst": o, "predicate": p, "tier": tier, "source": source, "evidence": str(evidence)[:300],
             "rule": RULE, "module": module, "derived": derived, "reviewed": reviewed}
        if review_source:
            e["review_source"] = review_source
        self.edges.append(e)
        if self.nodes[s]["kind"] != "entity":
            self._parent[p].setdefault(s, o)

    def parents(self, nid: str, pred: str) -> list[str]:
        """Ancestors of a non-entity node along one tree predicate, nearest first."""
        out, cur, idx = [], nid, self._parent[pred]
        while cur in idx and len(out) < 20:
            cur = idx[cur]
            out.append(cur)
        return out


def load_review(name: str) -> dict:
    p = REVIEW / f"{name}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def build() -> tuple[dict, list, dict]:
    g = Graph()
    nhom = {r["leaf_label"]: r["nhom"] for r in csv.DictReader(open(R / "leaf_label_nhom_de_xuat.csv", encoding="utf-8-sig"))}
    ents = {json.loads(l)["entity_id"]: json.loads(l) for l in open(D / "current/entities.jsonl", encoding="utf-8")}
    n_img = collections.Counter()
    for l in open(D / "current/images.jsonl", encoding="utf-8"):
        for k in json.loads(l)["links"]:
            n_img[k["entity_id"]] += 1
    grp = {eid: nhom.get(e["leaf_label"], "Z Chưa xếp")[:1] for eid, e in ents.items()}
    stats = collections.Counter()

    # ---- T1 admin tree (01/05/2024) + vùng / miền
    cat = json.load(open(D / "external/admin_units/dvhcvn_20240501.json", encoding="utf-8"))["data"]
    zone = {}
    for z, (mien, ps) in gazetteer.ZONES.items():
        g.node("mien:" + slug(mien), "mien", mien)
        g.node("vung:" + slug(z), "vung", z)
        g.edge("vung:" + slug(z), "PART_OF", "mien:" + slug(mien), "T1", "gazetteer.ZONES", z)
        for p in ps:
            zone[strip_level(p.replace("TP ", ""))] = "vung:" + slug(z)
    tinh_by_name = {}
    for t in cat:
        tid = g.node("tinh:" + t["level1_id"], "tinh", t["name"])
        tinh_by_name[strip_level(t["name"])] = tid
        if strip_level(t["name"]) in zone:
            g.edge(tid, "PART_OF", zone[strip_level(t["name"])], "T1", "gazetteer.ZONES", t["name"])
        for h in t["level2s"]:
            hid = g.node("huyen:" + h["level2_id"], "huyen", h["name"])
            g.edge(hid, "PART_OF", tid, "T1", "dvhcvn_20240501", h["name"])
            for x in h["level3s"]:
                g.edge(g.node("xa:" + x["level3_id"], "xa", x["name"]), "PART_OF", hid, "T1", "dvhcvn_20240501", x["name"])

    def find(name, units):
        if not name.strip():
            return None
        for f in (nf, strip_level):
            hit = [u for u in units if f(u["name"]) == f(name)]
            if len(hit) == 1:
                return hit[0]
        return None

    # ---- entities, types (leaf answers), value edges
    leaf_ans = load_review("leaves")
    pending_props = collections.defaultdict(dict)
    for eid, e in ents.items():
        gl = grp[eid]
        g.node(eid, "entity", e["entity_name"], group=gl, leaf=e["leaf_label"], images=n_img[eid])
        nid = g.node("nhom:" + gl, "nhom", nhom.get(e["leaf_label"], "Z Chưa xếp"))
        a = leaf_ans.get(e["leaf_label"])
        rs = a.get("source") if a else None
        reviewed_leaf = bool(a) and rs != "may"  # "may" = machine proposal nobody judged: ranking only
        st = (a or {}).get("short_type") or leaf_head(e["leaf_label"])
        tid = g.node("type:" + slug(st), "type", st)
        g.edge(eid, "INSTANCE_OF", tid, "T2", "leaf_label", e["leaf_label"], reviewed=reviewed_leaf, review_source=rs)
        parent = (a or {}).get("parent", "").strip()
        if parent and slug(parent) != slug(st) and tid not in g.parents("type:" + slug(parent), "SUBCLASS_OF"):  # no type cycles
            pid = g.node("type:" + slug(parent), "type", parent)
            g.edge(tid, "SUBCLASS_OF", pid, "T2", "leaf review", e["leaf_label"], reviewed=reviewed_leaf, review_source=rs)
            g.edge(pid, "SUBCLASS_OF", nid, "T2", "leaf group", e["leaf_label"])
        else:
            g.edge(tid, "SUBCLASS_OF", nid, "T2", "leaf group", e["leaf_label"])
        for key, val in ((a or {}).get("attrs") or {}).items():
            if key not in VALUE_PRED or not val.strip():
                continue
            values = [v.strip() for v in val.split(",") if v.strip()]
            in_name = [v for v in values if word_in(v, e["entity_name"])]
            if len(values) > 1 and len(in_name) == 1:  # "Tày, Nùng" narrowed by the name
                values, amb = in_name, False
            else:
                amb = len(values) > 1
            for v in values:
                vid = g.node(f"val:{key}:{slug(v)}", "value", v, value_kind=key)
                g.edge(eid, VALUE_PRED[key], vid, "T2", "leaf review", e["leaf_label"], module=gl, reviewed=reviewed_leaf and not amb, review_source=rs)
                for pat, par in SECT_PARENT if key == "he_phai" else []:
                    if re.search(pat, v):
                        g.edge(vid, "SUBCLASS_OF", g.node(f"val:ton_giao:{slug(par)}", "value", par, value_kind="ton_giao"), "T1", "sect→religion", v)
        # T1/T2: leaf list typed as brand / diocese, item found in the name (exactly one)
        lt = (a or {}).get("list_type", "")
        items = [m for m in leaf_members(e["leaf_label"]) if word_in(m, e["entity_name"])]
        if lt == "thuong_hieu" and len(items) == 1:
            g.edge(eid, "BRAND", g.node("org:" + slug(items[0]), "org", items[0]), "T1", "danh sách thương hiệu của lá", f'"{items[0]}" trong tên', module=gl, reviewed=reviewed_leaf, review_source=rs)
            stats["brand_from_leaf"] += 1
        if lt == "giao_phan" and len(items) == 1:
            pending_props[eid]["diocese_item"] = items[0]

    # ---- T0 addresses: lowest unit direct, ancestors derived
    def locate(eid, t, h, x, source, evidence):
        chain = [n for n in (x and "xa:" + x["level3_id"], h and "huyen:" + h["level2_id"], "tinh:" + t["level1_id"]) if n]
        chain += g.parents(chain[-1], "PART_OF")
        for i, n in enumerate(chain):
            g.edge(eid, "LOCATED_IN", n, "T0", source, evidence, derived=i > 0)
        return chain[0]

    located = {}
    rows = [(r, "entity_dia_chi_day_du.csv") for r in csv.DictReader(open(R / "entity_dia_chi_day_du.csv", encoding="utf-8-sig"))]
    rows += [(r, "entity_dia_chi_chung.csv (người dùng điền)") for r in csv.DictReader(open(R / "entity_dia_chi_chung.csv", encoding="utf-8-sig"))
             if r.get("nguon", "").strip() == "người dùng điền"]
    for r, src in rows:
        eid = r["entity_id"]
        if eid not in ents or eid in located and src.startswith("entity_dia_chi_day_du"):
            continue
        t = find(r["tinh_thanh"], cat)
        if not t:
            stats["addr_tinh_unmatched"] += 1
            continue
        h = find(r["huyen_quan"], t["level2s"])
        x = h and r["xa_phuong"].strip() and find(r["xa_phuong"], h["level3s"])
        ev = ", ".join(v for v in (r["so_nha_duong"], r["xa_phuong"], r["huyen_quan"], r["tinh_thanh"]) if v.strip())
        if eid in located:  # the user's later answer replaces the file row
            g.edges = [e for e in g.edges if not (e["src"] == eid and e["predicate"] == "LOCATED_IN")]
            g._seen = {k for k in g._seen if not (k[0] == eid and k[1] == "LOCATED_IN")}
        located[eid] = locate(eid, t, h or None, x or None, src, ev)
        street = r["so_nha_duong"].strip()
        if street and STREET.match(street):
            g.nodes[eid]["so_nha_duong"] = street
        elif street:
            stats["street_rejected"] += 1

    # ---- T0 church: parish -> deanery -> diocese
    for r in csv.DictReader(open(R / "entity_giao_xu.csv", encoding="utf-8-sig")):
        eid = r["entity_id"]
        if eid not in ents or not r["giao_xu"].strip():
            continue
        dio = slug(diocese_core(r["giao_phan"])) or "khong-ro"  # every diocese has a "Giáo hạt Chính Tòa": ids carry the diocese
        xu = g.node(f"giao_xu:{dio}:{slug(r['giao_xu'])}", "giao_xu", r["giao_xu"].strip())
        hat = r["giao_hat"].strip() and g.node(f"giao_hat:{dio}:{slug(r['giao_hat'])}", "giao_hat", r["giao_hat"].strip())
        phan = r["giao_phan"].strip() and g.node("giao_phan:" + slug(diocese_core(r["giao_phan"])), "giao_phan", r["giao_phan"].strip())
        if hat:
            g.edge(xu, "PART_OF", hat, "T0", "entity_giao_xu.csv", r["giao_xu"])
            if phan:
                g.edge(hat, "PART_OF", phan, "T0", "entity_giao_xu.csv", r["giao_hat"])
        ev = f'{r["giao_xu"]} / {r["giao_hat"]} / {r["giao_phan"]}'
        for i, n in enumerate([n for n in (xu, hat, phan) if n]):
            g.edge(eid, "PART_OF", n, "T0", "entity_giao_xu.csv", ev, derived=i > 0, module="A")
        pending_props[eid].pop("diocese_item", None)
    for eid, pp in pending_props.items():  # T2: diocese named in the entity name, no parish answer
        if pp.get("diocese_item"):
            d = pp["diocese_item"]
            g.edge(eid, "PART_OF", g.node("giao_phan:" + slug(diocese_core(d)), "giao_phan", d), "T2", "danh sách giáo phận của lá", f'"{d}" trong tên', module="A")

    # ---- T0 same place (place ids the user confirmed)
    groups = collections.defaultdict(list)
    for l in open(D / "attributes/entities.jsonl", encoding="utf-8"):
        a = json.loads(l)
        if a.get("place_confidence") == "confirmed" and a.get("place_id") and a["entity_id"] in ents:
            groups[a["place_id"]].append(a["entity_id"])
    for pid, members in groups.items():
        if len(members) >= 2:
            node = g.node("place_group:" + slug(pid.replace("place:", "")), "place_group", ents[members[0]]["entity_name"])
            for m in members:
                g.edge(m, "SAME_PLACE", node, "T0", "place_review (người dùng xác nhận)", pid)

    # ---- T0 landmarks split over many records (external.landmarks: Gemini proposal, user review on the
    # "Gom địa danh" page): one place_group with the usual name and other names ("Hồ Gươm" = "Hồ Hoàn Kiếm")
    lm = D / "attributes/graph_review/landmarks.json"
    for key, a in (json.loads(lm.read_text(encoding="utf-8")).items() if lm.exists() else ()):
        members = [m for m in a.get("members", []) if m in ents]
        if a.get("d") in (1, 2) and len(members) >= 2 and a.get("name"):
            # d=1 one place (SAME_PLACE); d=2 a complex / island of distinct works (PART_OF, user 28/11: "quần thể hơn
            # là cùng"). One node per name: groups sharing a name ("Hồ Gươm" + "Hồ Hoàn Kiếm") meet on the same id
            kind = "place_group" if a["d"] == 1 else "complex"
            node = g.node(f"{kind}:lm-" + slug(min(nf(x) for x in [a["name"], *(a.get("aliases") or [])])), kind,
                          a["name"], aliases=a.get("aliases") or None)
            for m in members:
                g.edge(m, "SAME_PLACE" if a["d"] == 1 else "PART_OF", node, "T0", "landmarks (Gemini đề xuất, người dùng duyệt)", a["name"])

    # ---- T3 persons: Wikipedia exact title + Wikidata human, name-position rule
    for l in open(D / "external/wiki/knowledge.jsonl", encoding="utf-8"):
        k = json.loads(l)
        eid = k["entity_id"]
        if eid not in ents:
            continue
        for s in k.get("subjects") or []:
            if not s.get("qid"):
                continue
            if not person_in_name(ents[eid]["entity_name"], ents[eid]["leaf_label"], grp[eid], [s["name"], s.get("title", "")]):
                stats["person_rejected"] += 1
                continue
            pid = g.node("person:" + s["qid"], "person", s.get("title") or s["name"], qid=s["qid"], url=s.get("url"))
            g.edge(eid, PERSON_PRED.get(grp[eid], "NAMED_AFTER"), pid, "T3", f'Wikipedia "{s.get("title")}" + Wikidata {s["qid"]}',
                   ents[eid]["entity_name"], module=grp[eid] if grp[eid] in "AB" else "core")
            child = pid
            for anc in s.get("ancestors") or []:  # Wikidata P22 father chain (up to 8 generations)
                father = g.node("person:" + anc["qid"], "person", anc["label"], qid=anc["qid"])
                g.edge(child, "CHILD_OF", father, "T3", "Wikidata P22", f"https://www.wikidata.org/wiki/{child.split(':', 1)[1]} P22")
                child = father

    # ---- T3 person layer (external.persons; user 28/11 "xây xong entity thì xây người"): the Wikidata humans the graph
    # names, with fathers, life years, occupations and positions; emperors joined to their dynasty (dynasties.json)
    pf = D / "external/wikidata/persons.json"
    if pf.exists():
        P = json.loads(pf.read_text(encoding="utf-8"))
        for q, p in P["people"].items():
            n = g.nodes[g.node("person:" + q, "person", p["label"], qid=q)]
            n["aliases"] = sorted(set(n.get("aliases", [])) | set(p["aliases"]))
            for k in ("birth_year", "death_year", "occupations", "positions"):
                if p.get(k) and k not in n:
                    n[k] = p[k]
        for q, p in P["people"].items():
            if p.get("father") in P["people"]:
                g.edge("person:" + q, "CHILD_OF", "person:" + p["father"], "T3", "Wikidata P22", f"https://www.wikidata.org/wiki/{q} P22")
            if p.get("mother") in P["people"]:
                g.edge("person:" + q, "CHILD_OF", "person:" + p["mother"], "T3", "Wikidata P25", f"https://www.wikidata.org/wiki/{q} P25")
                g.edges[-1]["role"] = "mẹ"
            for c in p.get("children") or []:  # P40 on the parent: the child's own P22 / P25 may be missing
                if c in P["people"]:
                    g.edge("person:" + c, "CHILD_OF", "person:" + q, "T3", "Wikidata P40", f"https://www.wikidata.org/wiki/{q} P40")
            for sp in p.get("spouses") or []:
                if sp in P["people"]:
                    g.edge("person:" + q, "SPOUSE_OF", "person:" + sp, "T3", "Wikidata P26", f"https://www.wikidata.org/wiki/{q} P26")
        dyn = json.loads((D / "attributes/manual/dynasties.json").read_text(encoding="utf-8"))
        for key, d in dyn.items():
            if key.startswith("_"):
                continue
            did = g.node("dynasty:" + key, "dynasty", d["label"])
            for king in d["kings"]:
                q = P["names"].get(nf(king))
                if q:
                    g.edge("person:" + q, "MEMBER_OF_DYNASTY", did, "T0", "dynasties.json (lịch sử phổ thông)", king)
                    stats["persons_dynasty"] += 1
        stats["persons_wikidata"] = len(P["people"])

    # ---- T0 org parents, then brand closure
    for child, par in json.loads((D / "attributes/manual/org_parent.json").read_text(encoding="utf-8")).items():
        g.edge(g.node("org:" + slug(child), "org", child.title()), "SUBSIDIARY_OF", g.node("org:" + slug(par), "org", par.title()), "T0", "org_parent.json", f"{child} → {par}")

    # ---- T3 Wikidata facts (relation "same" only: part_of facts belong to the landmark named in the entity name)
    for l in open(D / "external/wikidata/facts.jsonl", encoding="utf-8"):
        f = json.loads(l)
        eid = f["entity_id"]
        if eid not in ents:
            continue
        if f.get("relation") != "same":
            stats["wikidata_part_of_skipped"] += 1
            continue
        n = g.nodes[eid]
        if f["predicate"] == "YEAR_BUILT" and "year_built" not in n:
            n["year_built"], n["year_built_source"] = f["value"], f"Wikidata {f['qid']}"
        elif f["predicate"] == "COORD" and "lat" not in n and isinstance(f["value"], list) and len(f["value"]) == 2:
            n["lat"], n["lon"], n["coord_precision"], n["coord_source"] = f["value"][0], f["value"][1], "diem", f"Wikidata {f['qid']}"
        elif f["predicate"] == "STYLE":
            g.edge(eid, "HAS_STYLE", g.node("val:phong_cach:" + slug(f["value"]), "value", f["value"], value_kind="phong_cach"), "T3", f"Wikidata {f['qid']} P149", f["value"])
        elif f["predicate"] == "RELIGION":
            g.edge(eid, "HAS_RELIGION", g.node("val:ton_giao:" + slug(f["value"]), "value", f["value"], value_kind="ton_giao"), "T3", f"Wikidata {f['qid']} P140", f["value"])

    # ---- reviewed entity pairs
    for pid, a in load_review("pairs").items():
        s, o = a.get("a"), a.get("b")
        if s not in ents or o not in ents:
            continue
        rel = a.get("answer")
        ev = f'{ents[s]["entity_name"]} / {ents[o]["entity_name"]}'
        if rel == "cung_noi":
            g.edge(s, "SAME_AS", o, "T2", "cặp tên lồng nhau (đã duyệt)", ev, review_source=a.get("source"))
        elif rel == "a_thuoc_b":
            g.edge(s, "PART_OF", o, "T2", "cặp tên lồng nhau (đã duyệt)", ev, review_source=a.get("source"))
        elif rel == "b_thuoc_a":
            g.edge(o, "PART_OF", s, "T2", "cặp tên lồng nhau (đã duyệt)", ev, review_source=a.get("source"))

    # ---- T4 PA2 values judged correct
    for vid, a in load_review("pa2").items():
        if not a.get("ok") or a.get("entity_id") not in ents or a.get("pair") not in PA2_PRED:
            continue
        eid, pred, val = a["entity_id"], PA2_PRED[a["pair"]], a["value"]
        ev = a.get("quote", "")
        if pred == "PASSES_THROUGH":
            tgt = tinh_by_name.get(strip_level(val))
            if not tgt:
                continue
        elif pred == "WORSHIPS":
            tgt = next((n for n, x in g.nodes.items() if x["kind"] == "person" and nf(x["label"]) == nf(val)), None) or g.node("person:" + slug(val), "person", val)
        else:
            tgt = g.node("org:" + slug(val), "org", val)
        g.edge(eid, pred, tgt, "T4", f"PA2 {a['pair']} (bài báo + Gemini, đã chấm)", ev, module=grp[eid], review_source=a.get("source"))

    # ---- T5 newspapers (external.article_attrs: Gemini value + quote checked in the page; user 28/11 "trust gemini")
    by_ent, article_new = collections.defaultdict(list), {}
    person_by_name = {k: nid for nid, x in g.nodes.items() if x["kind"] == "person" for k in [nf(x["label"]), *x.get("aliases", [])]}
    opr = json.loads((D / "external/openpagerank.json").read_text(encoding="utf-8")) if (D / "external/openpagerank.json").exists() else {}

    def rank(v):  # catalogs (external.catalogs, T1) beat every newspaper; offline NER comes after Gemini
        return 99.0 if v.get("catalog") else -1.0 if v.get("model") == "ner" else (opr.get(v["domain"]) or {}).get("rank") or 0.0
    for path in (D / "attributes/catalog_attrs.jsonl", D / "attributes/article_attrs.jsonl"):
        for l in (open(path, encoding="utf-8") if path.exists() else ()):
            v = json.loads(l)
            if v.get("checked") and v["entity_id"] in ents:
                by_ent[v["entity_id"]].append(v)
    # Offline NER + cue words (external.article_facts, no LLM): the kinds judged precise enough on 20/11, year built
    # 12/13 and builder 14/15 (doc ke-hoach 8.12). They fill what Gemini left empty, for new images first of all.
    ner = D / "external/articles/facts.jsonl"
    for l in (open(ner, encoding="utf-8") if ner.exists() else ()):
        f = json.loads(l)
        key = NER_KEYS.get(f["predicate"])
        if key and f["entity_id"] in ents:
            by_ent[f["entity_id"]].append({"entity_id": f["entity_id"], "key": key, "value": f["value"], "checked": True,
                                           "quote": f["sentence"], "url": f["url"], "published": None, "model": "ner",
                                           "domain": re.sub(r"^www\.", "", f["url"].split("/")[2]) if "//" in f["url"] else ""})
    for eid, vals in by_ent.items():
        n, gl = g.nodes[eid], grp[eid]
        # conflicts: one-value properties take the first value, so the most trusted source goes first
        # (design: higher OpenPageRank, then the newest article)
        vals.sort(key=lambda v: (rank(v), v["published"] or ""), reverse=True)

        def src(v):
            if v.get("catalog"):
                return v["source"]
            if v.get("model") == "ner":
                return f"báo {v['domain']} + NER"
            return f"báo {v['domain']} (OPR {rank(v):.1f}, {v['published'] or 'không rõ ngày'}) + {llm(v)}"

        def ev(v):
            return f"«{v['quote']}» {v['url']}"

        for v in vals:
            k, val = v["key"], v["value"]
            kw = dict(module=gl, review_source=None if v.get("catalog") else "ner" if v.get("model") == "ner" else llm(v))
            T = "T1" if v.get("catalog") else "T5"
            if k in ARTICLE_VALUE:
                pred, kind = ARTICLE_VALUE[k]
                g.edge(eid, pred, g.node(f"val:{kind}:{slug(val)}", "value", val, value_kind=kind), T, src(v), ev(v), **kw)
            elif k in ARTICLE_PERSON:  # an existing person node (Wikipedia/Wikidata) by name, else a new one
                core = re.sub(r"\s*\([^)]*\)\s*$", "", val).strip()
                bare = TITLE.sub("", core).strip() or core  # "vua Gia Long" is the Gia Long node (28/11)
                pid = person_by_name.get(nf(core)) or person_by_name.get(nf(bare)) or g.node("person:" + slug(bare), "person", bare)
                person_by_name.setdefault(nf(core), pid)
                g.edge(eid, ARTICLE_PERSON[k], pid, T, src(v), ev(v), **kw)
                if k == "nguoi_lien_quan" and core != val:
                    g.edges[-1]["role"] = val[len(core):].strip(" ()")
            elif k in ARTICLE_ORG:
                g.edge(eid, ARTICLE_ORG[k], g.node("org:" + slug(val), "org", val), T, src(v), ev(v), **kw)
            elif k == "giao_phan" and diocese_core(val):
                g.edge(eid, "PART_OF", g.node("giao_phan:" + slug(diocese_core(val)), "giao_phan", val), T, src(v), ev(v), **kw)
            elif k == "di_qua" and tinh_by_name.get(strip_level(val)):
                g.edge(eid, "PASSES_THROUGH", tinh_by_name[strip_level(val)], T, src(v), ev(v), **kw)
            elif k in ARTICLE_PROPS:
                prop = ARTICLE_PROPS[k]
                if k == "ten_khac":
                    n.setdefault("aliases", [])
                    if val not in n["aliases"]:
                        n["aliases"].append(val)
                elif prop not in n and (k != "so_nha_duong" or STREET.match(val)):
                    if k.startswith("nam_"):
                        m = YEAR.search(val)
                        if not m:
                            continue
                        val = m.group(1)
                    n[prop], n[prop + "_source"] = val, f"{src(v)}: {ev(v)}"[:300]
        # address only when the user's files gave none. Per page: new era when published after 01/07/2025 and no
        # district named (the new system has none), else old era. Province = the one most pages name (one place per
        # article, spatial minimality of the design), then district / commune inside it.
        if eid in located:
            continue
        pages = collections.defaultdict(dict)
        for v in vals:
            if v["key"] in ("tinh_thanh", "quan_huyen", "xa_phuong"):
                pages[v["url"]].setdefault(v["key"], v)
        old = {u: p for u, p in pages.items() if "tinh_thanh" in p and ((p["tinh_thanh"]["published"] or "0") < REFORM or "quan_huyen" in p)}
        new = {u: p for u, p in pages.items() if "tinh_thanh" in p and u not in old}
        tinh = collections.Counter(strip_level(p["tinh_thanh"]["value"]) for p in old.values())
        if tinh and (len(tinh) == 1 or tinh.most_common(2)[0][1] > tinh.most_common(2)[1][1]):
            t = find(tinh.most_common(1)[0][0], cat)
            if t:
                p = max((p for p in old.values() if strip_level(p["tinh_thanh"]["value"]) == strip_level(t["name"])), key=len, default=None) \
                    or next(p for p in old.values() if find(p["tinh_thanh"]["value"], cat) is t)
                h = "quan_huyen" in p and find(p["quan_huyen"]["value"], t["level2s"])
                x = h and "xa_phuong" in p and find(p["xa_phuong"]["value"], h["level3s"])
                best = p["xa_phuong"] if x else p["quan_huyen"] if h else p["tinh_thanh"]
                chain = [c for c in (x and "xa:" + x["level3_id"], h and "huyen:" + h["level2_id"], "tinh:" + t["level1_id"]) if c]
                for i, c in enumerate(chain + g.parents(chain[-1], "PART_OF")):
                    g.edge(eid, "LOCATED_IN", c, "T5", src(best), ev(best), derived=i > 0, module=gl, review_source=llm(best))
                located[eid] = chain[0]
                stats["article_located_old"] += 1
                continue
            stats["article_tinh_unmatched"] += 1
        if new:
            article_new[eid] = max(new.values(), key=len)
    stats["article_entities"] = len(by_ent)

    # ---- T0 co-occurrence: two entities whose approved images come from the same article (design CO_OCCURS_WITH);
    # pages naming many entities are lists, not one place's story
    co = collections.Counter()
    for url, members in page_entities().items():
        ids = sorted({m["entity_id"] for m in members if m["entity_id"] in ents})
        if 2 <= len(ids) <= CO_MAX:
            co.update((a, b) for i, a in enumerate(ids) for b in ids[i + 1:])
    for (a, b), c in co.items():
        g.edge(a, "CO_OCCURS_WITH", b, "T0", "csv approve=yes (cùng page_url)", f"{c} bài chung")
        g.edges[-1]["weight"] = c

    # ---- persons behind a tomb / temple (user 28/11: "lăng mộ con cháu vua Gia Long" found one tomb): a WORSHIPS /
    # COMMEMORATES value that is a known person once titles are dropped ("vua Minh Mạng"), and a work named
    # "<lăng|đền|...> <person>" ("Bửu thành lăng Minh Mạng"), also point to that person node (derived)
    persons = {k: nid for nid, x in g.nodes.items() if x["kind"] == "person"
               for k in [nf(x["label"]), *x.get("aliases", [])] if len(k.split()) >= 2}
    for e in [e for e in g.edges if e["predicate"] in ("WORSHIPS", "COMMEMORATES") and g.nodes[e["dst"]]["kind"] == "value"]:
        pid = persons.get(nf(TITLE.sub("", g.nodes[e["dst"]]["label"]).strip()))
        if pid:
            g.edge(e["src"], e["predicate"], pid, e["tier"], e["source"], e["evidence"], derived=True, module=e["module"],
                   review_source=e.get("review_source"))
            stats["person_from_value"] += 1
    if persons:
        works = re.compile(r"\b(lăng|lăng mộ|mộ|đền|đền thờ|miếu|tượng đài|tượng|nhà lưu niệm|khu lưu niệm|dinh|dinh thự|biệt thự|"
                           r"biệt điện|phủ|phủ thờ|phủ đệ|từ đường|nhà thờ họ)(?: (?:cổ|của))?(?: (?:vua|chúa|hoàng đế|cựu hoàng|quốc trưởng))? ("
                           + "|".join(sorted(map(re.escape, persons), key=len, reverse=True)) + r")\b")
        for eid, n in g.nodes.items():
            if n["kind"] != "entity":
                continue
            for kind, name in works.findall(nf(n["label"])):
                if kind in ("dinh", "dinh thự", "biệt thự", "biệt điện", "phủ", "phủ thờ", "phủ đệ", "từ đường", "nhà thờ họ"):
                    g.edge(eid, "RELATED_TO", persons[name], "T3", "tên công trình + người (Wikidata)", f"«{n['label']}»",
                           derived=True, module="name_rule")
                    g.edges[-1]["role"] = "nơi ở / nơi thờ"
                    continue
                pred = "WORSHIPS" if kind in ("đền", "đền thờ", "miếu") else "COMMEMORATES"
                g.edge(eid, pred, persons[name], "T3", "tên công trình + người (Wikidata)", f"«{n['label']}»", derived=True, module="name_rule")
                stats["person_from_name"] += 1

    # ---- T1 second admin era (from 01/07/2025); the old units and their edges stay as they are
    era = era2025.load()
    src, M = era2025.SOURCE, "era2025"
    for code, name in era.provinces.items():
        g.node("tinh2025:" + code, "tinh_moi", name, era="2025", old_same=era.province_old.get(code) and "tinh:" + era.province_old[code])
    for code, (name, pcode, lat, lon) in era.wards.items():
        g.edge(g.node("xa2025:" + code, "xa_moi", name, era="2025", lat=lat, lon=lon), "PART_OF", "tinh2025:" + pcode, "T1", src, name, module=M)
    for t in cat:
        g.edge("tinh:" + t["level1_id"], "MERGED_INTO", "tinh2025:" + era.province_new[t["level1_id"]], "T1", src, t["name"], module=M)
    for nid in [n for n, x in g.nodes.items() if x["kind"] == "xa"]:
        new = era.ward_new.get(nid.split(":", 1)[1], [])
        for code, _ in new:
            g.edge(nid, "MERGED_INTO" if len(new) == 1 else "SPLIT_INTO", "xa2025:" + code, "T1", src, g.nodes[nid]["label"], module=M)
        if not new:
            stats["era2025_xa_unmapped"] += 1
    names_new = collections.defaultdict(dict)  # new province code -> folded commune name (no type word) -> code
    for code, (name, pcode, _, _) in era.wards.items():
        names_new[pcode].setdefault(strip_level(name), code)
    prov_new = {strip_level(name): code for code, name in era.provinces.items()}
    for eid, p in article_new.items():
        pc = prov_new.get(strip_level(p["tinh_thanh"]["value"]))
        if not pc:
            stats["article_tinh_unmatched"] += 1
            continue
        xc = "xa_phuong" in p and names_new[pc].get(strip_level(p["xa_phuong"]["value"]))
        best = p["xa_phuong"] if xc else p["tinh_thanh"]
        evid = f"«{best['quote']}» {best['url']}"
        source = f"báo {best['domain']} (OPR {rank(best):.1f}, {best['published']}) + {llm(best)}"
        if xc:
            g.edge(eid, "LOCATED_IN", "xa2025:" + xc, "T5", source, evid, module="era2025", review_source=llm(best))
        g.edge(eid, "LOCATED_IN", "tinh2025:" + pc, "T5", source, evid, derived=bool(xc), module="era2025", review_source=llm(best))
        stats["article_located_new"] += 1
    for eid, low in located.items():
        old_tinh = next(u for u in [low] + g.parents(low, "PART_OF") if u.startswith("tinh:"))
        ev = f'{g.nodes[low]["label"]} → {era2025.SOURCE}'
        new = era.ward_new.get(low.split(":", 1)[1], []) if low.startswith("xa:") else []
        if len(new) == 1:  # a divided old commune does not say which new one: province only
            g.edge(eid, "LOCATED_IN", "xa2025:" + new[0][0], "T1", src, ev, derived=True, module=M)
            stats["era2025_entity_xa"] += 1
        g.edge(eid, "LOCATED_IN", "tinh2025:" + era.province_new[old_tinh.split(":", 1)[1]], "T1", src, ev, derived=True, module=M)
        stats["era2025_entity_tinh"] += 1

    # ---- coordinates and H3: Wikidata point first, else the centroid of the entity's old commune
    for eid, low in located.items():
        n = g.nodes[eid]
        c = era.old_coord.get(low.split(":", 1)[1]) if low.startswith("xa:") else None
        if "lat" not in n and c:
            n["lat"], n["lon"], n["coord_precision"], n["coord_source"] = c[0], c[1], "tam_xa", f"{src}: tâm {g.nodes[low]['label']}"
    for eid in [n for n, x in g.nodes.items() if x["kind"] == "entity" and "lat" in x]:
        n = g.nodes[eid]
        cell = h3.latlng_to_cell(n["lat"], n["lon"], H3_RES)
        n["h3_r7"], n["h3_r9"] = cell, h3.latlng_to_cell(n["lat"], n["lon"], 9)
        cid = g.node("h3:" + cell, "h3_cell", cell, res=H3_RES, ring1=sorted(set(h3.grid_disk(cell, 1)) - {cell}))
        tier = "T1" if n["coord_precision"] == "tam_xa" else "T3"
        g.edge(eid, "CO_LOCATED_IN", cid, tier, n["coord_source"], f'{n["lat"]:.5f},{n["lon"]:.5f} ({n["coord_precision"]})', module="h3")
        stats["h3_" + n["coord_precision"]] += 1

    # ---- flatten: types, values, church, orgs
    for e in [e for e in g.edges if g.nodes[e["src"]]["kind"] == "entity" and not e["derived"]]:
        kind = g.nodes[e["dst"]]["kind"]
        tree = {"type": "SUBCLASS_OF", "value": "SUBCLASS_OF", "org": "SUBSIDIARY_OF"}.get(kind)
        if not tree:
            continue
        for anc in g.parents(e["dst"], tree):
            if g.nodes[anc]["kind"] == kind or (kind == "type" and g.nodes[anc]["kind"] == "nhom"):
                g.edge(e["src"], e["predicate"], anc, e["tier"], e["source"], e["evidence"], derived=True, module=e["module"],
                       reviewed=e["reviewed"], review_source=e.get("review_source"))

    for n in g.nodes.values():
        if n["kind"] == "entity":
            stats["entities"] += 1
    return g.nodes, g.edges, dict(stats)


def validate(nodes: dict, edges: list) -> list[str]:
    errors = []
    direct = collections.Counter()
    for e in edges:
        s, o = nodes.get(e["src"]), nodes.get(e["dst"])
        if not s or not o:
            errors.append(f"edge to a missing node: {e['src']} -{e['predicate']}-> {e['dst']}")
            continue
        if (e["predicate"], s["kind"], o["kind"]) not in ALLOWED:
            errors.append(f"edge not allowed: {e['predicate']} {s['kind']}->{o['kind']} ({e['src']} -> {e['dst']})")
        if not e.get("tier") or not e.get("source") or not e.get("evidence"):
            errors.append(f"edge without tier/source/evidence: {e['src']} -{e['predicate']}-> {e['dst']}")
        if not e["derived"] and s["kind"] == "entity" and (e["predicate"], o["kind"]) == ("INSTANCE_OF", "type") or (
                not e["derived"] and s["kind"] == "entity" and e["predicate"] == "LOCATED_IN"):
            direct[(e["src"], e["predicate"])] += 1
    for eid, n in nodes.items():
        if n["kind"] == "entity" and direct[(eid, "INSTANCE_OF")] != 1:
            errors.append(f"entity without exactly one type: {eid}")
    errors += [f"entity with {c} direct addresses: {k[0]}" for k, c in direct.items() if k[1] == "LOCATED_IN" and c > 1]
    parent = collections.defaultdict(set)
    for e in edges:
        if (e["predicate"], nodes.get(e["src"], {}).get("kind")) in TREES:
            parent[e["src"]].add(e["dst"])
    for nid, ps in parent.items():
        if len(ps) > 1 and nodes[nid]["kind"] not in ("value", "org", "type"):
            errors.append(f"tree node with {len(ps)} parents: {nid}")
        seen, cur = {nid}, next(iter(ps))
        while cur in parent:
            if cur in seen:
                errors.append(f"cycle through {nid}")
                break
            seen.add(cur)
            cur = next(iter(parent[cur]))
    return errors


def write(nodes: dict, edges: list, stats: dict, force: bool = False) -> dict:
    errors = validate(nodes, edges)
    if errors:
        raise SystemExit("graph2 check failed, nothing written:\n  " + "\n  ".join(errors[:30]) + (f"\n  … {len(errors)} errors" if len(errors) > 30 else ""))
    old = OUT / "stats.json"
    if old.exists() and not force:
        prev = json.loads(old.read_text(encoding="utf-8")).get("n_edges", 0)
        if prev and len(edges) < 0.9 * prev:
            raise SystemExit(f"graph2: edges dropped {prev} -> {len(edges)} (>10%); kept the previous graph (use --force)")
    tmp = OUT.with_name("graph2.tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with open(tmp / "nodes.jsonl", "w", encoding="utf-8") as fh:
        for n in nodes.values():
            fh.write(json.dumps(n, ensure_ascii=False) + "\n")
    with open(tmp / "edges.jsonl", "w", encoding="utf-8") as fh:
        for e in edges:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    summary = {"n_nodes": len(nodes), "n_edges": len(edges), "rule": RULE, **stats,
               "nodes": dict(collections.Counter(n["kind"] for n in nodes.values())),
               "edges": {f"{p}{' (derived)' if d else ''}": c for (p, d), c in sorted(collections.Counter((e["predicate"], e["derived"]) for e in edges).items())},
               "tiers": dict(collections.Counter(e["tier"] for e in edges if not e["derived"])),
               "unreviewed_direct": sum(1 for e in edges if not e["derived"] and not e["reviewed"])}
    (tmp / "stats.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    if OUT.exists():
        prev = OUT.with_name("graph2.prev")
        shutil.rmtree(prev, ignore_errors=True)
        OUT.rename(prev)
    tmp.rename(OUT)
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--force", action="store_true", help="write even when the edge count drops by more than 10%")
    args = ap.parse_args()
    nodes, edges, stats = build()
    print(json.dumps(write(nodes, edges, stats, args.force), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
