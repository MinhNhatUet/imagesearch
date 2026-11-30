import { useEffect, useRef, useState } from "react";
import { Check, Download, ExternalLink, FolderInput, HelpCircle, History, Search, Upload, X } from "lucide-react";
import { imagesAPI } from "../services/api";
import { useToast } from "../context/ToastContext";
import CsvImport from "./CsvImport";

// New images pushed by the offline flow (API, uploaded CSV, or files in work/incoming/) wait here for an
// admin. Yes = goes into search at the next pipeline run; No = never used. Backend: imgsearch.image_review.
const FILTERS = [
  { id: "pending", label: "Chờ duyệt" },
  { id: "yes", label: "Đã yes" },
  { id: "no", label: "Đã no" },
  { id: "all", label: "Tất cả" },
];
const VIA = { api: "API", upload: "tải lên", folder: "thư mục" };
const nf = new Intl.NumberFormat("vi-VN");
const when = (t) => (t ? new Date(t).toLocaleString("vi-VN", { dateStyle: "short", timeStyle: "short" }) : "");
const API_EXAMPLE = `POST /api/admin/incoming
X-Imgsearch-Token: <service token>
{"name": "lo-29-11", "items": [{"entity_id": "...", "entity_name": "Chùa Một Cột",
  "image_url": "https://...jpg", "mo_ta": "...", "page_url": "https://..."}]}`;

function Stat({ label, value, note, tone = "" }) {
  return (
    <div className="p-4 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
      <p className="text-sm text-slate-500">{label}</p>
      <p className={`text-2xl font-semibold mt-1 ${tone}`}>{value}</p>
      {note && <p className="text-xs text-slate-500 mt-1">{note}</p>}
    </div>
  );
}

