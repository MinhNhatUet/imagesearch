"""Standard catalogs matched before newspapers (docs/graph-pa1-thiet-ke-chuan-20261127.md 13.3 step 1).

Each catalog is a vi.wikipedia list page built from the legal list (heritage decisions, airport classes, ...).
Its table rows are matched to entities of the right leaf by name (generic type words dropped) and, when the row
names a province, by province (old or new era). Output db/attributes/catalog_attrs.jsonl in the shape of
article_attrs.jsonl (key/value/quote/url), read by graph2.build as tier T1 ahead of the newspapers.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.external.catalogs
"""
from __future__ import annotations

import collections
import json
import re

import lxml.html

from .. import config
from ..graph2.build import nf, strip_level, word_in
from . import knowledge

D = config.DATA
OUT = D / "attributes/catalog_attrs.jsonl"
MAX_HITS = 12
WIKI = "https://vi.wikipedia.org/wiki/"

# page, leaf regex (and groups) of the entities it may describe, name column, place column, {column: key}, fixed values.
# Several entities per row are fine: they are parts of one site ("Đường băng Đà Nẵng", "Tam quan chùa Bút Tháp").
CATALOGS = {
    "di_tich_qg_dac_biet": dict(page="Di tích quốc gia đặc biệt (Việt Nam)", leaf=r".", groups="ABH", name="Di tích", place="Địa điểm",
                                cols={"Hạng mục": "loai_di_tich"}, fixed={"cap_di_tich": "Di tích quốc gia đặc biệt"}),
    "san_bay": dict(page="Danh sách sân bay tại Việt Nam", leaf=r"(?i)sân bay", name=r"Sân bay|Tên sân bay", place=r"Tỉnh",
                    cols={"MãICAO/IATA": "ma_san_bay", "Cấp sân bay": "loai_san_bay", "Tình trạnghoạt động": "trang_thai"}),
    "san_golf": dict(page="Danh sách sân golf tại Việt Nam", leaf=r"(?i)golf", name="Tên sân golf", place="Tọa lạc",
                     cols={"Số lỗ": "so_lo_golf", "Diện tích": "quy_mo", "Tình trạng": "trang_thai"}),
    "san_van_dong": dict(page="Danh sách sân vận động tại Việt Nam", leaf=r"(?i)^sân vận động", name="Sân vận động", place="Địa điểm",
                         cols={"Sức chứa": "suc_chua", "Khánh thành": "nam_khanh_thanh", "Đội bóng": "doi_chu_nha", "Trạng thái": "trang_thai"},
                         unique=True),
    "cao_toc": dict(page="Hệ thống đường cao tốc Việt Nam", leaf=r"(?i)cao tốc", name=r"Các đoạn tuyến|Tuyến cao tốc", place=None,
                    cols={"Ký hiệu": "ma_tuyen", "Chiều dài dự kiến (km)": "chieu_dai", "Quy mô (làn xe)": "so_lan", "Trạng thái": "trang_thai"},
                    unique=True),
}
GENERIC = re.compile(r"^(?:(?:khu|quần thể|cụm|hệ thống|địa điểm|di tích|di chỉ|lịch sử|kiến trúc|nghệ thuật|khảo cổ|danh lam|thắng cảnh|"
                     r"và|quốc gia|đặc biệt|cảng hàng không|sân bay|quốc tế|sân golf|golf|sân vận động|svđ|đường cao tốc|cao tốc|"
                     r"đoạn|tuyến|câu lạc bộ|club|country|resort)\s+)+")


def clean(cell) -> str:
    for bad in cell.xpath('.//sup|.//style|.//*[contains(@class,"geo")]|.//*[contains(@class,"plainlinks")]'):
        bad.drop_tree()
    for br in cell.xpath(".//br"):
        br.tail = " " + (br.tail or "")
    return " ".join(cell.text_content().replace("﻿", " ").split())


def rows(table) -> list[dict]:
    """Table rows as {header: text}, rowspan / colspan expanded."""
    grid, carry = [], {}
    for tr in table.xpath(".//tr"):
        cells, col, out = tr.xpath("./th|./td"), 0, []
        for cell in cells:
            while col in carry:
                out.append(carry[col][1])
                carry[col][0] -= 1
                if not carry[col][0]:
                    del carry[col]
                col += 1
            text, span = clean(cell), int(cell.get("colspan", 1) or 1)
            for _ in range(span):
                if int(cell.get("rowspan", 1) or 1) > 1:
                    carry[col] = [int(cell.get("rowspan")) - 1, text]
                out.append(text)
                col += 1
        while col in carry:
            out.append(carry[col][1])
            carry[col][0] -= 1
            if not carry[col][0]:
                del carry[col]
            col += 1
        grid.append(out)
    head = grid[0] if grid else []
    return [dict(zip(head, r)) for r in grid[1:] if len(r) >= len(head) - 1 and r != head]


