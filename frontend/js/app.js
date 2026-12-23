import { api, auth, get, post } from "./api.js";
import { $, h, modal, toast } from "./ui.js";

const ROUTES = {
  home: { title: "Autopilot", icon: "home", load: () => import("./views/autopilot.js") },
  setup: { title: "Setup guide", icon: "setup", load: () => import("./views/setup.js") },
  queue: { title: "Review", icon: "queue", load: () => import("./views/queue.js") },
  rank: { title: "Video editor", icon: "rank", load: () => import("./views/rank.js") },
  perf: { title: "Performance", icon: "stats", load: () => import("./views/perf.js") },
  accounts: { title: "Accounts", icon: "accounts", load: () => import("./views/accounts.js") },
  settings: { title: "Settings", icon: "settings", load: () => import("./views/settings.js") },
  more: { title: "More", icon: "more", load: () => import("./views/more.js"), hidden: true },
};
const TABS = ["home", "queue", "rank", "perf", "more"];
const MORE = ["setup", "accounts", "settings"];

const ICONS = {
  home: "M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z",
  queue: "M4 5h16M4 12h16M4 19h10M18 17l2 2 3-4",
  sources: "M4 6h16v12H4zM10 9.5v5l4.5-2.5z",
  stats: "M5 20V11M12 20V5M19 20v-6",
  clip: "M8 4v16M16 4v16M3 9h5M16 9h5M3 15h5M16 15h5",
  accounts: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0",
  history: "M12 7v5l3 2M3.5 12a8.5 8.5 0 1 0 2.5-6M3 3.5V8h4.5",
  money: "M12 2v20M17 5.5H9.75a3.25 3.25 0 0 0 0 6.5h4.5a3.25 3.25 0 0 1 0 6.5H6",
  settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  rank: "M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0zM7 6H4a3 3 0 0 0 3 4M17 6h3a3 3 0 0 1-3 4",
  setup: "M9 11l3 3 8-8M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9",
};

export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("d", ICONS[name] || "");
  svg.append(p);
  return svg;
}

const app = { route: null, cleanup: null, badges: {} };
export const MORE_ROUTES = MORE.map((k) => [k, ROUTES[k]]);

function navLink(key, compact) {
  const r = ROUTES[key];
  return h("a", { href: "#" + key, class: "nav-link", "data-route": key },
    icon(r.icon), h("span", { class: "nav-label" }, r.title),
    h("span", { class: "nav-badge", hidden: true, "data-badge": key }));
}

function buildNav() {
  $("#nav-links").replaceChildren(...Object.keys(ROUTES).filter((k) => !ROUTES[k].hidden).map((k) => navLink(k)));
  $("#tabbar").replaceChildren(...TABS.map((k) => navLink(k, true)));
}

