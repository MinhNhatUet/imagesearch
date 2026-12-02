import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Loader2 } from "lucide-react";
import { authAPI, supabaseAuth, supabaseEnabled } from "../services/api";
import { useAuth } from "../context/AuthContext";
import { Wordmark } from "../components/BrandLogo";
import { AnimatePresence, motion } from "motion/react";
import { blur, transition } from "../lib/motion";

// Sign in <-> sign up: the heading swaps in place (fade, light blur, a short slide; text never scales) and the
// sign-up fields unfold and fold back (recipe disclosure.md: height on transition.disclosure, out of a light blur).
const swapText = {
  initial: { opacity: 0, y: 6, filter: blur.icon },
  animate: { opacity: 1, y: 0, filter: "blur(0px)", transition: transition.reveal },
  exit: { opacity: 0, y: -6, filter: blur.icon, transition: transition.swap },
};
const unfold = {
  initial: { height: 0, opacity: 0, filter: blur.disclosure },
  animate: { height: "auto", opacity: 1, filter: "blur(0px)", transition: transition.disclosure },
  exit: { height: 0, opacity: 0, filter: blur.disclosure, transition: transition.disclosure },
};
import ThemeToggle from "../components/ThemeToggle";
import PhotoWall from "../components/PhotoWall";
import VietnamMap from "../components/VietnamMap";


