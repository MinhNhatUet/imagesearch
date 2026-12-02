"""Part 2 of admin_tree.py (split under 300 lines, 30/11); import from admin_tree, not from here."""
from __future__ import annotations

from .. import config
from ..search.entities import fold
import collections
import json
import re
from .admin_tree_p1 import _COMMUNE_RE, _DISTRICT_RE, load, resolve, split, street_of


def link_addresses(nodes: dict, edges: list[dict], node, province_of_name) -> dict:
    """Street address -> its phường / xã (user, 2026-11-25: the chain starts from the address).
    The ward and district are read from the address text and looked up in the entity's province;
    the entity's own edge to that ward becomes a shortcut (via the address)."""
    units = load(province_of_name)
    by_id = {u["id"]: u for u in units}
    prov_of = collections.defaultdict(set)
    for e in edges:
        if e["predicate"] == "LOCATED_IN" and e["src"].startswith("entity:"):
            if e["dst"].startswith("place:") and (e["evidence_source"] != "article" or e.get("confident")):
                prov_of[e["src"]].add(nodes[e["dst"]]["label"])
            elif e["dst"] in by_id:
                prov_of[e["src"]].add(by_id[e["dst"]]["province"])
    served_units = collections.defaultdict(set)
    for e in edges:
        if e["predicate"] == "LOCATED_IN" and e["dst"] in by_id and (e["evidence_source"] != "article" or e.get("confident")):
            served_units[e["src"]].add(e["dst"])
    stats, linked, add = collections.Counter(), set(), []
    drop: set[int] = set()

    def distrust(e):
        """An article address that cannot be placed in the entity's own province is not served
        ("Nhà máy Xi măng Tân Quang (Tuyên Quang)" got the company's head office, 235 Nguyễn Trãi,
        Khương Đình, Hà Nội; user, 2026-11-25). Addresses from the entity name or a person stay."""
        if e["evidence_source"] == "article":
            e["confident"] = False
            stats["address_distrusted"] += 1
    have = {(e["src"], e["dst"]) for e in edges if e["predicate"] == "LOCATED_IN"}
    # One node per address: "số 02 đường Tôn Đức Thắng" and "2 Tôn Đức Thắng" (house number and street).
    canon = {}
    for e in edges:
        if e["predicate"] == "ADDRESS" and e["src"].startswith("entity:"):
            m = re.match(r"(?:so\s+)?0*(\d+[a-z]?(?:/\d+)?)\s+(?:duong\s+|pho\s+)?([a-z ]+?)\s*(?:,|$|\s+(?:phuong|quan|p|q)\b)",
                         fold(nodes[e["dst"]]["label"]))
            key = f"{m.group(1)} {m.group(2).strip()}" if m else e["dst"]
            e["dst"] = canon.setdefault((key, frozenset(prov_of.get(e["src"], ()))), e["dst"])
    seen_addr = set()
    edges[:] = [e for e in edges if e["predicate"] != "ADDRESS" or
                ((e["src"], e["dst"]) not in seen_addr and not seen_addr.add((e["src"], e["dst"])))]
    for e in [e for e in edges if e["predicate"] == "ADDRESS" and e["src"].startswith("entity:")]:
        provs = prov_of.get(e["src"], set())
        text = nodes[e["dst"]]["label"]
        c = _COMMUNE_RE.search(text)
        d = _DISTRICT_RE.search(text)
        if len(provs) != 1:
            stats["address_unresolved"] += 1
            distrust(e)
            continue
        prov = next(iter(provs))
        dtext, ctext = (d.group(1) if d else ""), (c.group(1) if c else "")
        if not (c or d):  # "Số 1 Tràng Tiền, Hoàn Kiếm, Hà Nội": comma parts that are unit names
            parts = [x.strip() for x in re.split(r"[,–-]", text)[1:]]
            dtext = next((x for x in parts if resolve(units, prov, x, "")[0]), "")
            ctext = next((x for x in parts if resolve(units, prov, dtext, x)[1]), "")
        did, cid = resolve(units, prov, dtext, ctext)
        uid = cid or did
        if not uid:
            stats["address_unresolved"] += 1
            distrust(e)
            continue
        u = by_id[uid]
        # An address that puts the entity in another district than its trusted units is someone
        # else's (an article about Phát Diệm quoting a Tràng An hotel): left out.
        known = {by_id[x]["district"] for x in served_units.get(e["src"], ())}
        if known and u["district"] not in known:
            stats["address_conflict"] += 1
            e["confident"], e["conflict"] = False, True  # never served, whatever the kind's trust
            continue
        node(uid, "admin", u["label"])
        nodes[uid].update(level="commune" if cid else "district", province=u["province"])
        # "Quận 7", "Q.7", "phường Tân Phong": the text is the unit itself (user, 2026-11-25), not an address;
        # the entity goes straight to the unit and no address node is made.
        first = text.split(",")[0].strip()
        if street_of(text) is None and not re.match(r"^(?:số\s*)?\d+[a-zA-Z]?(?:[/-]\d+)*\s+\D", first, re.I) \
                and (_ADDRESS_WORDS.search(first) or resolve(units, prov, first, "")[0] or resolve(units, prov, "", first)[1]):
            if (e["src"], uid) not in have:
                add.append({"src": e["src"], "predicate": "LOCATED_IN", "dst": uid, "tenant_id": config.DEFAULT_TENANT,
                            "evidence_source": e["evidence_source"], "evidence_text": text,
                            **({"confident": e.get("confident", False)} if e["evidence_source"] == "article" else {})})
                have.add((e["src"], uid))
            drop.add(id(e))
            stats["address_is_unit"] += 1
            continue
        nodes[e["dst"]]["kind"] = "address"
        if e["dst"] not in linked:
            target, street = uid, street_of(text)
            if street:  # address -> đường -> xã (an entity still keeps its own edge to the xã: it may lie in two)
                sid = "street:" + fold(street) + "|" + uid
                node(sid, "street", "Đường " + street)
                nodes[sid].update(level="street", province=u["province"])
                if sid not in linked:
                    add.append({"src": sid, "predicate": "PART_OF", "dst": uid, "tenant_id": config.DEFAULT_TENANT,
                                "evidence_source": "address_text", "evidence_text": text})
                    linked.add(sid)
                target = sid
            add.append({"src": e["dst"], "predicate": "PART_OF", "dst": target, "tenant_id": config.DEFAULT_TENANT,
                        "evidence_source": "address_text", "evidence_text": text})
            linked.add(e["dst"])
        if (e["src"], uid) not in have:  # search reads entity -> unit; as trusted as the address edge
            add.append({"src": e["src"], "predicate": "LOCATED_IN", "dst": uid, "tenant_id": config.DEFAULT_TENANT,
                        "evidence_source": e["evidence_source"], "evidence_text": text,
                        **({"confident": e.get("confident", False)} if e["evidence_source"] == "article" else {})})
            have.add((e["src"], uid))
        stats["address_linked"] += 1
    edges[:] = [e for e in edges if id(e) not in drop]
    edges.extend(add)
    touched = {e["src"] for e in edges} | {e["dst"] for e in edges}
    for nid in [n for n, v in nodes.items() if v["kind"] == "text" and n not in touched]:
        del nodes[nid]  # the "Quận 7" text node nothing points to any more
    return dict(stats)


