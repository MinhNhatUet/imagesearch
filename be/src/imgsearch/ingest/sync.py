"""Incremental sync of approved images from the review CSV into data.

The source CSV and the thumbnail cache are only ever read. Everything this job
writes lives under data/:

  current/images.jsonl     one record per approved image (deduplicated by URL)
  current/entities.jsonl   entities referenced by those images
  state/manifest.json      image_id -> content hash, as of the last sync
  state/sync_history.jsonl one line per run
  deltas/<timestamp>.json  added / changed / removed image ids for that run

Sources: LOC_ANH_DATA/general_10m_part_03.csv (the loc_anh project's review files) and part_09.csv (--source to change), plus new images pushed by the
offline flow and approved on /admin (imgsearch.image_review). Only rows with approve == "yes" are used. A row is one (entity, image) pair, so
an image keeps only the entity links that were approved. Downstream steps
(embedding, indexing) read the delta files and touch only what changed.

Run:  PYTHONPATH=be/src python3 -m imgsearch.ingest.sync [--dry-run]
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from .. import config

# The user's reviewed files (24/11: "dữ liệu là những ảnh được đánh yes trong file 03 và 09").
DEFAULT_SOURCE = [config.LOC_ANH_DATA / "general_10m_part_03.csv", config.LOC_ANH_DATA / "general_10m_part_09.csv"]
DEFAULT_DATA = config.DATA

REQUIRED_COLUMNS = ["entity_id", "entity_name", "leaf_label", "image_url", "image_width", "image_height",
                    "page_url", "page_title", "image_domain", "mo_ta", "approve"]
LINK_FIELDS = ["entity_id", "entity_name", "leaf_label", "page_url", "page_title", "mo_ta"]


class SyncError(RuntimeError):
    pass


def image_id_for(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()


def read_source(path: Path) -> list[dict]:
    """Read the CSV in one go and refuse a file that changed or is cut off mid-write."""
    before = path.stat()
    text = path.read_bytes().decode("utf-8-sig")
    after = path.stat()
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        raise SyncError("source changed while being read; run again")
    reader = csv.DictReader(io.StringIO(text))
    missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
    if missing:
        raise SyncError(f"source is missing columns: {missing}")
    rows = list(reader)
    for number, row in enumerate(rows, start=2):
        if None in row or any(row[c] is None for c in REQUIRED_COLUMNS):
            raise SyncError(f"malformed row at line {number}; the file may be mid-write, run again")
    return rows


def _int(value: str) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def build_records(rows: list[dict]) -> tuple[dict[str, dict], dict[str, dict]]:
    """Approved rows -> image records keyed by image_id, and the entities they reference."""
    images: dict[str, dict] = {}
    entities: dict[str, dict] = {}
    for row in rows:
        if row["approve"].strip().lower() != "yes":
            continue
        url = row["image_url"].strip()
        if not url:
            continue
        iid = image_id_for(url)
        record = images.setdefault(iid, {
            "image_id": iid, "image_url": url,
            "width": _int(row["image_width"]), "height": _int(row["image_height"]),
            "image_domain": row["image_domain"].strip(), "links": [],
        })
        link = {f: row[f].strip() for f in LINK_FIELDS}
        if link not in record["links"]:
            record["links"].append(link)
        entities[link["entity_id"]] = {"entity_id": link["entity_id"], "entity_name": link["entity_name"],
                                       "leaf_label": link["leaf_label"]}
    for record in images.values():
        record["links"].sort(key=lambda l: (l["entity_id"], l["page_url"], l["mo_ta"]))
    return images, entities


def excluded_entities(data: Path) -> set[str]:
    """Entities the user took out of the system (delete an id from the file to bring it back).
    The review CSVs stay untouched. A file that cannot be read stops the sync."""
    path = data / "attributes" / "manual" / "excluded_entities.json"
    return set(json.loads(path.read_text(encoding="utf-8"))["entity_ids"]) if path.exists() else set()


def content_hash(record: dict) -> str:
    return hashlib.sha1(json.dumps(record, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def compute_delta(old: dict[str, str], new: dict[str, str]) -> dict[str, list[str]]:
    return {
        "added": sorted(new.keys() - old.keys()),
        "changed": sorted(k for k in new.keys() & old.keys() if new[k] != old[k]),
        "removed": sorted(old.keys() - new.keys()),
    }


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _jsonl(records) -> str:
    return "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in records)


def sync(source: Path | list[Path] = DEFAULT_SOURCE, data: Path = DEFAULT_DATA,
         dry_run: bool = False, allow_shrink: bool = False, extra_rows: list[dict] | None = None) -> dict:
    """`extra_rows`: approved images pushed by the offline flow and approved on /admin (imgsearch.image_review),
    in the same columns as the review CSVs; main() reads them from PostgreSQL."""
    sources = [source] if isinstance(source, Path) else list(source)
    excluded = excluded_entities(data)
    rows = [row for src in sources for row in read_source(src) if row["entity_id"] not in excluded]
    rows += [row for row in extra_rows or [] if row["entity_id"] not in excluded]
    images, entities = build_records(rows)

    # Thumbnails are not used (user 2026-11-29: images come from image_url). image_file is frozen at its last
    # value so record hashes, and so the embeddings and index, do not change; new images get None.
    current = data / "current" / "images.jsonl"
    old_file = {}
    if current.exists():
        for line in current.open(encoding="utf-8"):
            r = json.loads(line)
            old_file[r["image_id"]] = r.get("image_file")
    for iid, record in images.items():
        record["image_file"] = old_file.get(iid)

    manifest_path = data / "state" / "manifest.json"
    old = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    new = {iid: content_hash(rec) for iid, rec in images.items()}
    delta = compute_delta(old, new)

    # A sudden large drop almost always means a bad source file, not real un-approvals.
    if old and len(new) < len(old) * 0.5 and not allow_shrink:
        raise SyncError(f"approved images dropped from {len(old)} to {len(new)}; "
                        "refusing to delete. Re-run with --allow-shrink if this is intended")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    summary = {
        "run": stamp, "source": [str(src) for src in sources], "source_rows": len(rows),
        "approved_images": len(images), "entities": len(entities),
        "missing_image_file": sum(1 for r in images.values() if r["image_file"] is None),
        "added": len(delta["added"]), "changed": len(delta["changed"]), "removed": len(delta["removed"]),
        "incoming_approved": len(extra_rows or []), "dry_run": dry_run,
    }
    if dry_run:
        return summary

    _write_atomic(data / "current" / "images.jsonl", _jsonl(images[k] for k in sorted(images)))
    _write_atomic(data / "current" / "entities.jsonl", _jsonl(entities[k] for k in sorted(entities)))
    if any(delta.values()):
        _write_atomic(data / "deltas" / f"{stamp}.json", json.dumps({"run": stamp, **delta}, indent=1))
    _write_atomic(manifest_path, json.dumps(new, sort_keys=True))
    history = data / "state" / "sync_history.jsonl"
    with history.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(summary, ensure_ascii=False) + "\n")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, nargs="+", default=DEFAULT_SOURCE)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--dry-run", action="store_true", help="report what would change, write nothing")
    parser.add_argument("--allow-shrink", action="store_true", help="permit removing more than half of the indexed images")
    args = parser.parse_args()
    try:
        # new images approved on /admin; without them a sync would quietly drop those images, so stop instead
        from .. import image_review
        extra = image_review.approved_rows()
    except Exception as exc:  # noqa: BLE001 - database down
        print(f"sync aborted: cannot read approved incoming images from PostgreSQL ({exc})", file=sys.stderr)
        return 1
    try:
        summary = sync(args.source, args.data, args.dry_run, args.allow_shrink, extra)
    except SyncError as exc:
        print(f"sync aborted: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