function markActive(key) {
  const tabKey = MORE.includes(key) ? "more" : key;
  document.querySelectorAll(".nav-link").forEach((a) => {
    const r = a.dataset.route;
    const on = a.closest("#tabbar") ? r === tabKey : r === key;
    a.classList.toggle("active", on);
    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
}

export function setBadge(key, n) {
  document.querySelectorAll(`[data-badge="${key}"]`).forEach((b) => { b.hidden = !n; b.textContent = n > 99 ? "99+" : n; });
}

async function route() {
  const dlg = document.getElementById("modal");
  if (dlg?.open) dlg.close();  // a dialog belongs to the page it was opened on
  let [key, query] = (location.hash.slice(1) || "home").split("?");
  if (["activity", "history", "sources", "clip", "stats", "money"].includes(key)) key = "home";  // pages from the old app
  const r = ROUTES[key] || ROUTES.home;
  const name = ROUTES[key] ? key : "home";
  if (app.cleanup) { try { app.cleanup(); } catch {} app.cleanup = null; }
  app.route = name;
  document.body.dataset.route = name;
  markActive(name);
  $("#page-title").textContent = name === "home" ? "ZofaxClipping" : r.title;
  $("#page-title-desk").textContent = r.title;
  document.title = name === "home" ? "ZofaxClipping" : `${r.title} · ZofaxClipping`;
  const view = $("#view");
  view.replaceChildren(h("div", { class: "loading" }, "Loading…"));
  try {
    const mod = await r.load();
    if (app.route !== name) return;
    const root = h("div", { class: "page" });
    view.replaceChildren(root);
    app.cleanup = (await mod.render(root, new URLSearchParams(query || ""))) || null;
  } catch (e) {
    if (e.name === "AuthError" || e.message === "Password needed") return;
    view.replaceChildren(h("div", { class: "card error-card" }, h("h3", {}, "Couldn't load this page"), h("p", {}, e.message),
      h("button", { onclick: route }, "Try again")));
  }
  window.scrollTo(0, 0);
}

export function refreshBadges() {
  get("/api/overview").then((o) => {
    setBadge("queue", o.pending_clips);
    setBadge("setup", o.setup_left || 0);
    setBadge("home", o.channels_need_niche || 0);
    const bb = $("#bell-badge");
    bb.hidden = !o.unread_notifications;
    bb.textContent = o.unread_notifications > 99 ? "99+" : o.unread_notifications;
    setBadge("accounts", o.accounts_need_attention);
    const cp = $("#clip-pill");
    const w = o.working || [];
    const running = w.find((j) => !["queued", "paused"].includes(j.status));
    cp.hidden = !w.length && !o.clipping_paused;
    cp.className = "pill clip-pill" + (o.clipping_paused ? " paused" : "");
    const more = (t) => h("span", { class: "desktop-only" }, t);
    cp.replaceChildren(...(o.clipping_paused ? ["❚❚ ", more("Clipping "), "paused"]
      : running ? [`✂ ${Math.round(running.progress * 100)}%`, w.length > 1 ? more(` · ${w.length - 1} more`) : ""]
      : [`✂ ${w.length}`, more(" waiting")]));
    cp.title = "See what's being made";
    const pill = $("#auto-pill");
    pill.hidden = false;
    pill.className = "pill " + (o.automation_enabled ? "pill-on" : "pill-off");
    pill.textContent = o.automation_enabled ? (o.autopilot_on ? "● Autopilot on" : "● Posting on") : "❚❚ Paused";
    pill.title = o.automation_enabled ? "Posting and the Autopilot are running. Tap to pause everything." : "Everything is paused. Tap to resume.";
    pill.onclick = async () => {
      await post("/api/automation", { enabled: !o.automation_enabled });
      toast(o.automation_enabled ? "Automation paused" : "Automation resumed");
      refreshBadges();
      if (app.route === "home") route();
    };
  }).catch(() => {});
}

async function openNotifications() {
  const { ago } = await import("./ui.js");
  const n = await get("/api/notifications");
  const list = n.items.length
    ? h("ul", { class: "list" }, n.items.map((x) => h("li", { class: "notif" + (x.read ? "" : " unread") },
      h("a", { href: x.url || "#home", onclick: () => $("#modal").close() },
        h("b", {}, x.title), h("div", { class: "small" }, x.body), h("div", { class: "muted small" }, ago(x.at))))))
    : h("p", { class: "muted" }, "No notifications yet.");
  modal(h("div", { class: "stack" },
    h("div", { class: "row between" }, h("h2", {}, "Notifications"),
      h("a", { class: "link sm", href: "#settings?section=notifications", onclick: () => $("#modal").close() }, "Settings")),
    !n.devices ? h("a", { class: "banner warn small", href: "#settings?section=notifications", onclick: () => $("#modal").close() },
      "Get these on your phone: turn on notifications in Settings.") : null,
    list));
  if (n.unread) { await post("/api/notifications/read"); refreshBadges(); }
}

function askPassword() {
  if ($("#modal").open && $("#pw")) return;
  const input = h("input", { id: "pw", type: "password", autocomplete: "current-password", required: true, placeholder: "Password" });
  const err = h("p", { class: "error", hidden: true }, "Wrong password");
  const form = h("form", { class: "stack", onsubmit: async (e) => {
    e.preventDefault();
    auth.set(input.value.trim());
    try { await api("/api/auth"); m.close(); route(); refreshBadges(); } catch { err.hidden = false; }
  } }, h("h2", {}, "Password"), h("p", { class: "muted" }, "Enter the password you set in ZofaxClipping's settings."), input, err,
    h("button", { class: "primary", type: "submit" }, "Unlock"));
  const m = modal(form);
  setTimeout(() => input.focus(), 50);
}
window.addEventListener("clipper:auth", askPassword);

/* Android "Share to ZofaxClipping": open the Autopilot with the shared clip link ready to add to a topic. */
function handleShared() {
  const p = new URLSearchParams(location.search);
  const raw = [p.get("url"), p.get("text"), p.get("title")].filter(Boolean).join(" ");
  const m = raw.match(/https?:\/\/\S+/);
  if (m) {
    history.replaceState(null, "", location.pathname + "#home?link=" + encodeURIComponent(m[0]));
  }
}

(async function init() {
  handleShared();
  buildNav();
  window.addEventListener("hashchange", route);
  try {
    const hl = await (await fetch("/api/health")).json();
    document.body.classList.toggle("is-desktop-app", !!hl.desktop);
    $("#sidebar").append(h("div", { class: "app-version" }, `${hl.app || "ZofaxClipping"} v${hl.version}`));
    window.ZOFAX_VERSION = hl.version;
    if (hl.auth && !auth.token) { askPassword(); return; }
  } catch {}
  route();
  refreshBadges();
  setInterval(refreshBadges, 10000);
  $("#bell").addEventListener("click", openNotifications);
  // Opened from a notification tap: go to its page.
  navigator.serviceWorker?.addEventListener("message", (e) => { if (e.data && e.data.url) location.hash = e.data.url.replace(/^\/?#?/, "#"); });
})();
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshBadges(); });

if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