def core(name: str) -> str:
    s = re.sub(r"\([^)]*\)", " ", nf(name))
    s = re.sub(r"\s*[–—-]\s*", " ", s)
    return GENERIC.sub("", " ".join(s.split())).strip()


def load_entities():
    ents, prov = {}, collections.defaultdict(set)
    labels = {}
    for l in open(D / "graph2/nodes.jsonl", encoding="utf-8"):
        n = json.loads(l)
        if n["kind"] == "entity":
            ents[n["id"]] = n
        elif n["kind"] in ("tinh", "tinh_moi"):
            labels[n["id"]] = strip_level(n["label"])
    for l in open(D / "graph2/edges.jsonl", encoding="utf-8"):
        e = json.loads(l)
        if e["predicate"] == "LOCATED_IN" and e["dst"] in labels and e["src"] in ents:
            prov[e["src"]].add(labels[e["dst"]])
    return ents, prov, set(labels.values())


def provinces_in(text: str, names: set[str]) -> set[str]:
    t = nf(text)
    return {p for p in names if word_in(p, t)}


def match(name: str, place: str, spec: dict, ents, prov, names) -> list[str]:
    c = core(name)
    if len(c.split()) < 2:  # one word ("Hòa", "Lam") matches too much
        return []
    want = provinces_in(place, names) if place else set()
    hits = []
    for eid, n in ents.items():
        if not re.search(spec["leaf"], n["leaf"]) or n["group"] not in spec.get("groups", n["group"]):
            continue
        texts = [n["label"], *n.get("aliases", [])]
        if any(word_in(c, core(t)) for t in texts):
            if not want or want & (prov[eid] or provinces_in(n["label"], names)):  # no address: the province in the name
                hits.append(eid)
    return hits


def run() -> dict:
    ents, prov, names = load_entities()
    out, stats = [], collections.Counter()
    for cat, spec in CATALOGS.items():
        data = knowledge._cached({"action": "parse", "page": spec["page"], "prop": "text|revid", "redirects": 1,
                                  "disablelimitreport": 1}, knowledge.WP_API)["parse"]
        doc = lxml.html.fromstring(data["text"]["*"])
        url = WIKI + spec["page"].replace(" ", "_")
        heading = ""
        for el in doc.xpath('//h2|//h3|//table[contains(@class,"wikitable")]'):
            if el.tag != "table":
                heading = el.text_content().strip()
                continue
            if heading.startswith("Các di tích đang"):  # not ranked yet
                continue
            for r in rows(el):
                name_col = next((k for k in r if re.match(spec["name"], k)), None)
                if not name_col or not r[name_col]:
                    continue
                stats[cat + "_rows"] += 1
                place = next((v for k, v in r.items() if spec["place"] and re.match(spec["place"], k)), "")
                place = place or " ".join(re.findall(r"\(([^)]*)\)", r[name_col]))  # "Vành đai 3 (Hà Nội)"
                vals = dict(spec.get("fixed", {}))
                for col, key in spec["cols"].items():
                    v = next((v for k, v in r.items() if k.replace(" ", "") == col.replace(" ", "")), "")
                    if v and v not in ("—", "-", "?"):
                        vals[key] = "cấp " + v if key == "loai_san_bay" else v
                year = re.search(r"\((\d{4})\)", heading if cat == "di_tich_qg_dac_biet" else r[name_col])
                if year:
                    vals["nam_cong_nhan" if cat == "di_tich_qg_dac_biet" else "nam_xay_dung"] = year.group(1)
                hits = match(r[name_col], place, spec, ents, prov, names)
                route = r.get("Tuyến cao tốc", "")
                if not hits and route and route != r[name_col]:  # expressway: segment, else route (its code only)
                    hits = match(route, place, spec, ents, prov, names)
                    vals = {k: v for k, v in vals.items() if k == "ma_tuyen"}
                if len(hits) > MAX_HITS:  # a name that common is not one site
                    stats[cat + "_too_many"] += 1
                    continue
                stats[cat + "_matched"] += bool(hits)
                quote = " | ".join(f"{k}: {v}" for k, v in r.items() if v)[:400]
                for eid in hits:
                    # "Di tích lịch sử, khảo cổ" is two heritage types
                    pairs = [(k, x) for k, v in vals.items() for x in
                             (["Di tích " + re.sub(r"^di tích\s+", "", t.strip(), flags=re.I) for t in v.split(",")] if k == "loai_di_tich" else [v])]
                    for k, v in pairs:
                        out.append({"entity_id": eid, "key": k, "value": v, "checked": True, "catalog": cat,
                                    "source": f"danh mục {cat} (vi.wikipedia rev {data['revid']})", "quote": quote, "url": url,
                                    "domain": "vi.wikipedia.org", "published": None, "model": "catalog", "row_name": r[name_col]})
    OUT.write_text("".join(json.dumps(v, ensure_ascii=False) + "\n" for v in out), encoding="utf-8")
    stats["values"], stats["entities"] = len(out), len({v["entity_id"] for v in out})
    return dict(stats)


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=1))
