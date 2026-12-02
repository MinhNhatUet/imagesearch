"""Part 2 of article_attrs.py (split under 300 lines, 30/11); import from article_attrs, not from here."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import argparse
import collections
import json
import time
from .article_attrs_p1 import BATCH, DONE_FILE, MODELS, NO_WAIT, OUT_FILE, QUOTA, WORKERS, _model, _stop, ask, context, entities


def run(limit: int | None = None) -> dict:
    done = {json.loads(l)["entity_id"] for l in open(DONE_FILE, encoding="utf-8")} if DONE_FILE.exists() else set()
    todo = [e for e in entities() if e["entity_id"] not in done and e["pages"]][:limit]
    print(f"{len(done)} done, {len(todo)} to read", flush=True)
    for e in todo:
        e["ctx"] = context(e, e.pop("pages"))
    no_ctx = [e for e in todo if not e["ctx"]]
    with open(DONE_FILE, "a", encoding="utf-8") as fh:  # nothing in the pages about it: read, no values
        for e in no_ctx:
            fh.write(json.dumps({"entity_id": e["entity_id"], "values": 0, "pages": 0}) + "\n")
    with_ctx = [e for e in todo if e["ctx"]]
    batches = [with_ctx[i:i + BATCH] for i in range(0, len(with_ctx), BATCH)]

    def one(batch):
        if _stop[0]:
            return batch, None
        for attempt in range(8):
            i = _model[0]
            try:
                return batch, ask(batch, MODELS[i])
            except Exception as exc:  # quota: next model, or wait long once all are out; anything else: short pause
                quota = bool(QUOTA.search(str(exc)))
                if quota and i + 1 < len(MODELS):
                    _model[0] = max(_model[0], i + 1)
                    print(f"quota on {MODELS[i]}; switching to {MODELS[i + 1]}", flush=True)
                    continue
                if quota and NO_WAIT[0]:  # pipeline run: every model is out of quota, leave the rest for a later run
                    _stop[0] = True
                    return batch, None
                wait = 1800 if quota else 60
                print(f"batch error ({attempt + 1}, {MODELS[i]}): {str(exc)[-160:]!r}; waiting {wait}s", flush=True)
                time.sleep(wait)
                if quota:
                    _model[0] = 0
        return batch, None

    stats = collections.Counter(no_context=len(no_ctx))
    with ThreadPoolExecutor(WORKERS) as ex, open(OUT_FILE, "a", encoding="utf-8") as fo, open(DONE_FILE, "a", encoding="utf-8") as fd:
        for n, (batch, res) in enumerate(ex.map(one, batches), 1):
            if res is None:
                stats["batches_failed"] += 1
                continue
            for e in batch:
                vals = res.get(e["entity_id"], [])
                for v in vals:
                    fo.write(json.dumps(v, ensure_ascii=False) + "\n")
                    stats["values_checked" if v["checked"] else "values_dropped"] += 1
                fd.write(json.dumps({"entity_id": e["entity_id"], "values": len(vals), "pages": len(e["ctx"])}) + "\n")
            fo.flush(), fd.flush()
            if n % 20 == 0:
                print(f"{n}/{len(batches)} batches {dict(stats)}", flush=True)
    return dict(stats)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--limit", type=int, help="read at most N entities (pilot)")
    ap.add_argument("--no-wait", action="store_true", help="stop instead of waiting when every model is out of quota (pipeline)")
    args = ap.parse_args()
    NO_WAIT[0] = args.no_wait
    print(json.dumps(run(args.limit), ensure_ascii=False))
    return 0
