import { Link } from "react-router-dom";
import { ArrowRight, Camera, Layers, MapPin, Network, Search, Sparkles } from "lucide-react";
import { Wordmark } from "../components/BrandLogo";
import ThemeToggle from "../components/ThemeToggle";
import { useAuth } from "../context/AuthContext";
import VietnamMap from "../components/VietnamMap";
import PhotoWall, { WALL } from "../components/PhotoWall";

// Public front page for signed-out visitors (signed-in ones get the search page at "/"). No figures on purpose.
const FEATURES = [
  { icon: Search, title: "Tìm bằng lời mô tả", text: "Gõ điều bạn nhớ: tên, nơi chốn hay khung cảnh. Không cần đúng tên gọi chính thức." },
  { icon: Camera, title: "Tìm bằng một bức ảnh", text: "Tải lên một tấm ảnh để tìm những nơi trông giống, hoặc xem thêm góc chụp khác." },
  { icon: Layers, title: "Nhiều ý trong một câu", text: "Hỏi cùng lúc nhiều nơi, kết quả được chia đủ cho từng ý bạn nhắc tới." },
  { icon: Network, title: "Hiểu mối liên hệ", text: "Nối địa danh với tỉnh thành, nhân vật, sự kiện để trả lời cả những câu hỏi vòng." },
];
const STEPS = [
  { title: "Mô tả", text: "Viết như đang kể cho bạn bè nghe về một nơi." },
  { title: "Xem kết quả", text: "Ảnh hợp nhất hiện lên trước, kèm tên và nơi chốn." },
  { title: "Khám phá tiếp", text: "Lưu ảnh, mở ảnh gốc hoặc tìm những nơi tương tự." },
];
const EXAMPLES = ["chùa cổ bên sông Hương", "cầu sơn đỏ giữa hồ", "nhà thờ gạch đỏ ở Sài Gòn", "phố cổ đèn lồng về đêm"];
const SHOWCASE = WALL.filter((p) => p.t && !/^[a-z0-9]+$/.test(p.t)).slice(0, 8);

const cta = "inline-flex items-center justify-center gap-2 rounded-xl px-5 py-3 font-semibold transition focus:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:ring-son";

