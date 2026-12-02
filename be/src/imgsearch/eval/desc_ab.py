"""Do the new LLM image descriptions (external/gemini_desc) help the e5-small caption vector? (user 2026-11-30)

Embeds as the descriptions arrive: each run encodes only images whose text is new or changed (hash per image,
the index/desc_index.py way), for two texts per described image:
  cap_cu      records.caption_document          (what the index has today)
  cap_cu+moi  caption_document + " | " + description
then scores Recall@10 by exact cosine over the described images only, for testset_chot single-intent queries
(relevant sets cut to the described images). One line per run is appended to db/eval/results/desc_ab_log.jsonl.
Offline A/B of the text branch only: not the full search (BM25, image vectors, rerank).

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.desc_ab [--loop MINUTES]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time

import numpy as np

from .. import config, records
from ..embed.encoders import load_encoder

DESC = config.DATA / "external" / "gemini_desc" / "descriptions.jsonl"
LOG = config.DATA / "eval" / "results" / "desc_ab_log.jsonl"
VARIANTS = {
    "cap_cu": lambda r, d: records.caption_document(r),
    "cap_cu+moi": lambda r, d: records.caption_document(r) + " | " + d,
}
store = lambda name: config.DATA / "embeddings" / f"ab-{name.replace('+', '-')}.npz"


def descriptions() -> dict[str, str]:
    out = {}
    with DESC.open(encoding="utf-8") as fh:
        for line in fh:
            d = json.loads(line)
            if d.get("description"):
                out.setdefault(d["image_id"], d["description"])   # first one wins, like the resume logic
    return out


def embed(enc, name: str, texts: dict[str, str]) -> tuple[np.ndarray, np.ndarray, int]:
    digest = {i: hashlib.sha1(t.encode("utf-8")).hexdigest() for i, t in texts.items()}
    old = {}
    if store(name).exists():
        z = np.load(store(name))
        old = {i: (h, v) for i, h, v in zip(z["ids"], z["hashes"], z["vectors"])}
    todo = [i for i in texts if i not in old or old[i][0] != digest[i]]
    vecs = {i: old[i][1] for i in texts if i not in todo}

    def save():
        ids = np.array(sorted(vecs))
        V = np.vstack([vecs[i] for i in ids]).astype(np.float32)
        np.savez(store(name), ids=ids, hashes=np.array([digest[i] for i in ids]), vectors=V)
        return ids, V

    for s in range(0, len(todo), 512):
        part = todo[s:s + 512]
        vecs.update(zip(part, enc.encode_documents([texts[i] for i in part])))
        if (s // 512) % 8 == 7:   # every ~4k images: a stop or reboot keeps what is done
            save()
    if todo:
        return (*save(), len(todo))
    ids = np.array(sorted(vecs))
    return ids, np.vstack([vecs[i] for i in ids]).astype(np.float32), 0


def run(enc) -> dict:
    t0 = time.time()
    gem = descriptions()
    recs = {r["image_id"]: r for r in records.load_images() if r["image_id"] in gem}
    tests = [json.loads(l) for l in (config.DATA / "eval" / "testset_chot.jsonl").open(encoding="utf-8")]
    tests = [(t["subtype"], t["query"], set(t["relevant"]) & recs.keys()) for t in tests if t["type"] == "single"]
    tests = [t for t in tests if t[2]]
    qv = enc.encode_queries([q for _, q, _ in tests])
    out = {"t": time.strftime("%Y-%m-%d %H:%M"), "images": len(recs),
           "queries": {k: sum(1 for s, _, _ in tests if s == k) for k in sorted({s for s, _, _ in tests})}}
    for name, fn in VARIANTS.items():
        ids, V, new = embed(enc, name, {i: fn(r, gem[i]) for i, r in recs.items()})
        by = {}
        for (sub, _, rel), v in zip(tests, qv):
            top = set(ids[np.argsort(-(V @ v))[:10]])
            by.setdefault(sub, []).append(len(rel & top) / min(10, len(rel)))
        out[name] = {k: round(float(np.mean(v)), 3) for k, v in sorted(by.items())}
        out[f"{name}_encoded"] = new
    out["seconds"] = round(time.time() - t0)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(out, ensure_ascii=False) + "\n")
    print(json.dumps(out, ensure_ascii=False), flush=True)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--loop", type=float, default=0, help="run again every this many minutes")
    args = ap.parse_args()
    enc = load_encoder("e5-small")
    while True:
        run(enc)
        if not args.loop:
            return 0
        time.sleep(args.loop * 60)


if __name__ == "__main__":
    raise SystemExit(main())
