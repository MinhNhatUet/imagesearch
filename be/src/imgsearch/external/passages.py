"""Layer 2 of the knowledge plan: passages about each approved entity, embedded for search by meaning.

Sources (offline, nothing fetched here):
  wiki     the lead and every passage of the full Wikipedia page of the place and of the person it
           is for (external.knowledge: knowledge.jsonl, passages.jsonl)
  article  sentences of the image's source article that mention the entity (external.articles
           text_pages; the mention test is external.article_facts.mentions), each with the next
           sentence, at most ARTICLE_MAX per entity

Each passage keeps its entity ids, source, title and URL, so a hit can show where it came from.
Vectors: e5-small "passage:" embeddings (the caption model, so the query vector the search
already computes is reused; nothing more is encoded per request). Vectors of unchanged
passages are reused from the previous build.

Output: db/external/passages/meta.jsonl, vectors.npy (float16), stats.json

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.external.passages
"""
from __future__ import annotations

import collections
import hashlib
import json
import re

import numpy as np

from .. import config

OUT = config.DATA / "external" / "passages"
WIKI = config.DATA / "external" / "wiki"
ARTICLE_MAX = 12
MAX_CHARS = 400
SENT = re.compile(r"(?<=[.!?…])\s+(?=[A-ZĐÀ-Ỹ\"“0-9])|\n+")


def _wiki() -> list[dict]:
    by_title, urls = collections.defaultdict(set), {}
    leads = {}
    for line in (WIKI / "knowledge.jsonl").open(encoding="utf-8"):
        k = json.loads(line)
        for page in ([k["place"]] if k.get("place") else []) + k.get("subjects", []):
            by_title[page["title"]].add(k["entity_id"])
            urls[page["title"]] = page.get("url", "")
            if page.get("extract"):
                leads[page["title"]] = page["extract"]
    out = []
    for title, lead in leads.items():
        out.append({"source": "wiki", "title": title, "url": urls[title], "text": lead[:MAX_CHARS * 2],
                    "entity_ids": sorted(by_title[title])})
    path = WIKI / "passages.jsonl"
    if path.exists():
        for line in path.open(encoding="utf-8"):
            p = json.loads(line)
            if p["title"] in by_title:
                out.append({"source": "wiki", "title": p["title"], "url": p.get("url", ""), "text": p["text"],
                            "entity_ids": sorted(by_title[p["title"]])})
    return out


def _articles() -> list[dict]:
    from .article_facts import mention_keys, mentions
    from .articles import page_entities, text_pages
    entities_of = page_entities()
    per_entity: dict[str, list[dict]] = collections.defaultdict(list)
    seen = set()
    for url, page in text_pages().items():
        sentences = [s.strip() for s in SENT.split(page.get("text") or "") if len(s.strip()) > 30]
        for ent in entities_of.get(url, []):
            keys = mention_keys(ent["entity_name"])
            for i, s in enumerate(sentences):
                if len(per_entity[ent["entity_id"]]) >= ARTICLE_MAX:
                    break
                if not mentions(s, keys):
                    continue
                text = s if len(s) >= MAX_CHARS or i + 1 >= len(sentences) else f"{s} {sentences[i + 1]}"
                text = text[:MAX_CHARS * 2]
                key = (ent["entity_id"], text)
                if key in seen:
                    continue
                seen.add(key)
                per_entity[ent["entity_id"]].append({"source": "article", "title": page.get("title") or "",
                                                     "url": url, "text": text, "entity_ids": [ent["entity_id"]]})
    return [p for ps in per_entity.values() for p in ps]


def build() -> dict:
    passages = _wiki() + _articles()
    for p in passages:
        p["id"] = hashlib.sha1(p["text"].encode("utf-8")).hexdigest()
    # Reuse vectors of passages whose text did not change.
    old = {}
    if (OUT / "meta.jsonl").exists() and (OUT / "vectors.npy").exists():
        vecs = np.load(OUT / "vectors.npy")
        for i, line in enumerate((OUT / "meta.jsonl").open(encoding="utf-8")):
            old[json.loads(line)["id"]] = vecs[i]
    todo = sorted({p["id"]: p["text"] for p in passages if p["id"] not in old}.items())
    if todo:
        from ..embed.encoders import TextEncoder
        enc = TextEncoder(config.CAPTION_MODEL)
        vectors = enc.encode_documents([t for _, t in todo], batch_size=64)
        old.update({pid: v.astype(np.float16) for (pid, _), v in zip(todo, vectors)})
    OUT.mkdir(parents=True, exist_ok=True)
    matrix = np.stack([old[p["id"]] for p in passages]).astype(np.float16) if passages else np.zeros((0, 384), np.float16)
    np.save(OUT / "vectors.npy", matrix)
    with (OUT / "meta.jsonl").open("w", encoding="utf-8") as fh:
        for p in passages:
            fh.write(json.dumps(p, ensure_ascii=False) + "\n")
    stats = {"passages": len(passages), "encoded_now": len(todo),
             "by_source": dict(collections.Counter(p["source"] for p in passages)),
             "entities": len({e for p in passages for e in p["entity_ids"]})}
    (OUT / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    return stats


COLLECTION = config.PASSAGE_COLLECTION


def upload() -> dict:
    """Copy the passages into their own Qdrant collection (search.passages queries it): upsert by a
    UUID made from the passage id, then delete points of passages that no longer exist."""
    import uuid
    from qdrant_client import QdrantClient, models
    client = QdrantClient(url=config.QDRANT_URL, api_key=config.QDRANT_API_KEY, timeout=60)
    if not client.collection_exists(COLLECTION):
        client.create_collection(COLLECTION, vectors_config=models.VectorParams(size=384, distance=models.Distance.COSINE))
        client.create_payload_index(COLLECTION, "source", models.PayloadSchemaType.KEYWORD)
    meta = [json.loads(line) for line in (OUT / "meta.jsonl").open(encoding="utf-8")]
    vectors = np.load(OUT / "vectors.npy").astype(np.float32)
    # The same text can belong to several entities (one row each): the point id covers both.
    ids = [str(uuid.UUID(hashlib.sha1(f"{m['id']}|{','.join(m['entity_ids'])}|{m['source']}".encode()).hexdigest()[:32]))
           for m in meta]
    for i in range(0, len(meta), 512):
        client.upsert(COLLECTION, points=[
            models.PointStruct(id=ids[j], vector=vectors[j].tolist(),
                               payload={k: meta[j].get(k) for k in ("id", "entity_ids", "text", "title", "url", "source")})
            for j in range(i, min(i + 512, len(meta)))], wait=True)
    keep, stale, offset = set(ids), [], None
    while True:
        points, offset = client.scroll(COLLECTION, limit=2048, offset=offset, with_payload=False, with_vectors=False)
        stale += [p.id for p in points if str(p.id) not in keep]
        if offset is None:
            break
    if stale:
        client.delete(COLLECTION, points_selector=models.PointIdsList(points=stale), wait=True)
    return {"collection": COLLECTION, "points": len(ids), "deleted": len(stale)}


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False))
    print(json.dumps(upload(), ensure_ascii=False))
