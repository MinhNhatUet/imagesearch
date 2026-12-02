import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ClipboardCheck,
  EyeOff,
  LayoutDashboard,
  Images,
  Network,
  Lock,
  LogOut,
  Plus,
  RotateCcw,
  Search,
  Trash2,
  Unlock,
  Users,
  X,
} from "lucide-react";
import { adminAPI } from "../services/api";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import BrandLogo from "../components/BrandLogo";
import AdminReview from "../components/AdminReview";
import AdminGraph from "../components/AdminGraph";
import AdminImages from "../components/AdminImages";
import ThemeToggle from "../components/ThemeToggle";

export default function AdminDashboard() {
  const { user, logout } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();

  const [tab, setTab] = useState("overview");
  const [hiddenItems, setHiddenItems] = useState([]);
  const [users, setUsers] = useState([]);
  const [queues, setQueues] = useState([]);
  const [loading, setLoading] = useState(false);

  const [showAddUser, setShowAddUser] = useState(false);
  const [newUser, setNewUser] = useState("");
  const [newPass, setNewPass] = useState("");
  const [newRole, setNewRole] = useState("user");

  const loadAll = async () => {
    setLoading(true);
    try {
      const [uRes, hRes, rRes] = await Promise.all([
        adminAPI.getUsers(),
        adminAPI.getHidden(),
        adminAPI.getReviewQueues(),
      ]);
      setUsers(uRes?.users || []);
      setHiddenItems(hRes?.items || []);
      setQueues(rRes?.queues || []);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleToggleUser = async (u) => {
    try {
      await adminAPI.updateUser(u.username, { disabled: !u.disabled });
      showToast(`Đã ${u.disabled ? "mở khóa" : "khóa"} tài khoản ${u.username}.`, "success");
      loadAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  const handleDeleteUser = async (u) => {
    const typed = window.prompt(
      `Xoá tài khoản “${u.username}”? Tài khoản, lịch sử tìm kiếm và ảnh đã lưu của người này sẽ mất hẳn (nhật ký vẫn giữ).\n\nGõ lại tên tài khoản để xác nhận:`);
    if (typed === null) return;
    if (typed.trim().toLowerCase() !== u.username) { showToast("Tên gõ lại không khớp, chưa xoá gì.", "error"); return; }
    try {
      await adminAPI.deleteUser(u.username);
      showToast(`Đã xoá tài khoản ${u.username}.`, "success");
      loadAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  const handleCreateUser = async (e) => {
    e.preventDefault();
    try {
      await adminAPI.createUser({ username: newUser.trim(), password: newPass, role: newRole });
      showToast(`Đã tạo tài khoản ${newUser}.`, "success");
      setShowAddUser(false);
      setNewUser("");
      setNewPass("");
      loadAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  const handleRestoreImage = async (imageId) => {
    try {
      await adminAPI.unhideImage(imageId);
      showToast("Đã khôi phục ảnh về kho tìm kiếm.", "success");
      loadAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  const navItems = [
    { id: "overview", label: "Tổng quan", icon: LayoutDashboard },
    { id: "images", label: "Duyệt ảnh mới", icon: Images },
    { id: "review", label: "Hàng đợi duyệt", icon: ClipboardCheck },
    { id: "graph", label: "Graph", icon: Network },
    { id: "hidden", label: "Ảnh đã gỡ", icon: EyeOff },
    { id: "users", label: "Quản lý người dùng", icon: Users },
  ];

  return (
    <div className="min-h-screen flex flex-col md:flex-row bg-slate-50 dark:bg-slate-950">
      <aside className="w-full md:w-64 bg-white dark:bg-slate-900 border-b md:border-b-0 md:border-r border-slate-200 dark:border-slate-800 p-4 flex flex-col justify-between">
        <div className="space-y-6">
          <div className="flex items-center justify-between">
            <Link to="/" className="flex items-center gap-2.5">
              <BrandLogo className="w-8 h-8" />
              <div>
                <p className="font-semibold text-sm text-son dark:text-white">VieImage</p>
                <p className="text-[11px] text-slate-500">Admin Console</p>
              </div>
            </Link>
            <div className="flex items-center gap-1">
              {/* phones: the bottom block with these two is hidden below md */}
              <Link to="/search" aria-label="Về trang tìm kiếm" title="Về trang tìm kiếm"
                className="md:hidden p-2 rounded-xl hover:bg-slate-100 dark:hover:bg-slate-800">
                <Search className="w-5 h-5 text-son" />
              </Link>
              <button type="button" aria-label="Đăng xuất" title="Đăng xuất"
                onClick={async () => { await logout(); navigate("/login"); }}
                className="md:hidden p-2 rounded-xl text-red-600 hover:bg-red-50 dark:hover:bg-red-950/50">
                <LogOut className="w-5 h-5" />
              </button>
              <ThemeToggle />
            </div>
          </div>

          <nav className="flex md:flex-col gap-1.5 overflow-x-auto">
            {navItems.map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                onClick={() => setTab(id)}
                className={`flex items-center gap-2.5 px-3.5 py-2.5 rounded-xl text-sm font-medium whitespace-nowrap transition ${
                  tab === id
                    ? "bg-son text-white"
                    : "hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-700 dark:text-slate-300"
                }`}
              >
                <Icon className="w-4 h-4 shrink-0" />
                {label}
              </button>
            ))}
          </nav>
        </div>

        <div className="pt-4 border-t border-slate-200 dark:border-slate-800 hidden md:flex flex-col gap-2">
          <Link
            to="/search"
            className="flex items-center gap-2 px-3 py-2 rounded-xl text-sm hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            <Search className="w-4 h-4 text-son" /> Về trang tìm kiếm
          </Link>
          <button
            onClick={async () => {
              await logout();
              navigate("/login");
            }}
            className="flex items-center gap-2 px-3 py-2 rounded-xl text-sm text-red-600 hover:bg-red-50 dark:hover:bg-red-950/50"
          >
            <LogOut className="w-4 h-4" /> Đăng xuất ({user?.username})
          </button>
        </div>
      </aside>

      <main className={`flex-1 p-6 sm:p-8 w-full mx-auto space-y-6 ${tab === "graph" || tab === "images" ? "max-w-none" : "max-w-6xl"}`}>
        {tab === "overview" && (
          <div className="space-y-6">
            <h1 className="text-2xl font-bold">Tổng quan hệ thống</h1>
            <div className="grid sm:grid-cols-3 gap-4">
              <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                <p className="text-sm text-slate-500">Hàng đợi duyệt</p>
                <p className="text-3xl font-bold text-son dark:text-red-300 mt-1">
                  {queues.reduce((s, q) => s + (q.pending || 0), 0)}
                </p>
              </div>
              <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                <p className="text-sm text-slate-500">Ảnh đã gỡ</p>
                <p className="text-3xl font-bold text-son dark:text-red-300 mt-1">
                  {hiddenItems.length}
                </p>
              </div>
              <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                <p className="text-sm text-slate-500">Người dùng</p>
                <p className="text-3xl font-bold text-son dark:text-red-300 mt-1">
                  {users.length}
                </p>
              </div>
            </div>
          </div>
        )}

        {tab === "images" && <AdminImages />}
        {tab === "review" && <AdminReview onChange={loadAll} />}
        {tab === "graph" && <AdminGraph />}

        {tab === "hidden" && (
          <div className="space-y-4">
            <h1 className="text-2xl font-bold">Ảnh đã gỡ khỏi tìm kiếm</h1>
            <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl overflow-x-auto">
              <table className="w-full text-sm text-left">
                <thead className="bg-slate-50 dark:bg-slate-800/60">
                  <tr>
                    <th className="p-3.5">Ảnh</th>
                    <th className="p-3.5">Mã ảnh</th>
                    <th className="p-3.5">Lý do</th>
                    <th className="p-3.5 text-right">Thao tác</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {loading ? (
                    <tr><td colSpan={4} className="p-6 text-center text-slate-500">Đang tải...</td></tr>
                  ) : hiddenItems.length === 0 ? (
                    <tr><td colSpan={4} className="p-6 text-center text-slate-500">Không có ảnh nào đang bị gỡ.</td></tr>
                  ) : (
                    hiddenItems.map((it) => (
                      <tr key={it.image_id}>
                        <td className="p-3.5">
                          <img
                            src={it.image_url || `/images/${it.image_id}.jpg`}
                            alt=""
                            loading="lazy"
                            className="w-16 h-12 object-cover rounded-lg"
                          />
                        </td>
                        <td className="p-3.5 font-mono text-xs">{it.image_id.slice(0, 12)}…</td>
                        <td className="p-3.5 text-slate-500">{it.reason}</td>
                        <td className="p-3.5 text-right">
                          <button
                            onClick={() => handleRestoreImage(it.image_id)}
                            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700 hover:border-son/50 hover:bg-son-soft hover:text-son-dark dark:hover:bg-slate-800 dark:hover:text-red-300 text-xs font-semibold"
                          >
                            <RotateCcw className="w-3.5 h-3.5" /> Khôi phục
                          </button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === "users" && (
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <h1 className="text-2xl font-bold">Quản lý người dùng</h1>
              <button
                onClick={() => setShowAddUser(true)}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-son hover:bg-son-dark text-white shadow-sm shadow-son/30 hover:shadow-md hover:shadow-son/30 text-sm font-semibold"
              >
                <Plus className="w-4 h-4" /> Tạo tài khoản
              </button>
            </div>
            <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl overflow-x-auto">
              <table className="w-full text-sm text-left">
                <thead className="bg-slate-50 dark:bg-slate-800/60">
                  <tr>
                    <th className="p-3.5">Username</th>
                    <th className="p-3.5">Vai trò</th>
                    <th className="p-3.5">Trạng thái</th>
                    <th className="p-3.5 text-right">Thao tác</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {users.map((u) => (
                    <tr key={u.username}>
                      <td className="p-3.5 font-medium">{u.username}</td>
                      <td className="p-3.5">{u.role}</td>
                      <td className="p-3.5">
                        <span
                          className={`px-2.5 py-1 rounded-full text-xs font-semibold ${
                            u.disabled
                              ? "bg-red-100 text-red-700 dark:bg-red-950 dark:text-red-300"
                              : "bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300"
                          }`}
                        >
                          {u.disabled ? "Đang khóa" : "Hoạt động"}
                        </span>
                      </td>
                      <td className="p-3.5 text-right whitespace-nowrap space-x-2">
                        <button
                          onClick={() => handleToggleUser(u)}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700 hover:border-son/50 hover:bg-son-soft hover:text-son-dark dark:hover:bg-slate-800 dark:hover:text-red-300 text-xs font-semibold"
                        >
                          {u.disabled ? (
                            <>
                              <Unlock className="w-3.5 h-3.5 text-emerald-600" /> Mở khóa
                            </>
                          ) : (
                            <>
                              <Lock className="w-3.5 h-3.5 text-amber-600" /> Khóa
                            </>
                          )}
                        </button>
                        <button
                          onClick={() => handleDeleteUser(u)}
                          disabled={u.username === user?.username}
                          title={u.username === user?.username ? "Không thể tự xoá tài khoản đang đăng nhập" : "Xoá tài khoản"}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-red-200 dark:border-red-900 text-red-700 dark:text-red-300 hover:bg-red-50 dark:hover:bg-red-950/40 text-xs font-semibold disabled:opacity-40 disabled:pointer-events-none"
                        >
                          <Trash2 className="w-3.5 h-3.5" /> Xoá
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </main>

      {showAddUser && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
          <form
            onSubmit={handleCreateUser}
            className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl max-w-md w-full p-6 space-y-4 shadow-xl"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-bold">Tạo tài khoản mới</h2>
              <button type="button" onClick={() => setShowAddUser(false)}>
                <X className="w-5 h-5" />
              </button>
            </div>
            <input
              required
              pattern="^[a-z0-9_.-]{3,40}$"
              placeholder="Tên đăng nhập (a-z, 0-9, _.-)"
              value={newUser}
              onChange={(e) => setNewUser(e.target.value)}
              className="w-full px-3.5 py-2.5 rounded-xl border border-slate-300 dark:border-slate-700 bg-transparent"
            />
            <input
              type="password"
              required
              placeholder="Mật khẩu"
              value={newPass}
              onChange={(e) => setNewPass(e.target.value)}
              className="w-full px-3.5 py-2.5 rounded-xl border border-slate-300 dark:border-slate-700 bg-transparent"
            />
            <select
              value={newRole}
              onChange={(e) => setNewRole(e.target.value)}
              className="w-full px-3.5 py-2.5 rounded-xl border border-slate-300 dark:border-slate-700 bg-transparent"
            >
              <option value="user">user</option>
              <option value="admin">admin</option>
            </select>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowAddUser(false)}
                className="px-4 py-2 rounded-xl border border-slate-300 dark:border-slate-700 text-sm"
              >
                Hủy
              </button>
              <button type="submit" className="px-4 py-2 rounded-xl bg-son text-white text-sm font-semibold">
                Tạo tài khoản
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
