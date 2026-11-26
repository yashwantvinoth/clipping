"use strict";

const $ = (s, el = document) => el.querySelector(s);
const state = { jobs: new Map(), token: "", polling: null, needsAuth: false };

try { state.token = localStorage.getItem("clipper-token") || ""; } catch {}

function withToken(url) {
  if (!state.token) return url;
  return url + (url.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(state.token);
}

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  if (state.token) headers["X-Access-Token"] = state.token;
  const res = await fetch(path, { ...opts, headers });
  if (res.status === 401) { askPassword(); throw new Error("Password needed"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    let msg = data.detail;
    if (Array.isArray(msg)) msg = msg.map(d => (d.msg || "").replace(/^Value error, /, "")).join(", ");
    throw new Error(msg || `Something went wrong (${res.status})`);
  }
  return data;
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), 2200);
}

function fmtTime(s) {
  s = Math.round(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(sec).padStart(2, "0");
}

/* ---------- password ---------- */
function askPassword() {
  const d = $("#login");
  if (!d.open) d.showModal();
}
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  state.token = $("#password").value.trim();
  try {
    await api("/api/auth");
    try { localStorage.setItem("clipper-token", state.token); } catch {}
    $("#login").close();
    $("#login-error").hidden = true;
    refresh();
  } catch {
    $("#login-error").hidden = false;
  }
});

/* ---------- form ---------- */
const lengthBtns = [...document.querySelectorAll("#length button")];
lengthBtns.forEach(b => b.addEventListener("click", () => {
  lengthBtns.forEach(x => x.classList.toggle("on", x === b));
}));
$("#count").addEventListener("input", e => ($("#count-val").textContent = e.target.value));

$("#paste").addEventListener("click", async () => {
  try {
    const text = await navigator.clipboard.readText();
    const m = text.match(/https?:\/\/\S+/);
    $("#url").value = m ? m[0] : text.trim();
  } catch {
    $("#url").focus();
    toast("Long-press the box and tap Paste");
  }
});

$("#form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const err = $("#form-error");
  err.hidden = true;
  const on = lengthBtns.find(b => b.classList.contains("on"));
  const body = {
    url: $("#url").value.trim(),
    clips: +$("#count").value,
    min_seconds: +on.dataset.min,
    max_seconds: +on.dataset.max,
    captions: $("#captions").checked,
  };
  const go = $("#go");
  go.disabled = true; go.textContent = "Starting…";
  try {
    const job = await api("/api/jobs", { method: "POST", body: JSON.stringify(body) });
    state.jobs.set(job.id, job);
    $("#url").value = "";
    render();
    startPolling();
    document.getElementById("job-" + job.id)?.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (ex) {
    err.textContent = ex.message; err.hidden = false;
  } finally {
    go.disabled = false; go.textContent = "Make clips";
  }
});

/* ---------- jobs ---------- */
async function refresh() {
  try {
    const list = await api("/api/jobs");
    state.jobs = new Map(list.map(j => [j.id, j]));
    render();
    if (list.some(isActive)) startPolling(); else stopPolling();
  } catch (e) { /* offline or auth; ignore */ }
}
const isActive = j => j.status !== "done" && j.status !== "error";

function startPolling() {
  if (!state.polling) state.polling = setInterval(refresh, 2000);
}
function stopPolling() {
  clearInterval(state.polling); state.polling = null;
}

function render() {
  const wrap = $("#jobs");
  const ids = [...state.jobs.keys()];
  // remove deleted
  [...wrap.children].forEach(el => { if (!state.jobs.has(el.dataset.id)) el.remove(); });
  ids.forEach((id, i) => {
    const job = state.jobs.get(id);
    let el = document.getElementById("job-" + id);
    if (!el) {
      el = $("#job-tpl").content.firstElementChild.cloneNode(true);
      el.id = "job-" + id; el.dataset.id = id;
      $(".job-del", el).addEventListener("click", () => removeJob(id));
    }
    if (wrap.children[i] !== el) wrap.insertBefore(el, wrap.children[i] || null);
    updateJob(el, job);
  });
  $("#empty").hidden = ids.length > 0;
}

