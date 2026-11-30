// imgsearch web UI. Plain ES module, no build step; talks to the API on the same origin.
// All text from the API is inserted with textContent, never as HTML.

const API = {
  search: (q, signal) => getJSON(`/search?${new URLSearchParams({ q, k: "24" })}`, signal),
  similar: (id, signal) => getJSON(`/search/similar?${new URLSearchParams({ image_id: id, k: "24" })}`, signal),
  image: (file, signal) => {
    const body = new FormData();
    body.append("file", file);
    return getJSON("/search/image?k=24", signal, { method: "POST", body });
  },
};
const MAX_UPLOAD = 10 * 1024 * 1024;
const ACCEPTED = ["image/jpeg", "image/png", "image/webp"];
const SKELETONS = 12;

const $ = (sel) => document.querySelector(sel);
const form = $("#search-form");
const input = $("#q");
const searchButton = $("#search-button");
const uploadButton = $("#upload-button");
const fileInput = $("#file-input");
const intro = $("#intro");
const statusEl = $("#status");
const errorEl = $("#error");
const understandingEl = $("#understanding");
const grid = $("#grid");
const emptyEl = $("#empty");
const overlay = $("#drop-overlay");
const dialog = $("#detail");

let controller = null;
let lastHits = [];
let lastQueryKind = null;
let openerCard = null;

// Session: /api/me gives the user and the CSRF token every POST must carry; 401 -> login page.
let me = null;
async function loadMe() {
  const res = await fetch("/api/me");
  if (res.status === 401) { location.assign("/login"); return; }
  me = await res.json();
  $("#account-name").textContent = `${me.username} (${me.role === "admin" ? "admin" : "người dùng"})`;
  $("#admin-link").hidden = me.role !== "admin";
}
$("#logout-button").addEventListener("click", async () => {
  await fetch("/api/logout", { method: "POST", headers: { "X-CSRF-Token": me?.csrf ?? "" } });
  location.assign("/login");
});
const ready = loadMe();

