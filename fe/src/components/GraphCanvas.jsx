import { useEffect, useMemo, useRef, useState } from "react";
import { forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY } from "d3-force";
import { Maximize2, Minus, Plus } from "lucide-react";

// Node kinds grouped by meaning so the colour says what a node is; Vietnamese names for the legend.
const KIND = {
  entity: ["#1F6F8B", "Địa danh"], place_group: ["#3FA7C4", "Nhóm địa điểm"],
  tinh: ["#475569", "Tỉnh"], tinh_moi: ["#475569", "Tỉnh (mới)"], huyen: ["#64748B", "Huyện"],
  xa: ["#94A3B8", "Xã"], xa_moi: ["#94A3B8", "Xã (mới)"], vung: ["#334155", "Vùng"], mien: ["#1E293B", "Miền"],
  giao_xu: ["#8B5CF6", "Giáo xứ"], parish: ["#8B5CF6", "Giáo xứ"], giao_hat: ["#7C3AED", "Giáo hạt"], deanery: ["#7C3AED", "Giáo hạt"],
  giao_phan: ["#6D28D9", "Giáo phận"], diocese: ["#6D28D9", "Giáo phận"], giao_tinh: ["#5B21B6", "Giáo tỉnh"],
  ton_giao: ["#A78BFA", "Tôn giáo"], nha_tho: ["#C4B5FD", "Nhà thờ"],
  person: ["#E76F51", "Người"], nguoi: ["#E76F51", "Người"], org: ["#F4A261", "Tổ chức"], tap_the: ["#F4A261", "Tập thể"],
  dynasty: ["#C99A06", "Triều đại"], thoi_ky: ["#C99A06", "Thời kỳ"], nam: ["#E0B43A", "Năm"], su_kien: ["#D62828", "Sự kiện"],
  value: ["#2A9D8F", "Giá trị"], type: ["#52B788", "Loại"], loai: ["#52B788", "Loại"], nhom: ["#40916C", "Nhóm"],
  h3_cell: ["#CBD5E1", "Ô lưới H3"], cell: ["#CBD5E1", "Ô lưới H3"],
  admin: ["#64748B", "Đơn vị hành chính"], place: ["#3FA7C4", "Nơi chốn"], group: ["#40916C", "Nhóm"],
  member: ["#F4A261", "Thành viên"], text: ["#A8A29E", "Văn bản"],
};
const SPARE = ["#0EA5E9", "#14B8A6", "#F59E0B", "#EC4899", "#84CC16", "#6366F1"];
export const kindColor = (k) => KIND[k]?.[0] ?? SPARE[[...(k || "")].reduce((a, c) => a + c.charCodeAt(0), 0) % SPARE.length];
export const kindName = (k) => KIND[k]?.[1] ?? k;
const radius = (n, sel) => (sel ? 15 : n.kind === "entity" ? 11 : 8.5);

