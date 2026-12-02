"""Task page for queries typed by people (held-out router test).

Picks 200 tasks from testset_intents_v1, shows what to look for (components and pictures, never the
original wording of a description, so it cannot prime the writer) and writes a local HTML page that
exports the typed queries. Join the export with human_tasks_v1.jsonl on qid to get relevant images.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.human_tasks
"""
from __future__ import annotations

import csv
import json
import random
import re

from qdrant_client import QdrantClient

from .. import config
from ..index.qdrant_index import point_id
from .router_ab import DIR

QUOTA = {"single/name": 30, "single/picture": 30, "multi": 60, "multihop/in_place": 30,
         "multihop/in_place_modifier": 10, "multihop/same_province": 20, "multihop/same_diocese": 20}
RELATION = {"in_place": r"^(?P<what>.+?) ở (?P<anchor>.+)$",
            "in_place_modifier": r"^(?P<what>.+?) ở (?P<anchor>.+?) (?P<extra>(?:nhìn|chụp|về|ban|lúc|bên|toàn)\b.*)$",
            "same_province": r"^(?P<what>.+?) cùng tỉnh với (?P<anchor>.+)$",
            "same_diocese": r"^(?P<what>.+?) cùng giáo phận với (?P<anchor>.+)$"}
PREFIX = re.compile(r"^(?:cho tôi xem ảnh|hình ảnh|tìm ảnh|ảnh) ")
LABEL = {"in_place": "ở trong", "in_place_modifier": "ở trong", "same_province": "cùng tỉnh với", "same_diocese": "cùng giáo phận với"}


def group_of(t: dict) -> str | None:
    if t["type"] == "single":
        return "single/name" if t["subtype"].startswith("name") else "single/picture"
    if t["type"] == "multi":
        return "multi"
    return f"multihop/{t['subtype']}" if t["subtype"] in RELATION else None


def piece(t: dict, tests: dict) -> dict | None:
    """One thing to ask for; None when it cannot be shown without the original wording."""
    group = group_of(t)
    if group is None or group == "multi":
        return None
    if group == "single/name":
        if t["query"].isascii():  # a name typed without accents would be read wrong on a card
            return None
        return {"fields": [["Địa điểm", PREFIX.sub("", t["query"])]], "images": t["relevant"][:3]}
    if group == "single/picture":
        return {"fields": [["Cảnh giống các ảnh này", ""]], "images": t["relevant"][:3]}
    if t["query"].isascii():  # typed without accents: "cho" on a card would not say chợ
        return None
    m = re.match(RELATION[t["subtype"]], PREFIX.sub("", t["query"]))
    if not m:
        return None
    what = re.sub(r"^(?:các|những) ", "", m["what"])
    fields = [["Cần tìm", what], ["Quan hệ", LABEL[t["subtype"]]], ["Mốc", m["anchor"]]]
    if "extra" in m.groupdict():
        fields.append(["Thêm yêu cầu", m["extra"]])
    return {"fields": fields, "images": []}


def pick(tests: dict, used: set[str], seed: int = 26) -> list[dict]:
    rng = random.Random(seed)
    pool = list(tests.values())
    rng.shuffle(pool)
    tasks, left = [], dict(QUOTA)
    for t in pool:
        group = group_of(t)
        if not left.get(group) or t["query"] in used:
            continue
        if group == "multi":
            pieces = [piece(tests[q], tests) if q in tests else None for q in t.get("parts", [])]
        else:
            pieces = [piece(t, tests)]
        if not pieces or any(p is None for p in pieces):
            continue
        left[group] -= 1
        tasks.append({"qid": t["qid"], "group": group.split("/")[0], "subtype": t["subtype"], "pieces": pieces,
                      "relevant": t["relevant"], "intent_relevant": t.get("intent_relevant")})
    rng.shuffle(tasks)  # a partly filled page still covers every group
    for n, task in enumerate(tasks):
        task["split"] = "test" if n % 2 else "dev"
    return tasks


