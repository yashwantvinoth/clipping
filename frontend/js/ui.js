// Small DOM + formatting helpers. Strings passed to h() are always inserted as text (never HTML).
export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k in el && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

export const $ = (s, el = document) => el.querySelector(s);

export function toast(msg) {
  const t = $("#toast");
  // An open dialog sits in the browser's top layer, above everything else; show the toast inside it so it's visible.
  const d = $("#modal");
  const host = d && d.open ? d : document.body;
  if (t.parentNode !== host) host.appendChild(t);
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), Math.max(2600, String(msg).length * 60));
}

export function modal(content, { onClose } = {}) {
  const d = $("#modal"), body = $("#modal-body");
  body.replaceChildren(content);
  d.onclose = () => onClose && onClose();
  if (!d.open) d.showModal();
  return { close: () => d.close() };
}
export function closeModal() { $("#modal").close(); }

export function confirmBox(message, okLabel = "OK", danger = false) {
  return new Promise((resolve) => {
    let result = false;
    const m = modal(h("div", { class: "stack" },
      h("p", { class: "lead" }, message),
      h("div", { class: "row end" },
        h("button", { class: "ghost", onclick: () => m.close() }, "Cancel"),
        h("button", { class: danger ? "danger" : "primary-sm", onclick: () => { result = true; m.close(); } }, okLabel))),
      { onClose: () => resolve(result) });
  });
}

export const num = (n) => {
  n = Number(n || 0);
  if (n >= 1e9) return (n / 1e9).toFixed(1).replace(/\.0$/, "") + "B";
  if (n >= 1e6) return (n / 1e6).toFixed(1).replace(/\.0$/, "") + "M";
  if (n >= 1e4) return (n / 1e3).toFixed(0) + "K";
  if (n >= 1e3) return (n / 1e3).toFixed(1).replace(/\.0$/, "") + "K";
  return String(Math.round(n));
};
export const full = (n) => Number(n || 0).toLocaleString();

export function ago(ts) {
  if (!ts) return "never";
  const s = Date.now() / 1000 - ts;
  if (s < 60) return "just now";
  if (s < 3600) return Math.floor(s / 60) + "m ago";
  if (s < 86400) return Math.floor(s / 3600) + "h ago";
  return Math.floor(s / 86400) + "d ago";
}

export function when(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000), now = new Date();
  const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const days = Math.round((new Date(d.toDateString()) - new Date(now.toDateString())) / 86400000);
  if (ts * 1000 <= Date.now() + 60000 && ts * 1000 >= Date.now() - 60000) return "now";
  if (days === 0) return "Today " + time;
  if (days === 1) return "Tomorrow " + time;
  if (days === -1) return "Yesterday " + time;
  return d.toLocaleDateString([], { month: "short", day: "numeric" }) + " " + time;
}

export const dur = (s) => {
  s = Math.round(s || 0);
  const m = Math.floor(s / 60), r = s % 60;
  return m ? `${m}:${String(r).padStart(2, "0")}` : `${r}s`;
};

export const PLATFORM = {
  youtube: { name: "YouTube", short: "YT" },
  tiktok: { name: "TikTok", short: "TT" },
  instagram: { name: "Instagram", short: "IG" },
  twitch: { name: "Twitch", short: "TW" },
};

export function badge(platform) {
  const p = PLATFORM[platform] || { name: platform, short: "?" };
  return h("span", { class: `pbadge p-${platform}`, title: p.name }, p.name);
}

export function avatar(src, label = "?") {
  if (src) return h("img", { class: "avatar", src, alt: "", referrerpolicy: "no-referrer", onerror: (e) => e.target.replaceWith(avatar(null, label)) });
  return h("span", { class: "avatar avatar-fallback" }, (label || "?").trim().charAt(0).toUpperCase());
}

export function empty(title, text, action) {
  return h("div", { class: "empty-state" }, h("h3", {}, title), text && h("p", {}, text), action);
}

export function seg(options, value, onChange) {
  const wrap = h("div", { class: "seg", role: "tablist" });
  for (const [val, label] of options) {
    wrap.append(h("button", {
      type: "button", class: val === value ? "on" : "", role: "tab", "aria-selected": String(val === value),
      onclick: () => { [...wrap.children].forEach((b) => { b.classList.remove("on"); b.setAttribute("aria-selected", "false"); });
        wrap.children[options.findIndex((o) => o[0] === val)].classList.add("on"); onChange(val); },
    }, label));
  }
  return wrap;
}

export function toggle(checked, onChange, label) {
  const input = h("input", { type: "checkbox", checked, onchange: (e) => onChange(e.target.checked) });
  return h("label", { class: "switch" }, input, h("span", { class: "track" }, h("span", { class: "knob" })), label && h("span", {}, label));
}

export function field(label, control, hint) {
  return h("label", { class: "field" }, h("span", { class: "field-label" }, label), control, hint && h("span", { class: "hint" }, hint));
}

export async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast("Copied"); } catch { toast("Couldn't copy"); }
}