export default function AuthPage() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [password2, setPassword2] = useState("");
  const [signup, setSignup] = useState(() => new URLSearchParams(window.location.search).has("signup"));
  const [loading, setLoading] = useState(false);

  const { refreshMe } = useAuth();
  const navigate = useNavigate();

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (signup && password !== password2) { window.alert("Hai lần nhập mật khẩu chưa giống nhau."); return; }
    setLoading(true);
    try {
      const creds = { username: username.trim().toLowerCase(), password };
      let res;
      if (supabaseEnabled && signup) {
        // the API makes the Supabase account, already confirmed: no email, no mail-rate limit
        res = await authAPI.register(creds);
      } else if (supabaseEnabled) {
        // a plain name signs in as the placeholder email the API gave it at sign-up; a full email stays as is
        const email = creds.username.includes("@") ? creds.username : `${creds.username}@users.imgsearch.invalid`;
        res = await authAPI.loginSupabase(await supabaseAuth(false, email, password));
      } else {
        res = signup ? await authAPI.register(creds) : await authAPI.login(creds);
      }
      await refreshMe();
      navigate(res.role === "admin" ? "/admin" : "/search", { replace: true });
    } catch (err) {
      // a dialog, not the toast at the bottom (user, 30/11); Supabase's English wording for a wrong password translated
      window.alert(/invalid login credentials/i.test(err.message) ? "Sai tên đăng nhập hoặc mật khẩu." : err.message);
    } finally {
      setLoading(false);
    }
  };

  const input =
    "w-full px-3.5 py-2 sm:py-2.5 rounded-xl border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-950 focus:outline-none focus:ring-2 focus:ring-son focus:border-son dark:focus:ring-red-300";

  return (
    <div className="relative min-h-[100dvh] overflow-hidden bg-slate-100 dark:bg-slate-950">
      <PhotoWall />

      <div className="absolute top-3 right-3 sm:top-5 sm:right-5 z-20">
        <ThemeToggle />
      </div>

      <main className="relative z-10 min-h-[100dvh] flex items-center justify-center px-4 pt-4 pb-14 sm:p-8">
        <div className="w-full max-w-md lg:max-w-5xl rounded-[28px] overflow-hidden shadow-2xl shadow-black/40 bg-white dark:bg-slate-900 grid lg:grid-cols-[auto_minmax(0,1fr)]">
          <div className="px-5 py-4 sm:p-10 lg:col-start-2 lg:row-start-1 self-center">
            <Wordmark className="text-xl sm:text-3xl" />
            <AnimatePresence mode="wait" initial={false}>
              <motion.div key={signup ? "up" : "in"} {...swapText}>
                <h1 className="mt-2 sm:mt-6 text-lg sm:text-xl font-semibold">{signup ? "Tạo tài khoản" : "Đăng nhập"}</h1>
                <p className="mt-1 hidden sm:block text-sm text-slate-500 dark:text-slate-400">
                  {signup ? "Tạo tài khoản để tìm ảnh địa danh Việt Nam bằng mô tả." : "Tìm ảnh địa danh Việt Nam bằng mô tả."}
                </p>
              </motion.div>
            </AnimatePresence>

            <form onSubmit={handleSubmit} className="mt-3 sm:mt-5 space-y-2.5 sm:space-y-4">
              <div>
                <label htmlFor="username" className="block text-sm font-medium mb-1 sm:mb-1.5">{supabaseEnabled ? "Tên đăng nhập hoặc email" : "Tên đăng nhập"}</label>
                <input id="username" type="text" required autoComplete="username" value={username}
                  {...(signup && !supabaseEnabled ? { pattern: "[a-zA-Z0-9_.\\-]{3,40}", title: "3–40 ký tự: chữ không dấu, số, dấu . _ -" } : {})}
                  onChange={(e) => setUsername(e.target.value)} className={input} />
                <AnimatePresence initial={false}>
                  {signup && !supabaseEnabled && <motion.p key="hint-u" {...unfold} className="overflow-hidden text-xs text-slate-500"><span className="block pt-1">3–40 ký tự: chữ không dấu, số, dấu . _ -</span></motion.p>}
                </AnimatePresence>
              </div>
              <div>
                <label htmlFor="password" className="block text-sm font-medium mb-1 sm:mb-1.5">Mật khẩu</label>
                <input id="password" type="password" required autoComplete={signup ? "new-password" : "current-password"} value={password}
                  minLength={signup ? 10 : undefined} onChange={(e) => setPassword(e.target.value)} className={input} />
                <AnimatePresence initial={false}>
                  {signup && <motion.p key="hint-p" {...unfold} className="overflow-hidden text-xs text-slate-500"><span className="block pt-1">Ít nhất 10 ký tự.</span></motion.p>}
                </AnimatePresence>
              </div>
              <AnimatePresence initial={false}>
                {signup && (
                  // the form's gap lives inside, so nothing jumps when the field has folded away
                  <motion.div key="password2" {...unfold} className="overflow-hidden -mx-1 px-1 !mt-0">
                    <div className="pt-4 pb-1">
                      <label htmlFor="password2" className="block text-sm font-medium mb-1 sm:mb-1.5">Nhập lại mật khẩu</label>
                      <input id="password2" type="password" required autoComplete="new-password" value={password2}
                        onChange={(e) => setPassword2(e.target.value)} className={input} />
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>
              <button
                type="submit"
                disabled={loading}
                className="w-full py-2 sm:py-2.5 px-4 rounded-xl bg-son hover:bg-son-dark text-white shadow-sm shadow-son/30 hover:shadow-md hover:shadow-son/30 font-semibold flex items-center justify-center gap-2 transition disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:ring-son"
              >
                {loading && <Loader2 className="w-4 h-4 animate-spin" />}
                <AnimatePresence mode="popLayout" initial={false}>
                  <motion.span key={signup ? "up" : "in"} {...swapText}>{signup ? "Tạo tài khoản" : "Đăng nhập"}</motion.span>
                </AnimatePresence>
              </button>
            </form>
            <p className="mt-3 sm:mt-5 text-sm text-center text-slate-500 dark:text-slate-400">
              {signup ? "Đã có tài khoản?" : "Chưa có tài khoản?"}{" "}
              <button type="button" onClick={() => { setSignup(!signup); setPassword(""); setPassword2(""); }}
                className="font-semibold text-son dark:text-red-300 hover:underline">
                {signup ? "Đăng nhập" : "Tạo tài khoản"}
              </button>
            </p>
          </div>

          {/* phone: a short map on top, the form under it, both on one screen; side by side from lg up */}
          <VietnamMap className="order-first lg:order-none lg:col-start-1 lg:row-start-1" />
        </div>
      </main>
    </div>
  );
}