// Neo4j-Browser-like canvas: drag nodes (they stay where dropped, double-click to release), drag the
// background to pan, wheel to zoom at the cursor, click a node to select it, double-click to expand its
// neighbours, Shift+drag from one node to another to add a relation, click a relation to delete it.
// A selected node shows only itself, its direct neighbours and the relations between them (user 01/12);
// relation names show around the focused node (hovered, else selected).
export default function GraphCanvas({ nodes, links, selected, onSelect, onExpand, onLinkClick, onConnect, className = "" }) {
  const svgRef = useRef(null);
  const sim = useRef(null);
  const data = useRef({ nodes: new Map(), links: [] });
  const autoFit = useRef(true);
  const [, setTick] = useState(0);
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const [hover, setHover] = useState(null);
  const [temp, setTemp] = useState(null); // line drawn while Shift+dragging
  const drag = useRef(null);

  const size = () => ({ w: svgRef.current?.clientWidth || 800, h: svgRef.current?.clientHeight || 600 });
  const fit = () => {
    const ns = [...data.current.nodes.values()].filter((n) => n.x !== undefined);
    if (!ns.length) return;
    const xs = ns.map((n) => n.x), ys = ns.map((n) => n.y);
    const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const { w, h } = size();
    const k = Math.min(2, Math.max(0.2, Math.min(w / (x1 - x0 + 120), h / (y1 - y0 + 120))));
    setView({ k, x: -k * (x0 + x1) / 2, y: -k * (y0 + y1) / 2 });
  };

  // keep simulation objects (positions) across updates, add new ones near their neighbour
  useEffect(() => {
    const old = data.current.nodes;
    const fresh = new Map();
    for (const n of nodes) {
      const prev = old.get(n.id);
      fresh.set(n.id, prev ? Object.assign(prev, n) : { ...n });
    }
    const ls = links
      .filter((l) => fresh.has(l.source) && fresh.has(l.target))
      .map((l) => ({ ...l, source: fresh.get(l.source), target: fresh.get(l.target) }));
    for (const l of ls) {
      for (const [a, b] of [[l.source, l.target], [l.target, l.source]]) {
        if (a.x === undefined && b.x !== undefined) {
          a.x = b.x + (Math.random() - 0.5) * 80;
          a.y = b.y + (Math.random() - 0.5) * 80;
        }
      }
    }
    data.current = { nodes: fresh, links: ls };
    const all = [...fresh.values()];
    if (!sim.current) {
      // settles fast and then stops, like Neo4j Browser; a dropped node stays pinned
      sim.current = forceSimulation()
        .alphaDecay(0.05)
        .velocityDecay(0.5)
        .force("charge", forceManyBody().strength(-520).distanceMax(700))
        .force("collide", forceCollide(30))
        .force("x", forceX(0).strength(0.02))
        .force("y", forceY(0).strength(0.02))
        .on("tick", () => setTick((t) => t + 1))
        .on("end", () => autoFit.current && fit());
    }
    const added = all.filter((n) => n.vx === undefined).length;
    if (added) autoFit.current = true;
    sim.current.nodes(all);
    sim.current.force("link", forceLink(ls).id((d) => d.id).distance(150).strength(0.4));
    // only the new nodes need room: old ones barely move when something is added
    sim.current.alpha(added ? Math.min(0.7, 0.2 + added / 50) : 0.05).restart();
  }, [nodes, links]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => () => sim.current?.stop(), []);

  const toWorld = (ev) => {
    const r = svgRef.current.getBoundingClientRect();
    return { x: (ev.clientX - r.left - r.width / 2 - view.x) / view.k, y: (ev.clientY - r.top - r.height / 2 - view.y) / view.k };
  };
  const nodeAt = (p) => [...data.current.nodes.values()].find((n) => Math.hypot(n.x - p.x, n.y - p.y) <= 16);

  const down = (ev, n) => {
    ev.stopPropagation();
    ev.currentTarget.setPointerCapture?.(ev.pointerId);
    autoFit.current = false;
    if (n && ev.shiftKey) {
      drag.current = { mode: "connect", from: n };
      setTemp({ x1: n.x, y1: n.y, x2: n.x, y2: n.y });
    } else if (n) {
      drag.current = { mode: "node", n, moved: false, wasPinned: n.fx != null };
      n.fx = n.x;
      n.fy = n.y;
      sim.current.alphaTarget(0.1).restart();
    } else {
      drag.current = { mode: "pan", sx: ev.clientX, sy: ev.clientY, v: view };
    }
  };
  const move = (ev) => {
    const d = drag.current;
    if (!d) return;
    if (d.mode === "pan") {
      setView({ ...d.v, x: d.v.x + ev.clientX - d.sx, y: d.v.y + ev.clientY - d.sy });
    } else if (d.mode === "node") {
      const p = toWorld(ev);
      d.n.fx = p.x;
      d.n.fy = p.y;
      d.moved = true;
    } else {
      const p = toWorld(ev);
      setTemp((t) => ({ ...t, x2: p.x, y2: p.y }));
    }
  };
  const up = (ev) => {
    const d = drag.current;
    drag.current = null;
    if (!d) return;
    if (d.mode === "node") {
      sim.current.alphaTarget(0);
      if (!d.moved) {
        if (d.wasPinned === false) { d.n.fx = null; d.n.fy = null; }
        onSelect(d.n.id);
      }
    } else if (d.mode === "connect") {
      setTemp(null);
      const target = nodeAt(toWorld(ev));
      if (target && target.id !== d.from.id) onConnect(d.from.id, target.id);
    }
  };
  // zoom keeping the point under (cx, cy) — screen offsets from the canvas centre — in place
  const zoom = (f, cx = 0, cy = 0) => {
    autoFit.current = false;
    setView((v) => {
      const k = Math.min(3, Math.max(0.2, v.k * f));
      const r = k / v.k;
      return { k, x: cx - (cx - v.x) * r, y: cy - (cy - v.y) * r };
    });
  };
  const wheel = (ev) => {
    const r = svgRef.current.getBoundingClientRect();
    zoom(ev.deltaY < 0 ? 1.15 : 1 / 1.15, ev.clientX - r.left - r.width / 2, ev.clientY - r.top - r.height / 2);
  };
  useEffect(() => {
    const el = svgRef.current;
    const stop = (e) => e.preventDefault();
    el.addEventListener("wheel", stop, { passive: false });
    return () => el.removeEventListener("wheel", stop);
  }, []);

  const { nodes: ns, links: ls } = data.current;
  const focus = hover ?? selected;
  const near = useMemo(() => {
    const s = new Set(focus ? [focus] : []);
    for (const l of ls) {
      if (l.source.id === focus) s.add(l.target.id);
      if (l.target.id === focus) s.add(l.source.id);
    }
    return s;
  }, [focus, ls, ns.size]); // eslint-disable-line react-hooks/exhaustive-deps
  const shown = useMemo(() => { // selected node + direct neighbours; null = everything
    if (!selected) return null;
    const s = new Set([selected]);
    for (const l of ls) {
      if (l.source.id === selected) s.add(l.target.id);
      if (l.target.id === selected) s.add(l.source.id);
    }
    return s;
  }, [selected, ls, ns.size]); // eslint-disable-line react-hooks/exhaustive-deps
  const kinds = useMemo(() => {
    const c = new Map();
    for (const n of ns.values()) c.set(n.kind, (c.get(n.kind) || 0) + 1);
    return [...c.entries()].sort((a, b) => b[1] - a[1]);
  }, [ns.size, nodes]); // eslint-disable-line react-hooks/exhaustive-deps
  const allLabels = ns.size <= 60 || view.k >= 1.4;
  const edgeNames = hover != null || near.size <= 11; // a busy selected node shows relation names on hover only
  const cut = (t, n) => (t && t.length > n ? t.slice(0, n - 1) + "…" : t || "");
  const { w, h } = size();
  const btn = "w-8 h-8 grid place-items-center rounded-lg bg-white/95 dark:bg-slate-800/95 border border-slate-200 dark:border-slate-700 shadow-sm hover:bg-slate-50 dark:hover:bg-slate-700";

  return (
    <div className={`relative rounded-2xl overflow-hidden border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950 ${className}`}>
      <svg ref={svgRef} className="w-full h-full touch-none select-none"
        onPointerDown={(e) => down(e, null)} onPointerMove={move} onPointerUp={up} onWheel={wheel}
        role="img" aria-label="Sơ đồ graph">
        <defs>
          <pattern id="dots" width="22" height="22" patternUnits="userSpaceOnUse">
            <circle cx="1" cy="1" r="1" className="fill-slate-300 dark:fill-slate-800" />
          </pattern>
          {["off", "on"].map((s) => (
            <marker key={s} id={`arrow-${s}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
              <path d="M0,0 L10,5 L0,10 z" fill={s === "on" ? "#1F6F8B" : "#94A3B8"} />
            </marker>
          ))}
        </defs>
        <rect width="100%" height="100%" fill="url(#dots)" />
        <g transform={`translate(${w / 2 + view.x},${h / 2 + view.y}) scale(${view.k})`}>
          {ls.map((l, i) => {
            const { source: s, target: t } = l;
            if (s.x === undefined || t.x === undefined) return null;
            if (shown && s.id !== selected && t.id !== selected) return null;
            const on = focus && (s.id === focus || t.id === focus);
            const rs = radius(s, s.id === selected), rt = radius(t, t.id === selected);
            const dx = t.x - s.x, dy = t.y - s.y, len = Math.hypot(dx, dy) || 1;
            const x1 = s.x + (dx / len) * rs, y1 = s.y + (dy / len) * rs, x2 = t.x - (dx / len) * (rt + 2), y2 = t.y - (dy / len) * (rt + 2);
            const angle = (Math.atan2(dy, dx) * 180) / Math.PI;
            const flip = angle > 90 || angle < -90;
            return (
              <g key={i} className="cursor-pointer" onPointerDown={(e) => e.stopPropagation()}
                onClick={() => onLinkClick({ src: s.id, predicate: l.p, dst: t.id, srcLabel: s.label, dstLabel: t.label })}>
                <title>{`${l.p} · bấm để xóa liên kết`}</title>
                <line x1={x1} y1={y1} x2={x2} y2={y2} stroke="transparent" strokeWidth="10" />
                <line x1={x1} y1={y1} x2={x2} y2={y2} stroke={on ? "#1F6F8B" : "#94A3B8"} strokeWidth={on ? 1.8 : 1}
                  markerEnd={`url(#arrow-${on ? "on" : "off"})`} />
                {on && edgeNames && (
                  <text x={(x1 + x2) / 2} y={(y1 + y2) / 2 - 4} fontSize="9.5" fontWeight="500" textAnchor="middle"
                    className="fill-son dark:fill-red-300 stroke-slate-50 dark:stroke-slate-950" strokeWidth="3" paintOrder="stroke"
                    transform={`rotate(${flip ? angle + 180 : angle} ${(x1 + x2) / 2} ${(y1 + y2) / 2})`}>
                    {l.p}
                  </text>
                )}
              </g>
            );
          })}
          {temp && <line x1={temp.x1} y1={temp.y1} x2={temp.x2} y2={temp.y2} stroke="#D62828" strokeDasharray="5 4" strokeWidth="2" />}
          {[...ns.values()].map((n) => {
            if (n.x === undefined || (shown && !shown.has(n.id))) return null;
            const sel = n.id === selected;
            const r = radius(n, sel);
            const label = sel || near.has(n.id) || allLabels;
            return (
              <g key={n.id} transform={`translate(${n.x},${n.y})`} className="cursor-grab"
                onPointerEnter={() => setHover(n.id)} onPointerLeave={() => setHover(null)}
                onPointerDown={(e) => down(e, n)}
                onDoubleClick={(e) => { e.stopPropagation(); if (n.fx != null) { n.fx = null; n.fy = null; } onExpand(n.id); }}>
                <title>{`${n.label} (${kindName(n.kind)}) · bấm đúp để mở rộng · Shift+kéo sang node khác để nối`}</title>
                {sel && <circle r={r + 6} fill="none" stroke="#D62828" strokeWidth="2.5" />}
                <circle r={r} fill={kindColor(n.kind)} className="stroke-white dark:stroke-slate-950" strokeWidth="2" />
                {label && (
                  <text y={r + 13} fontSize={sel ? 12.5 : 10.5} fontWeight={sel ? 600 : 500} textAnchor="middle" pointerEvents="none"
                    className="fill-slate-800 dark:fill-slate-100 stroke-slate-50 dark:stroke-slate-950" strokeWidth="3.5" paintOrder="stroke">
                    {cut(n.label, sel ? 40 : 28)}
                  </text>
                )}
              </g>
            );
          })}
        </g>
      </svg>

      <div className="absolute top-3 right-3 flex flex-col gap-1.5">
        <button type="button" onClick={() => zoom(1.25)} className={btn} aria-label="Phóng to"><Plus className="w-4 h-4" /></button>
        <button type="button" onClick={() => zoom(1 / 1.25)} className={btn} aria-label="Thu nhỏ"><Minus className="w-4 h-4" /></button>
        <button type="button" onClick={() => { autoFit.current = true; fit(); }} className={btn} aria-label="Vừa khung" title="Vừa khung"><Maximize2 className="w-4 h-4" /></button>
      </div>

      <div className="absolute left-3 bottom-3 max-w-[70%] flex flex-wrap gap-x-3 gap-y-1 px-3 py-2 rounded-xl bg-white/90 dark:bg-slate-900/90 border border-slate-200 dark:border-slate-700 text-xs">
        {kinds.map(([k, c]) => (
          <span key={k} className="inline-flex items-center gap-1.5">
            <span className="w-2.5 h-2.5 rounded-full" style={{ background: kindColor(k) }} />
            {kindName(k)} <span className="text-slate-400">{c}</span>
          </span>
        ))}
      </div>
    </div>
  );
}
