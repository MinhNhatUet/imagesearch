"""Visual description of every approved image by Gemini 3.8 Flash through the agy CLI (user 2026-11-30).

A new field only: db/external/gemini_desc/descriptions.jsonl, one line per image
  {"image_id", "image_url", "description", "model", "t"}   (or "error" instead of "description")
The CSV caption (mo_ta) is never changed. Each image is downloaded, shrunk to a 512 px long side into a temp
dir that is deleted after its call, BATCH images per call (the loc_anh/codex_duyet.py way of calling agy).
Resumable: images already in the file are skipped. Quota or rate limit (or STREAK failed calls in a row):
wait an hour, then go on, until every image is done.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.external.gemini_desc [--limit N] [--workers 8] [--batch 16]
      [--engine codex]   # 30/11: GPT-6 Luna via `codex exec -i` while the Gemini quota is out (rows say which model)
"""
from __future__ import annotations

import argparse
import io
import json
import random
import re
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from .. import config, records
from ..embed.build import USER_AGENT

RETRY_ERRORS = False   # --retry-errors: images whose download failed count as not done
ENGINE, MODEL, EFFORT = "agy", "gemini-3.8-flash-low", ""   # the Gemini 3.8 Flash setting loc_anh used for 9k image calls (median 17 s / 8 images)
OUT = config.DATA / "external" / "gemini_desc" / "descriptions.jsonl"
BATCH = 16   # 30/11: 8 workers x 16 images (4 x 8 gave ~845 images/hour)
EDGE = 512
STREAK = 5
QUOTA_RE = re.compile(r"quota|usage limit|rate.?limit|too many requests|\b429\b|exceeded|limit reached|try again (in|at|later)", re.I)
SCHEMA = {"type": "object", "required": ["ket_qua"], "properties": {"ket_qua": {"type": "array", "items": {
    "type": "object", "required": ["anh", "mo_ta"],
    "properties": {"anh": {"type": "integer"}, "mo_ta": {"type": "string"}}, "additionalProperties": False}}},
    "additionalProperties": False}
RULES = """Bạn viết mô tả hình ảnh cho hệ thống tìm ảnh địa điểm Việt Nam. Với MỖI ảnh dưới đây, mở file ảnh bằng công cụ
đọc file, nhìn kỹ rồi viết một mô tả tiếng Việt 1-3 câu (khoảng 25-60 từ) về những gì THẤY ĐƯỢC trong ảnh:
- chủ thể chính và loại công trình / cảnh / vật thể; kiến trúc, vật liệu, màu sắc nổi bật;
- góc chụp (toàn cảnh, cận cảnh, từ trên cao, bên trong, mặt tiền...), thời điểm (ngày, đêm, hoàng hôn), thời tiết nếu rõ;
- người, xe, hoạt động, chữ / biển hiệu đọc được nếu có.
Tên địa điểm đi kèm chỉ để tham khảo: dùng tên đó khi ảnh đúng là nơi ấy. KHÔNG bịa điều không thấy trong ảnh
(năm xây, lịch sử, số đo). Không mở đầu bằng "Ảnh chụp" hay "Bức ảnh". Ảnh không mở được thì mo_ta = "".
Trả JSON theo schema: ket_qua = [{anh: số thứ tự ảnh, mo_ta: ...}] cho mọi ảnh."""
LOCK = threading.Lock()


