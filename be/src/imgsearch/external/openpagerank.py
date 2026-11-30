"""OpenPageRank (0-10) of every source domain of the approved images, for ranking newspaper values (design pillar 3, step 4).

Key: API= in the project .env (user 28/11; the free key is bound to one IP, see the error text when it is not).
Cache: db/external/openpagerank.json {domain: {"rank": float|None, "global_rank": int|None}}; known domains are skipped.
Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.external.openpagerank
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from .. import config, records
from .article_attrs import domain

CACHE = config.DATA / "external" / "openpagerank.json"
URL = "https://openpagerank.com/api/v1.0/getPageRank?"
PER_CALL = 100  # API limit per request


def key() -> str:
    for line in config.ENV_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith("API="):
            return line.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit("API= (OpenPageRank key) not in .env")


def run() -> dict:
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    domains = sorted({domain(l["page_url"]) for r in records.load_images() for l in r["links"] if l["page_url"].startswith("http")}
                     | {domain("https://" + r["image_domain"]) for r in records.load_images() if r.get("image_domain")})
    todo = [d for d in domains if d not in cache]
    k = key()
    for i in range(0, len(todo), PER_CALL):
        q = urllib.parse.urlencode([("domains[]", d) for d in todo[i:i + PER_CALL]])
        req = urllib.request.Request(URL + q, headers={"API-OPR": k, "User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        try:
            resp = json.load(urllib.request.urlopen(req, timeout=60))
        except urllib.error.HTTPError as exc:
            raise SystemExit(f"OpenPageRank {exc.code}: {exc.read()[:200]!r}") from exc
        for x in resp.get("response", []):
            ok = x.get("status_code") == 200
            cache[x["domain"]] = {"rank": x.get("page_rank_decimal") if ok else None, "global_rank": int(x["rank"]) if ok and x.get("rank") else None}
        CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding="utf-8")
        time.sleep(1)
    return {"domains": len(domains), "fetched": len(todo), "with_rank": sum(1 for v in cache.values() if v["rank"])}


if __name__ == "__main__":
    print(json.dumps(run()))
    sys.exit(0)
