import loginWall from "../data/loginWall.json";

// Wall of curated places drifting slowly behind a page: 6 local showcase photos + approved-image original
// URLs (hotlinked, no copies kept). Shared by the login and landing pages.
const LOCAL = ["hoian", "thienmu", "phunhai", "l81", "binhtay", "metro"].map((k) => ({
  t: k, u: `/static/showcase/${k}_0.jpg`, r: 0.67,
}));
export const WALL = [...LOCAL, ...loginWall];

export default function PhotoWall({ veil = "bg-white/70 dark:bg-slate-950/80" }) {
  return (
    <>
      <div aria-hidden="true" className="absolute inset-x-0 top-0 p-2 columns-2 sm:columns-3 md:columns-4 lg:columns-5 xl:columns-6 gap-2 motion-safe:animate-wall">
        {WALL.map((p, i) => (
          <img
            key={i}
            src={p.u}
            alt=""
            loading="lazy"
            style={{ aspectRatio: `1 / ${p.r}` }}
            onError={(e) => { e.currentTarget.style.display = "none"; }}
            className="w-full mb-2 rounded-2xl object-cover bg-slate-200 dark:bg-slate-800 break-inside-avoid"
          />
        ))}
      </div>
      <div className={`absolute inset-0 ${veil}`} />
    </>
  );
}
