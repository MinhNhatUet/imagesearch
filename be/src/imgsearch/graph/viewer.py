"""Write a self-contained HTML page to browse and check the graph: db/graph/viewer.html.

Open the file in a browser (no server needed; thumbnails load from their source URLs).
It shows every node except images, every edge except DEPICTS (images are shown as
thumbnails on their entity instead), and, as a separate source drawn dashed, the facts
extracted from source articles (db/external/articles/facts.jsonl) when present.

Checking: every edge has 1 (right) / 2 (wrong) buttons; marks are kept in the browser
and "Tải CSV" downloads them. Nothing in data/ is changed by the page.

Run:  PYTHONPATH=be/src python3 -m imgsearch.graph.viewer
"""
from __future__ import annotations

import collections
import json
import os

from .. import config
from ..search.entities import fold

GRAPH_DIR = config.DATA / "graph"
FACTS = config.DATA / "external" / "articles" / "facts.jsonl"
SHOW_ARTICLE = os.environ.get("IMGSEARCH_VIEWER_ARTICLE") == "1"
MAX_THUMBS = 8


def build() -> dict:
    nodes, edges, thumbs, urls = {}, [], collections.defaultdict(list), {}
    for line in (GRAPH_DIR / "nodes.jsonl").open(encoding="utf-8"):
        n = json.loads(line)
        if n["kind"] == "image":
            urls[n["id"]] = n.get("label", "")  # an image node's label is its image_url
        else:
            nodes[n["id"]] = {"k": n["kind"], "l": n.get("label") or n["id"]}
    counts = collections.Counter()
    for line in (GRAPH_DIR / "edges.jsonl").open(encoding="utf-8"):
        e = json.loads(line)
        if e.get("via_chain"):  # entity -> province shortcut; the viewer follows xã -> huyện -> tỉnh
            continue
        # Clutter around province nodes (user, 2026-11-25): unjudged article edges search does not
        # use (IMGSEARCH_VIEWER_ARTICLE=1 shows them), and "member of" / "lists" a province, which
        # repeat the location. The tree stays: địa chỉ -> xã -> huyện -> tỉnh -> vùng -> miền.
        if e.get("evidence_source") == "article" and not e.get("confident") and not SHOW_ARTICLE:
            continue
        if e["predicate"] in ("MEMBER_OF", "LISTS") and e["dst"].startswith("place:"):
            continue
        if e["predicate"] == "DEPICTS":
            counts[e["dst"]] += 1
            if len(thumbs[e["dst"]]) < MAX_THUMBS:
                thumbs[e["dst"]].append(urls.get(e["src"], ""))
            continue
        edges.append([e["src"], e["predicate"], e["dst"], e.get("evidence_source", ""), e.get("evidence_text", "")]
                     + ([e["evidence_url"]] if e.get("evidence_url") else []))
    n_article = sum(1 for e in edges if e[3] == "article")
    if FACTS.exists() and not n_article and SHOW_ARTICLE:  # facts not yet merged into the graph: show them directly
        for line in FACTS.open(encoding="utf-8"):
            f = json.loads(line)
            src = f"entity:{f['entity_id']}"
            if src not in nodes:
                continue
            dst = f"fact:{fold(f['value'])}"
            nodes.setdefault(dst, {"k": "fact", "l": f["value"]})
            edges.append([src, f["predicate"], dst, "article", f["sentence"], f["url"]])
            n_article += 1
    for nid, c in counts.items():
        if nid in nodes:
            nodes[nid]["n"] = c
    # Nodes left with no visible link (their only edges were the hidden shortcuts / unjudged article
    # edges) are not shown (user, 2026-11-25: "xóa các node có 0 liên kết"). The graph itself keeps them.
    linked = {e[0] for e in edges} | {e[2] for e in edges}
    hidden_nodes = len(nodes) - len(linked & set(nodes))
    nodes = {k: v for k, v in nodes.items() if k in linked}
    return {"nodes": nodes, "edges": edges, "thumbs": thumbs, "article_edges": n_article, "hidden_unlinked": hidden_nodes}


