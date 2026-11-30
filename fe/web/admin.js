// Admin page: review inbox, accounts, audit log. Every value from the API is inserted with
// textContent; links are only ever http(s) and open without a referrer.

const $ = (sel) => document.querySelector(sel);
const errorEl = $("#admin-error");
let me = null;
let current = null;   // {queue, choices, free, offset}

const LABELS = {
  dong_y: "Đồng ý", tu_choi: "Từ chối", yes: "Cùng một địa điểm", no: "Khác địa điểm",
  khong: "Không có trên Wikidata", "1": "Đúng", "0": "Sai", "2": "Sai", bo: "Bỏ qua",
};
const TYPED_HINT = "Đồng ý = dùng gợi ý; hoặc gõ giá trị đúng; Bỏ qua = không đưa vào graph. Có hiệu lực ở lượt pipeline sau.";
const HINTS = {
  dia_chi: TYPED_HINT, giao_xu: TYPED_HINT, nam_xay: TYPED_HINT, nam_hoan_thanh: TYPED_HINT, ai_xay: TYPED_HINT,
  ton_giao: TYPED_HINT, hang_muc_con: TYPED_HINT, trung_noi: "Các bản ghi này có phải cùng một nơi không?",
  quan_the: "Các entity này có thuộc cùng một quần thể không? Đồng ý = gom thành một khu di tích.",
  su_kien: TYPED_HINT, thoi_ky: TYPED_HINT, nguoi_tuong_niem: TYPED_HINT, tac_gia: TYPED_HINT,
  gate: "Pipeline dừng một việc và chờ quyết định. Đồng ý = làm tiếp; từ chối = giữ bản cũ.",
  place: "Các bản ghi có cùng tên nhưng ghi chú khác nhau. Chọn xem bản ghi này có phải cùng địa điểm với nhóm không.",
  wikidata: "Mở các ứng viên, gõ QID đúng (ví dụ Q123) hoặc chọn Không có trên Wikidata.",
  article_fact: "Đọc câu trong bài báo: giá trị có đúng với địa điểm không? Đủ 20 mẫu với ≥ 90% đúng thì loại quan hệ đó được bật.",
  knowledge_question: "Câu hỏi và đáp án có đúng sự thật không (đối chiếu đoạn trích Wikipedia)?",
};
const FIELD_NAMES = {
  detail: "Chi tiết", opened: "Mở lúc", entity_name: "Địa điểm", place_id: "Nhóm", images: "Số ảnh",
  ly_do: "Lý do", dang_chon: "Đang chọn", ung_vien: "Ứng viên", loai: "Loại quan hệ", dia_diem: "Địa điểm",
  gia_tri: "Giá trị", cau: "Câu trong bài", url: "Bài báo", query: "Câu hỏi", kind: "Loại", answers: "Đáp án",
  goi_y: "Gợi ý", hien_co: "Đang có", dinh_dang: "Cách gõ", gia_tri_khac: "Giá trị khác", ung_vien_ten: "Ứng viên",
  ban_ghi: "Bản ghi",
  n_entities: "Số địa điểm", n_images: "Số ảnh", evidence: "Bằng chứng", evidence_found: "Thấy bằng chứng", passage: "Đoạn trích",
};

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children) if (c) node.append(c);
  return node;
}

function showError(message) {
  errorEl.textContent = message;
  errorEl.hidden = !message;
}