PAGE = """<!doctype html><html lang="vi"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Nhập câu tìm ảnh</title><style>
body{font:16px system-ui;margin:0 auto;max-width:760px;padding:16px;background:#f6f6f4;color:#1c1c1a}
header{position:sticky;top:0;background:#f6f6f4;padding:8px 0;border-bottom:1px solid #ccc;display:flex;gap:8px;flex-wrap:wrap;align-items:center}
section{background:#fff;border:1px solid #ddd;border-radius:8px;padding:12px;margin:12px 0}section.done{border-color:#2e7d32}
section.skip{opacity:.5}dl{margin:4px 0;display:grid;grid-template-columns:auto 1fr;gap:2px 12px}dt{color:#666}dd{margin:0;font-weight:600}
img{height:110px;max-width:100%;object-fit:cover;margin:4px 4px 0 0;border-radius:4px}.plus{margin:8px 0;color:#666}
input[type=text]{width:100%;box-sizing:border-box;font:inherit;padding:8px;margin-top:8px}button{font:inherit;padding:6px 12px}
</style><header><label>Người nhập <input id="who" size="10"></label><b id="count"></b><button id="save">Tải file kết quả</button></header>
<p>Với mỗi thẻ, gõ <b>một câu</b> như bạn sẽ gõ vào ô tìm kiếm để ra đúng những thứ trên thẻ. Gõ tự nhiên: không dấu, viết tắt,
nói vòng đều được. Đừng chép nguyên chữ trên thẻ nếu bình thường bạn không gõ vậy. Thẻ có nhiều mục thì hỏi tất cả trong một câu.
Không hiểu thẻ thì bấm Bỏ qua. Câu được tự lưu trên trình duyệt này.</p><main></main><script>
const tasks=__TASKS__, KEY="nhap_cau_v1";
let state={};try{state=JSON.parse(localStorage.getItem(KEY))||{}}catch(e){}
const who=document.getElementById("who");who.value=state._who||"";
const el=(tag,props={},...kids)=>{const n=Object.assign(document.createElement(tag),props);n.append(...kids);return n};
function save(){try{localStorage.setItem(KEY,JSON.stringify(state))}catch(e){}
 document.getElementById("count").textContent=`${tasks.filter(t=>(state[t.qid]||{}).q).length}/${tasks.length} câu`}
tasks.forEach((t,i)=>{const s=el("section",{},el("small",{textContent:`Thẻ ${i+1}`}));
 t.pieces.forEach((p,j)=>{if(j)s.append(el("div",{className:"plus",textContent:"+ và thêm"}));const d=el("dl");
  p.fields.forEach(([k,v])=>d.append(el("dt",{textContent:k}),el("dd",{textContent:v})));s.append(d);
  p.images.forEach(u=>s.append(el("img",{src:u,loading:"lazy",alt:"ảnh mẫu",referrerPolicy:"no-referrer"})))});
 const input=el("input",{type:"text",value:(state[t.qid]||{}).q||"",ariaLabel:`Câu tìm cho thẻ ${i+1}`});
 const skip=el("button",{textContent:"Bỏ qua"});
 const paint=()=>{const v=state[t.qid]||{};s.className=v.skip?"skip":v.q?"done":"";input.disabled=!!v.skip;skip.textContent=v.skip?"Làm lại":"Bỏ qua"};
 input.oninput=()=>{state[t.qid]={q:input.value.trim()};save();paint()};
 skip.onclick=()=>{state[t.qid]={q:"",skip:!(state[t.qid]||{}).skip};input.value="";save();paint()};
 s.append(input,skip);paint();document.querySelector("main").append(s)});
who.oninput=()=>{state._who=who.value.trim();save()};
document.getElementById("save").onclick=()=>{const rows=tasks.filter(t=>state[t.qid]).map(t=>({qid:t.qid,query:state[t.qid].q,skip:!!state[t.qid].skip,writer:who.value.trim()}));
 const a=el("a",{href:URL.createObjectURL(new Blob([JSON.stringify(rows,null,1)],{type:"application/json"})),download:`cau_nguoi_that_${who.value.trim()||"an_danh"}.json`});a.click()};
save();
</script></html>"""


def write_csv(path, shown: list[dict]) -> None:
    """The same cards as a sheet: one row per card, "cau_cua_ban" left to fill in."""
    if path.exists():  # may already hold typed queries
        return
    with path.open("w", encoding="utf-8-sig", newline="") as f:  # BOM: Excel reads the accents
        out = csv.writer(f)
        out.writerow(["the", "qid", "can_tim", "anh_1", "anh_2", "anh_3", "cau_cua_ban", "nguoi_nhap"])
        for n, task in enumerate(shown, 1):
            what = " + ".join("; ".join(f"{k}: {v}" if v else k for k, v in p["fields"]) for p in task["pieces"])
            images = [u for p in task["pieces"] for u in p["images"][:1 if len(task["pieces"]) > 1 else 3]]
            out.writerow([n, task["qid"], what, *(images + ["", "", ""])[:3], "", ""])


def main() -> None:
    load = lambda p: [json.loads(l) for l in p.open(encoding="utf-8")]
    tests = {t["qid"]: t for t in load(DIR.parent / "testset_intents_v1.jsonl")}
    used = {t["original"] for t in load(DIR / "paraphrase_v1.jsonl")}  # already used to develop the router
    tasks = pick(tests, used)
    ids = sorted({i for t in tasks for p in t["pieces"] for i in p["images"]})
    found = QdrantClient(url=config.QDRANT_URL, api_key=config.QDRANT_API_KEY).retrieve(config.COLLECTION, ids=[point_id(i) for i in ids], with_payload=["image_id", "image_url"])
    urls = {p.payload["image_id"]: p.payload["image_url"] for p in found}
    (DIR / "human_tasks_v1.jsonl").write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tasks), encoding="utf-8")
    shown = [{"qid": t["qid"], "pieces": [{"fields": p["fields"], "images": [urls[i] for i in p["images"] if urls.get(i)]}
                                          for p in t["pieces"]]} for t in tasks]
    blind = [t["qid"] for t in shown for p in t["pieces"] if p["fields"][0][1] == "" and not p["images"]]
    page = PAGE.replace("__TASKS__", json.dumps(shown, ensure_ascii=False).replace("<", "\\u003c"))
    (DIR / "nhap_cau_v1.html").write_text(page, encoding="utf-8")
    write_csv(DIR / "nhap_cau_v1.csv", shown)
    print(len(tasks), {g: sum(t["group"] == g for t in tasks) for g in ("single", "multi", "multihop")}, "picture tasks without a picture:", blind)


if __name__ == "__main__":
    main()
