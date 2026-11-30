import { useEffect, useState } from "react";
import { Download } from "lucide-react";
import { adminAPI } from "../services/api";
import { useToast } from "../context/ToastContext";
import CsvImport from "./CsvImport";

const LABELS = {
  dong_y: "Đồng ý", tu_choi: "Từ chối", yes: "Đúng / cùng nơi", no: "Không", bo: "Bỏ qua",
  khong: "Không có trên Wikidata", 1: "Đúng", 0: "Sai", 2: "Sai",
};
const FIELDS = {
  dia_diem: "Địa điểm", goi_y: "Gợi ý", hien_co: "Đang có", ly_do: "Lý do", cau: "Câu trong bài", url: "Nguồn",
  ban_ghi: "Bản ghi", ung_vien: "Ứng viên", gia_tri_khac: "Giá trị khác", dinh_dang: "Cách gõ", detail: "Chi tiết",
  entity_name: "Địa điểm", gia_tri: "Giá trị", loai: "Loại", query: "Câu hỏi",
};
const HIDDEN = new Set(["ids", "ten", "ung_vien_id"]);

function Value({ v }) {
  if (Array.isArray(v)) return <span>{v.join(" | ")}</span>;
  const text = v == null ? "" : String(v);
  if (/^https?:\/\//i.test(text))
    return <a href={text} target="_blank" rel="noopener noreferrer" className="text-son-dark underline break-all">{text}</a>;
  return <span>{text}</span>;
}

function Item({ queue, item, onDone }) {
  const { showToast } = useToast();
  const [text, setText] = useState("");
  const send = async (value) => {
    try {
      await adminAPI.answerReview(queue.queue, item.item_key, value);
      onDone();
    } catch (err) {
      showToast(err.message, "error");
    }
  };
  const choices = queue.choices.filter((c) => c !== "dong_y" || !queue.text || item.payload.goi_y);
  return (
    <div className="p-4 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 space-y-3">
      <dl className="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-1 text-sm">
        {Object.entries(item.payload)
          .filter(([k, v]) => !HIDDEN.has(k) && v !== "" && v != null && !(Array.isArray(v) && !v.length))
          .map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-slate-500">{FIELDS[k] || k}</dt>
              <dd className="break-words"><Value v={v} /></dd>
            </div>
          ))}
      </dl>
      <div className="flex flex-wrap gap-2 items-center">
        {(queue.text || queue.free) && (
          <form
            onSubmit={(e) => { e.preventDefault(); if (text.trim()) send(text.trim()); }}
            className="flex gap-2 flex-1 min-w-[240px]"
          >
            <input
              value={text}
              onChange={(e) => setText(e.target.value)}
              maxLength={200}
              aria-label="Giá trị đúng"
              placeholder={item.payload.dinh_dang || (queue.free ? "Q123" : "Giá trị đúng")}
              className="flex-1 px-3 py-2 rounded-xl border border-slate-300 dark:border-slate-700 bg-transparent text-sm"
            />
            <button type="submit" className="px-3 py-2 rounded-xl bg-son text-white text-sm font-semibold">Lưu</button>
          </form>
        )}
        {choices.map((c) => (
          <button key={c} type="button" onClick={() => send(c)}
            className="px-3 py-2 rounded-xl border border-slate-300 dark:border-slate-700 hover:border-son/50 hover:bg-son-soft hover:text-son-dark dark:hover:bg-slate-800 dark:hover:text-red-300 text-sm">
            {LABELS[c] || c}
          </button>
        ))}
      </div>
    </div>
  );
}

export default function AdminReview({ onChange }) {
  const { showToast } = useToast();
  const [queues, setQueues] = useState([]);
  const [current, setCurrent] = useState(null);
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);

  const loadQueues = async () => {
    try {
      const r = await adminAPI.getReviewQueues();
      setQueues(r?.queues || []);
      return r?.queues || [];
    } catch (err) {
      showToast(err.message, "error");
      return [];
    }
  };
  const open = async (q, offset = 0) => {
    setCurrent(q);
    try {
      const r = await adminAPI.getReviewItems(q.queue, offset);
      setItems((old) => (offset ? [...old, ...r.items] : r.items));
      setTotal(r.total);
    } catch (err) {
      showToast(err.message, "error");
    }
  };
  useEffect(() => {
    loadQueues().then((qs) => { const q = qs.find((x) => x.pending) || qs[0]; if (q) open(q); });
  }, []);

  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold">Hàng đợi duyệt</h1>
      <p className="text-sm text-slate-500">Đồng ý = dùng gợi ý; gõ giá trị đúng rồi Lưu; Bỏ qua = không đưa vào graph. Có hiệu lực ở lượt pipeline sau (30 phút). Trả lời hàng loạt: Tải CSV, điền cột answer, rồi Tải lên CSV.</p>
      <div className="flex flex-wrap gap-2">
        {queues.map((q) => (
          <button key={q.queue} onClick={() => open(q)}
            className={`px-3 py-1.5 rounded-xl text-sm border ${current?.queue === q.queue ? "bg-son text-white border-son" : "border-slate-300 dark:border-slate-700"}`}>
            {q.title} <span className="ml-1 font-semibold">{q.pending}</span>
          </button>
        ))}
      </div>
      {current && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            <p className="text-sm text-slate-500">{current.title}: {total} mục đang chờ</p>
            {/* plain link: the browser sends the session cookie and saves the file itself */}
            <a href={`/api/admin/review/${encodeURIComponent(current.queue)}/export.csv`} download
              className="ml-auto inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-son hover:bg-son-dark text-white shadow-sm shadow-son/30 hover:shadow-md hover:shadow-son/30 text-sm font-semibold">
              <Download className="w-4 h-4" /> Tải CSV (cả mục đã trả lời)
            </a>
            <CsvImport key={current.queue} endpoint={`/api/admin/review/${encodeURIComponent(current.queue)}/import`} what="mục"
              onDone={() => { open(current); loadQueues(); onChange?.(); }} />
          </div>
          {items.length === 0 && <p className="text-slate-500">Không có việc nào đang chờ.</p>}
          {items.map((it) => (
            <Item key={it.item_key} queue={current} item={it}
              onDone={() => { setItems((old) => old.filter((x) => x.item_key !== it.item_key)); setTotal((t) => t - 1); loadQueues(); onChange?.(); }} />
          ))}
          {items.length < total && (
            <button onClick={() => open(current, items.length)} className="px-4 py-2 rounded-xl border border-slate-300 dark:border-slate-700 text-sm">Xem thêm</button>
          )}
        </div>
      )}
    </div>
  );
}
