import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  Bookmark,
  BookmarkCheck,
  Bot,
  History,
  ImagePlus,
  LogOut,
  MapPin,
  Search,
  ShieldCheck,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import { adminAPI, searchAPI } from "../services/api";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { Wordmark } from "../components/BrandLogo";
import ThemeToggle from "../components/ThemeToggle";
import loginMap from "../data/loginMap.json";
import { AnimatePresence, motion, useAnimate } from "motion/react";
import { blur, rise, scale, spring, staggerCap, staggerStep, transition, useShouldReduceMotion } from "../lib/motion";

// ---- motion pieces (Animate UI rules and tokens, level "more"; see src/lib/motion.js)

// What enters a grid: rises 12px out of a 4px blur, fading on transition.reveal, the rise on spring.entrance.
const enterFrom = { opacity: 0, y: rise, filter: blur.surface };
const enterTo = (i) => ({
  opacity: 1, y: 0, filter: "blur(0px)",
  transition: { default: { ...transition.reveal, delay: Math.min(i, staggerCap) * staggerStep },
                y: { ...spring.entrance, delay: Math.min(i, staggerCap) * staggerStep } },
});
// A whole card pressed: lighter than a button (scale.choice), on spring.press.
const cardPress = { whileTap: { scale: scale.choice }, transition: spring.press };

// An icon replacing another in place (recipe swap.md): shrinks into a light blur while the next grows out of it.
function IconSwap({ k, children }) {
  return (
    <span className="relative inline-flex">
      <AnimatePresence mode="popLayout" initial={false}>
        <motion.span key={k} className="inline-flex"
          initial={{ opacity: 0, scale: scale.icon, filter: blur.icon }}
          animate={{ opacity: 1, scale: 1, filter: "blur(0px)", transition: transition.reveal }}
          exit={{ opacity: 0, scale: scale.icon, filter: blur.icon, transition: transition.reveal }}>
          {children}
        </motion.span>
      </AnimatePresence>
    </span>
  );
}

// A count that rolls to its new value and bumps when it grows (interactions/count-badge.md).
function CountBadge({ count, className }) {
  const [scope, animate] = useAnimate();
  const reduce = useShouldReduceMotion();
  const previous = useRef(count);
  const up = count >= previous.current;
  useEffect(() => {
    const grew = count > previous.current;
    previous.current = count;
    if (grew && !reduce && scope.current) animate(scope.current, { scale: [1.15, 1] }, spring.bounce);
  }, [count, reduce, animate, scope]);
  return (
    <span ref={scope} aria-label={`${count} ảnh đã lưu`} className={`relative inline-flex justify-center overflow-hidden tabular-nums ${className}`}>
      <AnimatePresence mode="popLayout" initial={false} custom={up}>
        <motion.span key={count} aria-hidden="true" custom={up}
          variants={{ from: (u) => ({ y: u ? "100%" : "-100%", opacity: 0 }), to: { y: 0, opacity: 1 },
                      out: (u) => ({ y: u ? "-100%" : "100%", opacity: 0 }) }}
          initial="from" animate="to" exit="out" transition={spring.entrance}>
          {count}
        </motion.span>
      </AnimatePresence>
    </span>
  );
}

// The photo dialog (recipe modal.md): tips forward to upright out of a light blur on spring.dialog, fading in
// ahead of it; dismissed, it goes back the way it came, quicker, speeding away.
const TIPPED = `perspective(500px) rotateX(-20deg) scale(${scale.dialog})`;
const UPRIGHT = "perspective(500px) rotateX(0deg) scale(1)";

// Hand-picked photos of famous places (same data as the login map), main cities first.
const FEATURED = ["Hồ Hoàn Kiếm", "Vịnh Hạ Long", "Tượng đài Chiến thắng Điện Biên Phủ", "Nhà thờ đá Sa Pa", "Cột cờ Lũng Cú", "Chùa Bái Đính",
  "Chùa Thiên Mụ", "Cầu Rồng", "Phố cổ Hội An", "Hồ Xuân Hương", "Nhà thờ Đức Bà", "Chợ nổi Cái Răng",
  "Nhà hát Lớn Hà Nội", "Tam Cốc – Bích Động", "Đường Hạnh Phúc", "Phong Nha – Kẻ Bàng", "Đại Nội Huế", "Chùa Linh Ứng Sơn Trà",
  "Tháp Bà Ponagar", "Landmark 81", "Ngọn hải đăng Vũng Tàu", "Hòn Thơm",
  "Cầu Long Biên", "Lăng Chủ tịch Hồ Chí Minh", "Đỉnh Fansipan", "Bản Cát Cát", "Nhà thờ đá Phát Diệm", "Lăng Tự Đức",
  "Cầu Trường Tiền", "Bãi Sau"];
