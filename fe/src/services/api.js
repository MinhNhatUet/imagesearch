export const BASE_URL = import.meta.env.VITE_API_BASE_URL || "";

let csrfToken = "";
export const setCsrfToken = (t) => {
  csrfToken = t || "";
};

// Backup backend (01/12): the Netlify site proxies /api to the main server (Heroku) and /b/api to the backup on
// the local machine. Both share the Neon database, so the session and CSRF token are valid on either.
// Only "unreachable" answers switch over (network error, 502/503/504 from the proxy or the platform): the request
// never reached the app, so retrying a POST does not apply it twice. After a switch the backup is used for 2 minutes.
const BACKUP_PREFIX = import.meta.env.VITE_BACKUP_PREFIX || "";  // "/b" only in the Netlify build (deploy/push_netlify.sh)
const DOWN = new Set([502, 503, 504]);
let backupUntil = 0;

async function fetchWithBackup(path, init) {
  const backup = () => fetch(`${BASE_URL}${BACKUP_PREFIX}${path}`, init);
  if (!BACKUP_PREFIX) return fetch(`${BASE_URL}${path}`, init);
  if (Date.now() < backupUntil) return backup();
  let res;
  try {
    res = await fetch(`${BASE_URL}${path}`, init);
    if (!DOWN.has(res.status)) return res;
  } catch {
    // main server unreachable
  }
  try {
    const alt = await backup();
    if (!DOWN.has(alt.status)) backupUntil = Date.now() + 120_000;
    return alt;
  } catch (e) {
    if (res) return res;
    throw e;
  }
}

async function request(path, options = {}) {
  const isFormData = options.body instanceof FormData;
  const method = (options.method || "GET").toUpperCase();

  const headers = {
    ...(isFormData ? {} : { "Content-Type": "application/json" }),
    ...(method !== "GET" && csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
    ...(options.headers || {}),
  };

  let res;
  try {
    res = await fetchWithBackup(path, { credentials: "same-origin", ...options, headers });
  } catch {
    throw new Error("Không thể kết nối tới máy chủ tìm kiếm. Kiểm tra API đang chạy rồi thử lại.");
  }

  if (res.status === 401) {
    // the session check at start-up (/api/me) answers 401 to every visitor: they stay on the landing page
    if (path !== "/api/me" && window.location.pathname !== "/login") {
      window.location.assign("/login");
    }
    throw new Error("Phiên đăng nhập đã hết hạn hoặc sai thông tin.");
  }

  let data = null;
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    data = await res.json().catch(() => null);
  } else {
    data = await res.text().catch(() => null);
  }

  if (!res.ok) {
    // only a short message the API wrote is shown; an HTML error page from the host (API restarting,
    // tunnel down) or a validation list becomes one plain sentence instead of a screen of markup
    const said = typeof data?.detail === "string" ? data.detail : typeof data?.message === "string" ? data.message : "";
    const msg = said && said.length <= 300 ? said
      : res.status >= 500 ? "Máy chủ tìm kiếm đang khởi động lại hoặc tạm thời không phản hồi. Thử lại sau ít phút."
      : `Yêu cầu không hợp lệ (${res.status}).`;
    throw new Error(msg);
  }

  return data;
}

// edited CSV export -> server check (apply=false) or update (apply=true)
export const uploadCsv = (endpoint, file, apply) => {
  const form = new FormData();
  form.append("file", file);
  return request(`${endpoint}?apply=${apply ? "true" : "false"}`, { method: "POST", body: form });
};

// new images pushed by the offline flow, waiting for an admin (backend imgsearch.image_review)
export const imagesAPI = {
  stats: () => request("/api/admin/images/stats"),
  entities: (status, q = "", batch = "", offset = 0) =>
    request(`/api/admin/images/entities?${new URLSearchParams({ status, q, offset: String(offset), ...(batch ? { batch } : {}) })}`),
  entity: (id, status = "all", batch = "") =>
    request(`/api/admin/images/entity?${new URLSearchParams({ id, status, ...(batch ? { batch } : {}) })}`),
  decide: (ids, approve) => request("/api/admin/images/decide", { method: "POST", body: JSON.stringify({ ids, approve }) }),
  history: (limit = 100) => request(`/api/admin/images/history?limit=${limit}`),
  exportUrl: ({ batch, ...params }) => `/api/admin/images/export.csv?${new URLSearchParams({ ...params, ...(batch ? { batch } : {}) })}`,
  uploadBatch: (file) => {
    const form = new FormData();
    form.append("file", file);
    return request("/api/admin/incoming/upload", { method: "POST", body: form });
  },
  scanFolder: () => request("/api/admin/incoming/scan", { method: "POST" }),
};