export default function LandingPage() {
  const { isAuthenticated } = useAuth();
  const start = isAuthenticated ? "/search" : "/login?signup";  // signed in: straight to the search page
  return (
    <div className="min-h-[100dvh] bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100">
      <header className="sticky top-0 z-30 backdrop-blur bg-white/75 dark:bg-slate-950/75 border-b border-slate-200/70 dark:border-slate-800">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 h-14 flex items-center justify-between gap-3">
          <Wordmark className="text-xl" />
          <div className="flex items-center gap-2">
            <ThemeToggle />
            <Link to={isAuthenticated ? "/search" : "/login"} className="rounded-xl px-4 py-2 text-sm font-semibold text-son-dark dark:text-red-300 hover:bg-son-soft dark:hover:bg-slate-800">
              {isAuthenticated ? "Vào tìm kiếm" : "Đăng nhập"}
            </Link>
          </div>
        </div>
      </header>

      {/* Hero over the drifting photo wall */}
      <section className="relative overflow-hidden">
        <PhotoWall veil="bg-white/80 dark:bg-slate-950/85" />
        <div className="relative max-w-6xl mx-auto px-4 sm:px-6 py-12 sm:py-20 grid gap-10 lg:grid-cols-[minmax(0,1fr)_auto] items-center">
          <div>
            <p className="inline-flex items-center gap-1.5 rounded-full bg-vang-soft text-vang-dark px-3 py-1 text-xs font-semibold">
              <MapPin className="w-3.5 h-3.5" /> Địa danh Việt Nam
            </p>
            <h1 className="mt-4 text-3xl sm:text-5xl font-bold tracking-tight leading-tight">
              Tìm ảnh địa danh <span className="text-son">bằng lời mô tả</span>
            </h1>
            <p className="mt-4 max-w-xl text-base sm:text-lg text-slate-600 dark:text-slate-300">
              Kể điều bạn nhớ về một nơi, VieImage tìm đúng bức ảnh: từ đình chùa, cầu cổ đến phố xá và danh thắng khắp ba miền.
            </p>
            <div className="mt-7 flex flex-col sm:flex-row gap-3">
              <Link to={start} className={`${cta} bg-son hover:bg-son-dark text-white shadow-md shadow-son/30`}>
                Bắt đầu tìm <ArrowRight className="w-4 h-4" />
              </Link>
              <Link to="/login" className={`${cta} border border-slate-300 dark:border-slate-600 bg-white/80 dark:bg-slate-900/80 hover:bg-white dark:hover:bg-slate-900`}>
                Tôi đã có tài khoản
              </Link>
            </div>
            <div className="mt-6 flex flex-wrap gap-2">
              {EXAMPLES.map((q) => (
                <Link key={q} to={start} className="rounded-full border border-slate-200 dark:border-slate-700 bg-white/80 dark:bg-slate-900/80 px-3 py-1.5 text-sm text-slate-600 dark:text-slate-300 hover:border-son/50 hover:text-son-dark">
                  “{q}”
                </Link>
              ))}
            </div>
          </div>
          <div className="rounded-[28px] overflow-hidden shadow-2xl shadow-black/20 justify-self-center">
            <VietnamMap />
          </div>
        </div>
      </section>

      <section className="max-w-6xl mx-auto px-4 sm:px-6 py-14 sm:py-20">
        <h2 className="text-2xl sm:text-3xl font-bold tracking-tight">Tìm theo cách bạn nghĩ</h2>
        <p className="mt-2 text-slate-600 dark:text-slate-300">Không phải nhớ từ khoá, cứ hỏi tự nhiên.</p>
        <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {FEATURES.map(({ icon: Icon, title, text }) => (
            <div key={title} className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-5">
              <span className="inline-grid place-items-center w-10 h-10 rounded-xl bg-son-soft text-son dark:bg-slate-800 dark:text-red-300">
                <Icon className="w-5 h-5" />
              </span>
              <h3 className="mt-4 font-semibold">{title}</h3>
              <p className="mt-1.5 text-sm text-slate-600 dark:text-slate-400">{text}</p>
            </div>
          ))}
        </div>
      </section>

      <section className="bg-white dark:bg-slate-900 border-y border-slate-200 dark:border-slate-800">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-14 sm:py-20 grid gap-10 lg:grid-cols-2 items-center">
          <div>
            <h2 className="text-2xl sm:text-3xl font-bold tracking-tight">Ba bước là có ảnh</h2>
            <ol className="mt-8 space-y-6">
              {STEPS.map((s, i) => (
                <li key={s.title} className="flex gap-4">
                  <span className="shrink-0 grid place-items-center w-9 h-9 rounded-full bg-son text-white font-semibold">{i + 1}</span>
                  <div>
                    <h3 className="font-semibold">{s.title}</h3>
                    <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">{s.text}</p>
                  </div>
                </li>
              ))}
            </ol>
          </div>
          <div className="grid grid-cols-2 gap-3">
            {SHOWCASE.slice(0, 4).map((p) => (
              <figure key={p.u} className="relative overflow-hidden rounded-2xl bg-slate-200 dark:bg-slate-800 aspect-[4/3]">
                <img src={p.u} alt={p.t} loading="lazy" className="w-full h-full object-cover"
                  onError={(e) => { e.currentTarget.parentElement.style.display = "none"; }} />
                <figcaption className="absolute inset-x-0 bottom-0 p-2 text-xs font-medium text-white bg-gradient-to-t from-black/70 to-transparent">{p.t}</figcaption>
              </figure>
            ))}
          </div>
        </div>
      </section>

      <section className="max-w-6xl mx-auto px-4 sm:px-6 py-14 sm:py-20">
        <div className="rounded-[28px] bg-gradient-to-br from-son to-son-dark text-white p-8 sm:p-12 flex flex-col lg:flex-row lg:items-center justify-between gap-6">
          <div>
            <h2 className="text-2xl sm:text-3xl font-bold tracking-tight flex items-center gap-2">
              <Sparkles className="w-6 h-6 text-vang" /> Bắt đầu hành trình của bạn
            </h2>
            <p className="mt-2 text-white/85">Tạo tài khoản bằng tên đăng nhập, không cần email.</p>
          </div>
          <Link to={start} className={`${cta} bg-white text-son-dark hover:bg-vang-soft shrink-0`}>
            Tạo tài khoản <ArrowRight className="w-4 h-4" />
          </Link>
        </div>
      </section>

      <footer className="border-t border-slate-200 dark:border-slate-800">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-6 flex flex-col sm:flex-row items-center justify-between gap-2 text-sm text-slate-500">
          <Wordmark className="text-base" />
          <span>Ảnh thuộc về các nguồn gốc được dẫn kèm.</span>
        </div>
      </footer>
    </div>
  );
}
