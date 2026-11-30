"""Administrative tree: commune -> district -> province (user, 2026-11-25: "nối node từ thôn, làng rồi
xã rồi quận huyện rồi lên tỉnh thành phố").

Before this, a district / commune was a node named only by its text ("admin:xa tan phu"), so the
many "xã Tân Phú" of different provinces were one node, and nothing linked a commune to its district
or province. Here each such node is matched to the official list of units (db/external/admin_units/
dvhcvn.json: 63 provinces, 696 districts, 10,047 communes, the units before the 2025 merger, which
is what the data uses) and replaced by a node per unit ("admin:00001") with PART_OF edges up to the
province node ("place:ha noi"). A match must be unique once the entity's province and the other
units named for the same entity are taken into account; otherwise the old node stays as it was.

The entity -> province edge stays as well: search uses it directly, and the chain is how a person
(and same-district / same-commune queries) reads where a place is.
"""
from __future__ import annotations

import collections
import json
import re

from .. import config
from ..search.entities import fold

SOURCE = config.DATA / "external" / "admin_units" / "dvhcvn.json"
TYPES = (("thi xa", "thi xa"), ("thi tran", "thi tran"), ("thanh pho", "thanh pho"), ("tp", "thanh pho"),
         ("huyen", "huyen"), ("quan", "quan"), ("q", "quan"), ("phuong", "phuong"), ("p", "phuong"), ("xa", "xa"))
DISTRICT_TYPES = {"huyen", "quan", "thi xa", "thanh pho"}


def split(label: str) -> tuple[str, str]:
    """"huyện Gia Lâm" -> ("huyen", "gia lam"); "Phường 05" -> ("phuong", "5")."""
    w = fold(label).replace(".", " ").split()
    for lead, typ in TYPES:
        n = len(lead.split())
        if w[:n] == lead.split():
            core = [x.lstrip("0") or "0" if x.isdigit() else x for x in w[n:]]
            return typ, " ".join(core)
    return "", " ".join(w)


def load(province_of_name) -> list[dict]:
    """Units with code, label, type, core, parent node id and province label."""
    if not SOURCE.exists():
        return []
    out = []
    for p in json.loads(SOURCE.read_text(encoding="utf-8"))["data"]:
        prov = province_of_name(re.sub(r"^(Tỉnh|Thành phố)\s+", "", p["name"]))
        if not prov:
            continue
        pnode = "place:" + fold(prov)
        for d in p["level2s"]:
            dt, dc = split(d["name"])
            did = "admin:" + d["level2_id"]
            out.append({"id": did, "label": d["name"], "type": dt, "core": dc, "parent": pnode, "province": prov, "district": did,
                        "unit_type": d["type"], "province_name": p["name"], "province_type": p["type"]})
            for c in d["level3s"]:
                ct, cc = split(c["name"])
                out.append({"id": "admin:" + c["level3_id"], "label": c["name"], "type": ct, "core": cc,
                            "parent": did, "province": prov, "district": did,
                            "unit_type": c["type"], "province_name": p["name"], "province_type": p["type"]})
    return out


ANSWERS = config.DATA / "attributes" / "manual" / "admin_answers.json"
# Districts renamed before the list's date (01/03/2025) that people still write the old way.
RENAMED = {("Thừa Thiên Huế", "hue"): ("thuan hoa", "phu xuan")}


def resolve(units: list[dict], province: str, district: str, commune: str) -> tuple[str | None, str | None]:
    """(district id, commune id) for a person's answer. The unit type is ignored ("Huyện Phong Điền"
    is a thị xã by 2025); a commune missing from the named district (merged or moved since) is looked
    up in the whole province when its name is not a number and is unique there."""
    in_prov = [u for u in units if u["province"] == province]
    dists = []
    if district and fold(district) not in ("ko", ""):
        core = split(district)[1]
        cores = RENAMED.get((province, core), (core,))
        dists = [u for u in in_prov if u["id"] == u["district"] and u["core"] in cores]
    comm = None
    if commune and fold(commune) not in ("ko", ""):
        core = split(commune)[1]
        cands = [u for u in in_prov if u["id"] != u["district"] and u["core"] == core]
        inside = [u for u in cands if u["district"] in {d["id"] for d in dists}]
        pick = inside if dists else cands
        if not pick and not core.isdigit():
            pick = cands
        if len(pick) == 1:
            comm = pick[0]
    if comm:
        return comm["district"], comm["id"]
    return (dists[0]["id"] if len(dists) == 1 else None), None


