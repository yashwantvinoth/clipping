// Ranking studio: build "Top N" countdown videos from your clips, with a live 9:16 preview.
import { auth, get, post, put, withToken } from "../api.js";
import { jobProgress } from "../progress.js";
import { badge, closeModal, dur, h, modal, seg, toast, toggle } from "../ui.js";

const DRAFT_KEY = "zofax-ranking-draft";
const FONT_CSS = { "Archivo Black": "'Archivo Black'", Anton: "'Anton'", "Bebas Neue": "'Bebas Neue'", "DejaVu Sans": "'DejaVu Sans', 'Arial Black', sans-serif" };
const FONT_SHORT = { "Archivo Black": "Archivo", Anton: "Anton", "Bebas Neue": "Bebas", "DejaVu Sans": "Sans" };
const CAP_COLORS = { yellow: "#FFE600", brand: "#FF8A1F", green: "#2EE66B", clean: "#FFFFFF", boxed: "#FFE600" };

function loadDraft() { try { return JSON.parse(localStorage.getItem(DRAFT_KEY) || "null"); } catch { return null; } }
function saveDraft(d) { try { localStorage.setItem(DRAFT_KEY, JSON.stringify(d)); } catch {} }

// Same grouping as the renderer: up to 3 words, split on pauses and punctuation.
function groupWords(words) {
  const out = []; let cur = [];
  for (const w of words) {
    const len = [...cur, w].map((x) => x[2]).join(" ").length;
    if (cur.length && (cur.length >= 3 || w[0] - cur[cur.length - 1][1] > 0.6 || len > 18)) { out.push(cur); cur = []; }
    cur.push(w);
    if (/[.!?,;:]$/.test(w[2])) { out.push(cur); cur = []; }
  }
  if (cur.length) out.push(cur);
  return out;
}