def done_ids() -> set[str]:
    if not OUT.exists():
        return set()
    with OUT.open(encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    return {r["image_id"] for r in rows if RETRY_ERRORS is False or r.get("description")}


def _write(rows: list[dict]) -> None:
    with LOCK:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        with OUT.open("a", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def _download(client: httpx.Client, url: str, path: Path) -> bool:
    from PIL import Image
    try:
        resp = client.get(url)
        resp.raise_for_status()
        with Image.open(io.BytesIO(resp.content)) as im:
            im = im.convert("RGB")
            im.thumbnail((EDGE, EDGE))
            im.save(path, "JPEG", quality=85)
        return True
    except Exception:  # noqa: BLE001 - dead link, error page, not an image
        return False


def results(batch: list[dict], data: dict | None) -> list[dict]:
    """Model answer -> one output row per image of the batch (images the model skipped are left for the next run)."""
    by_k = {int(it["anh"]): (it.get("mo_ta") or "").strip() for it in (data or {}).get("ket_qua", []) if str(it.get("anh", "")).isdigit()}
    now = int(time.time())
    return [{"image_id": r["image_id"], "image_url": r["image_url"], "description": by_k[k], "model": MODEL + (f"-{EFFORT}" if EFFORT else ""), "t": now}
            for k, r in enumerate(batch, 1) if by_k.get(k)]


def run_batch(batch: list[dict]) -> tuple[int, str]:
    """(images written, error text or "")."""
    done = done_ids()   # another unit (--reverse) may have done these since our todo list was made
    batch = [r for r in batch if r["image_id"] not in done]
    if not batch:
        return 0, ""
    with tempfile.TemporaryDirectory(prefix="gemini-desc-") as d, \
            httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
        tmp, ok, lines = Path(d), [], []
        for r in batch:
            path = tmp / f"{r['image_id']}.jpg"
            if _download(client, r["image_url"], path):
                ok.append(r)
                link = r["links"][0]
                lines.append(f"Ảnh {len(ok)}: {path} (địa điểm: {link['entity_name']}; nhóm: {link['leaf_label']})")
            else:
                _write([{"image_id": r["image_id"], "image_url": r["image_url"], "error": "download", "t": int(time.time())}])
        if not ok:
            return 0, ""
        if ENGINE == "codex":
            return _codex(tmp, ok, lines)
        (tmp / "yeu_cau.txt").write_text(RULES + "\n\n" + "\n".join(lines), encoding="utf-8")
        ask = (f"Đọc file {tmp / 'yeu_cau.txt'} bằng công cụ đọc file, làm đúng chỉ dẫn trong đó (mở từng file ảnh được liệt kê) "
               "rồi trả JSON theo schema. KHÔNG dùng lệnh shell/Bash; chỉ dùng công cụ đọc file.")
        cmd = ["agy", "--model", MODEL, *(["--effort", EFFORT] if EFFORT else []), "--output-format", "json", "--json-schema", json.dumps(SCHEMA), "--add-dir", str(tmp), "-p=" + ask]
        err = ""
        for attempt in range(3):   # agy sometimes fails for a moment (finished_reason: error)
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=900, cwd=str(tmp))
            try:
                data = json.loads(r.stdout).get("structured_output")
            except ValueError:
                data = None
            if data:
                rows = results(ok, data)
                _write(rows)
                return len(rows), ""
            err = (r.stderr or r.stdout)[-300:]
            if QUOTA_RE.search(err):
                break
            time.sleep(5 * (attempt + 1))
        return 0, err or "no structured output"


def _codex(tmp: Path, ok: list[dict], lines: list[str]) -> tuple[int, str]:
    """Images attached with -i in the listed order (the loc_anh/codex_duyet.py way), prompt on stdin."""
    sch, out = tmp / "schema.json", tmp / "out.json"
    sch.write_text(json.dumps(SCHEMA), encoding="utf-8")
    cmd = ["codex", "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "-C", str(tmp),
           "--output-schema", str(sch), "-o", str(out), "-m", MODEL]
    for r in ok:
        cmd += ["-i", str(tmp / f"{r['image_id']}.jpg")]
    ask = RULES.replace("mở file ảnh bằng công cụ\nđọc file, ", "") + "\n\nCác ảnh đính kèm theo đúng thứ tự:\n" + "\n".join(lines)
    err = ""
    for attempt in range(3):
        r = subprocess.run([*cmd, "-"], input=ask, capture_output=True, text=True, timeout=1500)
        try:
            rows = results(ok, json.loads(out.read_text(encoding="utf-8")))
            _write(rows)
            return len(rows), ""
        except (OSError, ValueError):
            err = (r.stderr or r.stdout)[-300:]
        if QUOTA_RE.search(err):
            break
        time.sleep(5 * (attempt + 1))
    return 0, err or "no structured output"


def main() -> int:
    global ENGINE, MODEL, EFFORT, RETRY_ERRORS
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=0, help="only this many images (a pilot)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--batch", type=int, default=BATCH, help="images per agy call")
    ap.add_argument("--effort", help="agy --effort, e.g. low (30/11: claude-sonnet-4-6 low)")
    ap.add_argument("--reverse", action="store_true", help="work from the end, so two units (e.g. codex + agy) don't overlap")
    ap.add_argument("--shuffle", action="store_true", help="random order: a third unit beside a forward and a --reverse one")
    ap.add_argument("--retry-errors", action="store_true", help="try the failed downloads again (once per run)")
    ap.add_argument("--engine", choices=["agy", "codex"], default="agy", help="agy = Gemini, codex = GPT")
    ap.add_argument("--model", help="agy model instead of Gemini, e.g. gpt-oss-120b-medium")
    args = ap.parse_args()
    if args.model:
        MODEL = args.model
    EFFORT = args.effort or ""
    RETRY_ERRORS = args.retry_errors
    if args.engine == "codex":
        ENGINE, MODEL = "codex", "gpt-6-luna"   # terra is refused for a ChatGPT-account Codex
    while True:
        done = done_ids()
        todo = [r for r in records.load_images() if r["image_id"] not in done]
        if args.reverse:
            todo.reverse()
        if args.shuffle:
            random.shuffle(todo)
        if args.limit:
            todo = todo[:args.limit]
        if not todo:
            print(json.dumps({"done": len(done), "left": 0}), flush=True)
            return 0
        batches = [todo[i:i + args.batch] for i in range(0, len(todo), args.batch)]
        print(json.dumps({"done": len(done), "left": len(todo), "batches": len(batches)}), flush=True)
        streak, wrote, stop = 0, 0, ""
        with ThreadPoolExecutor(args.workers) as pool:
            for n, err in pool.map(run_batch, batches):
                wrote += n
                streak = streak + 1 if err else 0
                if err and (QUOTA_RE.search(err) or streak >= STREAK):
                    stop = err
                    pool.shutdown(wait=True, cancel_futures=True)   # map() queued every batch: drop the ones not started
                    break
        print(json.dumps({"written": wrote, "stopped": stop[-200:]}, ensure_ascii=False), flush=True)
        if args.limit or not stop:
            return 0
        print("quota / repeated errors: waiting 1 hour", flush=True)
        time.sleep(3600)


if __name__ == "__main__":
    raise SystemExit(main())
