// Dấu Việt mark: a red seal ("con dấu") with an inner frame like a carved stamp, holding Vietnam in gold,
// with Phú Quốc, Hoàng Sa and Trường Sa as dots. Outline traced from GADM. Keep in sync with the favicon in index.html.
const VN = "M11.5 8.4L12.3 7.5L13.5 8.3L14.2 7.4L14.7 7.9L15.0 7.4L15.7 8.1L16.1 7.4L16.4 7.3L16.7 7.7L17.5 7.4L17.8 7.1L17.7 6.7L18.9 6.0L20.2 7.1L21.7 7.1L22.4 7.4L21.8 8.3L22.1 9.4L22.8 9.5L23.7 10.3L24.8 10.2L25.3 10.6L24.2 11.3L23.7 12.4L23.4 11.8L22.7 12.0L23.0 12.5L22.3 12.3L22.4 12.6L21.8 12.9L21.8 13.7L20.4 14.4L19.6 16.7L20.6 18.3L21.5 18.8L21.5 19.6L22.0 20.4L23.5 22.0L25.6 23.4L25.5 23.7L25.9 23.6L25.8 24.0L27.3 25.8L28.2 29.1L28.0 29.5L28.5 32.3L28.2 32.2L28.3 31.8L28.0 32.0L28.3 32.7L27.9 33.1L28.3 33.2L27.9 33.4L28.1 34.0L27.5 35.2L25.8 36.3L25.3 36.3L25.1 36.8L23.0 37.7L22.9 37.4L22.3 37.6L21.7 39.5L21.2 39.5L20.8 40.1L19.3 40.7L18.4 41.8L17.8 42.0L17.5 41.8L17.8 41.5L17.8 39.3L18.3 38.6L17.5 38.0L17.0 38.3L17.2 38.0L16.8 37.5L17.8 37.2L18.3 36.8L18.3 36.2L18.9 36.4L19.9 36.0L20.1 36.4L20.9 36.5L20.9 36.0L20.1 35.4L20.0 34.6L20.6 34.2L21.5 34.4L21.4 33.7L22.1 33.7L23.2 32.9L24.1 32.8L23.9 31.4L24.2 30.0L23.6 28.5L24.1 27.3L23.9 26.4L24.2 26.2L24.2 25.6L23.3 24.6L23.8 23.8L22.7 23.2L22.5 22.6L22.0 22.8L21.7 21.6L19.9 19.9L19.3 18.6L18.4 18.0L18.6 17.5L15.5 15.9L16.0 15.4L16.0 15.0L17.1 15.2L17.7 14.7L18.1 14.0L17.2 13.6L17.3 13.1L16.7 13.2L17.3 12.6L16.1 11.9L15.1 12.6L13.7 12.1L13.0 11.2L13.4 10.1L12.7 10.2L12.6 9.6Z";
const ISLES = [[15.6, 37.9, 0.9], [32.6, 21.9, 0.9], [34.4, 22.8, 0.9], [33, 23.9, 0.8], [36.2, 37.2, 0.8], [38.4, 38.6, 0.9], [37, 40.4, 0.8], [39.6, 41.2, 0.8]];

export default function BrandLogo({ className = "w-9 h-9" }) {
  return (
    <svg viewBox="0 0 48 48" className={className} aria-hidden="true">
      <rect width="48" height="48" rx="11" fill="#D62828" />
      <rect x="3.2" y="3.2" width="41.6" height="41.6" rx="8" fill="none" stroke="#F4B400" strokeWidth="1.3" />
      <path d={VN} fill="#F4B400" stroke="#F4B400" strokeWidth="0.8" strokeLinejoin="round" />
      {ISLES.map(([x, y, r], i) => <circle key={i} cx={x} cy={y} r={r} fill="#F4B400" />)}
    </svg>
  );
}

// Seal + name. The name follows the text colour of the context (deep seal red on light, white on dark).
export function Wordmark({ className = "" }) {
  return (
    <span className={`inline-flex items-center gap-[0.3em] font-semibold tracking-tight leading-none ${className}`}>
      <BrandLogo className="w-[1.3em] h-[1.3em] shrink-0" />
      <span className="text-son-dark dark:text-white">Dấu Việt</span>
    </span>
  );
}