const PLACES = new Map(loginMap.areas.flatMap((a) => a.places.map((p) => [p.title, { ...p, area: a.name }])));
const EXPLORE = FEATURED.map((t) => PLACES.get(t)).filter(Boolean);

// example descriptions, each checked to return the right places (28/11)
const EXAMPLES = [
  "lăng vua nhà Nguyễn ở Huế",
  "nhà thờ đá cổ ở Ninh Bình",
  "chợ nổi trên sông miền Tây",
  "ruộng bậc thang vùng cao",
  "phố cổ treo đèn lồng",
];

const shortLabel = (s) => (s || "").replace(/\s*\(.*$/, "").trim();

export default function SearchPage() {
  const { user, logout } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const fileInputRef = useRef(null);

  const [query, setQuery] = useState("");
  const [groupFilter, setGroupFilter] = useState("all");
  const [selectedFile, setSelectedFile] = useState(null);
  const [previewUrl, setPreviewUrl] = useState("");
  const [dragging, setDragging] = useState(false);

  const [hits, setHits] = useState([]);
  const [meta, setMeta] = useState(null);
  const [hasSearched, setHasSearched] = useState(false);
  const [loading, setLoading] = useState(false);
  const [detailItem, setDetailItem] = useState(null);
  // Agent search on/off, remembered in this browser only (storage may be blocked: then it starts off)
  const [agentMode, setAgentMode] = useState(() => {
    try { return localStorage.getItem("agentMode") === "1"; } catch { return false; }
  });
  const toggleAgent = () => {
    setAgentMode((on) => {
      try { localStorage.setItem("agentMode", on ? "0" : "1"); } catch { /* storage blocked */ }
      return !on;
    });
  };

  // type-ahead: the user's own past searches first, then place names from the photo collection.
  // An empty box shows the latest searches. Fetched 150 ms after typing stops, or at once on focus.
  const [sugg, setSugg] = useState({ items: [], open: false, active: -1 });
  const typed = useRef(false);
  const seq = useRef(0);
  const fetchSugg = async (q) => {
    const mine = ++seq.current;
    try {
      const r = await searchAPI.suggest(q);
      const items = [...(r?.history || []).map((name) => ({ kind: "history", name })),
        ...(r?.items || []).map((p) => ({ kind: "place", ...p }))];
      if (mine === seq.current) setSugg({ items, open: true, active: -1 });
    } catch { /* suggestions are optional */ }
  };
  const suggTimer = useRef(null);
  useEffect(() => {
    if (!typed.current) return undefined;
    suggTimer.current = setTimeout(() => fetchSugg(query.trim()), 150);
    return () => clearTimeout(suggTimer.current);
  }, [query]); // eslint-disable-line react-hooks/exhaustive-deps
  const forget = async (name) => {
    try {
      await searchAPI.deleteHistory(name);
      setSugg((s) => ({ ...s, active: -1, items: s.items.filter((it) => !(name === null ? it.kind === "history" : it.kind === "history" && it.name === name)) }));
      if (name === null) showToast("Đã xóa lịch sử tìm kiếm.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  };
  const hasHistory = sugg.items.some((it) => it.kind === "history");
  const pickSuggestion = (name) => { typed.current = false; setSugg({ items: [], open: false, active: -1 }); runTextSearch(name); };
  const onSuggestKey = (e) => {
    if (!sugg.open || !sugg.items.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const n = sugg.items.length, d = e.key === "ArrowDown" ? 1 : -1;
      // cycle through -1 (what was typed) and 0..n-1 (the suggestions)
      setSugg((s) => ({ ...s, active: ((s.active + 1 + d + n + 1) % (n + 1)) - 1 }));
    } else if (e.key === "Enter" && sugg.active >= 0 && sugg.active < sugg.items.length) {
      e.preventDefault();
      pickSuggestion(sugg.items[sugg.active].name);
    } else if (e.key === "Escape") {
      setSugg((s) => ({ ...s, open: false }));
    }
  };

  const handleSelectFile = (file) => {
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      showToast("Vui lòng chọn tệp hình ảnh hợp lệ (JPG, PNG, WebP).", "error");
      return;
    }
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    setSelectedFile(file);
    setPreviewUrl(URL.createObjectURL(file));
  };

  const clearSelectedFile = () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    setSelectedFile(null);
    setPreviewUrl("");
  };

  // images the user saved, kept in the app (server list of image ids, per account)
  const [saved, setSaved] = useState([]);
  const [showSaved, setShowSaved] = useState(false);
  const savedIds = useMemo(() => new Set(saved.map((x) => x.image_id)), [saved]);
  useEffect(() => { searchAPI.saved().then((r) => setSaved(r?.items || [])).catch(() => {}); }, []);
  const toggleSave = async (hit) => {
    const on = savedIds.has(hit.image_id);
    try {
      await (on ? searchAPI.unsave(hit.image_id) : searchAPI.save(hit.image_id));
      setSaved((list) => (on ? list.filter((x) => x.image_id !== hit.image_id) : [hit, ...list]));
      showToast(on ? "Đã bỏ lưu ảnh." : "Đã lưu ảnh. Xem lại ở mục Đã lưu.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  const runTextSearch = async (text) => {
    const q = (text ?? query).trim();
    if (!q) return;
    typed.current = false;
    clearTimeout(suggTimer.current); // a search started: drop a pending suggestion fetch so the list stays closed
    seq.current += 1;
    setShowSaved(false);
    setSugg({ items: [], open: false, active: -1 });
    setQuery(q);
    setLoading(true);
    setHasSearched(true);
    setGroupFilter("all");
    try {
      const data = agentMode ? await searchAPI.agent({ q, k: 24 }) : await searchAPI.text({ q, k: 24 });
      setHits(data?.hits || []);
      setMeta(data);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setLoading(false);
    }
  };

  const handleSearchImage = async () => {
    if (!selectedFile) return;
    setLoading(true);
    setHasSearched(true);
    setGroupFilter("all");
    try {
      const data = await searchAPI.image(selectedFile, 24);
      setHits(data?.hits || []);
      setMeta(data);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setLoading(false);
    }
  };

  const handleFindSimilar = async (item) => {
    setDetailItem(null);
    setLoading(true);
    setHasSearched(true);
    setGroupFilter("all");
    try {
      const data = await searchAPI.similar(item.image_id, 24);
      setHits(data?.hits || []);
      setMeta(data);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setLoading(false);
    }
  };

  const handleHideImage = async (item) => {
    try {
      await adminAPI.hideImage(item.image_id, "gỡ từ giao diện tìm kiếm");
      setHits((prev) => prev.filter((h) => h.image_id !== item.image_id));
      setDetailItem(null);
      showToast("Đã gỡ ảnh khỏi kết quả tìm kiếm.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  const availableGroups = useMemo(() => {
    const counts = new Map();
    for (const h of hits) {
      const g = shortLabel(h.leaf_labels?.[0]);
      if (g) counts.set(g, (counts.get(g) || 0) + 1);
    }
    return Array.from(counts.entries()).slice(0, 6);
  }, [hits]);

  const filteredHits = useMemo(() => {
    if (groupFilter === "all") return hits;
    return hits.filter((h) => shortLabel(h.leaf_labels?.[0]) === groupFilter);
  }, [hits, groupFilter]);
  const shown = showSaved ? saved : filteredHits; // the grid: saved images, or the search results

  const isAdmin = user?.role === "admin";
  const reduceMotion = useShouldReduceMotion();
  const home = !hasSearched && !loading && !showSaved;
  const goHome = () => { setShowSaved(false); setHasSearched(false); setHits([]); setMeta(null); setQuery(""); };
  // chips under the search box: white with a gold hover, logo red when chosen
  const chipDark = (on) =>
    `max-w-[18rem] truncate px-3.5 py-1.5 rounded-full text-sm border transition ${
      on ? "bg-son border-son text-white font-medium shadow-sm shadow-son/30"
         : "bg-white dark:bg-slate-900 border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-200 hover:border-vang hover:bg-vang-soft dark:hover:bg-slate-800"
    }`;
  // category labels can be long ("Bia ghi công …: bia tại trường học, …"): keep the part before ":" or "—"
  const groupName = (label) => label.split(/\s*[:—–]\s*/)[0];

  // the same search box on the home screen and above the results, so nothing jumps when a search starts
  const searchForm = (
    <form
      onSubmit={(e) => { e.preventDefault(); runTextSearch(); }}
      className="flex flex-col sm:flex-row gap-2 p-2 rounded-[22px] bg-white dark:bg-slate-900 border-2 border-slate-200 dark:border-slate-700 focus-within:border-son/60 shadow-sm focus-within:shadow-lg focus-within:shadow-son/10 transition text-slate-900 dark:text-slate-100"
    >
      <div className="relative flex-1">
        <Search className="w-5 h-5 absolute left-4 top-1/2 -translate-y-1/2 pointer-events-none text-slate-400" />
        <input
          type="text"
          value={query}
          onChange={(e) => { typed.current = true; setQuery(e.target.value); }}
          onKeyDown={onSuggestKey}
          onBlur={() => setTimeout(() => setSugg((s) => ({ ...s, open: false })), 150)}
          onFocus={() => fetchSugg(query.trim())}
          role="combobox"
          aria-expanded={sugg.open && sugg.items.length > 0}
          aria-controls="search-suggestions"
          aria-autocomplete="list"
          aria-activedescendant={sugg.active >= 0 ? `sugg-${sugg.active}` : undefined}
          autoComplete="off"
          aria-label="Mô tả địa điểm cần tìm"
          placeholder="Mô tả nơi bạn muốn xem, ví dụ: lăng vua nhà Nguyễn ở Huế"
          className="w-full pl-12 pr-4 py-3.5 text-base rounded-2xl bg-transparent focus:outline-none focus:ring-2 focus:ring-son/50"
        />
        <AnimatePresence>
        {sugg.open && sugg.items.length > 0 && (
          <motion.div
            initial={{ opacity: 0, scale: scale.menu }} animate={{ opacity: 1, scale: 1, transition: transition.menu }}
            exit={{ opacity: 0, scale: scale.menu, transition: transition.menu }} style={{ originY: 0 }}
            className="absolute z-40 left-0 right-0 mt-2 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 shadow-xl text-left text-slate-900 dark:text-slate-100 overflow-hidden">
            <ul id="search-suggestions" role="listbox" className="py-1.5">
              {sugg.items.map((it, i) => (
                <li key={`${it.kind}:${it.name}`} id={`sugg-${i}`} role="option" aria-selected={i === sugg.active}
                  onMouseDown={(e) => { e.preventDefault(); pickSuggestion(it.name); }}
                  onMouseEnter={() => setSugg((s) => ({ ...s, active: i }))}
                  className={`group flex items-center gap-3 px-4 py-2 cursor-pointer text-sm ${i === sugg.active ? "bg-slate-100 dark:bg-slate-800" : ""}`}>
                  {it.kind === "history"
                    ? <History className="w-4 h-4 text-slate-400 shrink-0" />
                    : <MapPin className="w-4 h-4 text-son shrink-0" />}
                  <span className="truncate">{it.name}</span>
                  {it.kind === "history" ? (
                    <button type="button" aria-label={`Xóa “${it.name}” khỏi lịch sử`} title="Xóa khỏi lịch sử"
                      onMouseDown={(e) => { e.preventDefault(); e.stopPropagation(); forget(it.name); }}
                      className="ml-auto p-1 rounded-md text-slate-400 hover:text-red-600 hover:bg-slate-200 dark:hover:bg-slate-700 shrink-0">
                      <X className="w-3.5 h-3.5" />
                    </button>
                  ) : (
                    <span className="ml-auto text-xs text-slate-400 shrink-0">{it.images} ảnh</span>
                  )}
                </li>
              ))}
            </ul>
            {hasHistory && (
              <button type="button"
                onMouseDown={(e) => { e.preventDefault(); if (window.confirm("Xóa toàn bộ lịch sử tìm kiếm của bạn?")) forget(null); }}
                className="w-full px-4 py-2 text-xs text-left text-slate-500 hover:text-red-600 border-t border-slate-100 dark:border-slate-800">
                Xóa toàn bộ lịch sử tìm kiếm
              </button>
            )}
          </motion.div>
        )}
        </AnimatePresence>
      </div>
      <div className="flex gap-2">
        <button
          type="button"
          onClick={() => fileInputRef.current?.click()}
          title="Tìm bằng ảnh"
          aria-label="Tìm bằng ảnh"
          className="inline-flex items-center justify-center px-3.5 rounded-2xl border border-slate-200 dark:border-slate-700 hover:border-son/50 hover:bg-son-soft hover:text-son-dark dark:hover:bg-slate-800 dark:hover:text-red-300 text-son dark:text-red-300 transition"
        >
          <ImagePlus className="w-5 h-5" />
        </button>
        <button
          type="submit"
          disabled={loading || !query.trim()}
          className={`flex-1 sm:flex-none rounded-2xl bg-son hover:bg-son-dark text-white shadow-sm shadow-son/30 hover:shadow-md hover:shadow-son/30 font-semibold transition disabled:opacity-60 px-7 py-3.5`}
        >
          Tìm ảnh
        </button>
      </div>
      <input
        ref={fileInputRef}
        type="file"
        accept="image/jpeg,image/png,image/webp"
        className="hidden"
        onChange={(e) => handleSelectFile(e.target.files?.[0])}
      />
    </form>
  );

  const agentSwitch = (
    <button
      type="button"
      role="switch"
      onClick={toggleAgent}
      aria-checked={agentMode}
      title="AI tách câu dài thành các ý rồi tìm từng ý (chậm hơn, khoảng 2–3 giây)"
      className="inline-flex items-center gap-2 text-sm"
    >
      <span className={`relative w-9 h-5 rounded-full transition ${agentMode ? "bg-vang" : "bg-slate-300 dark:bg-slate-600"}`}>
        <span className={`absolute top-0.5 w-4 h-4 rounded-full bg-white shadow transition-all ${agentMode ? "left-[18px]" : "left-0.5"}`} />
      </span>
      <Bot className="w-4 h-4" /> Tìm bằng AI cho câu dài
    </button>
  );

  return (
    <div
      className="min-h-screen flex flex-col bg-slate-50 dark:bg-slate-950"
      onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        const file = e.dataTransfer.files?.[0];
        if (file) handleSelectFile(file);
      }}
    >
      {/* one header for the home screen and the results: logo row, search box, examples and the AI switch */}
      <header className="bg-white dark:bg-slate-900 border-b border-slate-200 dark:border-slate-800">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 pt-3 pb-5 space-y-4">
          <div className="flex items-center gap-4">
            <button type="button" onClick={goHome} className="text-left" aria-label="Về trang đầu">
              <Wordmark className="text-xl sm:text-2xl" />
            </button>
            <h1 className="sr-only">Tìm ảnh địa danh Việt Nam</h1>
            <div className="ml-auto flex items-center gap-2">
              <span className="text-sm hidden lg:inline text-slate-500 dark:text-slate-400">{user?.username}</span>
              {isAdmin && (
                <Link to="/admin" className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-sm font-semibold text-son-dark bg-son-soft hover:bg-son hover:text-white dark:bg-slate-800 dark:text-red-300 transition">
                  <ShieldCheck className="w-4 h-4" /> Quản trị
                </Link>
              )}
              <button type="button" onClick={() => { if (showSaved) goHome(); else { setShowSaved(true); setDetailItem(null); } }} aria-pressed={showSaved}
                title={showSaved ? "Bấm lần nữa để về trang chủ" : "Xem ảnh đã lưu"}
                className={`inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-sm font-semibold border transition ${showSaved
                  ? "bg-son border-son text-white shadow-sm shadow-son/30"
                  : "border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-200 hover:border-son/50 hover:bg-son-soft hover:text-son-dark dark:hover:bg-slate-800"}`}>
                <Bookmark className="w-4 h-4" /> Đã lưu
                {saved.length > 0 && <CountBadge count={saved.length} className={`min-w-5 px-1.5 rounded-full text-xs ${showSaved ? "bg-white/25" : "bg-son text-white"}`} />}
              </button>
              <ThemeToggle />
              <button
                onClick={async () => { await logout(); navigate("/login"); }}
                aria-label="Đăng xuất"
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-sm font-medium text-slate-600 dark:text-slate-300 border border-slate-200 dark:border-slate-700 hover:border-son/50 hover:text-son-dark transition"
              >
                <LogOut className="w-4 h-4" />
                <span className="hidden sm:inline">Đăng xuất</span>
              </button>
            </div>
          </div>
          {searchForm}
          {/* under the box: example searches on the home screen, then filters by kind of place once results are in */}
          <div className="flex flex-wrap items-center gap-2">
            {home ? EXAMPLES.slice(0, 3).map((ex) => (
              <button key={ex} type="button" onClick={() => runTextSearch(ex)} className={chipDark(false)}>{ex}</button>
            )) : !showSaved && availableGroups.length > 1 && (
              <>
                <button type="button" onClick={() => setGroupFilter("all")} className={chipDark(groupFilter === "all")}>Tất cả ({hits.length})</button>
                {availableGroups.map(([label, count]) => (
                  <button key={label} type="button" onClick={() => setGroupFilter(label)} title={label} className={chipDark(groupFilter === label)}>
                    {groupName(label)} ({count})
                  </button>
                ))}
              </>
            )}
            <div className="ml-auto text-slate-600 dark:text-slate-300">{agentSwitch}</div>
          </div>
        </div>
      </header>

      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 py-5 space-y-4">
        {previewUrl && (
          <div className="flex flex-wrap items-center gap-4 p-3 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
            <img src={previewUrl} alt="Ảnh mẫu tìm kiếm" className="w-20 h-20 object-cover rounded-xl" />
            <div className="flex-1 min-w-[180px]">
              <p className="text-sm font-semibold truncate">{selectedFile?.name}</p>
              <p className="text-xs text-slate-500 dark:text-slate-400">Tìm những nơi trông giống ảnh này</p>
            </div>
            <div className="flex items-center gap-2">
              <button type="button" onClick={handleSearchImage} disabled={loading}
                className="px-4 py-2 rounded-xl bg-son hover:bg-son-dark text-white shadow-sm shadow-son/30 hover:shadow-md hover:shadow-son/30 text-sm font-semibold inline-flex items-center gap-1.5">
                <Upload className="w-4 h-4" /> Tìm bằng ảnh này
              </button>
              <button type="button" onClick={clearSelectedFile} aria-label="Bỏ ảnh"
                className="p-2 rounded-xl border border-slate-300 dark:border-slate-600 hover:bg-slate-100 dark:hover:bg-slate-800">
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>
        )}

        {home && (
          <section className="space-y-4">
            <h2 className="text-lg font-semibold">Địa danh nổi tiếng</h2>
            <div className="columns-2 sm:columns-3 lg:columns-5 xl:columns-6 gap-2">
              {EXPLORE.map((p, i) => (
                <motion.button key={p.title} type="button" onClick={() => runTextSearch(p.q || p.title)} title={`Tìm: ${p.q || p.title}`}
                  initial={enterFrom} whileInView={enterTo(i % 6)} viewport={{ once: true, margin: "0px 0px -40px 0px" }} {...cardPress}
                  className="group relative block w-full mb-2 break-inside-avoid rounded-xl overflow-hidden bg-slate-200 dark:bg-slate-800 text-left focus:outline-none focus-visible:ring-4 focus-visible:ring-vang">
                  <img src={p.img} alt={p.title} loading="lazy" style={{ aspectRatio: `1 / ${p.r}` }}
                    className="w-full h-auto object-cover group-hover:scale-[1.03] transition-transform duration-300" />
                  <span className="absolute inset-x-0 bottom-0 p-2.5 pt-8 bg-gradient-to-t from-black/75 to-transparent text-white">
                    <span className="block text-sm font-semibold leading-snug truncate">{p.title}</span>
                    <span className="block text-xs text-white/80">{p.area}</span>
                  </span>
                </motion.button>
              ))}
            </div>
          </section>
        )}

        {!home && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-slate-500 dark:text-slate-400">
            {showSaved && <span className="text-base font-semibold text-slate-900 dark:text-slate-100">Ảnh đã lưu</span>}
            {!loading && <span><strong className="text-slate-900 dark:text-slate-100">{shown.length}</strong> ảnh{!showSaved && isAdmin && Math.round(meta?.timings_ms?.total || 0) > 0 && `, ${Math.round(meta.timings_ms.total)} ms`}</span>}
            {meta?.agent?.used && (
              <div className="flex flex-wrap items-center gap-1.5">
                <Bot className="w-4 h-4 text-son dark:text-red-300" />
                {meta.agent.searches.map((q) => (
                  <span key={q} className="px-2.5 py-0.5 rounded-full text-xs bg-vang/15 text-slate-700 dark:text-slate-200">{q}</span>
                ))}
              </div>
            )}
            {meta?.agent && !meta.agent.used && <span className="text-xs">AI không chạy được nên đã tìm theo cách thường.</span>}
          </div>
        )}

        {loading && (
          <div className="columns-2 sm:columns-3 lg:columns-4 xl:columns-5 gap-2">
            {Array.from({ length: 12 }).map((_, i) => (
              <div key={i} className={`mb-2 break-inside-avoid rounded-xl bg-slate-200 dark:bg-slate-800 animate-pulse ${["h-56", "h-40", "h-64", "h-48"][i % 4]}`} />
            ))}
          </div>
        )}

        {!loading && (hasSearched || showSaved) && shown.length === 0 && (
          <div className="text-center py-16 px-4 rounded-2xl border border-dashed border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900">
            {showSaved ? <Bookmark className="w-10 h-10 text-slate-400 mx-auto mb-3" /> : <MapPin className="w-10 h-10 text-slate-400 mx-auto mb-3" />}
            <h3 className="text-lg font-semibold">{showSaved ? "Chưa lưu ảnh nào" : "Chưa tìm thấy ảnh phù hợp"}</h3>
            <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">
              {showSaved ? "Bấm biểu tượng lưu trên một ảnh để giữ nó ở đây." : "Thử câu ngắn hơn, hoặc gọi đúng tên nơi đó như “nhà thờ ở Nam Định”."}
            </p>
          </div>
        )}

        {!loading && shown.length > 0 && (
          <div className="columns-2 sm:columns-3 lg:columns-4 xl:columns-5 gap-2">
            {shown.map((hit, i) => {
              const title = hit.entity_names?.[0] || "Địa điểm Việt Nam";
              const src = hit.image_url || `/images/${hit.image_id}.jpg`;
              const isSaved = savedIds.has(hit.image_id);
              return (
                <motion.div key={hit.image_id} className="group relative mb-2 break-inside-avoid" initial={enterFrom} animate={enterTo(i)}>
                  <motion.button type="button" onClick={() => setDetailItem(hit)} title={title} {...cardPress}
                    className="relative block w-full rounded-xl overflow-hidden bg-slate-200 dark:bg-slate-800 text-left focus:outline-none focus-visible:ring-4 focus-visible:ring-vang">
                    <img src={src} alt={hit.captions?.[0] || title} loading="lazy"
                      style={hit.width && hit.height ? { aspectRatio: `${hit.width} / ${hit.height}` } : undefined}
                      className="w-full h-auto group-hover:scale-[1.03] transition-transform duration-300" />
                    {!showSaved && isAdmin && typeof hit.score === "number" && (
                      <span className="absolute top-2 left-2 z-10 px-2 py-0.5 rounded-full text-[11px] font-medium bg-black/60 text-white" title="Điểm tương đồng (chỉ admin thấy)">
                        {(hit.score * 100).toFixed(1)}%
                      </span>
                    )}
                    <span className="absolute inset-x-0 bottom-0 p-2.5 pt-8 bg-gradient-to-t from-black/75 to-transparent text-white text-sm font-medium truncate">{shortLabel(title) || title}</span>
                  </motion.button>
                  <button type="button" onClick={() => toggleSave(hit)} aria-pressed={isSaved}
                    aria-label={isSaved ? `Bỏ lưu ảnh ${title}` : `Lưu ảnh ${title}`} title={isSaved ? "Bỏ lưu" : "Lưu ảnh"}
                    className={`absolute top-2 right-2 z-10 p-2 rounded-full shadow transition ${isSaved
                      ? "bg-son text-white"
                      : "bg-white/90 text-slate-700 hover:bg-white hover:text-son opacity-0 group-hover:opacity-100 focus-visible:opacity-100"}`}>
                    <IconSwap k={isSaved ? "on" : "off"}>{isSaved ? <BookmarkCheck className="w-4 h-4" /> : <Bookmark className="w-4 h-4" />}</IconSwap>
                  </button>
                </motion.div>
              );
            })}
          </div>
        )}
      </main>

      {dragging && (
        <div className="fixed inset-0 z-50 bg-son/30 backdrop-blur-sm border-4 border-dashed border-vang flex items-center justify-center">
          <div className="bg-white dark:bg-slate-900 px-8 py-6 rounded-2xl shadow-xl text-center">
            <ImagePlus className="w-10 h-10 text-son mx-auto mb-2" />
            <p className="font-semibold text-lg">Thả ảnh vào đây để tìm nơi giống vậy</p>
          </div>
        </div>
      )}

      <AnimatePresence>
      {detailItem && (
        <motion.div key="photo-dialog" className="fixed inset-0 z-50 flex items-center justify-center p-4" onClick={() => setDetailItem(null)}
          initial={{ backgroundColor: "rgb(0 0 0 / 0)", backdropFilter: "blur(0px)" }}
          animate={{ backgroundColor: "rgb(0 0 0 / 0.75)", backdropFilter: "blur(4px)", transition: transition.overlay }}
          exit={{ backgroundColor: "rgb(0 0 0 / 0)", backdropFilter: "blur(0px)", transition: transition.overlay }}>
          <motion.div
            initial={{ opacity: 0, filter: blur.surface, transform: reduceMotion ? UPRIGHT : TIPPED }}
            animate={{ opacity: 1, filter: "blur(0px)", transform: UPRIGHT, transition: { ...spring.dialog, opacity: transition.dialogFade } }}
            exit={{ opacity: 0, filter: blur.surface, transform: reduceMotion ? UPRIGHT : TIPPED, transition: transition.dismiss }}
            role="dialog"
            aria-modal="true"
            aria-label={detailItem.entity_names?.[0] || "Chi tiết ảnh"}
            className="bg-white dark:bg-slate-900 rounded-3xl max-w-5xl w-full max-h-[90vh] overflow-hidden grid md:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="bg-black flex items-center justify-center max-h-[50vh] md:max-h-[90vh]">
              <img src={detailItem.image_url || `/images/${detailItem.image_id}.jpg`} alt={detailItem.entity_names?.[0] || "Ảnh địa điểm"}
                className="w-full h-full object-contain" />
            </div>
            <div className="p-6 flex flex-col gap-5 overflow-y-auto">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h2 className="text-xl font-semibold leading-snug">{detailItem.entity_names?.[0] || "Địa điểm Việt Nam"}</h2>
                  {detailItem.leaf_labels?.[0] && (
                    <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">{shortLabel(detailItem.leaf_labels[0])}</p>
                  )}
                </div>
                <button onClick={() => setDetailItem(null)} aria-label="Đóng" className="p-1.5 rounded-lg hover:bg-slate-100 dark:hover:bg-slate-800">
                  <X className="w-5 h-5" />
                </button>
              </div>

              {detailItem.captions?.length > 0 && (
                <div className="space-y-2 text-sm leading-relaxed text-slate-700 dark:text-slate-300">
                  {detailItem.captions.map((c, idx) => <p key={idx}>{c}</p>)}
                </div>
              )}

              {Array.isArray(detailItem.evidence) && detailItem.evidence.length > 0 && (
                <p className="p-3 rounded-xl bg-slate-100 dark:bg-slate-800 text-xs leading-relaxed">
                  <span className="font-semibold">Vì sao ảnh này hiện ra:</span> {detailItem.evidence.join(" → ")}
                </p>
              )}

              <div className="mt-auto pt-4 border-t border-slate-200 dark:border-slate-800 flex flex-wrap gap-2">
                <button onClick={() => handleFindSimilar(detailItem)}
                  className="flex-1 inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-son hover:bg-son-dark text-white shadow-sm shadow-son/30 hover:shadow-md hover:shadow-son/30 text-sm font-semibold transition">
                  <Sparkles className="w-4 h-4" /> Tìm ảnh tương tự
                </button>
                <button type="button" onClick={() => toggleSave(detailItem)} aria-pressed={savedIds.has(detailItem.image_id)}
                  className={`inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl text-sm font-semibold border transition ${savedIds.has(detailItem.image_id)
                    ? "bg-son-soft border-son/40 text-son-dark dark:bg-slate-800 dark:text-red-300"
                    : "border-slate-300 dark:border-slate-700 hover:border-son/50 hover:bg-son-soft hover:text-son-dark dark:hover:bg-slate-800"}`}>
                  <IconSwap k={savedIds.has(detailItem.image_id) ? "on" : "off"}>
                    {savedIds.has(detailItem.image_id) ? <BookmarkCheck className="w-4 h-4" /> : <Bookmark className="w-4 h-4" />}
                  </IconSwap>
                  {savedIds.has(detailItem.image_id) ? "Đã lưu" : "Lưu ảnh"}
                </button>
                <a href={detailItem.image_url || `/images/${detailItem.image_id}.jpg`} target="_blank" rel="noreferrer"
                  className="px-4 py-2.5 rounded-xl border border-slate-300 dark:border-slate-700 text-sm font-medium hover:border-son/50 hover:bg-son-soft hover:text-son-dark dark:hover:bg-slate-800 dark:hover:text-red-300 transition">
                  Mở ảnh gốc
                </a>
                {isAdmin && (
                  <button onClick={() => handleHideImage(detailItem)}
                    className="px-4 py-2.5 rounded-xl border border-red-300 text-red-600 text-sm font-medium hover:bg-red-50 dark:hover:bg-red-950/40 transition">
                    Gỡ ảnh
                  </button>
                )}
              </div>
            </div>
          </motion.div>
        </motion.div>
      )}
      </AnimatePresence>
    </div>
  );
}
