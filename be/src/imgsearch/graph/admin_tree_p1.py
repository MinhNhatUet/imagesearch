"""Part 1 of admin_tree.py (split under 300 lines, 30/11); import from admin_tree, not from here."""
from __future__ import annotations

from .. import config
from ..search.entities import fold
import collections
import json
import re
from . import admin_tree as _f  # names of later parts, read at call time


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
    if not _f.SOURCE.exists():
        return []
    out = []
    for p in json.loads(_f.SOURCE.read_text(encoding="utf-8"))["data"]:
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
    if not m or len(street.split()) < 1 or len(street) < 3 or _f._ADDRESS_WORDS.search(street) or street[:1].islower():
        return None
    return street