async function getJSON(url, signal, init = {}) {
  await ready;
  const headers = { ...(init.headers || {}), ...(init.method && init.method !== "GET" ? { "X-CSRF-Token": me?.csrf ?? "" } : {}) };
  const res = await fetch(url, { ...init, headers, signal });
  if (res.status === 401) { location.assign("/login"); throw new Error("đăng nhập lại"); }
  if (!res.ok) {
    let detail = "";
    try { detail = (await res.json()).detail ?? ""; } catch { /* body was not JSON */ }
    const err = new Error(typeof detail === "string" ? detail : res.statusText);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("data-")) node.setAttribute(key, value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  for (const child of children) if (child) node.append(child);
  return node;
}

const shortLabel = (label) => (label || "").replace(/\s*\(.*$/, "").trim();
// Images load from the source site (no copies kept); index.html sends no Referer, which some sites block.
const imageSrc = (hit) => hit.image_url || `/images/${hit.image_id}.jpg`;

// ---------- states ----------

function setBusy(busy, button) {
  grid.setAttribute("aria-busy", String(busy));
  for (const b of [searchButton, uploadButton]) {
    b.disabled = busy;
    b.classList.toggle("is-loading", busy && b === button);
  }
}

function showSkeletons() {
  grid.replaceChildren(...Array.from({ length: SKELETONS }, () =>
    el("li", { class: "skeleton", "aria-hidden": "true" },
      el("div", { class: "card" },
        el("div", { class: "card-media" }),
        el("div", { class: "card-body" }, el("div", { class: "line" }), el("div", { class: "line short" }))))));
}

function resetPanels() {
  errorEl.hidden = true;
  errorEl.textContent = "";
  emptyEl.hidden = true;
  understandingEl.hidden = true;
  understandingEl.replaceChildren();
}

function showError(message) {
  grid.replaceChildren();
  statusEl.replaceChildren();
  errorEl.textContent = message;
  errorEl.hidden = false;
}

// ---------- rendering ----------

function renderUnderstanding(data) {
  const parts = [];
  if (data.multihop) {
    const m = data.multihop;
    const scope = m.kind === "same_as" ? `có quan hệ cùng nhóm với: ${m.anchor}` : m.kind === "in_member" ? `thuộc: ${m.anchor}` : `nằm ở: ${m.anchor}`;
    parts.push(el("div", { class: "tag-row" },
      el("span", { text: "Hiểu là:" }),
      el("span", { class: "tag", text: `tìm "${m.ranked_by}"` }),
      el("span", { class: "tag", text: scope }),
      el("span", { class: "tag", text: `${m.qualifying_entities} địa điểm thỏa điều kiện` })));
  } else if (Array.isArray(data.intents) && data.intents.length > 1) {
    parts.push(el("div", { class: "tag-row" },
      el("span", { text: "Tách thành:" }),
      ...data.intents.map((t, i) => {
        const p = Array.isArray(data.part_plans) ? data.part_plans[i] : null;
        const scope = !p ? "" : p.kind === "same_as" ? ` · cùng nhóm với ${p.anchor}` : ` · thuộc ${p.anchor}`;
        return el("span", { class: "tag", text: t + scope });
      })));
  }
  if (Array.isArray(data.linked_entities) && data.linked_entities.length) {
    parts.push(el("div", { class: "tag-row" },
      el("span", { text: "Nhận ra:" }),
      ...data.linked_entities.map((l) => el("span", { class: "tag", text: l.name }))));
  }
  if (data.degraded) {
    parts.push(el("p", { class: "notice", text: "Hệ thống đang bận nên một nhánh tìm theo hình ảnh đã bị bỏ qua; kết quả có thể kém hơn bình thường." }));
  }
  understandingEl.replaceChildren(...parts);
  understandingEl.hidden = parts.length === 0;
}

function renderStatus(count, ms, queryThumb) {
  const items = [];
  if (queryThumb) items.push(queryThumb);
  items.push(el("span", { text: count ? `${count} ảnh` : "Không có ảnh" }));
  if (typeof ms === "number") items.push(el("span", { text: `${Math.round(ms)} ms` }));
  statusEl.replaceChildren(...items);
}

function card(hit, index) {
  const title = hit.entity_names?.[0] || "Ảnh không tên";
  const caption = hit.captions?.[0] || title;
  const media = el("div", { class: "card-media" });
  const img = el("img", { src: imageSrc(hit), alt: caption, loading: index < 8 ? "eager" : "lazy", decoding: "async", width: 400, height: 300 });
  img.addEventListener("load", () => img.classList.add("is-loaded"), { once: true });
  if (img.complete && img.naturalWidth) img.classList.add("is-loaded");
  img.addEventListener("error", () => {
    media.classList.add("missing");
    media.replaceChildren(el("span", { text: "Ảnh không còn trên trang nguồn" }));
  }, { once: true });
  media.append(img);
  const body = el("div", { class: "card-body" },
    el("span", { class: "card-title", text: title }),
    el("span", { class: "card-meta", text: shortLabel(hit.leaf_labels?.[0]) }));
  if (Array.isArray(hit.evidence)) {
    body.append(el("span", { class: "card-evidence", text: evidenceText(hit.evidence, true) }));
  }
  const button = el("button", { type: "button", class: "card", "data-index": String(index), "aria-label": `${title}. ${caption}` }, media, body);
  const item = el("li", { class: "enter" }, button);
  item.style.setProperty("--i", String(index));
  return item;
}

function evidenceText(path, short = false) {
  // path: [anchor, predicate, middle, predicate⁻¹, entity] or [place, LOCATED_IN⁻¹, entity]
  const labels = { MEMBER_OF: "thuộc", INSTANCE_OF: "thuộc nhóm", LOCATED_IN: "ở" };
  if (path.length === 5) {
    const rel = labels[path[1]] || path[1];
    return short ? `Cùng ${shortLabel(path[2])} với ${shortLabel(path[0])}`
                 : `${path[0]} ${rel} ${path[2]}; ${path[4]} cũng ${rel} ${path[2]}.`;
  }
  if (path.length === 3) return short ? `Ở ${path[0]}` : `${path[2]} ở ${path[0]}.`;
  return path.join(" → ");
}

function renderHits(data, queryThumb) {
  lastHits = data.hits || [];
  renderUnderstanding(data);
  renderStatus(lastHits.length, data.timings_ms?.total, queryThumb);
  grid.replaceChildren(...lastHits.map(card));
  emptyEl.hidden = lastHits.length > 0;
}

// ---------- actions ----------

async function run(kind, payload, { push = true } = {}) {
  controller?.abort();
  controller = new AbortController();
  const { signal } = controller;
  lastQueryKind = kind;
  intro.hidden = true;
  resetPanels();
  showSkeletons();
  statusEl.textContent = "Đang tìm…";
  setBusy(true, kind === "image" ? uploadButton : searchButton);

  if (push) {
    const params = new URLSearchParams();
    if (kind === "text") params.set("q", payload);
    if (kind === "similar") params.set("similar", payload);
    const url = kind === "image" ? location.pathname : `${location.pathname}?${params}`;
    history.pushState({ kind, payload: kind === "image" ? null : payload }, "", url);
  }

  try {
    let data;
    let thumb = null;
    if (kind === "text") {
      document.title = `${payload} – Tìm ảnh`;
      data = await API.search(payload, signal);
    } else if (kind === "similar") {
      document.title = "Ảnh tương tự – Tìm ảnh";
      thumb = el("img", { class: "query-thumb", src: `/images/${payload}.jpg`, alt: "Ảnh dùng để tìm" });
      data = await API.similar(payload, signal);
    } else {
      document.title = "Tìm bằng ảnh – Tìm ảnh";
      thumb = el("img", { class: "query-thumb", src: URL.createObjectURL(payload), alt: "Ảnh bạn tải lên" });
      data = await API.image(payload, signal);
    }
    renderHits(data, thumb);
  } catch (err) {
    if (err.name === "AbortError") return;
    showError(err.status === 404 ? "Không tìm thấy ảnh này trong kho (có thể đã bị gỡ duyệt)."
      : err.status === 413 ? "Ảnh lớn hơn 10 MB. Hãy chọn ảnh nhỏ hơn."
      : err.status === 400 ? "Không đọc được ảnh. Hãy thử ảnh JPG, PNG hoặc WebP khác."
      : "Không kết nối được máy chủ tìm kiếm. Kiểm tra API đang chạy rồi thử lại.");
  } finally {
    if (!signal.aborted) setBusy(false);
  }
}

function submitText(query, options) {
  const q = query.trim().replace(/\s+/g, " ");
  if (!q) {
    input.focus();
    return;
  }
  input.value = q;
  run("text", q, options);
}

function submitFile(file) {
  if (!file) return;
  if (!ACCEPTED.includes(file.type)) {
    intro.hidden = true;
    resetPanels();
    showError("Chỉ nhận ảnh JPG, PNG hoặc WebP.");
    return;
  }
  if (file.size > MAX_UPLOAD) {
    intro.hidden = true;
    resetPanels();
    showError("Ảnh lớn hơn 10 MB. Hãy chọn ảnh nhỏ hơn.");
    return;
  }
  input.value = "";
  run("image", file);
}

// ---------- detail dialog ----------

function openDetail(index, opener) {
  const hit = lastHits[index];
  if (!hit) return;
  openerCard = opener;
  const title = hit.entity_names?.[0] || "Ảnh không tên";
  $("#detail-title").textContent = title;
  const img = $("#detail-img");
  img.src = imageSrc(hit);
  img.alt = hit.captions?.[0] || title;
  $("#detail-group").textContent = (hit.leaf_labels || []).map(shortLabel).join(" · ");
  const evidence = $("#detail-evidence");
  if (Array.isArray(hit.evidence)) {
    evidence.replaceChildren(el("strong", { text: "Vì sao ảnh này phù hợp: " }), document.createTextNode(evidenceText(hit.evidence)));
    evidence.hidden = false;
  } else {
    evidence.hidden = true;
  }
  $("#detail-captions").replaceChildren(...(hit.captions || []).map((c) => el("li", { text: c })));
  $("#detail-sources").replaceChildren(...(hit.page_urls || []).map((u) => {
    let host = u;
    try { host = new URL(u).hostname; } catch { /* keep raw text */ }
    return el("li", {}, el("a", { href: u, target: "_blank", rel: "noopener noreferrer", text: host, title: u }));
  }));
  const original = $("#detail-original");
  original.href = hit.image_url;
  $("#detail-similar").dataset.imageId = hit.image_id;
  const hide = $("#detail-hide");
  hide.hidden = me?.role !== "admin";
  hide.dataset.index = String(index);
  dialog.showModal();
}

dialog.addEventListener("close", () => {
  openerCard?.focus();
  openerCard = null;
});
$("#detail-close").addEventListener("click", () => dialog.close());
dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
$("#detail-similar").addEventListener("click", (e) => {
  const id = e.currentTarget.dataset.imageId;
  openerCard = null;
  dialog.close();
  run("similar", id);
  $("#results-heading").focus();
});

// Admin takedown: the image leaves every search at once; restore it from the admin page.
$("#detail-hide").addEventListener("click", async (e) => {
  const index = Number(e.currentTarget.dataset.index);
  const hit = lastHits[index];
  if (!hit) return;
  const reason = prompt("Lý do gỡ ảnh này (ví dụ: quảng cáo, sai địa điểm, vi phạm bản quyền):", "");
  if (reason === null) return;
  try {
    await getJSON(`/api/admin/images/${encodeURIComponent(hit.image_id)}/hide`, undefined,
      { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason }) });
    dialog.close();
    grid.querySelector(`[data-index="${index}"]`)?.closest("li")?.remove();
    statusEl.textContent = "Đã gỡ ảnh. Có thể khôi phục ở trang Quản trị → Ảnh đã gỡ.";
  } catch (err) {
    showError(`Không gỡ được ảnh: ${err.message}`);
  }
});

