"""One shared address file for every model run (user, 2026-11-27: "dù file nào đánh cũng cập nhật vào đó").

entity_dia_chi_chung.csv (project root): one row per entity, updated from any CSV a model run wrote
(columns entity_id + xã / huyện / tỉnh, either spelling). Names are matched to the pre-merger list;
a name that does not match is kept in "khong_khop" and its column left empty. The user's own file
(entity_dia_chi_day_du.csv) is never touched and always wins; graph.enrich cross-checks these rows
against the NER flow before anything enters the graph.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.graph.address_file [file ...]
      (default: LOC_ANH_DATA/entity_xa_huyen_tinh_*.csv)
"""
from __future__ import annotations

import csv
import os
import sys
from pathlib import Path

from .. import config
from . import admin_graph, admin_tree, enrich
from .build import find_places

SHARED = config.INPUTS / "entity_dia_chi_chung.csv"
DEFAULT_GLOB = "entity_xa_huyen_tinh_*.csv"
COLUMNS = ["entity_id", "entity_name", "so_nha_duong", "xa_phuong", "huyen_quan", "tinh_thanh", "nguon", "file_nguon", "khong_khop"]
NAMES = {"entity_name": ("entity_name", "ten_entity"), "so_nha_duong": ("so_nha_duong",), "xa_phuong": ("xa_phuong",),
         "huyen_quan": ("huyen_quan", "quan_huyen"), "tinh_thanh": ("tinh_thanh", "tinh"), "nguon": ("nguon",)}


def matched(row: dict, index: enrich.Index) -> dict:
    """A row of any spelling -> shared columns with official names, cascading tỉnh -> huyện -> xã."""
    out = {key: next((v.strip() for c in cols if (v := row.get(c))), "") for key, cols in NAMES.items()}
    out["entity_id"], bad = row["entity_id"].strip(), []
    raw = {k: out[k] for k in ("xa_phuong", "huyen_quan", "tinh_thanh")}
    out.update(dict.fromkeys(raw, ""))
    province = index.province(raw["tinh_thanh"]) if raw["tinh_thanh"] else ""
    district = admin_graph.match(index.districts[province], raw["huyen_quan"], any_type=True) \
        if province and raw["huyen_quan"] else None
    commune = admin_graph.match(index.communes[district["id"]], raw["xa_phuong"]) if district and raw["xa_phuong"] else None
    if province:
        out["tinh_thanh"] = (district or index.districts[province][0])["province"]
    if district:
        out["huyen_quan"] = district["label"]
    if commune:
        out["xa_phuong"] = commune["label"]
    bad = [v for k, v in raw.items() if v and not out[k]]
    out["khong_khop"] = "; ".join(bad)
    return out


def merge(old: dict[str, dict], rows: list[dict], source: str, index: enrich.Index) -> dict[str, int]:
    """Upsert into `old`. A row never replaces one that reaches a finer level, and a person's row
    ("người dùng") is never replaced by a model's."""
    counts = {"added": 0, "updated": 0, "kept": 0}
    depth = lambda r: sum(bool(r.get(k)) for k in ("tinh_thanh", "huyen_quan", "xa_phuong"))
    person = lambda r: r.get("nguon", "").startswith("người dùng")
    for row in rows:
        if not (row.get("entity_id") or "").strip():
            continue
        new = {**matched(row, index), "file_nguon": source}
        have = old.get(new["entity_id"])
        if not depth(new) and not new["khong_khop"]:
            continue
        if have is None:
            counts["added"] += 1
        elif (person(have) and not person(new)) or (depth(new) < depth(have) and person(new) == person(have)):
            counts["kept"] += 1
            continue
        elif new == {**have, "file_nguon": source}:
            continue
        else:
            counts["updated"] += 1
        old[new["entity_id"]] = new
    return counts


def load(path: Path = SHARED) -> dict[str, dict]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return {r["entity_id"]: r for r in csv.DictReader(fh)}


def main() -> int:
    admin_tree.SOURCE = admin_graph.SOURCE
    index = enrich.Index(admin_tree.load(lambda n: (find_places(n) or [(None,)])[-1][0]))
    files = [Path(a) for a in sys.argv[1:]] or sorted(config.LOC_ANH_DATA.glob(DEFAULT_GLOB))
    shared = load()
    for path in files:
        with path.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        if rows and "entity_id" not in rows[0]:
            print(f"{path.name}: no entity_id column, skipped", file=sys.stderr)
            continue
        print(path.name, merge(shared, rows, path.name, index))
    tmp = SHARED.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(shared[e] for e in sorted(shared))
    os.replace(tmp, SHARED)
    print(f"{SHARED.name}: {len(shared)} entities, {sum(bool(r['xa_phuong']) for r in shared.values())} with a xã, "
          f"{sum(bool(r['khong_khop']) for r in shared.values())} with unmatched names")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
