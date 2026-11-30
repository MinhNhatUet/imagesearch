import { createContext, useCallback, useContext, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { AlertCircle, CheckCircle2, Info, X } from "lucide-react";
import { blur, scale, spring, transition } from "../lib/motion";

let nextId = 0; // unique keys (two toasts in the same millisecond must not share one)

const ToastContext = createContext(null);

export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([]);

  const showToast = useCallback((message, type = "error") => {
    const id = ++nextId;
    setToasts((prev) => [...prev, { id, message, type }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 4500);
  }, []);

  const dismiss = (id) => setToasts((prev) => prev.filter((t) => t.id !== id));

  return (
    <ToastContext.Provider value={{ showToast }}>
      {children}
      <ol className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 max-w-sm w-full px-4 sm:px-0 pointer-events-none">
        <AnimatePresence initial={false}>
          {toasts.map((t) => (
            <motion.li
              key={t.id}
              role={t.type === "error" ? "alert" : "status"}
              layout="position"
              initial={{ opacity: 0, y: "150%", scale: scale.toast, filter: blur.surface }}
              animate={{ opacity: 1, y: 0, scale: 1, filter: "blur(0px)", transition: spring.toast }}
              exit={{ opacity: 0, scale: scale.toast, filter: blur.surface, transition: transition.dismiss }}
              transition={spring.toast}
              style={{ originY: 1 }}
              className={`pointer-events-auto flex items-start gap-3 p-3.5 rounded-xl shadow-lg border text-sm font-medium ${
                t.type === "success"
                  ? "bg-emerald-50 border-emerald-200 text-emerald-900 dark:bg-emerald-950 dark:border-emerald-800 dark:text-emerald-100"
                  : t.type === "info"
                    ? "bg-vang-soft border-vang/50 text-slate-800 dark:bg-slate-900 dark:border-slate-700 dark:text-slate-100"
                    : "bg-red-50 border-red-200 text-red-900 dark:bg-red-950 dark:border-red-800 dark:text-red-100"
              }`}
            >
              {t.type === "success" ? (
                <CheckCircle2 className="w-5 h-5 shrink-0 text-emerald-600 dark:text-emerald-400" />
              ) : t.type === "info" ? (
                <Info className="w-5 h-5 shrink-0 text-vang-dark" />
              ) : (
                <AlertCircle className="w-5 h-5 shrink-0 text-red-600 dark:text-red-400" />
              )}
              <span className="flex-1">{t.message}</span>
              <button onClick={() => dismiss(t.id)} aria-label="Đóng thông báo" className="opacity-70 hover:opacity-100">
                <X className="w-4 h-4" />
              </button>
            </motion.li>
          ))}
        </AnimatePresence>
      </ol>
    </ToastContext.Provider>
  );
}

export const useToast = () => useContext(ToastContext);
