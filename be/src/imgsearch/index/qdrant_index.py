"""Keep the Qdrant collection in step with the synced records and stored embeddings.

One point per approved image, with two named vectors:
  cap  caption/context text vector (config.CAPTION_MODEL)
  img  image pixel vector (config.IMAGE_MODEL); absent when the image file is missing
and one sparse vector:
  bm25 accent-folded lexical terms of the same text (see search/lexical.py)

A run upserts points that are new or changed, deletes points whose image is no
longer approved (and, after a backup, any other point the corpus does not own), and records what it indexed in db/state/index_state.json.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.index.qdrant_index [--recreate]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
import uuid

from qdrant_client import QdrantClient, models

import os

from .. import config, descriptions, records
from ..embed.build import load_store
from ..search import lexical

STATE = config.DATA / "state" / "index_state.json"
# BM25 over the captions + the LLM description (descriptions.py), 30/11: scene words such as "khăn đỏ" or
# "ảnh đen trắng" are often only in the description. IMGSEARCH_BM25_DESC=0 goes back to the captions alone.
BM25_DESC = os.environ.get("IMGSEARCH_BM25_DESC", "1") == "1"


def point_id(image_id: str) -> str:
    return str(uuid.UUID(image_id[:32]))


def load_attributes() -> tuple[dict, dict]:
    """Derived attributes (imgsearch.attributes.build); empty when not built yet."""
    folder = config.DATA / "attributes"
    ents, imgs = {}, {}
    if (folder / "entities.jsonl").exists():
        ents = {r["entity_id"]: r for r in map(json.loads, (folder / "entities.jsonl").read_text(encoding="utf-8").splitlines())}
        imgs = {r["image_id"]: r for r in map(json.loads, (folder / "images.jsonl").read_text(encoding="utf-8").splitlines())}
    return ents, imgs


def payload_for(record: dict, attrs: tuple[dict, dict] = ({}, {})) -> dict:
    links = record["links"]
    ent_attrs, img_attrs = attrs
    linked = [ent_attrs[l["entity_id"]] for l in links if l["entity_id"] in ent_attrs]
    return {
        "place_ids": sorted({a["place_id"] for a in linked}),
        "provinces": sorted({a["province"] for a in linked if a.get("province")}),
        "view": sorted(img_attrs.get(record["image_id"], {}).get("view", {})),
        "tenant_id": config.DEFAULT_TENANT,
        "image_id": record["image_id"],
        "image_url": record["image_url"],
        "width": record["width"], "height": record["height"],
        "image_domain": record["image_domain"],
        "has_image_file": bool(record["image_file"]),
        "entity_ids": sorted({l["entity_id"] for l in links}),
        "entity_names": sorted({l["entity_name"] for l in links}),
        "leaf_labels": sorted({l["leaf_label"] for l in links}),
        "captions": [l["mo_ta"] for l in links],
        "page_urls": sorted({l["page_url"] for l in links}),
    }


def ensure_collection(client: QdrantClient, recreate: bool) -> None:
    if recreate and client.collection_exists(config.COLLECTION):
        client.delete_collection(config.COLLECTION)
    if client.collection_exists(config.COLLECTION):
        return
    client.create_collection(
        config.COLLECTION,
        vectors_config={
            "cap": models.VectorParams(size=config.MODELS[config.CAPTION_MODEL]["dim"], distance=models.Distance.COSINE),
            "img": models.VectorParams(size=config.MODELS[config.IMAGE_MODEL]["dim"], distance=models.Distance.COSINE),
        },
        sparse_vectors_config={"bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)},
    )
    for field in ("tenant_id", "entity_ids", "leaf_labels", "place_ids", "provinces", "view"):
        client.create_payload_index(config.COLLECTION, field, models.PayloadSchemaType.KEYWORD)
    ensure_caption_index(client)


def ensure_caption_index(client: QdrantClient) -> None:
    """Word index on captions: material queries ("cầu gỗ") match caption words (search._with_material, 01/12)."""
    client.create_payload_index(config.COLLECTION, "captions", models.TextIndexParams(
        type=models.TextIndexType.TEXT, tokenizer=models.TokenizerType.WORD, lowercase=True))


def drop_orphans(client: QdrantClient, keep: set[str]) -> int:
    """Delete points whose id is not in `keep` (e.g. a delete lost in an unclean shutdown), saving them first."""
    orphans, offset = [], None
    while True:
        found, offset = client.scroll(config.COLLECTION, limit=4096, offset=offset,
                                      with_payload=False, with_vectors=False)
        orphans += [p.id for p in found if p.id not in keep]
        if offset is None:
            break
    if orphans:
        backup = config.DATA / "backup" / f"qdrant_orphans_{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
        backup.parent.mkdir(parents=True, exist_ok=True)
        with backup.open("x", encoding="utf-8") as out:
            for start in range(0, len(orphans), 256):
                for p in client.retrieve(config.COLLECTION, ids=orphans[start:start + 256],
                                         with_payload=True, with_vectors=True):
                    out.write(p.model_dump_json() + "\n")
        client.delete(config.COLLECTION, models.PointIdsList(points=orphans), wait=True)
    return len(orphans)


def sync_index(recreate: bool = False) -> dict:
    client = QdrantClient(url=config.QDRANT_URL, api_key=config.QDRANT_API_KEY)
    signature = {"collection": config.COLLECTION, "cap": config.CAPTION_MODEL, "img": config.IMAGE_MODEL,
                 "lexical": lexical.VERSION}
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    if state.get("signature") not in (None, signature) and not recreate:
        raise SystemExit("models or collection changed since the last index run; re-run with --recreate")
    if recreate or not client.collection_exists(config.COLLECTION):
        state = {}
    ensure_collection(client, recreate)
    indexed: dict[str, str] = state.get("points", {})

    cap_ids, cap_hashes, cap_vectors = load_store(config.CAPTION_MODEL)
    img_ids, _, img_vectors = load_store(config.IMAGE_MODEL)
    cap_at = {i: n for n, i in enumerate(cap_ids)}
    img_at = {i: n for n, i in enumerate(img_ids)}

    images = records.load_images()
    attrs = load_attributes()
    text_of = descriptions.cap_text if BM25_DESC else records.caption_document
    texts = {r["image_id"]: text_of(r) for r in images}
    # Fixed at first build so existing points stay comparable; refreshed on --recreate or when the text kind changes.
    if state.get("lexical_text") != BM25_DESC:
        state.pop("average_length", None)
    average_length = state.get("average_length") or (
        sum(len(lexical.terms(t)) for t in texts.values()) / max(len(texts), 1))

    current, points = {}, []
    for record in images:
        iid = record["image_id"]
        if iid not in cap_at:
            continue  # not embedded yet; the next run picks it up
        payload = payload_for(record, attrs)
        digest = hashlib.sha1(json.dumps([payload, cap_hashes[cap_at[iid]], iid in img_at, hashlib.sha1(texts[iid].encode()).hexdigest()],
                                         sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        current[iid] = digest
        if indexed.get(iid) == digest:
            continue
        indices, values = lexical.document_vector(texts[iid], average_length)
        vectors = {"cap": cap_vectors[cap_at[iid]].tolist(),
                   "bm25": models.SparseVector(indices=indices, values=values)}
        if iid in img_at:
            vectors["img"] = img_vectors[img_at[iid]].tolist()
        points.append(models.PointStruct(id=point_id(iid), vector=vectors, payload=payload))

    for start in range(0, len(points), 256):
        client.upsert(config.COLLECTION, points[start:start + 256], wait=True)
    removed = sorted(set(indexed) - set(current))
    if removed:
        client.delete(config.COLLECTION, models.PointIdsList(points=[point_id(i) for i in removed]), wait=True)
    orphans = drop_orphans(client, {point_id(i) for i in current})

    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps({"signature": signature, "average_length": average_length, "lexical_text": BM25_DESC, "points": current}),
                     encoding="utf-8")
    return {"collection": config.COLLECTION, "upserted": len(points), "removed": len(removed), "orphans": orphans,
            "points_in_qdrant": client.count(config.COLLECTION, exact=True).count,
            "without_image_vector": sum(1 for i in current if i not in img_at)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--recreate", action="store_true", help="drop and rebuild the collection")
    print(json.dumps(sync_index(parser.parse_args().recreate)))


if __name__ == "__main__":
    main()
