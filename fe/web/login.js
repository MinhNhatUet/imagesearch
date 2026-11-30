// Login page: posts the credentials as JSON; the API sets an HttpOnly session cookie.
const form = document.querySelector("#login-form");
const error = document.querySelector("#login-error");

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  error.hidden = true;
  const button = form.querySelector("button");
  button.disabled = true;
  try {
    const res = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: form.username.value.trim(), password: form.password.value }),
    });
    if (res.ok) {
      const user = await res.json();
      location.assign(user.role === "admin" && new URLSearchParams(location.search).get("next") === "admin" ? "/admin" : "/");
      return;
    }
    let detail = "Đăng nhập không thành công.";
    try { detail = (await res.json()).detail || detail; } catch { /* not JSON */ }
    error.textContent = detail;
    error.hidden = false;
    form.password.value = "";
    form.password.focus();
  } finally {
    button.disabled = false;
  }
});