async function api(url, init = {}) {
  const headers = { ...(init.headers || {}) };
  if (init.method && init.method !== "GET") {
    headers["X-CSRF-Token"] = me?.csrf ?? "";
    if (init.body) headers["Content-Type"] = "application/json";
  }
  const res = await fetch(url, { ...init, headers });
  if (res.status === 401) { location.assign("/login?next=admin"); throw new Error("đăng nhập lại"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : `lỗi ${res.status}`);
  return data;
}

function valueNode(key, value) {
  if (Array.isArray(value)) return el("span", { text: value.join(" | ") });
  const text = value === null || value === undefined ? "" : String(value);
  if (/^https?:\/\//i.test(text)) {
    return el("a", { href: text, target: "_blank", rel: "noopener noreferrer", text });
  }
  const m = /^(Q\d+)\b/.exec(text);
  if (key === "dang_chon" && m) {
    return el("span", {}, el("a", { href: `https://www.wikidata.org/wiki/${m[1]}`, target: "_blank", rel: "noopener noreferrer", text: m[1] }), text.slice(m[1].length));
  }
  return el("span", { text });
}

// ---------------------------------------------------------------- review inbox

async function loadQueues() {
  const { queues } = await api("/api/admin/review");
  const box = $("#queues");
  box.replaceChildren();
  for (const q of queues) {
    const button = el("button", { class: "btn btn-secondary", type: "button", "aria-pressed": String(current?.queue === q.queue),
      onclick: () => openQueue(q) }, document.createTextNode(q.title), el("span", { class: "count", text: String(q.pending) }));
    box.append(button);
  }
  if (!current && queues.length) openQueue(queues.find((q) => q.pending) || queues[0]);
}

async function openQueue(q) {
  current = { ...q, offset: 0 };
  for (const b of document.querySelectorAll("#queues .btn")) b.setAttribute("aria-pressed", String(b.firstChild.textContent === q.title));
  $("#queue-title").textContent = q.title;
  $("#queue-hint").textContent = HINTS[q.queue] || "";
  $("#items").replaceChildren();
  await loadItems();
}

async function loadItems() {
  const data = await api(`/api/admin/review/${encodeURIComponent(current.queue)}?offset=${current.offset}`);
  for (const item of data.items) $("#items").append(itemCard(item));
  current.offset += data.items.length;
  $("#more").hidden = current.offset >= data.total;
  if (!data.total) $("#items").replaceChildren(el("p", { class: "muted", text: "Không có việc nào đang chờ." }));
}

function itemCard(item) {
  const dl = el("dl");
  for (const [k, v] of Object.entries(item.payload)) {
    if (k === "ung_vien_id" || k === "ids" || k === "ten" || v === "" || v === null || (Array.isArray(v) && !v.length)) continue;
    dl.append(el("dt", { text: FIELD_NAMES[k] || k }), el("dd", {}, valueNode(k, v)));
  }
  const card = el("article", { class: "item" }, dl);
  const answers = el("div", { class: "answers" });
  const send = async (value) => {
    try {
      await api(`/api/admin/review/${encodeURIComponent(current.queue)}`, { method: "POST", body: JSON.stringify({ key: item.item_key, answer: value }) });
      card.remove();
      showError("");
      loadQueues();
    } catch (e) { showError(e.message); }
  };
  if (current.free) {
    const input = el("input", { placeholder: "Q123", "aria-label": "QID đúng", pattern: "[Qq][0-9]+" });
    answers.append(el("form", { class: "answer-free", onsubmit: (ev) => { ev.preventDefault(); send(input.value.trim()); } },
      input, el("button", { class: "btn btn-primary", type: "submit", text: "Lưu QID" })));
  }
  if (current.text) {
    const input = el("input", { placeholder: item.payload.dinh_dang || "Giá trị đúng", "aria-label": "Giá trị đúng", maxlength: "200" });
    answers.append(el("form", { class: "answer-free", onsubmit: (ev) => { ev.preventDefault(); if (input.value.trim()) send(input.value.trim()); } },
      input, el("button", { class: "btn btn-primary", type: "submit", text: "Lưu" })));
  }
  for (const choice of current.choices.filter((c) => c !== "dong_y" || !current.text || item.payload.goi_y)) {
    answers.append(el("button", { class: "btn btn-secondary", type: "button", text: LABELS[choice] || choice, onclick: () => send(choice) }));
  }
  card.append(answers);
  return card;
}

$("#more").addEventListener("click", () => loadItems().catch((e) => showError(e.message)));

// ---------------------------------------------------------------- accounts

async function loadUsers() {
  const { users } = await api("/api/admin/users");
  const body = $("#users");
  body.replaceChildren();
  for (const u of users) {
    const role = el("select", { "aria-label": `Vai trò của ${u.username}` },
      el("option", { value: "user", text: "người dùng" }), el("option", { value: "admin", text: "admin" }));
    role.value = u.role;
    role.addEventListener("change", () => patchUser(u.username, { role: role.value }));
    const toggle = el("button", { class: "btn btn-secondary", type: "button", text: u.disabled ? "Mở khoá" : "Khoá",
      onclick: () => patchUser(u.username, { disabled: !u.disabled }) });
    const reset = el("button", { class: "btn btn-secondary", type: "button", text: "Đặt lại mật khẩu",
      onclick: () => {
        const pw = prompt(`Mật khẩu mới cho ${u.username} (≥ 10 ký tự):`);
        if (pw) patchUser(u.username, { password: pw });
      } });
    const status = u.disabled ? "đã khoá" : (u.locked_until && new Date(u.locked_until) > new Date() ? "tạm khoá (sai mật khẩu)" : "hoạt động");
    body.append(el("tr", {}, el("td", { text: u.username }), el("td", {}, role), el("td", { text: status }),
      el("td", { text: new Date(u.created_at).toLocaleString("vi-VN") }), el("td", {}, toggle, document.createTextNode(" "), reset)));
  }
}

async function patchUser(username, change) {
  try {
    await api(`/api/admin/users/${encodeURIComponent(username)}`, { method: "PATCH", body: JSON.stringify(change) });
    showError("");
  } catch (e) { showError(e.message); }
  loadUsers();
}

$("#new-user").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  try {
    await api("/api/admin/users", { method: "POST", body: JSON.stringify({ username: f.username.value.trim(), password: f.password.value, role: f.role.value }) });
    f.reset();
    showError("");
    loadUsers();
  } catch (e) { showError(e.message); }
});