def link(nodes: dict, edges: list[dict], node, province_of_name) -> dict:
    """Rewrite entity -> text-admin edges to official units and add the PART_OF chain."""
    units = load(province_of_name)
    if not units:
        return {"skipped": "no admin list"}
    by_core = collections.defaultdict(list)
    for u in units:
        by_core[u["core"]].append(u)
    unit_by_id = {u["id"]: u for u in units}
    provinces = collections.defaultdict(set)
    for e in edges:
        if e["predicate"] == "LOCATED_IN" and e["src"].startswith("entity:") and e["dst"].startswith("place:") and \
                (e["evidence_source"] != "article" or e.get("confident")):
            provinces[e["src"]].add(nodes[e["dst"]]["label"])
    admin_edges = collections.defaultdict(list)
    for e in edges:
        if e["predicate"] == "LOCATED_IN" and e["src"].startswith("entity:") and e["dst"].startswith("admin:"):
            admin_edges[e["src"]].append(e)

    def candidates(label: str, provs: set[str]) -> list[dict]:
        typ, core = split(label)
        cands = [u for u in by_core.get(core, []) if not typ or u["type"] == typ or
                 (typ == "thanh pho" and u["type"] in DISTRICT_TYPES)]
        return [u for u in cands if u["province"] in provs] if provs else cands

    stats, used = collections.Counter(), set()
    for ent, es in admin_edges.items():
        provs = provinces.get(ent, set())
        cands = {id(e): candidates(nodes[e["dst"]]["label"], provs) for e in es}
        # Districts that are certain for this entity narrow its communes ("xã Tân Phú, huyện Đồng Phú").
        districts = {c[0]["district"] for c in cands.values() if len(c) == 1}
        for e in es:
            c = cands[id(e)]
            if len(c) > 1 and districts:
                c = [u for u in c if u["district"] in districts] or c
            if len(c) > 1 and not provs:  # one province among the candidates is not enough to pick
                c = c if len({u["province"] for u in c}) == 1 and len(c) == 1 else c
            if len(c) != 1:
                stats["unresolved"] += 1
                continue
            u = c[0]
            node(u["id"], "admin", u["label"])
            nodes[u["id"]].update(level="district" if u["type"] in DISTRICT_TYPES else "commune",
                                  province=u["province"], source_label=nodes[e["dst"]]["label"])
            e["dst"] = u["id"]
            used.add(u["id"])
            stats["resolved"] += 1
    # Answers a person filled in (can_dien_xa ... csv, 2026-11-25): the smallest unit they named.
    if ANSWERS.exists():
        for eid, a in json.loads(ANSWERS.read_text(encoding="utf-8")).items():
            # "units": several xã / huyện ("Phường Nghi Thu / Phường Thu Thủy"): an entity may lie in more than one
            uids = a.get("units") or [a.get("commune") or a.get("district")]
            enode = "entity:" + eid
            for uid in uids:
                if uid in unit_by_id and enode in nodes:
                    u = unit_by_id[uid]
                    node(uid, "admin", u["label"])
                    nodes[uid].update(level="district" if uid == u["district"] else "commune", province=u["province"])
                    edges.append({"src": enode, "predicate": "LOCATED_IN", "dst": uid, "tenant_id": config.DEFAULT_TENANT,
                                  "evidence_source": "user", "evidence_text": a.get("text", "")})
                    used.add(uid)
                    stats["from_user"] += 1
    # Units named in the entity's own name ("Đền Phù Đổng - Gia Lâm, Hà Nội", "Chùa X (xã Y)"), looked
    # up only among the units of the entity's known province: a district by its name (2+ words, or
    # "quận 3"), a commune only after its type word, since commune names repeat a lot.
    placed = {e["src"] for e in edges if e["predicate"] == "LOCATED_IN" and e["dst"] in unit_by_id
              and (e["evidence_source"] != "article" or e.get("confident"))}  # unjudged ones do not count
    in_prov = collections.defaultdict(lambda: collections.defaultdict(list))
    for u in units:
        in_prov[u["province"]][u["core"]].append(u)
    for nid, n in list(nodes.items()):
        provs = provinces.get(nid, set())
        if not nid.startswith("entity:") or nid in placed or len(provs) != 1:
            continue
        table = in_prov[next(iter(provs))]
        name = " " + fold(n["label"]).replace(".", " ").replace("-", " ") + " "
        hits = []
        for core, us in table.items():
            if f" {core} " not in name or any(f" {st} {core} " in name for st in ("duong", "pho", "dai lo", "ql", "quoc lo")):
                continue  # "đường Hạ Long" is a street, not the city
            for u in us:
                typed = any(f" {lead} {core} " in name for lead, typ in TYPES if typ == u["type"])
                if u["type"] in DISTRICT_TYPES and (len(core.split()) >= 2 or typed) or typed:
                    hits.append(u)
        if not hits:
            continue
        # A commune written without its type word counts when the name also gives its district:
        # "Trường Mầm non MindX (Mộ Lao, Hà Đông, Hà Nội)" -> Phường Mộ Lao, Quận Hà Đông.
        named_districts = {u["id"] for u in hits if u["type"] in DISTRICT_TYPES}
        taken = {unit_by_id[d]["core"] for d in named_districts} | {fold(next(iter(provs)))}
        hits += [u for core, us in table.items() if f" {core} " in name and len(core.split()) >= 2
                 and core not in taken and not any(core in t or t in core for t in taken)  # "(Lào Cai)" is not Phường Lào Cai
                 for u in us if u["type"] not in DISTRICT_TYPES and u["district"] in named_districts and u not in hits]
        communes = [u for u in hits if u["type"] not in DISTRICT_TYPES]
        pick = communes if len(communes) == 1 else [u for u in hits if u["type"] in DISTRICT_TYPES]
        if len({u["id"] for u in pick}) != 1:
            stats["name_ambiguous"] += 1
            continue
        u = pick[0]
        node(u["id"], "admin", u["label"])
        nodes[u["id"]].update(level="district" if u["type"] in DISTRICT_TYPES else "commune", province=u["province"])
        edges.append({"src": nid, "predicate": "LOCATED_IN", "dst": u["id"], "tenant_id": config.DEFAULT_TENANT,
                      "evidence_source": "entity_name+admin_list", "evidence_text": n["label"]})
        used.add(u["id"])
        stats["from_name"] += 1
    # PART_OF chain for every unit used, up to the province.
    seen = {(e["src"], e["dst"]) for e in edges if e["predicate"] == "PART_OF"}
    todo = list(used)
    while todo:
        uid = todo.pop()
        u = unit_by_id[uid]
        if (uid, u["parent"]) in seen:
            continue
        seen.add((uid, u["parent"]))
        if u["parent"].startswith("admin:"):
            p = unit_by_id[u["parent"]]
            node(p["id"], "admin", p["label"])
            nodes[p["id"]].update(level="district", province=p["province"])
            todo.append(p["id"])
        edges.append({"src": uid, "predicate": "PART_OF", "dst": u["parent"], "tenant_id": config.DEFAULT_TENANT,
                      "evidence_source": "admin_list", "evidence_text": "Danh mục đơn vị hành chính (dvhcvn, 01/03/2025)"})
        stats["part_of"] += 1
    # Duplicate edges after the rewrite, and text nodes nothing points to any more.
    # On a duplicate keep the trusted edge: a person's answer that an unjudged article also gives
    # was dropped before (user, 2026-11-25: "Trường Mầm non MindX (Mộ Lao, Hà Đông)").
    trusted = lambda e: e["evidence_source"] != "article" or e.get("confident")
    keep, at = [], {}
    for e in edges:
        k = (e["src"], e["predicate"], e["dst"])
        if k not in at:
            at[k] = len(keep)
            keep.append(e)
        elif trusted(e) and not trusted(keep[at[k]]):
            keep[at[k]] = e
    edges[:] = keep
    pointed = {e["dst"] for e in edges} | {e["src"] for e in edges}
    for nid in [n for n, v in nodes.items() if v["kind"] == "admin" and n not in pointed]:
        del nodes[nid]
    stats["units"] = len(used)
    return dict(stats)