def write() -> dict:
    data = build()
    html = TEMPLATE.replace("__DATA__", json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"))
    out = GRAPH_DIR / "viewer.html"
    out.write_text(html, encoding="utf-8")
    return {"file": str(out), "nodes": len(data["nodes"]), "edges": len(data["edges"]),
            "article_edges": data["article_edges"], "bytes": out.stat().st_size}


TEMPLATE = r"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Graph Explorer — Kiểm tra đồ thị tri thức</title>
<style>
:root{
  --bg:#f4f5f7;--panel:#ffffff;--panel2:#f9fafb;--fg:#111827;--muted:#6b7280;--line:#e5e7eb;
  --accent:#2563eb;--accent-soft:rgba(37,99,235,.12);--ok:#16a34a;--bad:#dc2626;
  --shadow:0 4px 16px rgba(0,0,0,.08);
  --entity:#2563eb;--group:#9333ea;--type:#a855f7;--scope:#8b5cf6;--member:#0d9488;
  --place:#ea580c;--place_group:#d97706;--admin:#f59e0b;--org:#be185d;--person:#db2777;
  --year:#0891b2;--superlative:#e11d48;--value:#65a30d;--text:#64748b;--fact:#ca8a04;
}
[data-theme="dark"]{
  --bg:#0f1117;--panel:#181b23;--panel2:#1f2430;--fg:#f3f4f6;--muted:#9ca3af;--line:#2d3343;
  --accent:#60a5fa;--accent-soft:rgba(96,165,250,.15);--ok:#4ade80;--bad:#f87171;
  --shadow:0 6px 24px rgba(0,0,0,.4);
  --entity:#60a5fa;--group:#c084fc;--type:#d8b4fe;--scope:#a78bfa;--member:#2dd4bf;
  --place:#fb923c;--place_group:#fbbf24;--admin:#fcd34d;--org:#f472b6;--person:#f9a8d4;
  --year:#22d3ee;--superlative:#fb7185;--value:#a3e635;--text:#94a3b8;--fact:#facc15;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:13.5px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;height:100vh;display:flex;flex-direction:column;overflow:hidden}
button,input,select{font:inherit;color:inherit}
header{display:flex;gap:12px;align-items:center;padding:8px 14px;border-bottom:1px solid var(--line);background:var(--panel);flex-wrap:wrap;z-index:10}
header h1{font-size:15px;font-weight:700;margin:0;display:flex;align-items:center;gap:8px;letter-spacing:-.01em}
.badge-dot{width:10px;height:10px;border-radius:50%;background:var(--accent);box-shadow:0 0 8px var(--accent)}
.tabs{display:flex;gap:4px;background:var(--bg);padding:3px;border-radius:8px;border:1px solid var(--line)}
.tabs button{border:0;background:none;color:var(--muted);padding:5px 11px;border-radius:6px;cursor:pointer;font-weight:500;transition:.15s}
.tabs button:hover{color:var(--fg)}
.tabs button[aria-selected=true]{background:var(--panel);color:var(--fg);box-shadow:0 1px 3px rgba(0,0,0,.1)}
.stat{color:var(--muted);font-size:12.5px}
.hdr-right{margin-left:auto;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.btn{border:1px solid var(--line);background:var(--panel);color:var(--fg);padding:5px 10px;border-radius:7px;cursor:pointer;font-size:12.5px;font-weight:500;display:inline-flex;align-items:center;gap:5px;transition:.15s}
.btn:hover{background:var(--panel2);border-color:var(--muted)}
.btn.primary{background:var(--accent);color:#fff;border-color:var(--accent)}
.btn.primary:hover{filter:brightness(1.08)}
.btn.danger{background:var(--bad);color:#fff;border-color:var(--bad)}
.btn.danger:hover{filter:brightness(1.08)}
.btn:disabled{opacity:.4;cursor:not-allowed}
#results li.deleted-item{opacity:.5;text-decoration:line-through}
.deleted-banner{background:rgba(220,38,38,.1);border:1px solid var(--bad);color:var(--bad);padding:7px 10px;border-radius:7px;font-size:12.5px;display:flex;justify-content:space-between;align-items:center;gap:8px}

main{flex:1;display:flex;min-height:0;position:relative}
#explore{display:flex;flex:1;min-width:0;min-height:0}
#side{width:295px;border-right:1px solid var(--line);display:flex;flex-direction:column;background:var(--panel);transition:width .2s}
#side.collapsed{width:0;overflow:hidden;border-right:0}
#side .ctl{padding:10px;display:flex;flex-direction:column;gap:7px;border-bottom:1px solid var(--line)}
#side input,#side select,.bar select,.bar input{padding:6px 9px;border:1px solid var(--line);border-radius:7px;background:var(--bg);color:var(--fg);outline:none}
#side input:focus,#side select:focus,.bar input:focus{border-color:var(--accent)}
.quick-row{display:flex;gap:5px;flex-wrap:wrap}
.chip{font-size:11.5px;padding:3px 8px;border-radius:99px;border:1px solid var(--line);background:var(--bg);cursor:pointer;color:var(--muted);transition:.15s}
.chip:hover,.chip.on{border-color:var(--accent);color:var(--accent);background:var(--accent-soft)}
#results{overflow:auto;flex:1;margin:0;padding:0;list-style:none}
#results li{padding:8px 10px;border-bottom:1px solid var(--line);cursor:pointer;display:flex;align-items:flex-start;gap:7px;transition:background .1s}
#results li:hover{background:var(--panel2)}
#results li.on{background:var(--accent-soft);border-left:3px solid var(--accent);padding-left:7px}
#results .k{font-size:10.5px;padding:1px 6px;border-radius:99px;color:#fff;white-space:nowrap;margin-top:2px;font-weight:600}
#results .lbl-txt{flex:1;min-width:0;word-break:break-word;font-size:13px}
#results .deg{font-size:11px;color:var(--muted);white-space:nowrap;margin-top:2px}

#view{flex:1;display:flex;min-width:0;position:relative}
#canvas{flex:1;min-width:0;position:relative;background:radial-gradient(circle at 1px 1px,var(--line) 1px,transparent 0) 0 0/24px 24px;overflow:hidden;user-select:none}
svg{width:100%;height:100%;display:block;cursor:grab}
svg.panning{cursor:grabbing}
svg .edge-line{fill:none;stroke-opacity:.55;transition:stroke-opacity .15s,stroke-width .15s}
svg .edge-line.dim{stroke-opacity:.12}
svg .edge-line.hi{stroke-opacity:1;stroke-width:2.5}
svg .edge-lbl{font-size:10px;fill:var(--muted);pointer-events:none;paint-order:stroke;stroke:var(--bg);stroke-width:3px;stroke-linejoin:round}
svg .edge-lbl.dim{opacity:.15}
svg .node-g{cursor:pointer}
svg .node-g circle{stroke:var(--panel);stroke-width:2;transition:r .15s,stroke-width .15s,opacity .15s}
svg .node-g.center circle{stroke:var(--fg);stroke-width:3}
svg .node-g.selected circle{stroke:var(--accent);stroke-width:3.5}
svg .node-g.dim{opacity:.18}
svg .node-g text{font-size:11px;fill:var(--fg);pointer-events:none;paint-order:stroke;stroke:var(--bg);stroke-width:3.5px;stroke-linejoin:round;font-weight:500}
svg .node-g.center text{font-size:12.5px;font-weight:700}

.canvas-top{position:absolute;top:10px;left:10px;right:10px;display:flex;justify-content:space-between;align-items:flex-start;pointer-events:none;gap:8px;flex-wrap:wrap}
.toolbar{pointer-events:auto;display:flex;gap:6px;align-items:center;background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:5px 8px;box-shadow:var(--shadow);flex-wrap:wrap}
.toolbar label{font-size:12px;color:var(--muted);display:flex;align-items:center;gap:4px}
.toolbar select{padding:3px 6px;border:1px solid var(--line);border-radius:6px;background:var(--bg);font-size:12px}
.hist-bar{pointer-events:auto;display:flex;gap:4px;align-items:center;background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:4px 7px;box-shadow:var(--shadow);max-width:45vw;overflow:hidden}
.crumb{font-size:12px;color:var(--accent);cursor:pointer;white-space:nowrap;max-width:140px;overflow:hidden;text-overflow:ellipsis}
.crumb:hover{text-decoration:underline}

.pred-bar{position:absolute;top:54px;left:10px;pointer-events:auto;display:flex;gap:4px;flex-wrap:wrap;max-width:calc(100% - 20px)}
.pchip{font-size:11px;padding:2px 8px;border-radius:99px;border:1px solid var(--line);background:var(--panel);cursor:pointer;color:var(--fg);box-shadow:0 1px 4px rgba(0,0,0,.06);opacity:.92}
.pchip.off{opacity:.42;text-decoration:line-through;color:var(--muted)}

.legend{display:flex;gap:8px 12px;flex-wrap:wrap;font-size:11.5px;position:absolute;left:10px;bottom:10px;background:var(--panel);padding:6px 10px;border-radius:8px;border:1px solid var(--line);box-shadow:var(--shadow);max-width:calc(100% - 20px)}
.legend-item{display:inline-flex;align-items:center;gap:4px;cursor:pointer}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%}

#detail{width:420px;border-left:1px solid var(--line);overflow:auto;padding:14px;background:var(--panel);display:flex;flex-direction:column;gap:8px}
#detail h2{font-size:16px;margin:0;line-height:1.3}
.muted{color:var(--muted)}
.id-row{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:12px;color:var(--muted)}
.id-row code{background:var(--bg);padding:2px 6px;border-radius:5px;border:1px solid var(--line);font-size:11px;word-break:break-all}
.thumbs{display:grid;grid-template-columns:repeat(4,1fr);gap:5px;margin:4px 0}
.thumbs img{width:100%;aspect-ratio:1;object-fit:cover;border-radius:6px;background:var(--line);cursor:zoom-in;transition:transform .15s}
.thumbs img:hover{transform:scale(1.04)}
.edge{border:1px solid var(--line);border-radius:8px;padding:8px 10px;margin:5px 0;background:var(--panel2)}
.edge.m1{border-color:var(--ok);background:rgba(22,163,74,.06)}.edge.m2{border-color:var(--bad);background:rgba(220,38,38,.06)}
.edge .t{display:flex;gap:6px;align-items:baseline;flex-wrap:wrap}
.pred{font-weight:600;font-size:12px}
.lnk{color:var(--accent);cursor:pointer;font-weight:500}.lnk:hover{text-decoration:underline}
.ev{font-size:12px;color:var(--muted);margin-top:4px;line-height:1.4}
.src{font-size:10.5px;border:1px solid var(--line);border-radius:4px;padding:0 5px;background:var(--panel)}
.src.article{border-color:var(--fact);color:var(--fact)}.src.gaz{border-color:var(--place);color:var(--place)}
.mk{margin-left:auto;display:flex;gap:4px}
.mk button{border:1px solid var(--line);background:var(--panel);color:var(--fg);border-radius:5px;padding:1px 8px;cursor:pointer;font-size:12px;font-weight:600}
.m1 .mk [data-v="1"]{background:var(--ok);color:#fff;border-color:var(--ok)}
.m2 .mk [data-v="2"]{background:var(--bad);color:#fff;border-color:var(--bad)}

#check,#stats-tab{flex:1;overflow:auto;padding:16px 20px;display:none}
.bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
.bar button{padding:6px 12px;border-radius:7px;border:1px solid var(--line);background:var(--panel);cursor:pointer}
.stats-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px 16px;box-shadow:0 1px 4px rgba(0,0,0,.04)}
.card h3{margin:0 0 12px;font-size:14px}
.bar-row{display:flex;align-items:center;gap:8px;margin:6px 0;font-size:12.5px}
.bar-lbl{width:155px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bar-track{flex:1;height:10px;background:var(--bg);border-radius:99px;overflow:hidden}
.bar-fill{height:100%;border-radius:99px}
.bar-val{width:60px;text-align:right;color:var(--muted);font-variant-numeric:tabular-nums}

#lightbox{position:fixed;inset:0;background:rgba(0,0,0,.82);display:none;align-items:center;justify-content:center;z-index:100;cursor:zoom-out;padding:24px}
#lightbox img{max-width:92vw;max-height:90vh;border-radius:10px;box-shadow:0 12px 40px rgba(0,0,0,.6)}

@media (max-width:960px){
  #explore{flex-direction:column}
  #side{width:auto;max-height:28vh;border-right:0;border-bottom:1px solid var(--line)}
  #view{flex-direction:column}
  #detail{width:auto;max-height:36vh;border-left:0;border-top:1px solid var(--line)}
}
</style></head><body>
<header>
  <h1><span class="badge-dot"></span>Graph Explorer</h1>
  <div class="tabs" role="tablist">
    <button role="tab" aria-selected="true" data-tab="explore">Khám phá Graph</button>
    <button role="tab" aria-selected="false" data-tab="check">Chấm cạnh</button>
    <button role="tab" aria-selected="false" data-tab="stats">Thống kê</button>
  </div>
  <span class="stat" id="stat"></span>
  <div class="hdr-right">
    <span class="stat" id="prog"></span>
    <button class="btn" id="toggle-side" title="Ẩn/hiện danh sách node">☰ Danh sách</button>
    <button class="btn" id="theme-btn" title="Đổi giao diện Sáng/Tối">🌙 Tối</button>
    <button class="btn" id="dl-del" title="Tải danh sách node đã xóa">⬇ CSV node xóa</button>
    <button class="btn primary" id="dl">⬇ Tải CSV đã chấm</button>
  </div>
</header>
<main>
<section id="explore">
  <aside id="side">
    <div class="ctl">
      <input id="q" type="search" placeholder="Tìm node (có dấu / không dấu)…" autocomplete="off">
      <select id="kind"><option value="">Mọi loại node</option></select>
      <div class="quick-row">
        <button class="chip" id="btn-rand" title="Chọn ngẫu nhiên một địa điểm">🎲 Ngẫu nhiên</button>
        <button class="chip" id="btn-top" title="Sắp xếp theo số kết nối">🔥 Nhiều cạnh nhất</button>
        <button class="chip" id="btn-show-del" title="Hiện các node đã đánh dấu xóa">🗑 Đã xóa (<span id="del-cnt">0</span>)</button>
      </div>
    </div>
    <ul id="results"></ul>
  </aside>
  <div id="view">
    <div id="canvas">
      <svg id="svg">
        <defs>
          <marker id="arr" viewBox="0 -5 10 10" refX="18" refY="0" markerWidth="6" markerHeight="6" orient="auto">
            <path d="M0,-4L9,0L0,4Z" fill="var(--muted)" opacity="0.75"></path>
          </marker>
          <marker id="arr-hi" viewBox="0 -5 10 10" refX="18" refY="0" markerWidth="6" markerHeight="6" orient="auto">
            <path d="M0,-4L9,0L0,4Z" fill="var(--accent)"></path>
          </marker>
        </defs>
        <g id="viewport"></g>
      </svg>
      <div class="canvas-top">
        <div class="toolbar">
          <label>Độ sâu
            <select id="depth">
              <option value="1" selected>1-hop</option>
              <option value="2">2-hop</option>
            </select>
          </label>
          <label>Bố cục
            <select id="layout">
              <option value="force" selected>Force (Lực)</option>
              <option value="radial">Radial (Tròn)</option>
            </select>
          </label>
          <label>Tối đa
            <select id="maxnodes">
              <option value="40">40 node</option>
              <option value="70" selected>70 node</option>
              <option value="120">120 node</option>
            </select>
          </label>
          <button class="btn" id="z-in" title="Phóng to">+</button>
          <button class="btn" id="z-out" title="Thu nhỏ">−</button>
          <button class="btn" id="z-fit" title="Căn giữa vừa màn hình">⊡ Vừa khung</button>
        </div>
        <div class="hist-bar" id="hist-bar">
          <button class="btn" id="hist-back" disabled title="Quay lại">←</button>
          <button class="btn" id="hist-fwd" disabled title="Tiến tới">→</button>
          <span id="crumbs" style="display:flex;gap:4px;align-items:center;overflow:hidden"></span>
        </div>
      </div>
      <div class="pred-bar" id="pred-bar"></div>
      <div class="legend" id="legend"></div>
    </div>
    <div id="detail"><p class="muted">Chọn một node bên trái, hoặc bấm vào node trên đồ thị.</p></div>
  </div>
</section>
<section id="check">
  <div class="bar">
    <select id="cpred"></select>
    <select id="csrc"></select>
    <select id="cstate"><option value="">Tất cả</option><option value="todo">Chưa chấm</option><option value="1">Đã chấm 1 (Đúng)</option><option value="2">Đã chấm 2 (Sai)</option></select>
    <input id="cq" type="search" placeholder="Lọc theo chữ…">
    <span class="stat" id="ccount"></span>
  </div>
  <div id="clist"></div>
  <div class="bar"><button id="more">Xem thêm</button></div>
</section>
<section id="stats-tab">
  <div class="stats-grid" id="stats-grid"></div>
</section>
</main>
<div id="lightbox"><img id="lb-img" src="" alt=""></div>
<script>
const D=__DATA__;
const KV={
  entity:"entity (địa điểm)",group:"nhóm",type:"loại",scope:"phạm vi",member:"thành viên",
  place:"tỉnh / vùng",place_group:"cụm địa danh",admin:"hành chính (xã/quận)",
  org:"tổ chức",person:"nhân vật",year:"năm",superlative:"so sánh nhất",
  value:"giá trị / số liệu",text:"tên khác / địa chỉ",fact:"từ bài báo"
};
const PV={
  INSTANCE_OF:"thuộc nhóm",SUBCLASS_OF:"là loại",HAS_SCOPE:"phạm vi",LISTS:"liệt kê",
  MEMBER_OF:"là thành viên",LOCATED_IN:"nằm ở",CHILD_OF:"trực thuộc",ALIAS:"tên khác",HAS_FEATURE:"đặc điểm",
  PART_OF:"thuộc về (bài báo)",ADDRESS:"địa chỉ (bài báo)",BUILT_BY:"do ai đầu tư/xây",
  YEAR_BUILT:"năm xây",SUPERLATIVE:"nổi bật / nhất",COMMEMORATES:"tưởng niệm / thờ",
  SAME_PLACE:"cùng địa điểm",HAS_FACT:"thông tin (wiki/bài)"
};
const fold=s=>String(s||"").normalize("NFD").replace(/[\u0300-\u036f]/g,"").replace(/đ/g,"d").replace(/Đ/g,"D").toLowerCase();
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const N=D.nodes, E=D.edges, out={}, inn={};
E.forEach((e,i)=>{(out[e[0]]=out[e[0]]||[]).push(i);(inn[e[2]]=inn[e[2]]||[]).push(i)});
const deg=id=>(out[id]?out[id].length:0)+(inn[id]?inn[id].length:0);
const key=i=>E[i][0]+"|"+E[i][1]+"|"+E[i][2];
const srcCls=s=>s==="article"?"article":String(s).includes("gazetteer")?"gaz":"";
const srcVi=s=>({article:"bài báo",entity_name:"tên entity","entity_name+gazetteer":"bảng địa danh",leaf_label:"leaf_label","entity_name+leaf_label":"tên + leaf_label"}[s]||s);
const label=id=>N[id]?N[id].l:id;

// Theme
const root=document.documentElement;
let theme=localStorage.getItem("graph-theme")||(window.matchMedia("(prefers-color-scheme:dark)").matches?"dark":"light");
function applyTheme(t){theme=t;root.setAttribute("data-theme",t);localStorage.setItem("graph-theme",t);document.getElementById("theme-btn").textContent=t==="dark"?"☀️ Sáng":"🌙 Tối"}
applyTheme(theme);
document.getElementById("theme-btn").onclick=()=>applyTheme(theme==="dark"?"light":"dark");

// Marks & Deleted nodes
let marks={};try{marks=JSON.parse(localStorage.getItem("graph-marks")||"{}")}catch(e){}
let deletedNodes={};try{deletedNodes=JSON.parse(localStorage.getItem("graph-deleted-nodes")||"{}")}catch(e){}
let showDeleted=false;
function save(){try{localStorage.setItem("graph-marks",JSON.stringify(marks))}catch(e){};prog()}
function saveDeleted(){try{localStorage.setItem("graph-deleted-nodes",JSON.stringify(deletedNodes))}catch(e){};prog()}
function prog(){
  const v=Object.values(marks),dc=Object.keys(deletedNodes).length;
  document.getElementById("prog").textContent=`Đã chấm ${v.length} (${v.filter(x=>x==="1").length} đúng · ${v.filter(x=>x==="2").length} sai) · Đã xóa ${dc} node`;
  document.getElementById("del-cnt").textContent=dc;
  document.getElementById("dl-del").disabled=dc===0;
}
prog();

// Stats & filters
const kinds=[...new Set(Object.values(N).map(n=>n.k))];
const preds=[...new Set(E.map(e=>e[1]))];
const srcs=[...new Set(E.map(e=>e[3]))];
document.getElementById("stat").textContent=`${Object.keys(N).length.toLocaleString()} node · ${E.length.toLocaleString()} cạnh`;
const kindSel=document.getElementById("kind");
kinds.sort((a,b)=>(KV[a]||a).localeCompare(KV[b]||b)).forEach(k=>kindSel.add(new Option(`${KV[k]||k}`,k)));
document.getElementById("legend").innerHTML=kinds.map(k=>`<span class="legend-item" data-k="${k}"><span class="dot" style="background:var(--${k},var(--text))"></span>${KV[k]||k}</span>`).join("")+`<span class="muted">--- từ bài báo</span>`;

// Sidebar search
const ids=Object.keys(N), folded=ids.map(id=>fold(N[id].l));
let currentId=null, selectedId=null;
function search(){
  const q=fold(document.getElementById("q").value.trim()),k=kindSel.value,res=[];
  for(let i=0;i<ids.length&&res.length<300;i++){
    const id=ids[i];
    if(!showDeleted&&deletedNodes[id])continue;
    if(k&&N[id].k!==k)continue;
    if(!q||folded[i].includes(q))res.push(id);
  }
  res.sort((a,b)=>deg(b)-deg(a));
  document.getElementById("results").innerHTML=res.map(id=>`<li class="${id===currentId?"on":""}${deletedNodes[id]?" deleted-item":""}" data-id="${esc(id)}"><span class="k" style="background:var(--${N[id].k},var(--text))">${esc(N[id].k)}</span><span class="lbl-txt">${esc(N[id].l)}</span><span class="deg">${deg(id)}</span></li>`).join("");
}
document.getElementById("q").oninput=search;
kindSel.onchange=search;
document.getElementById("results").onclick=e=>{const li=e.target.closest("li");if(li)navigate(li.dataset.id)};
document.getElementById("toggle-side").onclick=()=>document.getElementById("side").classList.toggle("collapsed");
document.getElementById("btn-rand").onclick=()=>{
  const ents=ids.filter(id=>!deletedNodes[id]&&N[id].k==="entity"&&deg(id)>=2);
  if(ents.length)navigate(ents[Math.floor(Math.random()*ents.length)]);
};
document.getElementById("btn-top").onclick=()=>{document.getElementById("q").value="";kindSel.value="entity";search()};
document.getElementById("btn-show-del").onclick=()=>{showDeleted=!showDeleted;document.getElementById("btn-show-del").classList.toggle("on",showDeleted);search()};
document.getElementById("legend").onclick=e=>{const it=e.target.closest("[data-k]");if(it){kindSel.value=kindSel.value===it.dataset.k?"":it.dataset.k;search()}};

// History
const hist=[];let histIdx=-1;
function navigate(id){
  if(!N[id])return;
  if(hist[histIdx]!==id){hist.splice(histIdx+1);hist.push(id);histIdx=hist.length-1}
  updateHistUI();
  show(id,true);
}
function updateHistUI(){
  document.getElementById("hist-back").disabled=histIdx<=0;
  document.getElementById("hist-fwd").disabled=histIdx>=hist.length-1;
  const start=Math.max(0,histIdx-3),slice=hist.slice(start,histIdx+1);
  document.getElementById("crumbs").innerHTML=slice.map((id,idx)=>(idx>0?'<span class="muted">›</span>':'')+`<span class="crumb" data-h="${start+idx}" title="${esc(label(id))}">${esc(label(id))}</span>`).join("");
}
document.getElementById("hist-back").onclick=()=>{if(histIdx>0){histIdx--;updateHistUI();show(hist[histIdx],true)}};
document.getElementById("hist-fwd").onclick=()=>{if(histIdx<hist.length-1){histIdx++;updateHistUI();show(hist[histIdx],true)}};
document.getElementById("crumbs").onclick=e=>{const c=e.target.closest("[data-h]");if(c){histIdx=+c.dataset.h;updateHistUI();show(hist[histIdx],true)}};

// Detail panel
function edgeHtml(i,from){
  const e=E[i],other=e[0]===from?e[2]:e[0],dir=e[0]===from?"→":"←",m=marks[key(i)]||"";
  return `<div class="edge ${m?"m"+m:""}" data-i="${i}"><div class="t"><span class="pred">${dir} ${PV[e[1]]||e[1]}</span><span class="lnk" data-go="${esc(other)}">${esc(label(other))}</span>
  <span class="src ${srcCls(e[3])}">${esc(srcVi(e[3]))}</span><span class="mk"><button data-v="1" title="Đúng">1</button><button data-v="2" title="Sai">2</button></span></div>
  ${e[4]||e[5]?`<div class="ev">${esc(e[4]).slice(0,400)}${e[5]?` · <a href="${esc(e[5])}" target="_blank" rel="noopener">bài gốc</a>`:""}</div>`:""}</div>`;
}
function renderDetail(id){
  selectedId=id;
  const n=N[id];if(!n)return;
  const isDel=!!deletedNodes[id];
  const o=out[id]||[],i=inn[id]||[],th=D.thumbs[id]||[];
  let h=(isDel?`<div class="deleted-banner"><span>Node này đang được đánh dấu xóa</span><button class="btn" data-del="${esc(id)}">↩ Khôi phục</button></div>`:"")+
  `<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;flex-wrap:wrap">
    <h2 style="flex:1;min-width:180px${isDel?";text-decoration:line-through;opacity:.65":""}">${esc(n.l)}</h2>
    <div style="display:flex;gap:5px;flex-shrink:0">
      ${id!==currentId&&!isDel?`<button class="btn primary" data-center="${esc(id)}">🎯 Tâm</button>`:""}
      <button class="btn ${isDel?"":"danger"}" data-del="${esc(id)}" title="${isDel?"Khôi phục node":"Xóa node khỏi graph"}">${isDel?"↩ Khôi phục":"🗑 Xóa node"}</button>
    </div>
  </div>
  <div class="id-row"><span class="k" style="background:var(--${n.k},var(--text));color:#fff;padding:1px 7px;border-radius:99px">${esc(KV[n.k]||n.k)}</span>
  <span>${deg(id)} kết nối</span>${n.n?`<span>· ${n.n} ảnh</span>`:""}
  <code>${esc(id)}</code></div>`;
  if(th.length)h+=`<div class="thumbs">${th.map(t=>`<img loading="lazy" referrerpolicy="no-referrer" src="${esc(t)}" alt="">`).join("")}</div>`;
  const groups={};[...o,...i].forEach(x=>{(groups[E[x][1]]=groups[E[x][1]]||[]).push(x)});
  for(const p of Object.keys(groups)){
    const L=groups[p];
    h+=`<h3 style="font-size:13px;margin:10px 0 4px">${PV[p]||p} (${L.length})</h3>`+L.slice(0,150).map(x=>edgeHtml(x,id)).join("")+(L.length>150?`<p class="muted">… còn ${L.length-150} cạnh</p>`:"");
  }
  document.getElementById("detail").innerHTML=h;
}

// Interactive Graph Canvas (Pan/Zoom + Force/Radial)
const svg=document.getElementById("svg"),vp=document.getElementById("viewport");
let tf={x:0,y:0,k:1},hiddenPreds=new Set(),simTimer=null,simNodes=[],simEdges=[];

function applyTf(){vp.setAttribute("transform",`translate(${tf.x},${tf.y}) scale(${tf.k})`)}
function resetView(){
  const W=svg.clientWidth||800,H=svg.clientHeight||600;
  tf={x:W/2,y:H/2,k:1};applyTf();
}
document.getElementById("z-in").onclick=()=>{tf.k=Math.min(4,tf.k*1.25);applyTf()};
document.getElementById("z-out").onclick=()=>{tf.k=Math.max(0.2,tf.k/1.25);applyTf()};
document.getElementById("z-fit").onclick=resetView;

svg.addEventListener("wheel",e=>{
  e.preventDefault();
  const rect=svg.getBoundingClientRect(),mx=e.clientX-rect.left,my=e.clientY-rect.top;
  const factor=e.deltaY<0?1.12:0.89,nk=Math.max(0.18,Math.min(5,tf.k*factor));
  tf.x=mx-(mx-tf.x)*(nk/tf.k);
  tf.y=my-(my-tf.y)*(nk/tf.k);
  tf.k=nk;applyTf();
},{passive:false});

let panStart=null,dragNode=null;
svg.addEventListener("mousedown",e=>{
  const ng=e.target.closest(".node-g");
  if(ng){
    const nid=ng.dataset.nid;
    dragNode=simNodes.find(n=>n.id===nid);
    if(dragNode){dragNode.fx=dragNode.x;dragNode.fy=dragNode.y;dragNode.moved=false}
    return;
  }
  panStart={x:e.clientX-tf.x,y:e.clientY-tf.y};
  svg.classList.add("panning");
});
window.addEventListener("mousemove",e=>{
  if(dragNode){
    const rect=svg.getBoundingClientRect();
    dragNode.fx=(e.clientX-rect.left-tf.x)/tf.k;
    dragNode.fy=(e.clientY-rect.top-tf.y)/tf.k;
    dragNode.x=dragNode.fx;dragNode.y=dragNode.fy;
    dragNode.moved=true;
    renderSimPositions();
    return;
  }
  if(panStart){tf.x=e.clientX-panStart.x;tf.y=e.clientY-panStart.y;applyTf()}
});
window.addEventListener("mouseup",()=>{
  if(dragNode){dragNode.fx=null;dragNode.fy=null;dragNode=null}
  if(panStart){panStart=null;svg.classList.remove("panning")}
});

function show(id,recenter=true){
  if(!N[id])return;
  if(recenter){currentId=id;document.querySelectorAll("#results li").forEach(li=>li.classList.toggle("on",li.dataset.id===id))}
  renderDetail(id);
  if(recenter)buildGraph(id);
}

function buildGraph(centerId){
  if(simTimer){cancelAnimationFrame(simTimer);simTimer=null}
  const depth=+document.getElementById("depth").value;
  const maxN=+document.getElementById("maxnodes").value;
  const layout=document.getElementById("layout").value;

  const nodeSet=new Set([centerId]),frontier=[centerId],edgeIdxs=new Set(),presentPreds=new Set();
  for(let d=0;d<depth;d++){
    const next=[];
    for(const u of frontier){
      for(const ei of [...(out[u]||[]),...(inn[u]||[])]){
        const e=E[ei];
        if(deletedNodes[e[0]]||deletedNodes[e[2]])continue;
        presentPreds.add(e[1]);
        if(hiddenPreds.has(e[1]))continue;
        const v=e[0]===u?e[2]:e[0];
        if(!nodeSet.has(v)){
          if(nodeSet.size>=maxN)continue;
          nodeSet.add(v);next.push(v);
        }
        if(nodeSet.has(e[0])&&nodeSet.has(e[2]))edgeIdxs.add(ei);
      }
    }
    frontier.length=0;frontier.push(...next);
  }
  // Include edges between already-selected nodes
  for(const u of nodeSet){
    for(const ei of (out[u]||[])){
      const e=E[ei];
      if(!deletedNodes[e[0]]&&!deletedNodes[e[2]]&&!hiddenPreds.has(e[1])&&nodeSet.has(e[2]))edgeIdxs.add(ei);
    }
  }

  // Predicate filter chips
  const pbar=document.getElementById("pred-bar");
  pbar.innerHTML=[...presentPreds].map(p=>`<button class="pchip ${hiddenPreds.has(p)?"off":""}" data-p="${esc(p)}">${esc(PV[p]||p)}</button>`).join("");

  const arr=[...nodeSet];
  const R0=Math.min(svg.clientWidth||800,svg.clientHeight||600)*0.34;
  simNodes=arr.map((nid,idx)=>{
    if(nid===centerId)return {id:nid,x:0,y:0,vx:0,vy:0,r:17,center:true};
    const ang=2*Math.PI*(idx)/(Math.max(1,arr.length-1));
    const rad=layout==="radial"?R0*(0.75+0.25*(idx%2)):R0*(0.5+0.5*Math.random());
    const r=Math.max(7,Math.min(14,6+Math.log2(deg(nid)+1)*1.4));
    return {id:nid,x:rad*Math.cos(ang),y:rad*Math.sin(ang),vx:0,vy:0,r,center:false};
  });
  const byId=Object.fromEntries(simNodes.map(n=>[n.id,n]));
  simEdges=[...edgeIdxs].map(ei=>{const e=E[ei];return {s:byId[e[0]],t:byId[e[2]],p:e[1],art:e[3]==="article",ei}});

  // Render SVG DOM once
  let html="";
  simEdges.forEach((ed,idx)=>{
    html+=`<path class="edge-line" data-ei="${idx}" data-s="${esc(ed.s.id)}" data-t="${esc(ed.t.id)}" stroke="var(--muted)" stroke-width="1.4" ${ed.art?'stroke-dasharray="5 4"':""} marker-end="url(#arr)"/>`;
    if(simEdges.length<=45){
      html+=`<text class="edge-lbl" data-el="${idx}" text-anchor="middle">${esc(PV[ed.p]||ed.p)}</text>`;
    }
  });
  simNodes.forEach(n=>{
    const k=N[n.id]?N[n.id].k:"text",lab=label(n.id),short=lab.length>30?lab.slice(0,29)+"…":lab;
    html+=`<g class="node-g ${n.center?"center":""}" data-nid="${esc(n.id)}">
      <circle r="${n.r}" fill="var(--${k},var(--text))"><title>${esc(lab)} (${KV[k]||k})</title></circle>
      <text y="${n.r+13}" text-anchor="middle">${esc(short)}</text>
    </g>`;
  });
  vp.innerHTML=html;
  resetView();
  renderSimPositions();

  if(layout==="force"&&simNodes.length>1){
    let step=0;
    function tick(){
      const alpha=Math.max(0.05,1-step/120);
      for(let i=0;i<simNodes.length;i++){
        const a=simNodes[i];
        for(let j=i+1;j<simNodes.length;j++){
          const b=simNodes[j];
          let dx=b.x-a.x,dy=b.y-a.y,d2=dx*dx+dy*dy+1;
          if(d2<90000){
            const f=1800/d2*alpha,d=Math.sqrt(d2),fx=dx/d*f,fy=dy/d*f;
            if(!a.center&&a.fx==null){a.vx-=fx;a.vy-=fy}
            if(!b.center&&b.fx==null){b.vx+=fx;b.vy+=fy}
          }
        }
      }
      for(const ed of simEdges){
        const a=ed.s,b=ed.t,dx=b.x-a.x,dy=b.y-a.y,d=Math.sqrt(dx*dx+dy*dy)||1,target=135;
        const f=(d-target)*0.03*alpha,fx=dx/d*f,fy=dy/d*f;
        if(!a.center&&a.fx==null){a.vx+=fx;a.vy+=fy}
        if(!b.center&&b.fx==null){b.vx-=fx;b.vy-=fy}
      }
      for(const n of simNodes){
        if(n.center||n.fx!=null)continue;
        n.vx=(n.vx-n.x*0.004)*0.78;
        n.vy=(n.vy-n.y*0.004)*0.78;
        n.x+=n.vx;n.y+=n.vy;
      }
      renderSimPositions();
      step++;
      if(step<120)simTimer=requestAnimationFrame(tick);
    }
    simTimer=requestAnimationFrame(tick);
  }
}

function renderSimPositions(){
  const paths=vp.querySelectorAll(".edge-line"),lbls=vp.querySelectorAll(".edge-lbl"),nodes=vp.querySelectorAll(".node-g");
  simEdges.forEach((ed,idx)=>{
    const x1=ed.s.x,y1=ed.s.y,x2=ed.t.x,y2=ed.t.y;
    paths[idx].setAttribute("d",`M${x1.toFixed(1)},${y1.toFixed(1)}L${x2.toFixed(1)},${y2.toFixed(1)}`);
    if(lbls[idx]){lbls[idx].setAttribute("x",((x1+x2)/2).toFixed(1));lbls[idx].setAttribute("y",((y1+y2)/2-4).toFixed(1))}
  });
  simNodes.forEach((n,idx)=>{nodes[idx].setAttribute("transform",`translate(${n.x.toFixed(1)},${n.y.toFixed(1)})`)});
}

// Hover highlight & click on graph
vp.addEventListener("mouseover",e=>{
  const ng=e.target.closest(".node-g");if(!ng)return;
  const nid=ng.dataset.nid,adj=new Set([nid]);
  vp.querySelectorAll(".edge-line").forEach(p=>{
    const hit=p.dataset.s===nid||p.dataset.t===nid;
    p.classList.toggle("hi",hit);p.classList.toggle("dim",!hit);
    p.setAttribute("marker-end",hit?"url(#arr-hi)":"url(#arr)");
    if(hit){adj.add(p.dataset.s);adj.add(p.dataset.t)}
  });
  vp.querySelectorAll(".node-g").forEach(g=>g.classList.toggle("dim",!adj.has(g.dataset.nid)));
});
vp.addEventListener("mouseout",e=>{
  if(!e.target.closest(".node-g"))return;
  vp.querySelectorAll(".edge-line").forEach(p=>{p.classList.remove("hi","dim");p.setAttribute("marker-end","url(#arr)")});
  vp.querySelectorAll(".node-g").forEach(g=>g.classList.remove("dim"));
});
vp.addEventListener("click",e=>{
  const ng=e.target.closest(".node-g");if(!ng)return;
  const nid=ng.dataset.nid;
  if(dragNode&&dragNode.moved)return;
  vp.querySelectorAll(".node-g").forEach(g=>g.classList.toggle("selected",g.dataset.nid===nid));
  renderDetail(nid);
});
vp.addEventListener("dblclick",e=>{
  const ng=e.target.closest(".node-g");if(ng)navigate(ng.dataset.nid);
});

document.getElementById("pred-bar").onclick=e=>{
  const b=e.target.closest("[data-p]");if(!b)return;
  const p=b.dataset.p;
  hiddenPreds.has(p)?hiddenPreds.delete(p):hiddenPreds.add(p);
  if(currentId)buildGraph(currentId);
};
["depth","layout","maxnodes"].forEach(id=>document.getElementById(id).onchange=()=>{if(currentId)buildGraph(currentId)});

// Global click handlers
document.addEventListener("click",e=>{
  const go=e.target.closest("[data-go]");
  if(go){navigate(go.dataset.go);tab("explore");return}
  const cen=e.target.closest("[data-center]");
  if(cen){navigate(cen.dataset.center);return}
  const delBtn=e.target.closest("[data-del]");
  if(delBtn){
    const id=delBtn.dataset.del;
    if(deletedNodes[id]){delete deletedNodes[id]}else{deletedNodes[id]=1}
    saveDeleted();search();
    if(deletedNodes[id]&&id===currentId){
      const next=ids.find(x=>!deletedNodes[x]&&N[x].k==="entity")||ids.find(x=>!deletedNodes[x]);
      if(next)navigate(next);else{vp.innerHTML="";renderDetail(id)}
    }else{
      if(currentId)buildGraph(currentId);
      renderDetail(id);
    }
    return;
  }
  const mk=e.target.closest(".mk button");
  if(mk){
    const ed=mk.closest(".edge"),k=key(+ed.dataset.i);
    marks[k]===mk.dataset.v?delete marks[k]:marks[k]=mk.dataset.v;
    ed.className="edge "+(marks[k]?"m"+marks[k]:"");
    save();return;
  }
  const th=e.target.closest(".thumbs img");
  if(th){document.getElementById("lb-img").src=th.src;document.getElementById("lightbox").style.display="flex"}
});
document.getElementById("lightbox").onclick=()=>document.getElementById("lightbox").style.display="none";

// Check tab
const cp=document.getElementById("cpred"),cs=document.getElementById("csrc");
cp.add(new Option("Mọi quan hệ",""));preds.forEach(p=>cp.add(new Option(`${PV[p]||p} (${E.filter(e=>e[1]===p).length})`,p)));
cs.add(new Option("Mọi nguồn",""));srcs.forEach(p=>cs.add(new Option(srcVi(p),p)));
let limit=100;
function list(){
  const p=cp.value,sr=cs.value,st=document.getElementById("cstate").value,q=fold(document.getElementById("cq").value.trim());
  const L=[];
  E.forEach((e,i)=>{
    if(p&&e[1]!==p||sr&&e[3]!==sr)return;
    const m=marks[key(i)];
    if(st==="todo"&&m||st&&st!=="todo"&&m!==st)return;
    if(q&&!fold(label(e[0])+" "+label(e[2])+" "+e[4]).includes(q))return;
    L.push(i);
  });
  document.getElementById("ccount").textContent=`${L.length.toLocaleString()} cạnh`;
  document.getElementById("clist").innerHTML=L.slice(0,limit).map(i=>`<div style="margin-bottom:2px"><span class="lnk" data-go="${esc(E[i][0])}">${esc(label(E[i][0]))}</span></div>`+edgeHtml(i,E[i][0])).join("");
  document.getElementById("more").style.display=L.length>limit?"":"none";
}
[cp,cs,document.getElementById("cstate")].forEach(x=>x.onchange=()=>{limit=100;list()});
document.getElementById("cq").oninput=()=>{limit=100;list()};
document.getElementById("more").onclick=()=>{limit+=100;list()};

// Stats tab
function renderStats(){
  const kc={},pc={},sc={};
  Object.values(N).forEach(n=>kc[n.k]=(kc[n.k]||0)+1);
  E.forEach(e=>{pc[e[1]]=(pc[e[1]]||0)+1;sc[e[3]]=(sc[e[3]]||0)+1});
  const mkBars=(title,obj,mapLbl,colorFn)=>{
    const rows=Object.entries(obj).sort((a,b)=>b[1]-a[1]),max=rows[0]?rows[0][1]:1;
    return `<div class="card"><h3>${title}</h3>`+rows.map(([k,v])=>`<div class="bar-row"><span class="bar-lbl" title="${esc(mapLbl(k))}">${esc(mapLbl(k))}</span><div class="bar-track"><div class="bar-fill" style="width:${(v/max*100).toFixed(1)}%;background:${colorFn(k)}"></div></div><span class="bar-val">${v.toLocaleString()}</span></div>`).join("")+`</div>`;
  };
  document.getElementById("stats-grid").innerHTML=
    mkBars("Phân bố Node theo loại",kc,k=>KV[k]||k,k=>`var(--${k},var(--accent))`)+
    mkBars("Phân bố Cạnh theo quan hệ",pc,k=>PV[k]||k,()=>"var(--accent)")+
    mkBars("Nguồn bằng chứng (Evidence)",sc,k=>srcVi(k),k=>k==="article"?"var(--fact)":"var(--member)");
}

// Tabs & CSV
function tab(t){
  document.querySelectorAll(".tabs button").forEach(b=>b.setAttribute("aria-selected",b.dataset.tab===t));
  document.getElementById("explore").style.display=t==="explore"?"flex":"none";
  document.getElementById("check").style.display=t==="check"?"block":"none";
  document.getElementById("stats-tab").style.display=t==="stats"?"block":"none";
  if(t==="check")list();
  if(t==="stats")renderStats();
}
document.querySelectorAll(".tabs button").forEach(b=>b.onclick=()=>tab(b.dataset.tab));
document.getElementById("dl").onclick=()=>{
  const q=v=>'"'+String(v??"").replace(/"/g,'""')+'"';
  const rows=[["src","src_label","quan_he","dst","dst_label","nguon","bang_chung","url","dung (1/2)"].join(",")];
  E.forEach((e,i)=>{const m=marks[key(i)];if(m)rows.push([e[0],label(e[0]),e[1],e[2],label(e[2]),e[3],e[4],e[5]||"",m].map(q).join(","))});
  const a=document.createElement("a");a.href=URL.createObjectURL(new Blob(["\ufeff"+rows.join("\n")],{type:"text/csv"}));a.download="graph_checked.csv";a.click();
};
document.getElementById("dl-del").onclick=()=>{
  const q=v=>'"'+String(v??"").replace(/"/g,'""')+'"';
  const rows=[["node_id","kind","label","degree"].join(",")];
  Object.keys(deletedNodes).forEach(id=>{if(N[id])rows.push([id,N[id].k,N[id].l,deg(id)].map(q).join(","))});
  const a=document.createElement("a");a.href=URL.createObjectURL(new Blob(["\ufeff"+rows.join("\n")],{type:"text/csv"}));a.download="graph_deleted_nodes.csv";a.click();
};

search();
const start=ids.find(id=>N[id].k==="entity"&&fold(N[id].l).startsWith("nha tho chinh toa bui chu"))||ids.find(id=>N[id].k==="entity")||ids[0];
if(start)navigate(start);
</script></body></html>
"""

if __name__ == "__main__":
    print(json.dumps(write(), ensure_ascii=False, indent=1))