// ---------- wiring ----------

form.addEventListener("submit", (e) => {
  e.preventDefault();
  submitText(input.value);
});
input.addEventListener("keydown", (e) => {
  // Vietnamese input methods compose characters; Enter during composition must not submit.
  if (e.key === "Enter" && (e.isComposing || e.keyCode === 229)) e.preventDefault();
});
document.addEventListener("keydown", (e) => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName) || dialog.open;
  if (e.key === "/" && !typing) {
    e.preventDefault();
    input.focus();
    input.select();
  }
});
document.querySelectorAll("[data-example]").forEach((chip) =>
  chip.addEventListener("click", () => submitText(chip.dataset.example)));
grid.addEventListener("click", (e) => {
  const button = e.target.closest("button.card");
  if (button) openDetail(Number(button.dataset.index), button);
});
uploadButton.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => {
  submitFile(fileInput.files[0]);
  fileInput.value = "";
});

let dragDepth = 0;
const hasFiles = (e) => Array.from(e.dataTransfer?.types || []).includes("Files");
window.addEventListener("dragenter", (e) => { if (hasFiles(e)) { dragDepth++; overlay.hidden = false; } });
window.addEventListener("dragleave", (e) => { if (hasFiles(e) && --dragDepth <= 0) { dragDepth = 0; overlay.hidden = true; } });
window.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
window.addEventListener("drop", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  dragDepth = 0;
  overlay.hidden = true;
  submitFile(e.dataTransfer.files[0]);
});

function fromURL() {
  const params = new URLSearchParams(location.search);
  if (params.get("q")) {
    input.value = params.get("q");
    run("text", params.get("q"), { push: false });
  } else if (/^[0-9a-f]{40}$/.test(params.get("similar") || "")) {
    run("similar", params.get("similar"), { push: false });
  } else {
    controller?.abort();
    input.value = "";
    intro.hidden = false;
    resetPanels();
    grid.replaceChildren();
    statusEl.replaceChildren();
    setBusy(false);
    document.title = "Tìm ảnh";
  }
}
window.addEventListener("popstate", fromURL);
fromURL();