_COMMUNE_RE = re.compile(r"\b((?:phường|xã|thị trấn|p\.)\s*[\wÀ-ỹ]+(?:\s+[\wÀ-ỹ]+){0,3}?)(?=\s*(?:,|-|–|quận|huyện|thị xã|thành phố|tp|$))", re.I)
_DISTRICT_RE = re.compile(r"\b((?:quận|huyện|thị xã|thành phố|tp\.?|q\.)\s*[\wÀ-ỹ]+(?:\s+[\wÀ-ỹ]+){0,3}?)(?=\s*(?:,|-|–|tỉnh|thành phố|tp|$|\s+là\b))", re.I)


_STREET_LEAD = re.compile(r"^(?:số\s*)?\d+[a-zA-Z]?(?:[/-]\d+[a-zA-Z]?)*\s*(?:(?:đường|phố|đại lộ|quốc lộ|ngõ|ngách)\s+)?|^(?:đường|phố|đại lộ)\s+", re.I)


def street_of(address: str) -> str | None:
    """"số 208 Nguyễn Hữu Cảnh, phường 22" -> "Nguyễn Hữu Cảnh"; None when the first part has no
    house number or street word (then it is a place name, not a street)."""
    first = address.split(",")[0].strip()
    m = _STREET_LEAD.match(first)
    street = first[m.end():].strip(" -") if m else ""
    if m and not re.match(r"^(?:số\s*)?\d", first, re.I) and len(street.split()) < 2:
        return None  # "Đường Lâm" (a village) without a house number is not a street
    if not m or len(street.split()) < 1 or len(street) < 3 or _ADDRESS_WORDS.search(street) or street[:1].islower():
        return None
    return street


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


if __name__ == "__main__":
    assert split("huyện Gia Lâm") == ("huyen", "gia lam")
    assert split("Phường 05") == ("phuong", "5")
    assert split("TP. Biên Hòa") == ("thanh pho", "bien hoa")
    print("ok")
