"""Fetch the source pages (page_url) of approved images and keep their main text.

Offline enrichment only: nothing here runs at query time. Everything is written under
db/external/articles/ and nothing in the synced records is changed.

  pages.jsonl          one line per fetched URL: url, entity ids, status, fetched_at, title, text
  raw/<sha1>.html.gz   the HTML as downloaded (kept so extraction can be re-run without refetching)

Politeness: robots.txt is honoured, at most one request per second per website, a
generic User-Agent, and a URL that was already fetched is never fetched again.

Run:  PYTHONPATH=be/src python3 -m imgsearch.external.articles --sample 0   (all pages; --sample 200 = pilot)
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import os
import random
import threading
import time
import urllib.robotparser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx

from .. import config, records
from . import page_text

OUT = config.DATA / "external" / "articles"
USER_AGENT = "Mozilla/5.0 (compatible; imgsearch-enrichment/0.1)"
PER_SITE_DELAY = 1.0
MAX_PER_SITE = 8  # pilot: spread the sample over many websites
SEED = 20261120


# Shared article layer (plan approved 2026-11-24): loc_anh downloads every page once, keeps the raw HTML in
# LOC_ANH_DATA/.pages_raw and extracts it (header: title · source · date + sapo, then body); its NER runs
# on that text into LOC_ANH_DATA/ner_ket_qua.jsonl. imgsearch only reads these (read only), with its own
# copy of the extractor (external/page_text.py) since the projects split on 2026-11-29.
SHARED_NER = config.LOC_ANH_DATA / "ner_ket_qua.jsonl"
shared_raw = page_text.raw_path


def shared() -> dict:
    """pages_shared.jsonl: text of every approved page whose raw HTML loc_anh kept, from loc_anh's extractor
    (no network). Re-reads a page only when its raw file is newer than the line already written."""
    path = OUT / "pages_shared.jsonl"
    old = {}
    if path.exists():
        for line in path.open(encoding="utf-8"):
            r = json.loads(line)
            old[r["url"]] = r
    out, n_new = {}, 0
    for url, ents in page_entities().items():
        raw = shared_raw(url)
        if not raw.exists():
            if url in old:
                out[url] = old[url]
            continue
        mt = int(raw.stat().st_mtime)
        if url in old and old[url].get("raw_mtime") == mt:
            out[url] = old[url]
            continue
        body = page_text.extract_excerpt(page_text.load_raw(url) or "")[1]
        title = body.split("\n", 1)[0] if body else ""
        out[url] = {"url": url, **ents[0], "status": "ok_shared" if len(body) >= MIN_HTML_TEXT else "no_text_shared",
                    "title": title or ents[0].get("page_title"), "text": body, "raw_mtime": mt}
        n_new += 1
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out.values()), encoding="utf-8")
    os.replace(tmp, path)
    return {"shared_pages": len(out), "read_now": n_new}


def page_entities() -> dict[str, list[dict]]:
    """page_url -> the approved entities whose images come from that page."""
    out: dict[str, dict[str, dict]] = {}
    for r in records.load_images():
        for link in r["links"]:
            url = link["page_url"].strip()
            if url.startswith("http"):
                out.setdefault(url, {})[link["entity_id"]] = {
                    "entity_id": link["entity_id"], "entity_name": link["entity_name"],
                    "leaf_label": link["leaf_label"], "page_title": link["page_title"]}
    return {u: sorted(v.values(), key=lambda e: e["entity_id"]) for u, v in out.items()}


def all_pages() -> list[dict]:
    return [{"url": u, **ents[0]} for u, ents in sorted(page_entities().items())]


def sample_pages(n: int) -> list[dict]:
    """One page per entity, entities shuffled, at most MAX_PER_SITE pages per website."""
    by_entity: dict[str, dict] = {}
    for r in records.load_images():
        for link in r["links"]:
            url = link["page_url"].strip()
            if url.startswith("http"):
                by_entity.setdefault(link["entity_id"], {}).setdefault(url, link)
    rng = random.Random(SEED)
    entity_ids = sorted(by_entity)
    rng.shuffle(entity_ids)
    picked, per_site, seen = [], collections.Counter(), set()
    for eid in entity_ids:
        for url, link in sorted(by_entity[eid].items()):
            site = urlparse(url).netloc
            if url in seen or per_site[site] >= MAX_PER_SITE:
                continue
            picked.append({"url": url, "entity_id": eid, "entity_name": link["entity_name"],
                           "leaf_label": link["leaf_label"], "page_title": link["page_title"]})
            per_site[site] += 1
            seen.add(url)
            break
        if len(picked) >= n:
            break
    return picked


class Fetcher:
    def __init__(self) -> None:
        self.client = httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": USER_AGENT})
        self.robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.locks: dict[str, threading.Lock] = collections.defaultdict(threading.Lock)
        self.last: dict[str, float] = {}

    def _wait(self, site: str) -> None:
        delay = PER_SITE_DELAY - (time.monotonic() - self.last.get(site, 0))
        if delay > 0:
            time.sleep(delay)
        self.last[site] = time.monotonic()

    def allowed(self, url: str) -> bool:
        parts = urlparse(url)
        site = parts.netloc
        if site not in self.robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                self._wait(site)
                resp = self.client.get(f"{parts.scheme}://{site}/robots.txt")
                rp.parse(resp.text.splitlines() if resp.status_code == 200 else [])
            except httpx.HTTPError:
                rp.parse([])
            self.robots[site] = rp
        return self.robots[site].can_fetch(USER_AGENT, url)

    def fetch(self, page: dict) -> dict:
        try:
            return self._fetch(page)
        except Exception as exc:  # noqa: BLE001 - one bad page must not stop the whole run
            return {**page, "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "status": f"error:{type(exc).__name__}"}

    def _fetch(self, page: dict) -> dict:
        import trafilatura  # crawl-only dependency: the API imports this module but never crawls
        url, site = page["url"], urlparse(page["url"]).netloc
        out = {**page, "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        with self.locks[site]:
            if not self.allowed(url):
                return {**out, "status": "robots_disallow"}
            try:
                self._wait(site)
                resp = self.client.get(url)
            except httpx.HTTPError as exc:
                return {**out, "status": f"error:{type(exc).__name__}"}
        if resp.status_code != 200 or "html" not in resp.headers.get("content-type", "html"):
            return {**out, "status": f"http_{resp.status_code}"}
        html = resp.text
        key = hashlib.sha1(url.encode()).hexdigest()
        (OUT / "raw").mkdir(parents=True, exist_ok=True)
        with gzip.open(OUT / "raw" / f"{key}.html.gz", "wt", encoding="utf-8") as fh:
            fh.write(html)
        try:
            meta = trafilatura.extract_metadata(html)
        except Exception:  # noqa: BLE001 - date/metadata parsing fails on some pages; the text still matters
            meta = None
        try:
            text = trafilatura.extract(html, include_comments=False, include_tables=False, favor_precision=True) or ""
        except Exception as exc:  # noqa: BLE001
            return {**out, "status": f"extract_error:{type(exc).__name__}", "raw": f"raw/{key}.html.gz"}
        return {**out, "status": "ok" if len(text) >= 200 else "no_text", "raw": f"raw/{key}.html.gz",
                "title": (meta.title if meta else None) or page.get("page_title"), "text": text}


def run(sample: int, workers: int = 12) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "pages.jsonl"
    done = {}
    if path.exists():
        for line in path.open(encoding="utf-8"):
            r = json.loads(line)
            done[r["url"]] = r
    pages = all_pages() if sample <= 0 else sample_pages(sample)
    todo = [p for p in pages if p["url"] not in done and not shared_raw(p["url"]).exists()]  # loc_anh already has it
    # Interleave websites (round-robin, biggest first) so workers do not queue on one site's lock.
    by_site = collections.defaultdict(list)
    for p in todo:
        by_site[urlparse(p["url"]).netloc].append(p)
    queues = sorted(by_site.values(), key=len, reverse=True)
    todo = [q[i] for i in range(max(map(len, queues), default=0)) for q in queues if i < len(q)]
    fetcher = Fetcher()
    with ThreadPoolExecutor(workers) as pool, path.open("a", encoding="utf-8") as fh:
        for result in pool.map(fetcher.fetch, todo):
            fh.write(json.dumps(result, ensure_ascii=False) + "\n")
            fh.flush()
            done[result["url"]] = result
    return {"pages": len(done), "fetched_now": len(todo),
            "status": dict(collections.Counter(r["status"].split(":")[0] for r in done.values()))}


TRANSIENT = ("http_429", "http_428", "http_5", "error:")
RETRY_DELAY = 4.0  # seconds between requests to one site on the retry pass (first pass: PER_SITE_DELAY)


def retry(workers: int = 6) -> dict:
    """Fetch again the pages whose first attempt failed for a temporary reason (rate limit, server
    error, network). Same politeness rules, slower per site. Results go to pages_retry.jsonl;
    pages.jsonl is left as it was. Blocked pages (403, robots.txt, anti-bot) are not retried."""
    global PER_SITE_DELAY
    first = [json.loads(line) for line in (OUT / "pages.jsonl").open(encoding="utf-8")]
    path = OUT / "pages_retry.jsonl"
    done = {json.loads(line)["url"] for line in path.open(encoding="utf-8")} if path.exists() else set()
    todo = [{k: p[k] for k in ("url", "entity_id", "entity_name", "leaf_label", "page_title") if k in p}
            for p in first if p["status"].startswith(TRANSIENT) and p["url"] not in done]
    by_site = collections.defaultdict(list)
    for p in todo:
        by_site[urlparse(p["url"]).netloc].append(p)
    queues = sorted(by_site.values(), key=len, reverse=True)
    todo = [q[i] for i in range(max(map(len, queues), default=0)) for q in queues if i < len(q)]
    PER_SITE_DELAY = RETRY_DELAY
    fetcher = Fetcher()
    status = collections.Counter()
    with ThreadPoolExecutor(workers) as pool, path.open("a", encoding="utf-8") as fh:
        for result in pool.map(fetcher.fetch, todo):
            fh.write(json.dumps({**result, "attempt": 2}, ensure_ascii=False) + "\n")
            fh.flush()
            status[result["status"].split(":")[0]] += 1
    return {"retried": len(todo), "sites": len(by_site), "status": dict(status)}


# ---------------------------------------------------------------- HTML fallback (2026-11-23)
# "nếu không tải được thì dùng html": pages that were downloaded but where trafilatura found no
# article (status no_text / extract_error) are read again from the HTML kept in raw/ (title, meta
# description, figure captions, image alt text, paragraphs). No network: pages that could not be
# downloaded at all (403, robots.txt, errors) stay without text. Results: pages_fallback.jsonl.

MIN_HTML_TEXT = 150
_SKIP_TAGS = ("script", "style", "noscript", "nav", "footer", "header", "aside", "form", "iframe")


def html_text(html: str) -> tuple[str, str]:
    """(title, text) read straight from HTML."""
    import lxml.html
    try:
        doc = lxml.html.fromstring(html)
    except Exception:  # noqa: BLE001 - empty or broken document
        return "", ""
    for bad in [e for t in _SKIP_TAGS for e in doc.iter(t)]:
        if bad.getparent() is not None:
            bad.getparent().remove(bad)
    title = " ".join((doc.findtext(".//title") or "").split())
    lines = []
    for xp in ("//meta[@property='og:title']/@content", "//meta[@name='description']/@content",
               "//meta[@property='og:description']/@content", "//h1", "//figcaption", "//img/@alt",
               "//h2|//h3|//p|//li|//blockquote"):
        for el in doc.xpath(xp):
            t = " ".join((el if isinstance(el, str) else el.text_content()).split())
            if len(t) >= (15 if xp == "//img/@alt" else 25):
                lines.append(t)
    return title, "\n".join(dict.fromkeys(lines))


def text_pages() -> dict[str, dict]:
    """url -> the longest text found for it over every pass (first fetch, recall, retry, HTML fallback)."""
    best: dict[str, dict] = {}
    for name in ("pages.jsonl", "pages_recall.jsonl", "pages_retry.jsonl", "pages_fallback.jsonl",
                 "pages_recrawl.jsonl"):
        path = OUT / name
        if not path.exists():
            continue
        for line in path.open(encoding="utf-8"):
            p = json.loads(line)
            if p["status"].startswith("ok") and len(p.get("text") or "") > len(best.get(p["url"], {}).get("text") or ""):
                best[p["url"]] = p
    path = OUT / "pages_shared.jsonl"     # the shared extraction (with the article header) wins over our own passes
    if path.exists():
        for line in path.open(encoding="utf-8"):
            p = json.loads(line)
            if p["status"].startswith("ok"):
                best[p["url"]] = p
    return best


def fallback() -> dict:
    have = text_pages()
    path = OUT / "pages_fallback.jsonl"
    done = {json.loads(line)["url"] for line in path.open(encoding="utf-8")} if path.exists() else set()
    latest: dict[str, dict] = {}
    for name in ("pages.jsonl", "pages_retry.jsonl"):
        for line in (OUT / name).open(encoding="utf-8"):
            p = json.loads(line)
            latest[p["url"]] = {**latest.get(p["url"], {}), **p}
    wanted = page_entities()
    todo = [p for u, p in latest.items() if u in wanted and u not in have and u not in done
            and p.get("raw") and (OUT / p["raw"]).exists()]
    status = collections.Counter()
    with path.open("a", encoding="utf-8") as fh:
        for p in todo:
            out = {k: p[k] for k in ("url", "entity_id", "entity_name", "leaf_label", "page_title", "raw") if k in p}
            out["fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            try:
                with gzip.open(OUT / p["raw"], "rt", encoding="utf-8") as g:
                    title, text = html_text(g.read())
                out.update(status="ok_html" if len(text) >= MIN_HTML_TEXT else "no_text_html",
                           title=title or p.get("page_title"), text=text)
            except Exception as exc:  # noqa: BLE001 - one bad file must not stop the pass
                out["status"] = f"error:{type(exc).__name__}"
            fh.write(json.dumps(out, ensure_ascii=False) + "\n")
            status[out["status"].split(":")[0]] += 1
    no_html = sum(1 for u, p in latest.items() if u in wanted and u not in have and not p.get("raw"))
    return {"tried": len(todo), "status": dict(status), "never_downloaded": no_html}


# ---------------------------------------------------------------- recrawl (2026-11-24)
# "cào lại các trang chưa có": pages still without text after every pass above.
#   http    last attempt failed for a temporary reason (network error, 5xx, 429, 202): fetched
#           once more, RECRAWL_DELAY s between requests to one site, longer timeout.
#   render  downloaded, but the text is drawn by JavaScript (no_text_html): opened in headless
#           Chromium (same User-Agent, robots.txt checked) and the rendered DOM read like a download.
# Never retried: 403 / 404 / robots.txt disallow, and anti-bot challenge pages (a short page that
# only sets a cookie and reloads, e.g. laodong.vn) - getting past those is not ours to do.
# Results: pages_recrawl.jsonl (attempt 3).

RECRAWL_DELAY = 5.0
CHROMIUM = os.environ.get("IMGSEARCH_CHROMIUM", "chromium")


def _challenge(html: str) -> bool:
    """An anti-bot interstitial: almost no visible text, a script that sets a cookie and reloads."""
    low = html.lower()
    return len(html) < 20000 and "document.cookie" in low and ("location.reload" in low or "location.href" in low
                                                               or "window.location" in low)


def _render(url: str) -> str:
    import subprocess
    out = subprocess.run([CHROMIUM, "--headless", "--disable-gpu", "--no-sandbox", "--mute-audio",
                          f"--user-agent={USER_AGENT}", "--virtual-time-budget=8000", "--timeout=30000",
                          "--dump-dom", url], capture_output=True, text=True, timeout=60)
    return out.stdout


def _extract(page: dict, html: str, how: str) -> dict:
    import trafilatura
    try:
        text = trafilatura.extract(html, include_comments=False, include_tables=False, favor_precision=True) or ""
    except Exception:  # noqa: BLE001
        text = ""
    title = ""
    if len(text) < 200:
        title, text = html_text(html)
        ok = len(text) >= MIN_HTML_TEXT
    else:
        ok = True
    return {**page, "status": f"ok_{how}" if ok else f"no_text_{how}", "text": text,
            "title": title or page.get("page_title")}


def recrawl(workers: int = 6) -> dict:
    have = text_pages()
    wanted = page_entities()
    path = OUT / "pages_recrawl.jsonl"
    done = {json.loads(line)["url"] for line in path.open(encoding="utf-8")} if path.exists() else set()
    latest: dict[str, dict] = {}
    for name in ("pages.jsonl", "pages_retry.jsonl", "pages_fallback.jsonl"):
        for line in (OUT / name).open(encoding="utf-8"):
            p = json.loads(line)
            latest[p["url"]] = {**latest.get(p["url"], {}), **p}
    keys = ("url", "entity_id", "entity_name", "leaf_label", "page_title")
    http_todo, render_todo, skipped = [], [], collections.Counter()
    for u, p in latest.items():
        if u not in wanted or u in have or u in done:
            continue
        st = p["status"]
        if st.startswith(TRANSIENT) or st == "http_202":
            http_todo.append({k: p[k] for k in keys if k in p})
        elif st.startswith("no_text") and p.get("raw") and (OUT / p["raw"]).exists():
            with gzip.open(OUT / p["raw"], "rt", encoding="utf-8") as g:
                if _challenge(g.read()):
                    skipped["anti_bot_challenge"] += 1
                    continue
            render_todo.append({k: p[k] for k in keys + ("raw",) if k in p})
        else:
            skipped[st.split(":")[0]] += 1
    global PER_SITE_DELAY
    PER_SITE_DELAY = RECRAWL_DELAY
    fetcher = Fetcher()
    fetcher.client = httpx.Client(timeout=45, follow_redirects=True, headers={"User-Agent": USER_AGENT})

    def render(page: dict) -> dict:
        site = urlparse(page["url"]).netloc
        out = {**page, "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        with fetcher.locks[site]:
            if not fetcher.allowed(page["url"]):
                return {**out, "status": "robots_disallow"}
            fetcher._wait(site)
            try:
                html = _render(page["url"])
            except Exception as exc:  # noqa: BLE001
                return {**out, "status": f"error:{type(exc).__name__}"}
        if not html or _challenge(html):
            return {**out, "status": "no_text_render"}
        key = hashlib.sha1(page["url"].encode()).hexdigest()
        with gzip.open(OUT / "raw" / f"{key}.rendered.html.gz", "wt", encoding="utf-8") as fh:
            fh.write(html)
        return _extract({**out, "raw": f"raw/{key}.rendered.html.gz"}, html, "render")

    def interleave(todo):
        by_site = collections.defaultdict(list)
        for p in todo:
            by_site[urlparse(p["url"]).netloc].append(p)
        queues = sorted(by_site.values(), key=len, reverse=True)
        return [q[i] for i in range(max(map(len, queues), default=0)) for q in queues if i < len(q)]

    status = collections.Counter()
    with path.open("a", encoding="utf-8") as fh:
        for fn, todo, n in ((fetcher.fetch, http_todo, workers), (render, render_todo, int(os.environ.get("IMGSEARCH_RENDER_WORKERS", "1")))):
            with ThreadPoolExecutor(n) as pool:
                for result in pool.map(fn, interleave(todo)):
                    if result["status"] == "ok":
                        result["status"] = "ok_http"
                    fh.write(json.dumps({**result, "attempt": 3}, ensure_ascii=False) + "\n")
                    fh.flush()
                    status[result["status"].split(":")[0]] += 1
    return {"http": len(http_todo), "render": len(render_todo), "skipped": dict(skipped), "status": dict(status)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sample", type=int, default=200, help="0 = every source page of every approved image")
    p.add_argument("--workers", type=int, default=24)
    p.add_argument("--retry", action="store_true", help="fetch again pages that failed for a temporary reason")
    p.add_argument("--fallback", action="store_true", help="pages without text: read their kept raw HTML (no network)")
    p.add_argument("--recrawl", action="store_true", help="pages still without text: fetch again / render JavaScript")
    p.add_argument("--shared", action="store_true", help="read the pages loc_anh kept (LOC_ANH_DATA/.pages_raw), no network")
    args = p.parse_args()
    if args.shared:
        out = shared()
    elif args.recrawl:
        out = recrawl(min(args.workers, 6))
    elif args.fallback:
        out = fallback()
    else:
        out = retry(min(args.workers, 6)) if args.retry else run(args.sample, args.workers)
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
