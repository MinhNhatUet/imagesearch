import { useRef, useState } from "react";
import { Upload, X } from "lucide-react";
import { useToast } from "../context/ToastContext";
import { uploadCsv } from "../services/api";

// Upload an edited CSV export: the server checks it first (nothing is written), the admin sees what
// would change and any errors, then applies it. A file with errors is never applied.
export default function CsvImport({ endpoint, what = "dòng", onDone }) {
  const { showToast } = useToast();
  const input = useRef(null);
  const [file, setFile] = useState(null);
  const [check, setCheck] = useState(null);
  const [busy, setBusy] = useState(false);

  const changes = check ? (check.changes ?? (check.to_yes || 0) + (check.to_no || 0)) : 0;
  const close = () => { setFile(null); setCheck(null); if (input.current) input.current.value = ""; };

  const pick = async (f) => {
    if (!f) return;
    setFile(f);
    setBusy(true);
    try {
      setCheck(await uploadCsv(endpoint, f, false));
    } catch (err) {
      showToast(err.message, "error");
      close();
    } finally {
      setBusy(false);
    }
  };
  const apply = async () => {
    setBusy(true);
    try {
      const r = await uploadCsv(endpoint, file, true);
      showToast(`Đã cập nhật ${r.applied} ${what}.`, "success");
      close();
      onDone?.();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <button type="button" onClick={() => input.current?.click()} disabled={busy}
        className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-300 dark:border-slate-700 hover:border-son/50 hover:bg-son-soft hover:text-son-dark dark:hover:bg-slate-800 dark:hover:text-red-300 text-sm font-semibold disabled:opacity-60">
        <Upload className="w-4 h-4" /> {busy && !check ? "Đang kiểm tra…" : "Tải lên CSV"}
      </button>
      <input ref={input} type="file" accept=".csv,text/csv" className="hidden" onChange={(e) => pick(e.target.files?.[0])} />

      {check && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4" onClick={close}>
          <div role="dialog" aria-modal="true" aria-label="Kiểm tra file CSV" onClick={(e) => e.stopPropagation()}
            className="w-full max-w-lg bg-white dark:bg-slate-900 rounded-2xl shadow-2xl p-6 space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2 className="text-lg font-semibold">Kiểm tra trước khi cập nhật</h2>
                <p className="text-sm text-slate-500 break-all">{file?.name}</p>
              </div>
              <button onClick={close} aria-label="Đóng" className="p-1.5 rounded-lg hover:bg-slate-100 dark:hover:bg-slate-800"><X className="w-5 h-5" /></button>
            </div>
            <ul className="text-sm space-y-1">
              <li>{check.rows} {what} có giá trị trong file</li>
              {"to_yes" in check ? (
                <li><strong>{check.to_yes}</strong> sẽ đổi sang yes, <strong>{check.to_no}</strong> sẽ đổi sang no</li>
              ) : (
                <li><strong>{check.changes}</strong> sẽ được cập nhật</li>
              )}
              <li>{check.unchanged} giữ nguyên (đã đúng như file)</li>
              <li className="text-slate-500">Ô để trống được bỏ qua, không xóa gì.</li>
            </ul>
            {check.error_count > 0 && (
              <div className="p-3 rounded-xl bg-red-50 dark:bg-red-950/40 text-sm text-red-700 dark:text-red-300 space-y-1 max-h-48 overflow-y-auto">
                <p className="font-semibold">{check.error_count} dòng lỗi, sửa rồi tải lên lại:</p>
                {check.errors.map((e, i) => <p key={i}>Dòng {e.line}: {e.reason}</p>)}
              </div>
            )}
            <div className="flex justify-end gap-2">
              <button onClick={close} className="px-4 py-2 rounded-xl border border-slate-300 dark:border-slate-700 text-sm">Hủy</button>
              <button onClick={apply} disabled={busy || check.error_count > 0 || changes === 0}
                className="px-4 py-2 rounded-xl bg-son hover:bg-son-dark text-white shadow-sm shadow-son/30 hover:shadow-md hover:shadow-son/30 text-sm font-semibold disabled:opacity-50">
                {changes ? `Cập nhật ${changes} ${what}` : "Không có gì để cập nhật"}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