function ImageCard({ row, onDecide, busy }) {
  const status = row.status;
  const btn = (value, on) =>
    `flex-1 inline-flex items-center justify-center gap-1 py-1.5 rounded-lg text-sm font-semibold border transition ${
      on
        ? value === "yes" ? "bg-emerald-600 border-emerald-600 text-white shadow-sm" : "bg-son border-son text-white shadow-sm"
        : "bg-white dark:bg-slate-900 border-slate-200 dark:border-slate-700 hover:border-slate-400"
    }`;
  return (
    <div className="mb-3 break-inside-avoid rounded-xl overflow-hidden bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
      <a href={row.image_url} target="_blank" rel="noreferrer" className="block relative bg-slate-200 dark:bg-slate-800">
        <img src={row.image_url} alt={row.mo_ta || row.entity_name} loading="lazy"
          style={row.width && row.height ? { aspectRatio: `${row.width} / ${row.height}` } : undefined}
          onError={(e) => { e.currentTarget.style.minHeight = "8rem"; }}
          className="w-full h-auto" />
        <span className={`absolute top-2 left-2 px-2 py-0.5 rounded-full text-xs font-semibold text-white ${
          status === "yes" ? "bg-emerald-600" : status === "no" ? "bg-son" : "bg-slate-700/80"}`}>
          {status === "yes" ? "Yes" : status === "no" ? "No" : "Chờ duyệt"}
        </span>
      </a>
      <div className="p-2.5 space-y-2">
        <div className="flex gap-2">
          <button type="button" disabled={busy} onClick={() => onDecide([row.id], "yes")} className={btn("yes", status === "yes")}>
            <Check className="w-4 h-4" /> Yes
          </button>
          <button type="button" disabled={busy} onClick={() => onDecide([row.id], "no")} className={btn("no", status === "no")}>
            <X className="w-4 h-4" /> No
          </button>
        </div>
        {row.mo_ta && <p className="text-xs text-slate-600 dark:text-slate-300 line-clamp-3" title={row.mo_ta}>{row.mo_ta}</p>}
        <p className="text-[11px] text-slate-400 flex flex-wrap gap-x-2">
          <span>lô {row.batch_id} · ảnh {row.id}</span>
          {row.decided_by && <span>{row.decided_by}, {when(row.decided_at)}</span>}
          {row.page_url && <a href={row.page_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-0.5 hover:underline">trang gốc <ExternalLink className="w-3 h-3" /></a>}
        </p>
      </div>
    </div>
  );
}

export default function AdminImages() {
  const { showToast } = useToast();
  const [stats, setStats] = useState(null);
  const [status, setStatus] = useState("pending");
  const [batch, setBatch] = useState("");
  const [q, setQ] = useState("");
  const [list, setList] = useState([]);
  const [more, setMore] = useState(false);
  const [entity, setEntity] = useState(null);
  const [rows, setRows] = useState([]);
  const [busy, setBusy] = useState(false);
  const [history, setHistory] = useState(null);
  const [help, setHelp] = useState(false);
  const batchFile = useRef(null);

  const run = async (fn) => {
    try { return await fn(); } catch (err) { showToast(err.message, "error"); return null; }
  };
  const loadStats = async () => { const r = await run(imagesAPI.stats); if (r) setStats(r); };
  const loadList = async (append = false) => {
    const r = await run(() => imagesAPI.entities(status, q.trim(), batch, append ? list.length : 0));
    const items = r?.items || [];
    const next = append ? [...list, ...items] : items;
    setList(next);
    setMore(items.length === 50);
    return next;
  };
  const openEntity = async (e) => {
    setEntity(e || null);
    if (!e) { setRows([]); return; }
    const r = await run(() => imagesAPI.entity(e.entity_id, status, batch));
    setRows(r?.items || []);
  };
  const reload = async () => {
    loadStats();
    const next = await loadList();
    openEntity((entity && next.find((x) => x.entity_id === entity.entity_id)) || next[0]);
  };

  useEffect(() => { loadStats(); }, []);
  useEffect(() => { loadList().then((next) => openEntity(next[0])); }, [status, batch]); // eslint-disable-line react-hooks/exhaustive-deps

  const decide = async (ids, approve) => {
    setBusy(true);
    const r = await run(() => imagesAPI.decide(ids, approve));
    setBusy(false);
    if (!r) return;
    showToast(`Đã đánh ${approve} cho ${r.decided} ảnh.`, "success");
    reload();
  };
  const uploadBatch = async (file) => {
    if (!file) return;
    const r = await run(() => imagesAPI.uploadBatch(file));
    if (batchFile.current) batchFile.current.value = "";
    if (!r) return;
    showToast(`Lô ${r.batch_id}: thêm ${r.added} ảnh, bỏ qua ${r.skipped} ảnh trùng${r.error_count ? `, ${r.error_count} dòng lỗi` : ""}.`,
      r.error_count ? "info" : "success");
    reload();
  };
  const scan = async () => {
    const r = await run(imagesAPI.scanFolder);
    if (!r) return;
    if (!r.files.length) { showToast("Thư mục work/incoming đang trống.", "info"); return; }
    const ok = r.files.filter((f) => !f.error);
    showToast(`Đã nhận ${ok.length} file (${ok.reduce((s, f) => s + f.added, 0)} ảnh)${r.files.length > ok.length ? `, ${r.files.length - ok.length} file lỗi (xem work/incoming/loi)` : ""}.`,
      r.files.length > ok.length ? "info" : "success");
    reload();
  };

  const empty = stats && stats.pending + stats.yes + stats.no === 0;
  const btn2 = "inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 hover:border-son/50 hover:bg-son-soft hover:text-son-dark dark:hover:bg-slate-800 text-sm font-semibold shadow-sm transition";

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-2">
        <div className="mr-auto">
          <h1 className="text-2xl font-semibold">Duyệt ảnh mới</h1>
          <p className="text-sm text-slate-500 max-w-3xl">
            Ảnh do luồng offline đẩy lên (API, file CSV hoặc thư mục work/incoming) chờ admin duyệt. Ảnh Yes vào tìm kiếm ở lượt pipeline sau (tối đa 30 phút); ảnh No không được dùng.
          </p>
        </div>
        <button type="button" onClick={() => batchFile.current?.click()}
          className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-son hover:bg-son-dark text-white text-sm font-semibold shadow-sm shadow-son/30 hover:shadow-md transition">
          <Upload className="w-4 h-4" /> Tải lên lô ảnh
        </button>
        <input ref={batchFile} type="file" accept=".csv,text/csv" className="hidden" onChange={(e) => uploadBatch(e.target.files?.[0])} />
        <button type="button" onClick={scan} className={btn2}><FolderInput className="w-4 h-4" /> Nhận file từ thư mục</button>
        <a href={imagesAPI.exportUrl({ status, q: q.trim(), batch })} download className={btn2}><Download className="w-4 h-4" /> Tải CSV</a>
        <CsvImport endpoint="/api/admin/images/import" what="ảnh" onDone={reload} />
        <button type="button" onClick={async () => { const r = await run(() => imagesAPI.history(100)); if (r) setHistory(r.items); }} className={btn2}>
          <History className="w-4 h-4" /> Lịch sử
        </button>
        <button type="button" onClick={() => setHelp(!help)} className={btn2} aria-expanded={help}><HelpCircle className="w-4 h-4" /> Cách đẩy ảnh</button>
      </div>

      {(help || empty) && (
        <div className="p-4 rounded-2xl bg-vang-soft dark:bg-slate-800 border border-vang/40 text-sm space-y-2">
          <p className="font-semibold">Ba cách đưa ảnh mới vào hàng chờ</p>
          <ol className="list-decimal pl-5 space-y-1">
            <li><b>API</b> cho luồng offline tự động (mỗi lô tối đa 5.000 ảnh, cùng địa danh + cùng link ảnh chỉ nhận một lần):</li>
          </ol>
          <pre className="p-3 rounded-xl bg-white dark:bg-slate-900 text-xs overflow-x-auto">{API_EXAMPLE}</pre>
          <ol start={2} className="list-decimal pl-5 space-y-1">
            <li><b>Tải lên lô ảnh</b>: file CSV có các cột như file general_10m (bắt buộc entity_id, entity_name, image_url; cột approve nếu có sẽ bỏ qua).</li>
            <li><b>Thư mục</b>: chép file CSV đó vào <code>{stats?.inbox || "work/incoming"}</code>; pipeline 30 phút tự nhận, hoặc bấm “Nhận file từ thư mục”. File đã nhận chuyển sang <code>done/</code>, file lỗi sang <code>loi/</code> kèm lý do.</li>
          </ol>
        </div>
      )}

      {stats && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <Stat label="Chờ duyệt" value={nf.format(stats.pending)} note={`${stats.batches.length} lô đã nhận`} />
          <Stat label="Đã yes" value={nf.format(stats.yes)} tone="text-emerald-600" />
          <Stat label="Đã no" value={nf.format(stats.no)} tone="text-son" />
          <Stat label="Yes chưa vào tìm kiếm" value={nf.format(stats.waiting_for_pipeline)} note={`Pipeline gần nhất: ${when(stats.last_sync) || "chưa chạy"}`} />
        </div>
      )}

      {!empty && (
        <div className="grid gap-4 lg:grid-cols-[19rem_minmax(0,1fr)]">
          <aside className="rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-3 flex flex-col gap-3 lg:h-[calc(100vh-17rem)] min-h-[360px]">
            <div className="grid grid-cols-4 gap-1 p-1 rounded-xl bg-slate-100 dark:bg-slate-800 text-xs">
              {FILTERS.map((f) => (
                <button key={f.id} type="button" onClick={() => setStatus(f.id)} aria-pressed={status === f.id}
                  className={`py-1.5 rounded-lg font-medium ${status === f.id ? "bg-white dark:bg-slate-950 shadow-sm text-son-dark dark:text-red-300" : "text-slate-500"}`}>
                  {f.label}
                </button>
              ))}
            </div>
            <select value={batch} onChange={(e) => setBatch(e.target.value)} aria-label="Lô ảnh"
              className="w-full px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-transparent text-sm">
              <option value="">Tất cả lô</option>
              {stats?.batches.map((b) => (
                <option key={b.id} value={b.id}>Lô {b.id}: {b.name} ({VIA[b.via] || b.via}, {when(b.created_at)}) · {b.pending} chờ</option>
              ))}
            </select>
            <form onSubmit={(e) => { e.preventDefault(); loadList().then((n) => openEntity(n[0])); }} className="relative">
              <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Lọc địa danh theo tên, Enter" aria-label="Lọc địa danh"
                className="w-full pl-9 pr-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-transparent text-sm focus:outline-none focus:ring-2 focus:ring-son/30" />
            </form>
            <div className="flex-1 overflow-y-auto -mx-1 px-1 space-y-0.5">
              {list.map((e) => (
                <button key={e.entity_id} type="button" onClick={() => openEntity(e)}
                  className={`w-full text-left px-2.5 py-2 rounded-xl text-sm ${entity?.entity_id === e.entity_id ? "bg-son-soft text-son-dark dark:bg-slate-800 dark:text-red-300 font-medium" : "hover:bg-slate-100 dark:hover:bg-slate-800"}`}>
                  <span className="block leading-snug">{e.entity_name}</span>
                  <span className="block text-xs mt-0.5 text-slate-500">{e.pending} chờ · {e.yes} yes · {e.no} no</span>
                </button>
              ))}
              {more && <button type="button" onClick={() => loadList(true)} className={`${btn2} w-full justify-center mt-1`}>Xem thêm</button>}
              {!list.length && <p className="text-sm text-slate-500 px-2 py-4">Không có ảnh nào trong mục này.</p>}
            </div>
          </aside>

          <section className="min-w-0 space-y-3">
            {entity ? (
              <>
                <div className="flex flex-wrap items-center gap-2 p-4 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                  <div className="mr-auto min-w-0">
                    <h2 className="text-lg font-semibold leading-snug">{entity.entity_name}</h2>
                    <p className="text-sm text-slate-500">{entity.leaf_label ? `${entity.leaf_label} · ` : ""}{rows.length} ảnh đang hiện</p>
                  </div>
                  <button type="button" disabled={busy || !rows.length} onClick={() => decide(rows.map((r) => r.id), "yes")}
                    className="px-3 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-sm font-semibold shadow-sm disabled:opacity-50 transition">
                    Yes cả {rows.length} ảnh
                  </button>
                  <button type="button" disabled={busy || !rows.length}
                    onClick={() => window.confirm(`Đánh no cho cả ${rows.length} ảnh của “${entity.entity_name}”?`) && decide(rows.map((r) => r.id), "no")}
                    className="px-3 py-2 rounded-xl bg-son hover:bg-son-dark text-white text-sm font-semibold shadow-sm shadow-son/30 disabled:opacity-50 transition">
                    No cả {rows.length} ảnh
                  </button>
                </div>
                <div className="columns-1 sm:columns-2 xl:columns-3 2xl:columns-4 gap-3">
                  {rows.map((r) => <ImageCard key={r.id} row={r} onDecide={decide} busy={busy} />)}
                </div>
              </>
            ) : (
              <p className="p-8 text-center text-slate-500 rounded-2xl border border-dashed border-slate-300 dark:border-slate-700">Không còn ảnh nào trong mục này.</p>
            )}
          </section>
        </div>
      )}

      {history && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4" onClick={() => setHistory(null)}>
          <div role="dialog" aria-modal="true" aria-label="Lịch sử duyệt ảnh" onClick={(e) => e.stopPropagation()}
            className="w-full max-w-3xl max-h-[85vh] overflow-hidden flex flex-col bg-white dark:bg-slate-900 rounded-2xl shadow-2xl">
            <div className="flex items-center justify-between p-5 border-b border-slate-200 dark:border-slate-800">
              <h2 className="text-lg font-semibold">Lịch sử duyệt ảnh (100 quyết định gần nhất)</h2>
              <button onClick={() => setHistory(null)} aria-label="Đóng" className="p-1.5 rounded-lg hover:bg-slate-100 dark:hover:bg-slate-800"><X className="w-5 h-5" /></button>
            </div>
            <div className="overflow-y-auto">
              {!history.length && <p className="p-6 text-slate-500">Chưa có quyết định nào.</p>}
              <table className="w-full text-sm">
                <tbody>
                  {history.map((h) => (
                    <tr key={h.id} className="border-b border-slate-100 dark:border-slate-800">
                      <td className="p-2 pl-5 w-16"><img src={h.image_url} alt="" loading="lazy" className="w-14 h-10 object-cover rounded" /></td>
                      <td className="p-2">{h.entity_name}</td>
                      <td className={`p-2 font-semibold ${h.status === "yes" ? "text-emerald-600" : "text-son"}`}>{h.status}</td>
                      <td className="p-2 text-slate-500 whitespace-nowrap">{h.decided_by} · {h.via === "csv" ? "CSV" : "web"}</td>
                      <td className="p-2 pr-5 text-slate-500 whitespace-nowrap">{when(h.decided_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