_ADDRESS_WORDS = re.compile(r"\b(quận|huyện|thị xã|thị trấn|thành phố|tp\.?|xã|phường|đường|phố|đại lộ|ngõ|ngách|khu phố|ấp|thôn|làng|xóm|"
                            r"km\s*\d+|q\.?\s*\d+|p\.?\s*\d+|số\s*\d+|\d+[a-z]?/\d+)\b", re.I)


_FEATURE = re.compile(r"\d+\s*(m|km|ha|tầng|vòm|tấn|mw|kw|năm|tuổi|m2|m²)\b|^(cao|dài|rộng|nơi|đi|gồm|có|dùng|sản xuất|xây|cổ|lớn|nhỏ|mặt|khối|phức|nhà|khu|bãi|tòa|tượng|đền|chùa)\b", re.I)


_UNIT_TYPED = re.compile(r"^(?:quận|huyện|thị xã|thị trấn|thành phố|tp\.?|xã|phường|tỉnh|q\.|p\.)\s*[\wÀ-ỹ]", re.I)


def is_unit_name(text: str, provinces: set[str], cores: dict[str, set[str]]) -> bool:
    """A "tên khác" that is really an administrative unit ("phường Hưng Thạnh", "Mũi Né" as a commune):
    it starts with a unit word (<= 5 words), or is a unit name of the entity's own province."""
    text = text.strip()
    if len(text.split()) > 5 or re.search(r"\b(là|nằm|được|của|với)\b", text):
        return False
    if re.match(r"^(?:xã|xa)\s+hội\b", text, re.I):  # "xã hội" (social) is not "xã" (commune)
        return False
    if _UNIT_TYPED.match(text):
        return True
    core = split(text)[1]
    return core in cores and bool(provinces & cores[core]) and text[:1].isupper() and len(core.split()) >= 2


def unit_cores(province_of_name) -> dict[str, set[str]]:
    """Folded unit name (district / commune, without its type word) -> provinces that have one."""
    out = collections.defaultdict(set)
    for u in load(province_of_name):
        out[u["core"]].add(u["province"])
    return out