export const authAPI = {
  me: () => request("/api/me"),
  login: (payload) =>
    request("/api/login", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  // open sign-up: creates a normal account and signs it in
  register: (payload) => request("/api/register", { method: "POST", body: JSON.stringify(payload) }),
  logout: () => request("/api/logout", { method: "POST" }),
  // Supabase access token -> the API's own session cookie
  loginSupabase: (access_token) =>
    request("/api/login/supabase", { method: "POST", body: JSON.stringify({ access_token }) }),
};

// Sign-in hosted at Supabase Auth when both are set at build time (VITE_* keys of nhat/.env); else the API's own login
const SUPABASE_URL = (import.meta.env.VITE_SUPABASE_URL || "").replace(/\/$/, "");
const SUPABASE_ANON_KEY = import.meta.env.VITE_SUPABASE_ANON_KEY || "";
export const supabaseEnabled = !!(SUPABASE_URL && SUPABASE_ANON_KEY);

// email + password at Supabase -> access token, or null after a sign-up that waits for the email confirmation
export async function supabaseAuth(signup, email, password) {
  let res;
  try {
    res = await fetch(`${SUPABASE_URL}/auth/v1/${signup ? "signup" : "token?grant_type=password"}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", apikey: SUPABASE_ANON_KEY },
      body: JSON.stringify({ email, password }),
    });
  } catch {
    throw new Error("Không kết nối được máy chủ đăng nhập.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.msg || data.error_description || data.message || `Lỗi đăng nhập (${res.status})`);
  }
  return data.access_token || null;
}

export const searchAPI = {
  suggest: (q) => request(`/api/suggest?${new URLSearchParams({ q })}`),
  // the signed-in user's saved images, kept in the app (nothing is downloaded)
  saved: () => request("/api/me/saved"),
  save: (image_id) => request("/api/me/saved", { method: "POST", body: JSON.stringify({ image_id }) }),
  unsave: (image_id) => request("/api/me/saved/delete", { method: "POST", body: JSON.stringify({ image_id }) }),
  // the signed-in user's own search history: one query, or everything when query is null
  deleteHistory: (query = null) =>
    request("/api/me/history/delete", { method: "POST", body: JSON.stringify({ query }) }),
  text: ({ q, k = 24 }) => {
    const params = new URLSearchParams({ q, k: String(k) });
    return request(`/api/search?${params.toString()}`);
  },
  // Agent mode (API /search/agent): an LLM splits and rewrites the query, then the basic search runs each part.
  agent: ({ q, k = 24 }) => {
    const params = new URLSearchParams({ q, k: String(k) });
    return request(`/api/search/agent?${params.toString()}`);
  },
  image: (file, k = 24) => {
    const form = new FormData();
    form.append("file", file);
    return request(`/api/search/image?k=${k}`, {
      method: "POST",
      body: form,
    });
  },
  similar: (image_id, k = 24) => {
    const params = new URLSearchParams({ image_id, k: String(k) });
    return request(`/api/search/similar?${params.toString()}`);
  },
};

export const adminAPI = {
  getUsers: () => request("/api/admin/users"),
  createUser: (payload) =>
    request("/api/admin/users", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteUser: (username) => request(`/api/admin/users/${encodeURIComponent(username)}`, { method: "DELETE" }),
  updateUser: (username, payload) =>
    request(`/api/admin/users/${encodeURIComponent(username)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  getHidden: () => request("/api/admin/hidden"),
  hideImage: (image_id, reason = "gỡ bởi admin") =>
    request(`/api/admin/images/${image_id}/hide`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  unhideImage: (image_id) =>
    request(`/api/admin/images/${image_id}/hide`, {
      method: "DELETE",
    }),
  getReviewQueues: () => request("/api/admin/review"),
  getReviewItems: (queue, offset = 0) =>
    request(`/api/admin/review/${encodeURIComponent(queue)}?offset=${offset}`),
  answerReview: (queue, key, answer) =>
    request(`/api/admin/review/${encodeURIComponent(queue)}`, {
      method: "POST",
      body: JSON.stringify({ key, answer }),
    }),
  searchNodes: (q, kind = "", skip = 0) =>
    request(`/api/admin/graph/search?${new URLSearchParams({ q, kind, skip: String(skip) })}`),
  getNeighborhood: (id, depth = 2) =>
    request(`/api/admin/graph/neighborhood?${new URLSearchParams({ id, depth: String(depth) })}`),
  getNode: (id) => request(`/api/admin/graph/node?${new URLSearchParams({ id })}`),
  editNode: (id, props) =>
    request(`/api/admin/graph/node?${new URLSearchParams({ id })}`, {
      method: "PATCH",
      body: JSON.stringify({ props }),
    }),
  deleteNode: (id) =>
    request(`/api/admin/graph/node?${new URLSearchParams({ id })}`, { method: "DELETE" }),
  createNode: (kind, label) =>
    request("/api/admin/graph/node", { method: "POST", body: JSON.stringify({ kind, label }) }),
  addEdge: (src, predicate, dst) =>
    request("/api/admin/graph/edge", { method: "POST", body: JSON.stringify({ src, predicate, dst }) }),
  deleteEdge: (src, predicate, dst) =>
    request("/api/admin/graph/edge/delete", {
      method: "POST",
      body: JSON.stringify({ src, predicate, dst }),
    }),
  getAudit: (limit = 50) => request(`/api/admin/audit?limit=${limit}`),
};
