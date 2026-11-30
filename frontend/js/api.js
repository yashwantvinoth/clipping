// Talks to the ZofaxClipping engine. Handles the optional password.
const state = { token: "" };
try { state.token = localStorage.getItem("clipper-token") || ""; } catch {}

export const auth = {
  get token() { return state.token; },
  set(token) { state.token = token; try { localStorage.setItem("clipper-token", token); } catch {} },
  clear() { state.token = ""; try { localStorage.removeItem("clipper-token"); } catch {} },
};

export function withToken(url) {
  if (!url || !state.token) return url;
  return url + (url.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(state.token);
}

export class AuthError extends Error {}

export async function api(path, { method = "GET", body } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (state.token) headers["X-Access-Token"] = state.token;
  const res = await fetch(path, { method, headers, body: body !== undefined ? JSON.stringify(body) : undefined });
  if (res.status === 401) {
    window.dispatchEvent(new Event("clipper:auth"));
    throw new AuthError("Password needed");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    let msg = data.detail;
    if (Array.isArray(msg)) msg = msg.map((d) => (d.msg || "").replace(/^Value error, /, "")).join(", ");
    throw new Error(msg || `Something went wrong (${res.status})`);
  }
  return data;
}

export const get = (p) => api(p);
export const post = (p, body = {}) => api(p, { method: "POST", body });
export const patch = (p, body = {}) => api(p, { method: "PATCH", body });
export const put = (p, body = {}) => api(p, { method: "PUT", body });
export const del = (p) => api(p, { method: "DELETE" });

// Open an external page (e.g. account sign-in). In the Windows app this uses the real browser.
export function openExternal(url) {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.open_url) {
    window.pywebview.api.open_url(url);
    return;
  }
  const w = window.open(url, "_blank", "noopener");
  if (!w) location.href = url;
}