function updateJob(el, job) {
  el.classList.toggle("done", job.status === "done");
  el.classList.toggle("error", job.status === "error");
  $(".job-title", el).textContent = job.title || job.url;
  const thumb = $(".job-thumb", el);
  const t = job.thumbnail || "";
  if (thumb.getAttribute("src") !== t) thumb.setAttribute("src", t);
  let stage = job.stage || "";
  if (job.status === "done") stage = `${job.clips.length} clip${job.clips.length === 1 ? "" : "s"} ready`;
  if (job.status === "error") stage = "Failed";
  if (isActive(job)) stage += ` ${Math.round(job.progress * 100)}%`;
  $(".job-stage", el).textContent = stage;
  $(".bar-fill", el).style.width = Math.max(3, job.progress * 100) + "%";
  const errEl = $(".job-error", el);
  errEl.hidden = !job.error; errEl.textContent = job.error || "";

  const clipsEl = $(".clips", el);
  job.clips.forEach((c) => {
    if (clipsEl.querySelector(`[data-index="${c.index}"]`)) return;
    clipsEl.appendChild(makeClip(job, c));
  });
}

function makeClip(job, c) {
  const el = $("#clip-tpl").content.firstElementChild.cloneNode(true);
  el.dataset.index = c.index;
  const v = $("video", el);
  v.poster = withToken(c.thumb);
  v.src = withToken(c.video);
  $(".clip-title", el).textContent = c.title;
  $(".clip-meta", el).textContent = `${Math.round(c.duration)}s · from ${fmtTime(c.start)}`;
  const dl = $(".dl", el);
  dl.href = withToken(c.video + "?download=1");
  $(".share", el).addEventListener("click", () => shareClip(job, c));
  $(".copy", el).addEventListener("click", async () => {
    const text = c.title + (job.title ? `\n\nFrom: ${job.title}` : "");
    try { await navigator.clipboard.writeText(text); toast("Copied"); } catch { toast("Couldn't copy"); }
  });
  return el;
}

async function shareClip(job, c) {
  try {
    toast("Preparing video…");
    const blob = await (await fetch(withToken(c.video))).blob();
    const file = new File([blob], `clip-${c.index}.mp4`, { type: "video/mp4" });
    if (navigator.canShare && navigator.canShare({ files: [file] })) {
      await navigator.share({ files: [file], title: c.title, text: c.title });
      return;
    }
  } catch (e) {
    if (e && e.name === "AbortError") return;
  }
  // Fallback: download it
  const a = document.createElement("a");
  a.href = withToken(c.video + "?download=1"); a.download = "";
  document.body.appendChild(a); a.click(); a.remove();
  toast("Sharing isn't supported here, so it's downloading instead");
}

async function removeJob(id) {
  const job = state.jobs.get(id);
  const msg = job && isActive(job) ? "Stop and delete this job?" : "Delete these clips?";
  if (!confirm(msg)) return;
  try {
    await api("/api/jobs/" + id, { method: "DELETE" });
    state.jobs.delete(id);
    render();
  } catch (e) { toast(e.message); }
}

/* ---------- shared links (Android "Share to Clipper") ---------- */
function handleShared() {
  const p = new URLSearchParams(location.search);
  const raw = [p.get("url"), p.get("text"), p.get("title")].filter(Boolean).join(" ");
  const m = raw.match(/https?:\/\/\S+/);
  if (m) {
    $("#url").value = m[0];
    history.replaceState(null, "", location.pathname);
    toast("Link added. Tap Make clips");
  }
}

/* ---------- start ---------- */
(async function init() {
  handleShared();
  try {
    const h = await (await fetch("/api/health")).json();
    if (h.auth && !state.token) { askPassword(); return; }
  } catch {}
  refresh();
})();

document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}
