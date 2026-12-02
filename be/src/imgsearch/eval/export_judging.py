"""Export the top-10 results of test queries for a person to judge (1 = relevant, 2 = not).

Writes db/eval/judging/<name>.csv (the file to fill in) and <name>.html (a local page
that shows the images; it can fill in the same answers and download them as CSV).
An existing CSV with answers is never overwritten: the export stops instead.

Run:  PYTHONPATH=be/src python3 -m imgsearch.eval.export_judging --type visual
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import sys

import httpx

from .. import config

API = "http://127.0.0.1:8100/search"
COLUMNS = ["qid", "query", "rank", "image_id", "entity_names", "caption", "image_url", "dap_an_cu", "dung (1/2)"]


def export(types: list[str], testset: str, name: str, k: int = 10, subtypes: list[str] | None = None,
           per_subtype: int = 0, unjudged_only: bool = False) -> dict:
    """subtypes / per_subtype: only those subtypes, a fixed random sample of each; unjudged_only: skip
    (query, image) pairs a person already judged (eval.judgments), so nobody judges twice."""
    out_dir = config.EVAL / "judging"
    csv_path, html_path = out_dir / f"{name}.csv", out_dir / f"{name}.html"
    if csv_path.exists():
        with csv_path.open(encoding="utf-8-sig") as fh:
            if any((r.get("dung (1/2)") or "").strip() for r in csv.DictReader(fh)):
                raise SystemExit(f"{csv_path} already has answers; not overwriting")
    tests = [json.loads(l) for l in (config.EVAL / testset).open(encoding="utf-8")]
    tests = [t for t in tests if t["type"] in types and (not subtypes or t["subtype"] in subtypes)]
    if per_subtype:
        import random
        by: dict[str, list] = {}
        for t in tests:
            by.setdefault(t["subtype"], []).append(t)
        tests = [t for group in by.values() for t in random.Random(20261130).sample(group, min(per_subtype, len(group)))]
    seen = {}
    if unjudged_only:
        from .judgments import HUMAN_FILES, load  # only what a person judged is skipped: Claude's labels get judged again
        for f in HUMAN_FILES:
            for q, v in load(f).items():
                seen.setdefault(q, set()).update(v["yes"] | v["no"])
    rows = []
    with httpx.Client(timeout=30, headers=config.api_headers()) as client:
        for t in tests:
            hits = client.get(API, params={"q": t["query"], "k": k}).json()["hits"]
            for rank, h in enumerate(hits, 1):
                if h["image_id"] in seen.get(t["qid"], ()):
                    continue
                rows.append({"qid": t["qid"], "query": t["query"], "rank": rank, "image_id": h["image_id"],
                             "entity_names": " | ".join(h.get("entity_names") or []),
                             "caption": (h.get("captions") or [""])[0], "image_url": h.get("image_url", ""),
                             "dap_an_cu": 1 if h["image_id"] in t["relevant"] else "", "dung (1/2)": ""})
    out_dir.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    html_path.write_text(render_html(rows, name), encoding="utf-8")
    return {"queries": len(tests), "rows": len(rows), "csv": str(csv_path), "html": str(html_path)}


def render_html(rows: list[dict], name: str) -> str:
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["qid"], []).append(r)
    parts = []
    for i, (qid, items) in enumerate(groups.items(), 1):
        cards = []
        for r in items:
            key = f'{qid}|{r["image_id"]}'
            cards.append(
                f'<figure class="card" data-key="{html.escape(key)}">'
                f'<img loading="lazy" referrerpolicy="no-referrer" src="{html.escape(r["image_url"])}" alt="">'
                f'<figcaption><b>#{r["rank"]}</b> {html.escape(r["entity_names"])}'
                f'{" <span class=old>đáp án cũ</span>" if r["dap_an_cu"] else ""}'
                f'<small>{html.escape(r["caption"])}</small></figcaption>'
                f'<div class="pick"><button data-v="1">1 · đúng</button><button data-v="2">2 · sai</button></div>'
                f'</figure>')
        parts.append(f'<section><h2>{i}. {html.escape(items[0]["query"])}</h2><div class="grid">{"".join(cards)}</div></section>')
    data = json.dumps([[f'{r["qid"]}|{r["image_id"]}', {c: r[c] for c in COLUMNS[:-1]}] for r in rows], ensure_ascii=False)
    return TEMPLATE.replace("__NAME__", name).replace("__BODY__", "".join(parts)).replace("__DATA__", data)


TEMPLATE = """<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Chấm kết quả tìm ảnh</title>
<style>
:root{--bg:#fafaf9;--fg:#1c1917;--muted:#57534e;--card:#fff;--line:#e7e5e4;--ok:#15803d;--bad:#b91c1c}
@media (prefers-color-scheme:dark){:root{--bg:#1c1917;--fg:#f5f5f4;--muted:#a8a29e;--card:#292524;--line:#44403c;--ok:#4ade80;--bad:#f87171}}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,sans-serif}
header{position:sticky;top:0;z-index:1;background:var(--bg);border-bottom:1px solid var(--line);padding:10px 16px;display:flex;gap:12px;align-items:center;flex-wrap:wrap}
main{padding:0 16px 40px;max-width:1500px;margin:auto}h2{font-size:17px;margin:28px 0 10px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px}
.card{margin:0;background:var(--card);border:2px solid var(--line);border-radius:8px;overflow:hidden;display:flex;flex-direction:column}
.card img{width:100%;aspect-ratio:4/3;object-fit:cover;background:var(--line)}
figcaption{padding:6px 8px;font-size:13px;flex:1}figcaption small{display:block;color:var(--muted);margin-top:4px}
.old{font-size:11px;border:1px solid var(--muted);border-radius:4px;padding:0 4px;margin-left:4px}
.pick{display:flex;border-top:1px solid var(--line)}.pick button{flex:1;padding:8px;border:0;background:none;color:var(--fg);cursor:pointer;font:inherit}
.card[data-v="1"]{border-color:var(--ok)}.card[data-v="1"] [data-v="1"]{background:var(--ok);color:#fff}
.card[data-v="2"]{border-color:var(--bad)}.card[data-v="2"] [data-v="2"]{background:var(--bad);color:#fff}
#dl{padding:8px 14px;border-radius:6px;border:0;background:var(--fg);color:var(--bg);cursor:pointer;font:inherit}
</style></head><body>
<header><b>Chấm kết quả: __NAME__</b><span id="count"></span><button id="dl">Tải CSV đã chấm</button>
<span style="color:var(--muted)">Bấm 1 nếu ảnh khớp câu, 2 nếu không. Phím tắt: rê chuột lên ảnh rồi gõ 1 hoặc 2.</span></header>
<main>__BODY__</main>
<script>
const ROWS=__DATA__, KEY="judge:__NAME__";
let ans={};try{ans=JSON.parse(localStorage.getItem(KEY)||"{}")}catch(e){}
const cards=[...document.querySelectorAll(".card")];
function paint(){cards.forEach(c=>{c.dataset.v=ans[c.dataset.key]||""});
 document.getElementById("count").textContent=Object.keys(ans).length+" / "+cards.length+" ảnh đã chấm";
 try{localStorage.setItem(KEY,JSON.stringify(ans))}catch(e){}}
function set(c,v){ans[c.dataset.key]=v;paint()}
cards.forEach(c=>c.querySelectorAll("button").forEach(b=>b.onclick=()=>set(c,b.dataset.v)));
let hover=null;cards.forEach(c=>{c.onmouseenter=()=>hover=c});
document.addEventListener("keydown",e=>{if(hover&&(e.key==="1"||e.key==="2"))set(hover,e.key)});
document.getElementById("dl").onclick=()=>{
 const cols=["qid","query","rank","image_id","entity_names","caption","image_url","dap_an_cu","dung (1/2)"];
 const q=v=>'"'+String(v??"").replace(/"/g,'""')+'"';
 const lines=[cols.join(",")].concat(ROWS.map(([k,r])=>cols.map(c=>q(c==="dung (1/2)"?(ans[k]||""):r[c])).join(",")));
 const a=document.createElement("a");a.href=URL.createObjectURL(new Blob(["\\ufeff"+lines.join("\\n")],{type:"text/csv"}));
 a.download="__NAME__.csv";a.click()};
paint();
</script></body></html>
"""


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--type", nargs="+", default=["visual"])
    p.add_argument("--testset", default="testset_v1.jsonl")
    p.add_argument("--name", default=None)
    p.add_argument("--subtypes", nargs="*", default=None)
    p.add_argument("--per-subtype", type=int, default=0)
    p.add_argument("--unjudged-only", action="store_true")
    args = p.parse_args()
    print(json.dumps(export(args.type, args.testset, args.name or f"{'_'.join(args.type)}_top10", subtypes=args.subtypes,
                            per_subtype=args.per_subtype, unjudged_only=args.unjudged_only), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.exit(main())
