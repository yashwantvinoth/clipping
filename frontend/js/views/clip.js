import { del, get, post, withToken } from "../api.js";
import { badge, confirmBox, dur, h, seg, toast, toggle } from "../ui.js";

const LENGTHS = [["15-30", "15–30s"], ["20-60", "20–60s"], ["45-90", "45–90s"]];

export async function render(root, params) {
  let len = "20-60", captions = true, autoPost = false;
  const accounts = await get("/api/accounts");
  const chosen = new Set();
  const url = h("input", { class: "input", type: "url", inputmode: "url", placeholder: "https://youtube.com/watch?v=…", required: true, value: params.get("url") || "" });
  const count = h("input", { type: "range", min: 1, max: 10, value: 5 });
  const countVal = h("b", {}, "5");
  count.oninput = () => (countVal.textContent = count.value);
  const err = h("p", { class: "error", hidden: true });
  const go = h("button", { class: "primary", type: "submit" }, "Make clips");
  const jobsEl = h("div", { class: "stack" });

  const form = h("form", { class: "card stack", autocomplete: "off", onsubmit: async (e) => {
    e.preventDefault(); err.hidden = true; go.disabled = true; go.textContent = "Starting…";
    const [mn, mx] = len.split("-").map(Number);
    try {
      await post("/api/jobs", { url: url.value.trim(), clips: +count.value, min_seconds: mn, max_seconds: mx, captions,
        account_ids: [...chosen], auto_post: autoPost && chosen.size > 0 });
      url.value = ""; load();
    } catch (ex) { err.textContent = ex.message; err.hidden = false; }
    go.disabled = false; go.textContent = "Make clips";
  } },
  h("p", { class: "muted" }, "Paste a YouTube link (most video sites work). Clips go to Review, where you can post them or just download them."),
  h("div", { class: "row" }, url, h("button", { type: "button", class: "ghost", onclick: async () => {
    try { const t = await navigator.clipboard.readText(); const m = t.match(/https?:\/\/\S+/); url.value = m ? m[0] : t.trim(); }
    catch { url.focus(); toast("Long-press the box and tap Paste"); }
  } }, "Paste")),
  h("div", { class: "field" }, h("span", { class: "field-label" }, "Clip length"), seg(LENGTHS, len, (v) => (len = v))),
  h("label", { class: "field" }, h("span", { class: "field-label" }, "Number of clips ", countVal), count),
  toggle(true, (v) => (captions = v), "Animated captions"),
  accounts.length ? h("div", { class: "field" }, h("span", { class: "field-label" }, "Post to (optional)"),
    h("div", { class: "chips" }, accounts.map((a) => {
      const chip = h("button", { type: "button", class: "chip", onclick: () => { chosen.has(a.id) ? chosen.delete(a.id) : chosen.add(a.id); chip.classList.toggle("on"); } },
        h("span", {}, a.name), badge(a.platform));
      return chip;
    })),
    toggle(false, (v) => (autoPost = v), "Auto-post on the smart schedule (skip review)")) : null,
  go, err);

  root.replaceChildren(form, jobsEl);

  async function load() {
    const jobs = (await get("/api/jobs?limit=20")).filter((j) => !(j.options || {}).source_id);
    jobsEl.replaceChildren(...jobs.map(jobCard));
    return jobs;
  }

  function jobCard(j) {
    const active = j.status !== "done" && j.status !== "error";
    return h("article", { class: "card" },
      h("div", { class: "row" }, j.thumbnail ? h("img", { class: "thumb-wide", src: j.thumbnail, alt: "", referrerpolicy: "no-referrer" }) : null,
        h("div", { class: "grow" }, h("b", { class: "ellipsis" }, j.title || j.url),
          h("div", { class: "muted small" }, j.status === "done" ? `${j.clips.length} clips ready · in Review` : j.status === "error" ? "Failed" : `${j.stage} ${Math.round(j.progress * 100)}%`)),
        h("button", { class: "icon-btn", "aria-label": "Delete", onclick: async () => {
          if (await confirmBox(active ? "Stop and delete this job?" : "Delete these clips? Clips already posted stay up.", "Delete", true)) { await del(`/api/jobs/${j.id}`); load(); }
        } }, "✕")),
      active ? h("div", { class: "progress" }, h("div", { class: "progress-fill", style: { width: `${Math.max(3, j.progress * 100)}%` } })) : null,
      j.error ? h("p", { class: "error" }, j.error) : null,
      j.cleaned ? h("p", { class: "muted small" }, "These clip videos were cleaned up to save space (thumbnails and stats are kept).") : null,
      j.clips.length && !j.cleaned ? h("div", { class: "mini-clips" }, j.clips.map((c) => clipTile(j, c))) : null,
      j.status === "done" && j.clips.length ? h("a", { class: "button ghost", href: "#queue" }, "Review & post →") : null);
  }

  function clipTile(j, c) {
    return h("div", { class: "mini-clip" },
      h("video", { src: withToken(c.video), poster: withToken(c.thumb), controls: true, playsinline: true, preload: "none" }),
      h("div", { class: "small ellipsis-2" }, c.title),
      h("div", { class: "row" },
        h("button", { class: "primary-sm grow", onclick: () => share(c) }, "Share"),
        h("a", { class: "button ghost sm", href: withToken(c.video + "?download=1"), download: "" }, "Save")),
      h("div", { class: "muted small" }, dur(c.duration)));
  }

  async function share(c) {
    try {
      toast("Preparing video…");
      const blob = await (await fetch(withToken(c.video))).blob();
      const file = new File([blob], `clip-${c.index}.mp4`, { type: "video/mp4" });
      if (navigator.canShare && navigator.canShare({ files: [file] })) { await navigator.share({ files: [file], title: c.title }); return; }
    } catch (e) { if (e && e.name === "AbortError") return; }
    const a = h("a", { href: withToken(c.video + "?download=1"), download: "" });
    document.body.append(a); a.click(); a.remove();
    toast("Sharing isn't supported here, so it's downloading instead");
  }

  let jobs = await load();
  const t = setInterval(async () => {
    if (jobs.some((j) => j.status !== "done" && j.status !== "error")) jobs = await load().catch(() => jobs);
  }, 2500);
  const kick = () => { jobs = [{ status: "queued" }]; };
  form.addEventListener("submit", kick);
  return () => clearInterval(t);
}
