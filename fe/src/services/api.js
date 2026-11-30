export const BASE_URL = import.meta.env.VITE_API_BASE_URL || "";

let csrfToken = "";
export const setCsrfToken = (t) => {
  csrfToken = t || "";
};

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
    res = await fetch(`${BASE_URL}${path}`, {
      credentials: "same-origin",
      ...options,
      headers,
    });
  } catch {
    throw new Error("Không thể kết nối tới máy chủ tìm kiếm. Kiểm tra API đang chạy rồi thử lại.");
  }

  if (res.status === 401) {
    if (window.location.pathname !== "/login") {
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
    const msg =
      data?.detail ||
      data?.message ||
      (typeof data === "string" && data) ||
      `Lỗi máy chủ (${res.status})`;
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
};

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
    return request(`/search?${params.toString()}`);
  },
  // Agent mode (API /search/agent): an LLM splits and rewrites the query, then the basic search runs each part.
  agent: ({ q, k = 24 }) => {
    const params = new URLSearchParams({ q, k: String(k) });
    return request(`/search/agent?${params.toString()}`);
  },
  image: (file, k = 24) => {
    const form = new FormData();
    form.append("file", file);
    return request(`/search/image?k=${k}`, {
      method: "POST",
      body: form,
    });
  },
  similar: (image_id, k = 24) => {
    const params = new URLSearchParams({ image_id, k: String(k) });
    return request(`/search/similar?${params.toString()}`);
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
