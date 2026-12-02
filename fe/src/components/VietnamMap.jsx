import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowLeft, ExternalLink } from "lucide-react";
import { blur, scale, spring, staggerStep, transition } from "../lib/motion";
import map from "../data/loginMap.json";

// Same equirectangular projection the map paths were built with (lon0, lat1, kx, scale in loginMap.json).
const xy = (lat, lon) => [(lon - map.lon0) * map.kx * map.scale, (map.lat1 - lat) * map.scale];
const ISLANDS = [
  { label: "Quần đảo Hoàng Sa", at: [16.5, 111.6], dots: [[16.53, 111.6], [16.45, 111.75], [16.6, 111.45], [16.35, 111.55]] },
  { label: "Quần đảo Trường Sa", at: [10.2, 112.4], dots: [[10.4, 114.3], [9.9, 113.9], [9.4, 113.2], [8.9, 112.6], [10.9, 114.4], [8.65, 111.9]] },
];
// Atlas-like land colours by terrain region (set per province by scripts/vnmap.py): darker green
// mountains, drier yellow-green highlands and south-central coast, light green river deltas.
const LAND = {
  nui_bac: "#7FA35F", trung_du: "#98BA70", dong_bang_song_hong: "#C6E09F", bac_trung_bo: "#A8C77E",
  duyen_hai_nam_trung_bo: "#C9CF8C", tay_nguyen: "#9FB063", dong_nam_bo: "#B4CD84", dbscl: "#CDE6A4",
};
// one point per area, showing its first (best) hand-picked place
const POINTS = map.areas.map((a) => ({ ...a.places[0], area: a.name, lat: a.lat, lon: a.lon, at: xy(a.lat, a.lon) }));
// each point's pointer target reaches at most half way to its nearest neighbour (Đà Nẵng and Hội An are ~9px
// apart), so a close neighbour drawn later never takes the pointer from it
for (const p of POINTS) {
  const near = Math.min(...POINTS.filter((q) => q !== p).map((q) => Math.hypot(q.at[0] - p.at[0], q.at[1] - p.at[1])));
  p.hit = Math.max(4, Math.min(14, near / 2));
}

