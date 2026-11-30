"""Second admin era (Nghị quyết 202/2025/QH15, from 01/07/2025: 34 provinces, 3,321 communes, no district).

Both eras stay in the graph: old units keep their edges, and each gets MERGED_INTO (or SPLIT_INTO when the
old commune was divided) to the new unit. Source: the data of vietnamadminunits 1.0.4 (MIT), copied to
db/external/admin_units/vietnamadminunits_1.0.4 (README there). Old commune codes are the GSO codes the
01/05/2024 catalog uses; communes merged between 05/2024 and 06/2025 are not in it and get no new unit.
"""
from __future__ import annotations

import collections
import json
import sqlite3
from dataclasses import dataclass, field

from .. import config

SRC = config.DATA / "external/admin_units/vietnamadminunits_1.0.4"
SOURCE = "vietnamadminunits 1.0.4 (NQ 202/2025/QH15)"


@dataclass
class Era:
    provinces: dict[str, str] = field(default_factory=dict)          # new code -> name
    province_old: dict[str, str] = field(default_factory=dict)       # new code -> old code with the same key
    province_new: dict[str, str] = field(default_factory=dict)       # old code -> new code
    wards: dict[str, tuple] = field(default_factory=dict)            # new code -> (name, new province code, lat, lon)
    ward_new: dict[str, list] = field(default_factory=dict)          # old code -> [(new code, default)]
    old_coord: dict[str, tuple] = field(default_factory=dict)        # old code -> (lat, lon) centroid


def load() -> Era:
    era = Era()
    db = sqlite3.connect(SRC / "dataset.db")
    new_key = {}
    for prov, ward, pcode, wcode, lat, lon, pkey, wkey in db.execute(
            "select province, ward, provinceCode, wardCode, wardLat, wardLon, provinceKey, wardKey from admin_units"):
        era.provinces[pcode] = prov
        era.wards[wcode] = (ward, pcode, lat, lon)
        new_key[(pkey, wkey)] = wcode
    prov_code = {pkey: pcode for pkey, pcode in db.execute("select distinct provinceKey, provinceCode from admin_units")}
    old_prov = {pkey: pcode for pkey, pcode in db.execute("select distinct provinceKey, provinceCode from admin_units_legacy")}
    old_by_key = {}
    for pkey, dkey, wkey, wcode, lat, lon in db.execute(
            "select provinceKey, districtKey, wardKey, wardCode, wardLat, wardLon from admin_units_legacy"):
        old_by_key[f"{pkey}_{dkey}_{wkey}"] = wcode
        if lat is not None and lon is not None:
            era.old_coord[wcode] = (lat, lon)
    conv = json.loads((SRC / "converter_2025.json").read_text(encoding="utf-8"))
    for npkey, olds in conv["DICT_PROVINCE"].items():
        for opkey in olds:
            era.province_new[old_prov[opkey]] = prov_code[npkey]
        if npkey in old_prov:
            era.province_old[prov_code[npkey]] = old_prov[npkey]
    targets = collections.defaultdict(list)
    for npkey, wards in conv["DICT_PROVINCE_WARD_NO_DIVIDED"].items():
        for nwkey, olds in wards.items():
            for o in olds:
                targets[o].append((new_key[(npkey, nwkey)], True))
    for npkey, olds in conv["DICT_PROVINCE_WARD_DIVIDED"].items():
        for o, parts in olds.items():
            targets[o] += [(new_key[(npkey, p["newWardKey"])], bool(p["isDefaultNewWard"])) for p in parts]
    era.ward_new = {old_by_key[o]: t for o, t in targets.items() if o in old_by_key}
    return era