_COUNTRIES = {"viet nam", "trung quoc", "tay ban nha", "bi", "phap", "my", "nhat ban", "han quoc", "paris", "lao", "campuchia",
              "thai lan", "singapore", "malaysia", "duc", "anh", "nga", "y", "an do", "uc", "canada", "san francisco", "monaco"}


def known_streets() -> set[str]:
    """Folded street names found in the addresses of the source articles and in the user's answers
    ("Hàm Nghi", "Nguyễn Huy Tưởng" in brackets are streets, not other names)."""
    out: set[str] = set()
    facts = config.DATA / "external" / "articles" / "facts.jsonl"
    if facts.exists():
        for line in facts.open(encoding="utf-8"):
            f = json.loads(line)
            if f["predicate"] == "ADDRESS":
                st = street_of(f["value"])
                if st:
                    out.add(fold(st))
    mine = config.DATA / "attributes" / "manual" / "address_answers.json"
    if mine.exists():
        for text in json.loads(mine.read_text(encoding="utf-8")).values():
            st = street_of(text)
            if st:
                out.add(fold(st))
    return out


def classify_note(part: str, province: str | None, cores: dict[str, set[str]], streets: frozenset = frozenset()) -> str:
    """What a bracketed bit of an entity name is (user, 2026-11-25: "(giày)" is what a factory makes,
    "(Thái Lão, Hưng Nguyên)" an address, "(cao 72m)" a feature, none of them another name):
    "address" | "feature" | "alias"."""
    part = part.strip()
    core = split(part)[1]
    if re.search(r"\bxã hội\b", part, re.I):
        return "feature"
    if _ADDRESS_WORDS.search(part) or fold(part) in streets or re.match(r"^\d+[a-zA-Z]?(?:[/-]\d+[a-zA-Z]?)*\s+\D", part):
        return "address"
    if core in cores and part[:1].isupper() and (province is None or province in cores[core]) \
            and (len(core.split()) >= 2 or province is not None):
        return "address"
    # A place name inside a bracket is a location, not another name (user, 2026-11-25: "quá nhiều tên quận
    # huyện xã phường"): a unit name of any province, or a country / foreign city.
    if core in cores and part[:1].isupper() and not part.isupper() and not re.search(r"\d", part):
        return "address"
    if fold(part) in _COUNTRIES:
        return "skip"  # a country is no address and no other name: "ở Việt Nam" must not match every such entity
    if _FEATURE.search(part) or part[:1].islower() or len(part.split()) > 4:
        return "feature"
    return "alias"


def ensure_chain(nodes: dict, edges: list[dict], node, province_of_name) -> int:
    """PART_OF chain (xã -> huyện -> tỉnh) for every official unit that has none yet: units reached only
    through an address ("xã Bạch Đằng" in a street address) were left without a parent."""
    by_id = {u["id"]: u for u in load(province_of_name)}
    has_parent = {e["src"] for e in edges if e["predicate"] == "PART_OF" and e["src"].startswith("admin:")}
    added, todo = 0, [n for n in list(nodes) if n in by_id and n not in has_parent]
    while todo:
        uid = todo.pop()
        if uid in has_parent:
            continue
        u = by_id[uid]
        if u["parent"].startswith("admin:"):
            p = by_id[u["parent"]]
            node(p["id"], "admin", p["label"])
            nodes[p["id"]].update(level="district", province=p["province"])
            todo.append(p["id"])
        edges.append({"src": uid, "predicate": "PART_OF", "dst": u["parent"], "tenant_id": config.DEFAULT_TENANT,
                      "evidence_source": "admin_list", "evidence_text": "Danh mục đơn vị hành chính (dvhcvn, 01/03/2025)"})
        has_parent.add(uid)
        added += 1
    return added


def link_regions(nodes: dict, edges: list[dict], node) -> int:
    """tỉnh -PART_OF-> vùng -PART_OF-> miền (gazetteer.ZONES)."""
    from . import gazetteer
    added = 0

    def part_of(src, dst, text):
        nonlocal added
        edges.append({"src": src, "predicate": "PART_OF", "dst": dst, "tenant_id": config.DEFAULT_TENANT,
                      "evidence_source": "gazetteer:region", "evidence_text": text})
        added += 1
    for zone, (region, provinces) in gazetteer.ZONES.items():
        zid, rid = node("region:" + fold(zone), "region", zone), node("region:" + fold(region), "region", region)
        nodes[zid]["level"], nodes[rid]["level"] = "zone", "region"
        part_of(zid, rid, f"{zone} thuộc {region}")
        for p in provinces:
            pid = "place:" + fold(p)
            if pid in nodes:
                part_of(pid, zid, f"{p} thuộc vùng {zone}")
    return added