// Map of Vietnam with one point per tourist area. Clicking a point opens its photo over the map;
// "Bản đồ" (or Esc) closes it and the map is back.
export default function VietnamMap({ className = "" }) {
  const [open, setOpen] = useState(null);
  const [tip, setTip] = useState(null); // the point under the pointer or keyboard focus: {p, x, y} in px of the box
  const [origin, setOrigin] = useState("50% 50%"); // the clicked point: the photo grows out of it and back into it
  const box = useRef(null);
  const back = useRef(null);
  const lastPoint = useRef(null);

  const close = () => { setOpen(null); setTimeout(() => lastPoint.current?.focus(), 0); };
  useEffect(() => {
    if (!open) return undefined;
    back.current?.focus();
    const esc = (e) => e.key === "Escape" && close();
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [open]);
  const showTip = (e, p) => {
    const b = box.current.getBoundingClientRect(), pt = e.currentTarget.getBoundingClientRect();
    setTip({ p, x: pt.left + pt.width / 2 - b.left, y: pt.top - b.top });
  };
  const choose = (e, p) => {
    setTip(null);
    lastPoint.current = e.currentTarget;
    const b = box.current.getBoundingClientRect(), pt = e.currentTarget.getBoundingClientRect();
    setOrigin(`${((pt.left + pt.width / 2 - b.left) / b.width) * 100}% ${((pt.top + pt.height / 2 - b.top) / b.height) * 100}%`);
    setOpen(p);
  };

  return (
    <div ref={box} className={`relative bg-gradient-to-br from-[#CFE7F5] via-[#A9D3EC] to-[#7DB8DD] dark:from-[#1E3A4C] dark:to-[#10283A] p-3 sm:p-6 overflow-hidden ${className}`}>
      <svg
        viewBox={`0 0 ${map.w} ${map.h}`}
        className="block h-[min(40dvh,calc(100dvh-460px))] min-h-[160px] w-auto mx-auto lg:h-[min(78vh,640px)]"
        role="group"
        aria-label="Bản đồ Việt Nam với các khu du lịch"
        aria-hidden={open ? "true" : undefined}
      >
        <defs>
          <filter id="land-shadow" x="-10%" y="-10%" width="120%" height="120%">
            <feDropShadow dx="0" dy="2" stdDeviation="3" floodColor="#0B3954" floodOpacity="0.35" />
          </filter>
        </defs>
        <g filter="url(#land-shadow)">
          {map.provinces.map((p) => (
            <path key={p.n} d={p.d} fill={LAND[p.r] || "#B5D08A"} stroke="#FFFFFF" strokeOpacity="0.7" strokeWidth="0.6">
              <title>{p.n}</title>
            </path>
          ))}
        </g>
        <path d={map.outline} fill="none" stroke="#4F6F3A" strokeWidth="1" strokeLinejoin="round" />

        {ISLANDS.map((g) => {
          const [lx, ly] = xy(...g.at);
          return (
            <g key={g.label}>
              {g.dots.map((p, i) => { const [x, y] = xy(...p); return <circle key={i} cx={x} cy={y} r="1.9" fill="#E9D9A6" stroke="#8A6D1F" strokeWidth="0.6" />; })}
              <text x={lx} y={ly + 20} fontSize="11" textAnchor="middle" fill="#0B3954" fillOpacity="0.75">{g.label}</text>
            </g>
          );
        })}

        {POINTS.map((p, i) => {
          const [x, y] = p.at;
          return (
            // each point pops in once, north to south (a rare moment: spring.bounce, staggered)
            <motion.g
              initial={{ opacity: 0, scale: 0 }} animate={{ opacity: 1, scale: 1 }}
              transition={{ ...spring.bounce, delay: 0.2 + i * staggerStep }}
              style={{ transformBox: "fill-box", transformOrigin: "center" }}
              key={p.area}
              role="button"
              tabIndex={open ? -1 : 0}
              aria-label={`${p.area}: ${p.title}`}
              onClick={(e) => choose(e, p)}
              onPointerEnter={(e) => e.pointerType === "mouse" && showTip(e, p)}
              onPointerLeave={() => setTip(null)}
              onFocus={(e) => showTip(e, p)}
              onBlur={() => setTip(null)}
              onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), choose(e, p))}
              className="cursor-pointer outline-none group"
            >
              <circle cx={x} cy={y} r={p.hit} fill="transparent" />
              <circle cx={x} cy={y} r="6" fill="#D62828" stroke="#FFFFFF" strokeWidth="2.2"
                className="transition-all group-hover:[r:8] group-hover:fill-[#F4B400] group-focus-visible:[r:9] group-focus-visible:fill-[#F4B400]" />
            </motion.g>
          );
        })}
      </svg>

      {/* the name of the point under the pointer (recipe overlay.md, tooltip): grows from its point out of 0.7;
          moving to the next point, it follows at once (a warm tooltip doesn't animate again) */}
      <AnimatePresence>
        {tip && !open && (
          <motion.div key="tip" role="tooltip" className="pointer-events-none absolute z-20 -translate-x-1/2 -translate-y-full"
            style={{ left: tip.x, top: tip.y - 6 }}>
            <motion.div
              initial={{ opacity: 0, scale: scale.tooltip }}
              animate={{ opacity: 1, scale: 1, transition: spring.tooltip }}
              exit={{ opacity: 0, scale: scale.tooltip, transition: transition.swap }}
              style={{ originY: 1 }}
              className="px-3 py-1.5 rounded-xl bg-slate-900/95 text-white shadow-lg text-center whitespace-nowrap">
              <span className="block text-sm font-semibold leading-tight">{tip.p.area}</span>
              <span className="block text-xs text-white/75 leading-tight">{tip.p.title}</span>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* the photo of the chosen place, over the map */}
      <AnimatePresence>
      {open && (
        <motion.div key="place" role="dialog" aria-modal="false" aria-label={`${open.title}, ${open.area}`}
          initial={{ opacity: 0, scale: scale.popover, filter: blur.surface }}
          animate={{ opacity: 1, scale: 1, filter: "blur(0px)", transition: spring.pop }}
          exit={{ opacity: 0, scale: scale.popover, filter: blur.surface, transition: transition.dismiss }}
          style={{ transformOrigin: origin }}
          className="absolute inset-0 z-10 bg-slate-900 flex flex-col">
          <div className="relative flex-1 min-h-0">
            <img src={open.img} alt={open.title} className="absolute inset-0 w-full h-full object-cover" />
            <div className="absolute inset-0 bg-gradient-to-t from-slate-900 via-slate-900/20 to-transparent" />
            <button ref={back} type="button" onClick={close}
              className="absolute top-4 left-4 inline-flex items-center gap-1.5 px-3.5 py-2 rounded-full bg-white/90 hover:bg-white text-son text-sm font-semibold shadow focus:outline-none focus-visible:ring-4 focus-visible:ring-vang">
              <ArrowLeft className="w-4 h-4" /> Bản đồ
            </button>
          </div>
          <div className="p-5 sm:p-6 text-white space-y-2">
            <p className="text-sm text-vang font-medium">{open.area}</p>
            <h3 className="text-2xl font-semibold leading-tight">{open.title}</h3>
            {open.text && <p className="text-sm text-white/80 leading-relaxed line-clamp-3">{open.text}</p>}
            {open.url && (
              <a href={open.url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-sm font-medium text-white hover:underline">
                Đọc trên Wikipedia <ExternalLink className="w-3.5 h-3.5" />
              </a>
            )}
          </div>
        </motion.div>
      )}
      </AnimatePresence>
    </div>
  );
}
