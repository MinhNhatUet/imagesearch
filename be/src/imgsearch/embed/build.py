"""Incremental batch embedding.

One file per model under db/embeddings/<model>.npz holding ids, content hashes
and vectors. A run recomputes only images that are new or whose input changed,
and drops images that are no longer approved. Image pixels come from the review
thumbnail cache (read only) or a temporary download that is deleted after encoding; no copy is kept.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.embed.build --model e5-base
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
import time
from pathlib import Path

import httpx
import numpy as np

from .. import config, descriptions, records
from .encoders import load_encoder

USER_AGENT = "Mozilla/5.0 (compatible; imgsearch-embed/0.1)"


def load_store(key: str) -> tuple[list[str], list[str], np.ndarray]:
    path = config.EMBEDDINGS / f"{key}.npz"
    if not path.exists():
        return [], [], np.zeros((0, config.MODELS[key]["dim"]), np.float32)
    data = np.load(path, allow_pickle=False)
    return list(data["ids"]), list(data["hashes"]), data["vectors"]


def _image_files(todo: list, tmp: Path) -> tuple[list, set]:
    """(id, hash, image path) for each record: the image_url downloaded into `tmp` (thumbnails are not
    used, user 2026-11-29). Ids whose image cannot be had or opened are returned apart."""
    from PIL import Image
    client = httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": USER_AGENT})
    out, failed = [], set()
    for i, h, record in todo:
        # shortcut: sequential, one request per image; parallel per-site queues when millions are new
        path = tmp / f"{i}.img"
        try:
            resp = client.get(record["image_url"])
            resp.raise_for_status()
            path.write_bytes(resp.content)
        except httpx.HTTPError:
            failed.add(i)
            continue
        try:
            with Image.open(path) as im:
                im.verify()
        except Exception:  # noqa: BLE001 - not an image (an error page, a truncated file)
            failed.add(i)
            continue
        out.append((i, h, path))
    return out, failed


def build(key: str) -> dict:
    spec = config.MODELS[key]
    images = records.load_images()
    if spec["kind"] == "clip":
        items = [(r["image_id"], "file", r) for r in images]
    else:
        items = []
        for r in images:
            text = descriptions.cap_text(r)  # captions + the LLM description (descriptions.py)
            items.append((r["image_id"], hashlib.sha1(text.encode("utf-8")).hexdigest(), text))

    old_ids, old_hashes, old_vectors = load_store(key)
    old = {i: (h, n) for n, (i, h) in enumerate(zip(old_ids, old_hashes))}
    todo = [(i, h, payload) for i, h, payload in items if old.get(i, (None,))[0] != h]

    started = time.monotonic()
    new_vectors = {}
    failed = set()
    with tempfile.TemporaryDirectory(prefix="imgsearch-embed-") as tmp:  # downloads are deleted on exit
        if todo and spec["kind"] == "clip":
            todo, failed = _image_files(todo, Path(tmp))
        if todo:
            encoder = load_encoder(key)
            payloads = [p for _, _, p in todo]
            vectors = encoder.encode_images(payloads) if spec["kind"] == "clip" else encoder.encode_documents(payloads)
            new_vectors = {i: v for (i, _, _), v in zip(todo, vectors)}
    # An image that could not be read keeps no vector (retried next run), unless it had one before.
    items = [it for it in items if it[0] not in failed or it[0] in old]

    ids = [i for i, _, _ in items]
    hashes = [h for _, h, _ in items]
    vectors = np.stack([new_vectors[i] if i in new_vectors else old_vectors[old[i][1]] for i in ids]) if ids \
        else np.zeros((0, spec["dim"]), np.float32)
    config.EMBEDDINGS.mkdir(parents=True, exist_ok=True)
    tmp = config.EMBEDDINGS / f"{key}.tmp.npz"
    np.savez(tmp, ids=np.array(ids), hashes=np.array(hashes), vectors=vectors.astype(np.float32))
    tmp.replace(config.EMBEDDINGS / f"{key}.npz")
    return {"model": key, "total": len(ids), "embedded_now": len(todo), "unreadable": len(failed),
            "dropped": len(set(old_ids) - set(ids)), "seconds": round(time.monotonic() - started, 1)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", required=True, choices=sorted(config.MODELS))
    print(json.dumps(build(parser.parse_args().model)))


if __name__ == "__main__":
    main()
