"""Pure-description vectors (plan doc 8.22): e5-small over records.description_document (captions without entity
names or group labels), in their own Qdrant collection with the same point ids as the main one, so the search
can fuse them for descriptive queries. Only images whose description text changed are re-encoded.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.index.desc_index
"""
from __future__ import annotations

import hashlib
import json

import numpy as np
from qdrant_client import QdrantClient, models

from .. import config, records
from ..embed.encoders import load_encoder
from .qdrant_index import point_id

COLLECTION = config.COLLECTION + "_desc"
STORE = config.DATA / "embeddings" / "e5-small-desc.npz"


def build() -> dict:
    images = records.load_images()
    texts = {r["image_id"]: records.description_document(r) for r in images}
    texts = {i: t for i, t in texts.items() if t}
    digest = {i: hashlib.sha1(t.encode("utf-8")).hexdigest() for i, t in texts.items()}
    old = {}
    if STORE.exists():
        z = np.load(STORE)
        old = {i: (h, v) for i, h, v in zip(z["ids"], z["hashes"], z["vectors"])}
    todo = [i for i in texts if i not in old or old[i][0] != digest[i]]
    vecs = {i: old[i][1] for i in texts if i not in todo}
    if todo:
        enc = load_encoder("e5-small")
        for start in range(0, len(todo), 512):
            part = todo[start:start + 512]
            for i, v in zip(part, enc.encode_documents([texts[i] for i in part])):
                vecs[i] = v
    ids = sorted(vecs)
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp.npz")
    np.savez(tmp, ids=np.array(ids), hashes=np.array([digest[i] for i in ids]), vectors=np.stack([vecs[i] for i in ids]).astype(np.float32))
    tmp.replace(STORE)

    client = QdrantClient(url=config.QDRANT_URL)
    if client.collection_exists(COLLECTION):
        client.delete_collection(COLLECTION)  # derived copy, rebuilt whole from the store above
    client.create_collection(COLLECTION, vectors_config={"desc": models.VectorParams(size=config.MODELS["e5-small"]["dim"], distance=models.Distance.COSINE)})
    for field in ("tenant_id", "entity_ids"):
        client.create_payload_index(COLLECTION, field, models.PayloadSchemaType.KEYWORD)
    by_id = {r["image_id"]: r for r in images}
    points = [models.PointStruct(id=point_id(i), vector={"desc": vecs[i].tolist()},
                                 payload={"tenant_id": config.DEFAULT_TENANT,
                                          "entity_ids": sorted({l["entity_id"] for l in by_id[i]["links"]})})
              for i in ids]
    for start in range(0, len(points), 256):
        client.upsert(COLLECTION, points[start:start + 256], wait=True)
    return {"collection": COLLECTION, "points": len(points), "encoded_now": len(todo), "empty_description": len(images) - len(texts)}


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False))
