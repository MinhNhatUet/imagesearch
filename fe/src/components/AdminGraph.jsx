import { useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, HelpCircle, Plus, Search, Trash2 } from "lucide-react";
import { adminAPI } from "../services/api";
import GraphCanvas, { kindColor, kindName } from "./GraphCanvas";
import { useToast } from "../context/ToastContext";

const FIXED = new Set(["id", "kind", "tenant_id"]);
// kinds present in the graph (Neo4j, 28/11), most useful first; "" = any kind (needs a name)
const KINDS = ["entity", "", "place_group", "place", "admin", "parish", "deanery", "person", "org", "dynasty",
  "type", "group", "member", "value", "text", "cell"];

const PREDICATES = ["PART_OF", "LOCATED_IN", "SAME_PLACE", "INSTANCE_OF", "THUOC_TON_GIAO", "THO", "TUONG_NIEM",
  "GAN_VOI", "THOI_KY", "TAC_GIA", "BUILT_BY", "YEAR_BUILT", "YEAR_COMPLETED", "THUOC"];

export default function AdminGraph() {
  const { showToast } = useToast();
  const [q, setQ] = useState("");
  const [kind, setKind] = useState("entity");
  const [results, setResults] = useState([]);
  const [more, setMore] = useState(false);
  const [node, setNode] = useState(null);
  const [edges, setEdges] = useState([]);
  const [draft, setDraft] = useState({});
  const [newKey, setNewKey] = useState("");
  const [newNode, setNewNode] = useState({ kind: "entity", label: "" });
  const [link, setLink] = useState({ predicate: "PART_OF", out: true, q: "", results: [] });
  const [canvas, setCanvas] = useState({ nodes: [], links: [] });
  const [depth, setDepth] = useState(1); // 1 step keeps the first view readable; double-click expands

  const gen = useRef(0); // bumped when the drawing is replaced, so answers for an older pick are dropped
  const addAround = async (id, d) => {
    const g = gen.current;
    const r = await run(() => adminAPI.getNeighborhood(id, d));
    if (!r || g !== gen.current) return;
    if (r.truncated) showToast("Nhiều node quá, chỉ hiện 600 node đầu.", "info");
    setCanvas((c) => {
      const nodes = new Map(c.nodes.map((n) => [n.id, n]));
      for (const n of r.nodes) nodes.set(n.id, n);
      const links = new Map(c.links.map((l) => [`${l.source}|${l.p}|${l.target}`, l]));
      for (const l of r.links) links.set(`${l.source}|${l.p}|${l.target}`, l);
      return { nodes: [...nodes.values()], links: [...links.values()] };
    });
  };

  // add a node and its relations to what the canvas already shows
  const merge = (r) => {
    setCanvas((c) => {
      const nodes = new Map(c.nodes.map((n) => [n.id, n]));
      nodes.set(r.node.id, { id: r.node.id, label: r.node.label, kind: r.node.kind });
      for (const e of r.edges) if (!nodes.has(e.id)) nodes.set(e.id, { id: e.id, label: e.label, kind: e.kind });
      const links = new Map(c.links.map((l) => [`${l.source}|${l.p}|${l.target}`, l]));
      for (const e of r.edges) {
        const [source, target] = e.out ? [r.node.id, e.id] : [e.id, r.node.id];
        links.set(`${source}|${e.p}|${target}`, { source, target, p: e.p });
      }
      return { nodes: [...nodes.values()], links: [...links.values()] };
    });
  };
  // picking from the list replaces the drawing: only that node and its neighbours are shown
  const show = (id) => { gen.current += 1; setCanvas({ nodes: [], links: [] }); open(id); addAround(id, depth); };
  const forget = (id) => setCanvas((c) => ({ nodes: c.nodes.filter((n) => n.id !== id),
    links: c.links.filter((l) => l.source !== id && l.target !== id) }));

  const run = async (fn, okText) => {
    try {
      const r = await fn();
      if (okText) showToast(okText, "success");
      return r;
    } catch (err) {
      showToast(err.message, "error");
      return null;
    }
  };
  // name search, or with an empty box the list of the chosen kind (entities by default), 50 at a time
  const search = async (e, append = false) => {
    e?.preventDefault();
    if (!q.trim() && !kind) { setResults([]); setMore(false); return; }
    const r = await run(() => adminAPI.searchNodes(q.trim(), kind, append ? results.length : 0));
    const items = r?.items || [];
    setResults(append ? [...results, ...items] : items);
    setMore(items.length === 50);
  };
  useEffect(() => { search(); }, [kind]); // eslint-disable-line react-hooks/exhaustive-deps
  const open = async (id) => {
    const g = gen.current;
    const r = await run(() => adminAPI.getNode(id));
    if (!r || g !== gen.current) return;
    setNode(r.node);
    setEdges(r.edges);
    merge(r);
    setDraft(Object.fromEntries(Object.entries(r.node.props).filter(([k]) => !FIXED.has(k)).map(([k, v]) => [k, String(v ?? "")])));
  };
  const save = async () => {
    const props = {};
    for (const [k, v] of Object.entries(draft)) {
      const old = node.props[k];
      if (String(old ?? "") !== v) props[k] = v === "" ? null : v;
    }
    if (!Object.keys(props).length) return;
    if (await run(() => adminAPI.editNode(node.id, props), "Đã lưu node.")) open(node.id);
  };
  const remove = async () => {
    if (!window.confirm(`Xóa node "${node.label}" và mọi liên kết của nó? Lần dựng graph sau vẫn giữ việc xóa này.`)) return;
    if (await run(() => adminAPI.deleteNode(node.id), "Đã xóa node.")) {
      setResults((rs) => rs.filter((x) => x.id !== node.id));
      forget(node.id);
      setNode(null);
    }
  };
  const createNode = async (e) => {
    e.preventDefault();
    if (!newNode.label.trim()) return;
    const r = await run(() => adminAPI.createNode(newNode.kind, newNode.label.trim()), "Đã thêm node.");
    if (r?.node) { setNewNode({ ...newNode, label: "" }); open(r.node.id); }
  };
  const findTarget = async (e) => {
    e.preventDefault();
    if (!link.q.trim()) return;
    const r = await run(() => adminAPI.searchNodes(link.q.trim()));
    setLink({ ...link, results: (r?.items || []).filter((x) => x.id !== node.id) });
  };
  const addEdge = async (target) => {
    const pred = link.predicate.trim().toUpperCase();
    const [src, dst] = link.out ? [node.id, target.id] : [target.id, node.id];
    if (await run(() => adminAPI.addEdge(src, pred, dst), "Đã thêm liên kết.")) {
      setLink({ ...link, q: "", results: [] });
      open(node.id);
    }
  };
  const deleteLink = async (src, p, dst, text) => {
    if (!window.confirm(`Xóa liên kết ${text}?`)) return;
    if (await run(() => adminAPI.deleteEdge(src, p, dst), "Đã xóa liên kết.")) {
      setCanvas((c) => ({ ...c, links: c.links.filter((l) => !(l.source === src && l.p === p && l.target === dst)) }));
      if (node) open(node.id);
    }
  };
  const removeEdge = (e) => {
    const [src, dst] = e.out ? [node.id, e.id] : [e.id, node.id];
    deleteLink(src, e.p, dst, `${e.p} với "${e.label}"`);
  };
  const connect = async (src, dst) => {
    const pred = link.predicate.trim().toUpperCase();
    if (!window.confirm(`Thêm liên kết ${pred} (chọn tên quan hệ ở ô "Thêm liên kết")?`)) return;
    if (await run(() => adminAPI.addEdge(src, pred, dst), "Đã thêm liên kết.")) {
      setCanvas((c) => ({ ...c, links: [...c.links, { source: src, target: dst, p: pred }] }));
      open(src);
    }
  };

  const box = "rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800";
  const input = "px-3 py-2 rounded-xl border border-slate-300 dark:border-slate-700 bg-transparent text-sm focus:outline-none focus:ring-2 focus:ring-son/40";
  const primary = "px-4 py-2 rounded-xl bg-son hover:bg-son-dark text-white shadow-sm shadow-son/30 hover:shadow-md hover:shadow-son/30 text-sm font-semibold";
  const chip = (k) => (
    <span className="inline-flex items-center gap-1 text-xs text-slate-500 dark:text-slate-400 shrink-0">
      <span className="w-2 h-2 rounded-full" style={{ background: kindColor(k) }} />{kindName(k)}
    </span>
  );
  const byPredicate = edges.reduce((g, e) => ((g[`${e.out ? "→" : "←"} ${e.p}`] ||= []).push(e), g), {});

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">Graph</h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">Chọn một địa danh để xem các node liên quan, rồi sửa thuộc tính hoặc liên kết.</p>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-[17rem_minmax(0,1fr)] 2xl:grid-cols-[18rem_minmax(0,1fr)_24rem]">
        {/* left: pick a node */}
        <aside className={`${box} p-3 flex flex-col gap-3 lg:h-[calc(100vh-10rem)] min-h-[420px]`}>
          <form onSubmit={search} className="space-y-2">
            <div className="relative">
              <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
              <input value={q} onChange={(e) => setQ(e.target.value)} onBlur={() => !q.trim() && search()}
                placeholder={kind ? `Lọc ${kindName(kind).toLowerCase()} theo tên` : "Tìm node theo tên"} aria-label="Tên node" className={`${input} w-full pl-9`} />
            </div>
            <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Loại node" className={`${input} w-full`}>
              {KINDS.map((k) => <option key={k} value={k}>{k ? kindName(k) : "Mọi loại (cần gõ tên)"}</option>)}
            </select>
          </form>
          <p className="text-xs text-slate-500 dark:text-slate-400 px-1">
            {q.trim() ? `Kết quả cho “${q.trim()}”` : kind ? `${kindName(kind)}, nhiều liên kết nhất trước` : "Gõ tên rồi Enter"}
          </p>
          <div className="flex-1 overflow-y-auto -mx-1 px-1 space-y-0.5">
            {results.map((r) => (
              <button key={r.id} onClick={() => show(r.id)}
                className={`w-full text-left px-2.5 py-2 rounded-xl text-sm transition ${node?.id === r.id ? "bg-son text-white" : "hover:bg-slate-100 dark:hover:bg-slate-800"}`}>
                <span className="block leading-snug">{r.label}</span>
                <span className={`flex items-center gap-2 mt-0.5 ${node?.id === r.id ? "[&_*]:text-white/80" : ""}`}>
                  {chip(r.kind)}
                  {r.degree != null && <span className="text-xs text-slate-400">{r.degree} liên kết</span>}
                </span>
              </button>
            ))}
            {more && <button onClick={() => search(null, true)} className="w-full mt-1 py-2 rounded-xl border border-slate-300 dark:border-slate-700 text-sm">Xem thêm</button>}
            {!results.length && <p className="text-sm text-slate-500 px-2 py-4">Không có node nào.</p>}
          </div>
          <details className="border-t border-slate-200 dark:border-slate-800 pt-2">
            <summary className="cursor-pointer text-sm font-medium px-1">Thêm node mới</summary>
            <form onSubmit={createNode} className="mt-2 space-y-2">
              <select value={newNode.kind} onChange={(e) => setNewNode({ ...newNode, kind: e.target.value })} aria-label="Loại node mới" className={`${input} w-full`}>
                {KINDS.filter(Boolean).map((k) => <option key={k} value={k}>{kindName(k)}</option>)}
              </select>
              <input value={newNode.label} onChange={(e) => setNewNode({ ...newNode, label: e.target.value })} placeholder="Tên node"
                aria-label="Tên node mới" maxLength={300} className={`${input} w-full`} />
              <button type="submit" className={`${primary} w-full inline-flex items-center justify-center gap-1`}><Plus className="w-4 h-4" /> Thêm node</button>
            </form>
          </details>
        </aside>

        {/* centre: the graph */}
        <section className="flex flex-col gap-2 min-w-0">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <label className="flex items-center gap-2">Mở rộng
              <select value={depth} onChange={(e) => setDepth(Number(e.target.value))} aria-label="Số bước" className={input}>
                {[1, 2, 3].map((d) => <option key={d} value={d}>{d} bước</option>)}
              </select>
            </label>
            <details className="relative">
              <summary className="list-none cursor-pointer inline-flex items-center gap-1 px-3 py-2 rounded-xl border border-slate-300 dark:border-slate-700">
                <HelpCircle className="w-4 h-4" /> Cách thao tác
              </summary>
              <ul className="absolute z-10 mt-2 w-80 p-3 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 shadow-lg space-y-1 text-sm">
                <li>Bấm node: xem chi tiết. Bấm đúp: mở rộng thêm một bước.</li>
                <li>Kéo node để di chuyển, kéo nền để dời, lăn chuột để phóng to.</li>
                <li>Giữ Shift rồi kéo từ node này sang node khác để nối.</li>
                <li>Bấm vào một cạnh để xóa liên kết đó.</li>
              </ul>
            </details>
            {canvas.nodes.length > 0 && (
              <button onClick={() => setCanvas({ nodes: [], links: [] })} className="ml-auto px-3 py-2 rounded-xl border border-slate-300 dark:border-slate-700">Xóa sơ đồ</button>
            )}
          </div>
          {canvas.nodes.length > 0 ? (
            <GraphCanvas className="h-[calc(100vh-13rem)] min-h-[460px]" nodes={canvas.nodes} links={canvas.links} selected={node?.id} onSelect={open}
              onExpand={(id) => { open(id); addAround(id, 1); }}
              onConnect={connect}
              onLinkClick={(l) => deleteLink(l.src, l.predicate, l.dst, `${l.srcLabel} —${l.predicate}→ ${l.dstLabel}`)} />
          ) : (
            <div className={`${box} h-[calc(100vh-13rem)] min-h-[460px] grid place-items-center text-center text-slate-500 p-6`}>
              <p>Chọn một địa danh ở cột trái để xem sơ đồ.</p>
            </div>
          )}
        </section>

        {/* right: the selected node */}
        {node && (
          <aside className={`${box} p-4 space-y-5 min-w-0 lg:col-span-2 2xl:col-span-1 2xl:h-[calc(100vh-10rem)] 2xl:overflow-y-auto`}>
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                {chip(node.kind)}
                <h2 className="text-lg font-semibold break-words mt-1">{node.label}</h2>
                <p className="text-xs text-slate-400 break-all">{node.id}</p>
              </div>
              <button onClick={remove} className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-red-300 text-red-600 text-xs font-semibold shrink-0">
                <Trash2 className="w-3.5 h-3.5" /> Xóa node
              </button>
            </div>

            <div className="space-y-2">
              <h3 className="font-semibold text-sm">Thuộc tính</h3>
              {Object.entries(draft).map(([k, v]) => (
                <label key={k} className="grid grid-cols-[7rem_1fr] gap-2 items-center text-sm">
                  <span className="text-slate-500 break-all">{k}</span>
                  <input value={v} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} className={input} />
                </label>
              ))}
              <div className="flex gap-2">
                <input value={newKey} onChange={(e) => setNewKey(e.target.value)} placeholder="thuộc tính mới (a-z, _)" aria-label="Tên thuộc tính mới" className={`${input} flex-1 min-w-0`} />
                <button type="button" className="px-3 py-2 rounded-xl border border-slate-300 dark:border-slate-700 text-sm"
                  onClick={() => { if (/^[a-z_][a-z0-9_]*$/.test(newKey) && !FIXED.has(newKey)) { setDraft({ ...draft, [newKey]: "" }); setNewKey(""); } }}>
                  Thêm
                </button>
                <button type="button" onClick={save} className={primary}>Lưu</button>
              </div>
              <p className="text-xs text-slate-500">Để trống một ô rồi Lưu là xóa thuộc tính đó.</p>
            </div>

            <div className="space-y-2">
              <h3 className="font-semibold text-sm">Liên kết ({edges.length})</h3>
              {Object.entries(byPredicate).map(([group, es]) => (
                <div key={group}>
                  <p className="text-xs font-medium text-son dark:text-red-300 mb-1">{group} ({es.length})</p>
                  <ul className="space-y-0.5 text-sm">
                    {es.map((e, i) => (
                      <li key={i} className="flex items-center gap-2 group">
                        <span className="w-2 h-2 rounded-full shrink-0" style={{ background: kindColor(e.kind) }} title={kindName(e.kind)} />
                        <button onClick={() => open(e.id)} className="text-left hover:underline truncate" title={e.src ? `nguồn: ${e.src}` : undefined}>{e.label}</button>
                        <button onClick={() => removeEdge(e)} aria-label={`Xóa liên kết với ${e.label}`} className="ml-auto text-slate-400 hover:text-red-600 shrink-0">
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>

            <details className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
              <summary className="cursor-pointer font-semibold text-sm">Thêm liên kết</summary>
              <div className="mt-3 space-y-2">
                <div className="flex flex-wrap gap-2">
                  <select value={link.out ? "out" : "in"} onChange={(e) => setLink({ ...link, out: e.target.value === "out" })} aria-label="Chiều" className={input}>
                    <option value="out">node này → node khác</option>
                    <option value="in">node khác → node này</option>
                  </select>
                  <input list="predicates" value={link.predicate} onChange={(e) => setLink({ ...link, predicate: e.target.value })}
                    aria-label="Tên quan hệ" placeholder="PART_OF" className={`${input} w-40`} />
                  <datalist id="predicates">{PREDICATES.map((p) => <option key={p} value={p} />)}</datalist>
                </div>
                <form onSubmit={findTarget} className="flex gap-2">
                  <input value={link.q} onChange={(e) => setLink({ ...link, q: e.target.value })} placeholder="Tìm node đích theo tên"
                    aria-label="Node đích" className={`${input} flex-1 min-w-0`} />
                  <button type="submit" className="px-3 py-2 rounded-xl border border-slate-300 dark:border-slate-700 text-sm">Tìm</button>
                </form>
                <div className="max-h-40 overflow-y-auto space-y-0.5">
                  {link.results.map((r) => (
                    <button key={r.id} onClick={() => addEdge(r)} className="flex w-full items-center gap-2 text-left px-2 py-1 rounded-lg text-sm hover:bg-slate-100 dark:hover:bg-slate-800">
                      {link.out ? <ArrowRight className="w-3.5 h-3.5 text-son shrink-0" /> : <ArrowLeft className="w-3.5 h-3.5 text-son shrink-0" />}
                      <span className="truncate">{r.label}</span> {chip(r.kind)}
                    </button>
                  ))}
                </div>
              </div>
            </details>
          </aside>
        )}
      </div>
    </div>
  );
}