export async function render(root, params) {
  const editJob = params?.get("job") || null;   // "Edit in studio" from Review / Autopilot
  const [lib, saved, accounts, editing] = await Promise.all([get("/api/rankings/library"), get("/api/rankings/style"), get("/api/accounts"),
    editJob ? get(`/api/rankings/${editJob}/spec`) : null]);
  let videos = lib.videos;
  const draft = editing ? { hook: editing.spec.hook, order: "manual", style: editing.spec.style, segments: [] } : loadDraft();
  const st = { ...saved.style, ...(draft?.style || {}) };
  st.hook_highlight = (st.hook_highlight || []).flatMap((p) => String(p).split(/\s+/)).filter(Boolean);  // phrases → words
  const state = {
    hook: draft?.hook ?? saved.style.hook,
    order: draft?.order || "countdown",           // countdown | countup | manual (ranks stay with clips)
    segments: [],
    sel: 0,
    leftTab: "clips", rightTab: "canvas",
  };
  const clipKey = (s) => `${s.job_id}:${s.idx}`;
  const findClip = (job_id, idx) => { for (const v of videos) for (const c of v.clips) if (c.job_id === job_id && c.idx === idx) return { v, c }; return null; };
  for (const d of draft?.segments || []) {   // restore the draft, skipping clips that are gone
    const f = findClip(d.job_id, d.idx);
    if (f) state.segments.push({ ...f.c, credit: f.c.credit || f.v.credit_name, label: d.label ?? f.c.title, start: d.start ?? 0, end: d.end ?? f.c.duration, rank: d.rank });
  }
  if (editing) {
    editing.spec.segments.forEach((d, i) => {
      const c = editing.clips[i];
      if (c) state.segments.push({ ...c, label: d.label ?? c.title, start: d.start ?? 0, end: d.end ?? c.duration, rank: d.rank });
    });
    if (editing.clips.some((c) => !c)) setTimeout(() => toast("Some clips of this video were cleaned up, so they're missing."), 300);
  }

  const n = () => state.segments.length;
  const hookText = () => (state.hook || "").replaceAll("{n}", String(n() || 5)).replaceAll("{title}", "");
  function assignRanks() {
    if (state.order === "countdown") state.segments.forEach((s, i) => (s.rank = n() - i));
    else if (state.order === "countup") state.segments.forEach((s, i) => (s.rank = i + 1));
    else state.segments.forEach((s, i) => (s.rank = s.rank || n() - i));
  }
  const segDur = (s) => Math.max(0.5, (s.end ?? s.duration) - (s.start || 0));
  const total = () => state.segments.reduce((a, s) => a + segDur(s), 0);
  const persist = () => !editing && saveDraft({ hook: state.hook, order: state.order, style: st,
    segments: state.segments.map((s) => ({ job_id: s.job_id, idx: s.idx, label: s.label, start: s.start, end: s.end, rank: s.rank })) });
  function changed({ timeline = true, panels = false } = {}) {
    assignRanks(); persist(); paintOverlay(); summary();
    if (timeline) drawTimeline();
    if (panels) { drawLeft(); drawRight(); }
  }

  // ---------------------------------------------------------------- preview
  const video = h("video", { class: "rk-video", playsinline: true, muted: false, preload: "auto" });
  const ov = {
    hook: h("div", { class: "rk-hook" }), badge: h("div", { class: "rk-badge" }), label: h("div", { class: "rk-label" }),
    list: h("div", { class: "rk-list" }), caps: h("div", { class: "rk-caps" }), credit: h("div", { class: "rk-credit" }),
    empty: h("div", { class: "rk-empty" }, h("b", {}, "Add clips to start"), h("span", {}, "Pick clips on the left (or tap Auto-fill). They play here in ranking order.")),
  };
  const stage = h("div", { class: "rk-stage" }, video, ov.list, ov.hook, ov.badge, ov.label, ov.caps, ov.credit, ov.empty);
  new ResizeObserver(() => stage.style.setProperty("--k", String(stage.clientWidth / 1080))).observe(stage);
  const timeEl = h("span", { class: "rk-time" }, "0:00.0");
  const playBtn = h("button", { type: "button", class: "rk-play", "aria-label": "Play" }, "▶");
  let playing = false;

  function globalT() {
    const s = state.segments[state.sel];
    if (!s) return 0;
    const before = state.segments.slice(0, state.sel).reduce((a, x) => a + segDur(x), 0);
    return before + Math.max(0, (video.currentTime || 0) - (s.start || 0));
  }
  function fmt(t) { const m = Math.floor(t / 60); return `${m}:${(t % 60).toFixed(1).padStart(4, "0")}`; }

  function loadSeg(i, autoplay) {
    const s = state.segments[i];
    if (!s) { video.removeAttribute("src"); video.load(); paintOverlay(); return; }
    state.sel = i;
    const src = withToken(s.video);
    const go = () => { video.currentTime = s.start || 0; if (autoplay) video.play().catch(() => {}); paintOverlay(); };
    if (video.dataset.src !== src) { video.dataset.src = src; video.src = src; video.addEventListener("loadedmetadata", go, { once: true }); }
    else go();
    document.querySelectorAll(".rk-card").forEach((c, j) => c.classList.toggle("sel", j === i));
  }
  video.addEventListener("timeupdate", () => {
    const s = state.segments[state.sel];
    if (s && video.currentTime >= (s.end ?? s.duration) - 0.05) {
      if (playing && state.sel < n() - 1) loadSeg(state.sel + 1, true);
      else { video.pause(); setPlaying(false); }
    }
    paintOverlay();
  });
  function setPlaying(p) { playing = p; playBtn.textContent = p ? "❚❚" : "▶"; playBtn.setAttribute("aria-label", p ? "Pause" : "Play"); }
  playBtn.onclick = () => {
    if (!n()) return toast("Add some clips first");
    if (playing) { video.pause(); setPlaying(false); return; }
    setPlaying(true);
    const s = state.segments[state.sel];
    if (s && video.currentTime >= (s.end ?? s.duration) - 0.1 && state.sel === n() - 1) loadSeg(0, true);
    else video.play().catch(() => setPlaying(false));
  };
  const prevBtn = h("button", { type: "button", class: "icon-btn", "aria-label": "Previous clip", onclick: () => loadSeg(Math.max(0, state.sel - 1), playing) }, "⏮");
  const nextBtn = h("button", { type: "button", class: "icon-btn", "aria-label": "Next clip", onclick: () => loadSeg(Math.min(n() - 1, state.sel + 1), playing) }, "⏭");

  function paintOverlay() {
    const k = (v) => `calc(var(--k) * ${v}px)`;
    const font = FONT_CSS[st.font] || FONT_CSS["Archivo Black"];
    stage.style.background = st.bg;
    stage.style.setProperty("--rk-font", font);
    stage.style.setProperty("--rk-text", st.text_color);
    stage.style.setProperty("--rk-hl", st.hl_color);
    stage.style.setProperty("--rk-outline", k(st.outline * 2));
    video.style.objectFit = st.fit === "fill" ? "cover" : "contain";
    Object.assign(video.style, st.fit === "framed" ? { top: `${st.frame_top}%`, height: `${st.frame_h}%` } : { top: "0", height: "100%" });
    ov.empty.hidden = n() > 0;
    const s = state.segments[state.sel];
    const t = globalT(), T = total();
    timeEl.textContent = `${fmt(t)} / ${fmt(T)}`;
    // hook
    const hold = st.hook_hold || 0;
    ov.hook.hidden = !st.hook_on || !hookText() || (hold && t > hold);
    const marks = new Set((st.hook_highlight || []).map((w) => w.replaceAll("{n}", String(n() || 5)).replace(/\W/g, "").toLowerCase()));
    (st.hook_highlight || []).forEach((p) => String(p).split(/\s+/).forEach((w) => marks.add(w.replaceAll("{n}", String(n() || 5)).replace(/\W/g, "").toLowerCase())));
    ov.hook.replaceChildren(...hookText().split("\n").flatMap((line, li) => [li ? h("br") : "",
      ...line.split(" ").flatMap((w, i) => [i ? " " : "", marks.has(w.replace(/\W/g, "").toLowerCase()) && w ? h("span", { class: "hl" }, w) : w])]));
    Object.assign(ov.hook.style, { top: `${st.hook_y}%`, fontSize: k(st.hook_size) });
    // badge + label
    ov.badge.hidden = !st.badge_on || !s;
    ov.badge.textContent = s ? `#${s.rank}` : "";
    ov.badge.style.background = s && s.rank === 1 && st.gold_first ? "#FFC21A" : st.badge_color;
    ov.label.hidden = !st.label_on || !s || !s.label;
    ov.label.textContent = s?.label || "";
    Object.assign(ov.label.style, { top: `${st.label_y}%`, fontSize: k(st.label_size) });
    // countdown list
    ov.list.hidden = !st.list_on || !n();
    if (st.list_on && n()) {
      const maxRank = Math.max(...state.segments.map((x) => x.rank));
      let acc = 0; const started = new Map();
      state.segments.forEach((x, i) => { started.set(x.rank, { on: acc <= t + 0.001 && (i <= state.sel), cur: i === state.sel, label: x.label }); acc += segDur(x); });
      ov.list.replaceChildren(...Array.from({ length: maxRank }, (_, i) => {
        const r = i + 1, info = started.get(r);
        return h("div", { class: "rk-li" + (info?.cur ? " cur" : "") }, h("span", { class: "hl" }, `${r}.`),
          info?.on && info.label ? " " + (info.label.length > 22 ? info.label.slice(0, 21) + "…" : info.label) : "");
      }));
      Object.assign(ov.list.style, { top: `${st.list_y}%`, fontSize: k(st.list_size), lineHeight: "1.32" });
    }
    // captions
    ov.caps.hidden = true;
    if (st.captions_on && s && !s.captioned && s.words?.length) {
      const ct = video.currentTime || 0;
      const g = groupWords(s.words).find((gr) => ct >= gr[0][0] && ct <= gr[gr.length - 1][1] + 0.15 && gr[0][1] > (s.start || 0));
      if (g) {
        ov.caps.hidden = false;
        const color = CAP_COLORS[st.caption_style] || "#FFE600";
        ov.caps.replaceChildren(...g.flatMap((w, i) => {
          const on = ct >= w[0] && (i === g.length - 1 || ct < g[i + 1][0]);
          return [i ? " " : "", h("span", { style: on ? { color } : {} }, w[2].toUpperCase())];
        }));
        Object.assign(ov.caps.style, { bottom: `${100 - st.caption_y}%`, fontSize: k(st.caption_size) });
        ov.caps.classList.toggle("boxed", st.caption_style === "boxed");
      }
    }
    ov.credit.hidden = !s?.credit || !!s?.captioned;
    ov.credit.textContent = s?.credit ? `Credit: ${s.credit}` : "";
  }

  // ---------------------------------------------------------------- header
  const sumEl = h("span", { class: "muted small" });
  function summary() {
    const T = total();
    sumEl.textContent = `${n()} clip${n() === 1 ? "" : "s"} · ${dur(T)} · 1080×1920`;
    warnEl.hidden = T <= 180;
  }
  const warnEl = h("span", { class: "small warn-text", hidden: true }, "Over 3 min: too long for YouTube Shorts");
  const saveLook = h("button", { type: "button", class: "ghost sm", onclick: async () => {
    try { await put("/api/rankings/style", { style: { ...st, hook: state.hook } }); toast("Saved. Automatic rankings will use this look."); }
    catch (e) { toast(e.message); }
  } }, "Save look as default");
  const renderBtn = h("button", { type: "button", class: "primary", onclick: () => openRender() }, editing ? "Save changes" : "Render");
  const header = h("div", { class: "rk-head card" },
    h("div", { class: "grow" }, h("b", {}, editing ? `Editing “${editing.title}”` : "Ranking studio"),
      h("div", {}, editing ? h("span", { class: "muted small" }, "Your changes make a new version; it replaces this one in Review. ") : null, sumEl, " ", warnEl)),
    h("div", { class: "row" }, editing ? h("a", { class: "button ghost sm", href: "#queue" }, "Cancel") : null, saveLook, renderBtn));

  // ---------------------------------------------------------------- left panel
  const left = h("section", { class: "card rk-panel rk-left" });
  function drawLeft() {
    const tabs = seg([["clips", "Clips"], ["ranking", "Ranking"], ["auto", "Automatic"]], state.leftTab, (v) => { state.leftTab = v; drawLeft(); });
    let body;
    if (state.leftTab === "clips") body = clipsTab();
    else if (state.leftTab === "ranking") body = rankingTab();
    else body = autoTab();
    left.replaceChildren(tabs, body);
  }

  function clipsTab() {
    const inUse = new Set(state.segments.map(clipKey));
    const newClips = newClipsBox();
    if (!videos.length) {
      return h("div", { class: "stack" }, newClips, h("p", { class: "muted small" }, "No clips yet. Clip a video above, or from Clip a video / your channels; finished clips show up here."));
    }
    return h("div", { class: "stack rk-lib" }, newClips,
      videos.map((v) => h("div", { class: "rk-vid" },
        h("div", { class: "rk-vid-head" },
          h("div", { class: "grow" }, h("b", { class: "ellipsis" }, v.title), h("div", { class: "muted small" },
            [v.source_name, v.plain ? "clean clips" : "has captions burned in"].filter(Boolean).join(" · "))),
          h("button", { type: "button", class: "ghost sm", title: "Use this video's best clips as a countdown", onclick: () => autofill(v) }, "Auto-fill")),
        h("div", { class: "rk-thumbs" }, v.clips.map((c) => {
          const used = inUse.has(clipKey(c));
          return h("button", { type: "button", class: "rk-thumb" + (used ? " used" : ""), title: c.title, onclick: () => {
            if (used) return toast("Already in the ranking");
            state.segments.push({ ...c, credit: c.credit || v.credit_name, label: c.title, start: c.best_start ?? 0, end: c.best_end ?? c.duration });
            changed({ panels: true }); loadSeg(n() - 1, false);
          } }, h("img", { src: withToken(c.thumb), alt: "", loading: "lazy" }),
          h("span", { class: "rk-thumb-t ellipsis-2" }, c.title || `Clip ${c.idx}`),
          h("span", { class: "rk-thumb-d" }, used ? "✓ Added" : `+ ${dur(c.duration)}`));
        })))));
  }

  function autofill(v, count = Math.min(5, v.clips.length)) {
    const best = [...v.clips].sort((a, b) => (b.score || 0) - (a.score || 0)).slice(0, count).reverse();
    state.segments = best.map((c) => ({ ...c, credit: c.credit || v.credit_name, label: c.title, start: c.best_start ?? 0, end: c.best_end ?? c.duration }));
    state.order = "countdown"; state.sel = 0;
    changed({ panels: true }); loadSeg(0, false);
    toast(`Filled with the ${best.length} best clips: #1 plays last`);
  }

  let pendingJobs = [];
  function newClipsBox() {
    const url = h("input", { class: "input", type: "url", placeholder: "Paste a video link to clip for a ranking" });
    const count = h("select", { class: "input rk-count" }, [5, 7, 10].map((x) => h("option", { value: x }, `${x} clips`)));
    const go = h("button", { type: "button", class: "primary-sm", onclick: async () => {
      if (!url.value.trim()) return toast("Paste a link first");
      go.disabled = true;
      try {
        await post("/api/jobs", { url: url.value.trim(), clips: +count.value, min_seconds: 10, max_seconds: 30, captions: false, plain: true });
        toast("Clipping it. The clips appear here when they're ready."); url.value = ""; pollNew();
      } catch (e) { toast(e.message); }
      go.disabled = false;
    } }, "Clip it");
    const fileIn = h("input", { type: "file", accept: "video/*,.mkv,.mov,.mp4,.webm", hidden: true, onchange: () => {
      const f = fileIn.files[0]; if (!f) return;
      const q = new URLSearchParams({ filename: f.name, clips: count.value, min_seconds: 10, max_seconds: 30, captions: false, plain: true });
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/jobs/upload?" + q);
      if (auth.token) xhr.setRequestHeader("X-Access-Token", auth.token);
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) up.textContent = `Uploading ${Math.round(e.loaded / e.total * 100)}%`; };
      xhr.onload = () => { up.textContent = "Upload a file"; if (xhr.status < 300) { toast("Uploaded. Clipping it now."); pollNew(); } else toast("Upload failed"); };
      xhr.onerror = () => { up.textContent = "Upload a file"; toast("Upload failed"); };
      xhr.send(f);
    } });
    const up = h("button", { type: "button", class: "ghost sm", onclick: () => fileIn.click() }, "Upload a file");
    return h("div", { class: "rk-new" },
      h("span", { class: "field-label" }, "New clips for a ranking"),
      h("div", { class: "row" }, url, go),
      h("div", { class: "row" }, count, up, fileIn),
      h("p", { class: "hint" }, "Clipped without captions or titles, so the ranking's own text stays clean."),
      pendingJobs.length ? h("div", {}, pendingJobs.map((j) => jobProgress(j, { compact: true, onChange: pollNew }))) : null);
  }
  let pollTimer;
  async function pollNew() {
    clearTimeout(pollTimer);
    const o = await get("/api/overview").catch(() => null);
    if (!o) return;
    const before = pendingJobs.length;
    pendingJobs = o.working.filter((j) => j.options?.plain && !j.options?.ranking_auto);
    if (pendingJobs.length < before || (!pendingJobs.length && before)) {
      videos = (await get("/api/rankings/library")).videos;
    }
    if (state.leftTab === "clips") drawLeft();
    if (pendingJobs.length) pollTimer = setTimeout(pollNew, 2500);
  }

  function slider(label, key, min, max, step = 1, unit = "", after) {
    const val = h("b", {}, `${st[key]}${unit}`);
    const input = h("input", { type: "range", min, max, step, value: st[key] });
    input.oninput = () => { st[key] = Number(input.value); val.textContent = `${st[key]}${unit}`; changed({ timeline: false }); after && after(); };
    return h("label", { class: "field rk-slider" }, h("span", { class: "field-label" }, label, val), input);
  }
  function onOff(label, key, hint) {
    return h("div", { class: "rk-toggle" }, toggle(!!st[key], (v) => { st[key] = v; changed({ timeline: false, panels: true }); }, label),
      hint ? h("p", { class: "hint" }, hint) : null);
  }
  function color(label, key) {
    const input = h("input", { type: "color", value: st[key], class: "rk-color" });
    input.oninput = () => { st[key] = input.value.toUpperCase(); changed({ timeline: false }); };
    return h("label", { class: "rk-color-row" }, h("span", { class: "field-label" }, label), h("span", { class: "muted small" }, st[key]), input);
  }

  function rankingTab() {
    return h("div", { class: "stack" },
      h("div", { class: "field" }, h("span", { class: "field-label" }, "Order"),
        seg([["countdown", `#${n() || "N"} → #1`], ["countup", "#1 → last"], ["manual", "Keep ranks"]], state.order, (v) => { state.order = v; changed({ panels: true }); }),
        h("p", { class: "hint" }, state.order === "manual" ? "Ranks stay with their clips when you reorder." : "Ranks follow the play order. Countdown saves the best (#1) for last."),
        h("button", { type: "button", class: "ghost sm", onclick: () => {
          state.order = "manual";
          for (let i = state.segments.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [state.segments[i], state.segments[j]] = [state.segments[j], state.segments[i]]; }
          changed({ panels: true }); loadSeg(0, false);
        } }, "🔀 Shuffle order")),
      onOff("Rank badge", "badge_on", "The #N pill in the top right, changing with each clip."),
      st.badge_on ? color("Badge colour", "badge_color") : null,
      st.badge_on ? onOff("Gold badge for #1", "gold_first") : null,
      onOff("Credit each clip", "credit_on", "“Credit: creator · platform” at the top of each clip while it plays. Every clip's creator and link also go in the description."),
      onOff("Clip label", "label_on", "Each clip's name, big, while it plays. Edit names in the timeline."),
      st.label_on ? h("div", { class: "grid-2" }, slider("Size", "label_size", 30, 180, 1, "px"), slider("Height", "label_y", 5, 95, 1, "%")) : null,
      onOff("Countdown list", "list_on", "Every number on screen from the start; names fill in as their clips play."),
      st.list_on ? h("div", { class: "grid-2" }, slider("Size", "list_size", 24, 110, 1, "px"), slider("Height", "list_y", 5, 90, 1, "%")) : null);
  }

  function autoTab() {
    const url = h("input", { class: "input", type: "url", placeholder: "https://youtube.com/watch?v=…" });
    const count = h("select", { class: "input" }, [3, 5, 7, 10].map((x) => h("option", { value: x, selected: x === 5 }, `Top ${x}`)));
    const hook = h("input", { class: "input", placeholder: `Hook title (default: ${saved.style.hook})` });
    const chosen = new Set();
    let auto = false;
    const go = h("button", { type: "button", class: "primary", onclick: async () => {
      if (!url.value.trim()) return toast("Paste a link first");
      go.disabled = true;
      try {
        await post("/api/rankings/auto", { url: url.value.trim(), count: +count.value, hook: hook.value.trim() || null,
          account_ids: [...chosen], auto_post: auto && chosen.size > 0 });
        toast("Started. Follow it on Home; the ranking video lands in Review."); url.value = "";
      } catch (e) { toast(e.message); }
      go.disabled = false;
    } }, "Make it automatically");
    return h("div", { class: "stack" },
      h("p", { class: "muted small" }, "Paste a link: ZofaxClipping clips it, ranks the moments (best = #1, shown last), renders the video with your saved look, and sends it to Review."),
      url, h("div", { class: "grid-2" }, count, hook),
      accounts.length ? h("div", { class: "field" }, h("span", { class: "field-label" }, "Post to (optional)"),
        h("div", { class: "chips" }, accounts.map((a) => {
          const chip = h("button", { type: "button", class: "chip", onclick: () => { chosen.has(a.id) ? chosen.delete(a.id) : chosen.add(a.id); chip.classList.toggle("on"); } },
            h("span", {}, a.name), badge(a.platform));
          return chip;
        })), toggle(false, (v) => (auto = v), "Auto-post on the smart schedule (skip review)")) : null,
      go,
      h("div", { class: "rk-auto-note" }, h("b", {}, "Want this every day, hands-free?"),
        h("p", { class: "small muted" }, "The Autopilot picks topics, finds viral clips, renders and posts ranking videos for you."),
        h("a", { class: "button ghost sm", href: "#home" }, "Open Autopilot →")),
      h("p", { class: "hint" }, "Tip: set the look here first, then tap “Save look as default” so automatic rankings match."));
  }

  // ---------------------------------------------------------------- right panel
  const right = h("section", { class: "card rk-panel rk-right" });
  function drawRight() {
    const tabs = seg([["canvas", "Canvas & title"], ["captions", "Captions"]], state.rightTab, (v) => { state.rightTab = v; drawRight(); });
    right.replaceChildren(tabs, state.rightTab === "canvas" ? canvasTab() : captionsTab());
  }
  function canvasTab() {
    const hookIn = h("textarea", { class: "input rk-hook-in", rows: 2, placeholder: "Ranking funniest\ninstant regret moments", maxlength: 160 }, state.hook || "");
    const chips = h("div", { class: "chips rk-words" });
    const drawChips = () => {
      const marks = new Set(st.hook_highlight || []);
      chips.replaceChildren(...hookText().split(/\s+/).filter(Boolean).map((w) => {
        const key = w === String(n() || 5) ? "{n}" : w;
        return h("button", { type: "button", class: "chip" + (marks.has(key) || marks.has(w) ? " on" : ""), onclick: () => {
          const m = new Set(st.hook_highlight || []);
          if (m.has(key) || m.has(w)) { m.delete(key); m.delete(w); } else m.add(key);
          st.hook_highlight = [...m]; changed({ timeline: false }); drawChips();
        } }, w);
      }));
    };
    hookIn.oninput = () => { state.hook = hookIn.value; changed({ timeline: false }); drawChips(); };
    drawChips();
    return h("div", { class: "stack" },
      h("div", { class: "field" }, h("span", { class: "field-label" }, "Clip fit"),
        seg([["framed", "Under title"], ["fill", "Fill"], ["fit", "Fit"]], st.fit, (v) => { st.fit = v; changed({ timeline: false, panels: true }); }),
        h("p", { class: "hint" }, st.fit === "framed" ? "The clip sits just under the title with space above and below: the layout big ranking channels use."
          : "Fill crops wide footage to 9:16. Fit shows all of it on the background colour.")),
      st.fit === "framed" ? h("div", { class: "grid-2" }, slider("Clip top", "frame_top", 0, 45, 1, "%"), slider("Clip height", "frame_h", 35, 100, 1, "%")) : null,
      color("Background", "bg"),
      onOff("Hook title", "hook_on", "Text held at the top. Put it on two lines (press Enter) and colour the key words: it reads faster. {n} = number of clips."),
      st.hook_on ? h("div", { class: "stack" },
        hookIn,
        h("span", { class: "field-label" }, "Tap a word to highlight it"), chips,
        h("div", { class: "field" }, h("span", { class: "field-label" }, "Font"),
          seg(lib.fonts.map((f) => [f, FONT_SHORT[f] || f]), st.font, (v) => { st.font = v; changed({ timeline: false }); })),
        h("div", { class: "grid-2" }, slider("Size", "hook_size", 30, 160, 1, "px"), slider("Height", "hook_y", 2, 90, 1, "%")),
        h("div", { class: "grid-2" }, slider("Hold", "hook_hold", 0, 20, 1, "s"), slider("Outline", "outline", 0, 20, 1)),
        h("p", { class: "hint" }, "Hold 0 = on screen for the whole video."),
        color("Text", "text_color"), color("Highlight", "hl_color")) : null);
  }
  function captionsTab() {
    const style = h("select", { class: "input" }, Object.entries(lib.caption_styles).map(([v, l]) => h("option", { value: v, selected: v === st.caption_style }, l)));
    style.onchange = () => { st.caption_style = style.value; changed({ timeline: false }); };
    const burned = state.segments.filter((s) => s.captioned).length;
    return h("div", { class: "stack" },
      onOff("Animated captions", "captions_on", "Word-by-word captions from each clip's speech."),
      st.captions_on ? h("div", { class: "stack" }, h("label", { class: "field" }, h("span", { class: "field-label" }, "Style"), style),
        h("div", { class: "grid-2" }, slider("Size", "caption_size", 36, 130, 1, "px"), slider("Height", "caption_y", 40, 95, 1, "%"))) : null,
      burned ? h("p", { class: "hint warn-text" }, `${burned} clip${burned > 1 ? "s" : ""} already ha${burned > 1 ? "ve" : "s"} captions burned in, so they keep their own. Clip videos from this studio to get clean clips.`) : null);
  }

  // ---------------------------------------------------------------- timeline
  const timeline = h("section", { class: "card rk-timeline" });
  let dragFrom = null;
  function drawTimeline() {
    const head = h("div", { class: "rk-tl-head" }, h("b", {}, "Timeline"), h("span", { class: "muted small" }, n() ? "Drag to reorder · tap to preview" : ""),
      n() ? h("button", { type: "button", class: "ghost sm danger-text", onclick: () => { state.segments = []; state.sel = 0; changed({ panels: true }); loadSeg(-1); } }, "Clear") : null);
    if (!n()) { timeline.replaceChildren(head, h("p", { class: "muted small" }, "Empty. Add clips from the Clips tab, or use Auto-fill on a video.")); return; }
    const T = total();
    const cards = state.segments.map((s, i) => {
      const label = h("input", { class: "input rk-label-in", value: s.label || "", placeholder: "Label", maxlength: 120 });
      label.oninput = () => { s.label = label.value; persist(); paintOverlay(); };
      const tin = h("input", { class: "input rk-trim", type: "number", min: 0, max: s.duration, step: 0.1, value: (s.start || 0).toFixed(1), title: "Start (s)" });
      const tout = h("input", { class: "input rk-trim", type: "number", min: 0, max: s.duration, step: 0.1, value: (s.end ?? s.duration).toFixed(1), title: "End (s)" });
      const fix = () => {
        let a = Math.max(0, Math.min(Number(tin.value) || 0, s.duration - 1));
        let b = Math.max(a + 1, Math.min(Number(tout.value) || s.duration, s.duration));
        s.start = +a.toFixed(1); s.end = +b.toFixed(1); tin.value = s.start.toFixed(1); tout.value = s.end.toFixed(1);
        changed({ timeline: false }); dEl.textContent = dur(segDur(s));
        if (state.sel === i) loadSeg(i, false);
      };
      tin.onchange = fix; tout.onchange = fix;
      const dEl = h("span", { class: "muted small" }, dur(segDur(s)));
      const move = (d) => { const j = i + d; if (j < 0 || j >= n()) return; [state.segments[i], state.segments[j]] = [state.segments[j], state.segments[i]]; state.sel = j; changed(); loadSeg(j, false); };
      const card = h("div", { class: "rk-card" + (i === state.sel ? " sel" : ""), draggable: "true", style: { flexGrow: String(Math.max(1, segDur(s) / Math.max(T, 1) * n())) },
        ondragstart: (e) => { dragFrom = i; e.dataTransfer.effectAllowed = "move"; card.classList.add("dragging"); },
        ondragend: () => card.classList.remove("dragging"),
        ondragover: (e) => { e.preventDefault(); card.classList.add("over"); },
        ondragleave: () => card.classList.remove("over"),
        ondrop: (e) => { e.preventDefault(); card.classList.remove("over"); if (dragFrom == null || dragFrom === i) return;
          const [m] = state.segments.splice(dragFrom, 1); state.segments.splice(i, 0, m); dragFrom = null; state.sel = i; changed(); loadSeg(i, false); },
        onclick: (e) => { if (e.target.closest("input,button")) return; loadSeg(i, false); } },
        h("div", { class: "rk-card-top" }, h("img", { src: withToken(s.thumb), alt: "" }), h("span", { class: "rk-rank" }, `#${s.rank}`)),
        label,
        h("div", { class: "rk-card-row" }, tin, h("span", { class: "muted small" }, "→"), tout, dEl),
        h("div", { class: "rk-card-row" },
          h("button", { type: "button", class: "icon-btn", "aria-label": "Move left", onclick: () => move(-1) }, "◀"),
          h("button", { type: "button", class: "icon-btn", "aria-label": "Move right", onclick: () => move(1) }, "▶"),
          h("span", { class: "grow" }),
          h("button", { type: "button", class: "icon-btn danger-text", "aria-label": "Remove", onclick: () => {
            state.segments.splice(i, 1); state.sel = Math.min(state.sel, n() - 1); changed({ panels: true }); loadSeg(Math.max(0, state.sel), false);
          } }, "✕")));
      return card;
    });
    timeline.replaceChildren(head, h("div", { class: "rk-cards" }, cards));
  }

  // ---------------------------------------------------------------- render
  function openRender() {
    if (!n()) return toast("Add some clips first");
    const chosen = new Set(); let auto = false;
    const go = h("button", { type: "button", class: "primary" }, "Render video");
    const box = h("div", { class: "stack" });
    go.onclick = async () => {
      go.disabled = true;
      try {
        const job = await post("/api/rankings", { hook: state.hook, style: st, account_ids: [...chosen], auto_post: auto && chosen.size > 0,
          replaces_clip: editing?.clip_id || null,
          segments: state.segments.map((s) => ({ job_id: s.job_id, idx: s.idx, label: s.label, start: s.start, end: s.end, rank: s.rank })) });
        follow(job, box);
      } catch (e) { toast(e.message); go.disabled = false; }
    };
    box.append(
      h("h2", {}, "Render ranking video"),
      h("p", { class: "muted" }, `${n()} clips · ${dur(total())} · “${hookText().replace("\n", " ")}”. Renders on your PC, then lands in Review.`),
      accounts.length && !editing ? h("div", { class: "field" }, h("span", { class: "field-label" }, "Post to (optional)"),
        h("div", { class: "chips" }, accounts.map((a) => {
          const chip = h("button", { type: "button", class: "chip", onclick: () => { chosen.has(a.id) ? chosen.delete(a.id) : chosen.add(a.id); chip.classList.toggle("on"); } },
            h("span", {}, a.name), badge(a.platform));
          return chip;
        })), toggle(false, (v) => (auto = v), "Post automatically on the smart schedule (skip review)")) : null,
      h("div", { class: "row end" }, h("button", { type: "button", class: "ghost", onclick: closeModal }, "Cancel"), go));
    modal(box);
  }
  function follow(job, box) {
    const area = h("div", {});
    box.replaceChildren(h("h2", {}, "Rendering…"), area,
      h("p", { class: "hint" }, "You can close this; it keeps going and shows on Home."),
      h("div", { class: "row end" }, h("button", { type: "button", class: "ghost", onclick: closeModal }, "Close")));
    const tick = async () => {
      if (!box.isConnected) return;
      const j = await get(`/api/jobs/${job.id}`).catch(() => null);
      if (!j) return;
      if (j.status === "done") {
        const c = j.clips[0];
        box.replaceChildren(h("h2", {}, "Ranking ready"),
          h("video", { class: "rk-result", src: withToken(c.video), poster: withToken(c.thumb), controls: true, playsinline: true }),
          h("p", { class: "muted small" }, "It's in Review: post it now or schedule it."),
          h("div", { class: "row end" }, h("a", { class: "button ghost", href: withToken(c.video + "?download=1"), download: "" }, "Save"),
            h("a", { class: "button primary", href: "#queue", onclick: closeModal }, "Open Review →")));
        return;
      }
      if (j.status === "error") { area.replaceChildren(h("p", { class: "error" }, j.error || "Render failed")); return; }
      area.replaceChildren(jobProgress(j, { compact: true, onChange: tick }));
      setTimeout(tick, 1500);
    };
    tick();
  }

  // ---------------------------------------------------------------- layout
  const preview = h("section", { class: "card rk-center" }, stage,
    h("div", { class: "rk-transport" }, prevBtn, playBtn, nextBtn, timeEl));
  root.replaceChildren(h("div", { class: "rk-studio" }, header, left, preview, right, timeline));
  assignRanks(); summary(); drawLeft(); drawRight(); drawTimeline(); paintOverlay();
  if (n()) loadSeg(0, false);
  pollNew();
  return () => { clearTimeout(pollTimer); video.pause(); };
}