$("#my-password").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  try {
    await api("/api/me/password", { method: "POST", body: JSON.stringify({ old: f.old.value, new: f.new.value }) });
    location.assign("/login?next=admin");
  } catch (e) { showError(e.message); }
});

// ---------------------------------------------------------------- taken-down images

async function loadHidden() {
  const { items } = await api("/api/admin/hidden");
  const body = $("#hidden-list");
  if (!items.length) {
    body.replaceChildren(el("tr", {}, el("td", { colspan: "5", text: "Chưa có ảnh nào bị gỡ." })));
    return;
  }
  body.replaceChildren(...items.map((h) => {
    const thumb = h.image_url && /^https?:/.test(h.image_url)
      ? el("img", { src: h.image_url, alt: "", class: "hidden-thumb", loading: "lazy", referrerpolicy: "no-referrer" })
      : el("code", { text: h.image_id.slice(0, 12) });
    const restore = el("button", { class: "btn btn-secondary", type: "button", text: "Khôi phục",
      onclick: async () => {
        try {
          await api(`/api/admin/images/${encodeURIComponent(h.image_id)}/hide`, { method: "DELETE" });
          showError("");
        } catch (e) { showError(e.message); }
        loadHidden();
      } });
    return el("tr", {}, el("td", {}, thumb), el("td", { text: h.reason || "—" }), el("td", { text: h.hidden_by }),
      el("td", { text: new Date(h.hidden_at).toLocaleString("vi-VN") }), el("td", {}, restore));
  }));
}

// ---------------------------------------------------------------- audit

async function loadAudit() {
  const { events } = await api("/api/admin/audit");
  $("#audit").replaceChildren(...events.map((e) => el("tr", {},
    el("td", { text: new Date(e.at).toLocaleString("vi-VN") }), el("td", { text: e.actor }), el("td", { text: e.action }),
    el("td", {}, el("code", { text: JSON.stringify(e.detail) })), el("td", { text: e.ip || "" }))));
}

// ---------------------------------------------------------------- tabs, start

const loaders = { review: loadQueues, users: loadUsers, hidden: loadHidden, audit: loadAudit };
for (const tab of document.querySelectorAll(".tab")) {
  tab.addEventListener("click", () => {
    for (const t of document.querySelectorAll(".tab")) t.setAttribute("aria-selected", String(t === tab));
    for (const p of document.querySelectorAll(".tab-panel")) p.hidden = p.id !== `tab-${tab.dataset.tab}`;
    loaders[tab.dataset.tab]().catch((e) => showError(e.message));
  });
}

$("#logout-button").addEventListener("click", async () => {
  await api("/api/logout", { method: "POST" }).catch(() => {});
  location.assign("/login");
});

(async () => {
  try {
    me = await api("/api/me");
    if (me.role !== "admin") { location.assign("/"); return; }
    $("#account-name").textContent = `${me.username} (admin)`;
    await loadQueues();
  } catch (e) { showError(e.message); }
})();
