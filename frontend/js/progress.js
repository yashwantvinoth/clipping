// Live progress cards for clipping jobs: step tracker, progress bar, time left, pause / resume / stop.
import { del, post } from "./api.js";
import { confirmBox, h, toast } from "./ui.js";

const STEPS = [
  ["download", "Download"],
  ["transcribe", "Transcribe"],
  ["find", "Pick moments"],
  ["render", "Make clips"],
];
const RANK_STEPS = [["find", "Prepare clips"], ["render", "Render ranking"]];
const GATHER_STEPS = [["find", "Find viral clips"], ["download", "Download clips"]];
const ORDER = STEPS.map(([k]) => k);

export function secs(s) {
  s = Math.max(0, Math.round(s || 0));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}

export const isActive = (j) => j.status !== "done" && j.status !== "error";

// Which step the job is on (paused / queued jobs: the last step it reached).
function stepIndex(j, order = ORDER) {
  const i = order.indexOf(j.status);
  if (i >= 0) return i;
  const reached = Object.keys(j.stage_times || {}).map((k) => order.indexOf(k)).filter((x) => x >= 0);
  return reached.length ? Math.max(...reached) : -1;
}

function statusLine(j) {
  if (j.status === "paused") return j.paused ? "Paused. Continues from where it stopped when you resume." : "Paused with all clipping.";
  if (j.status === "queued") return j.queue_position > 1 ? `Waiting in line (#${j.queue_position})` : (j.stage || "Up next");
  if (j.paused) return "Pausing after this step…";
  return j.stage;
}

export function jobProgress(j, { onChange = () => {}, compact = false } = {}) {
  const isRank = j.options?.kind === "ranking";
  const isGather = j.options?.kind === "ap_gather";
  const steps_ = isRank ? RANK_STEPS : isGather ? GATHER_STEPS : STEPS;
  const at = stepIndex(j, steps_.map(([k]) => k));
  const paused = j.status === "paused";
  const queued = j.status === "queued";
  const pct = Math.round((j.progress || 0) * 100);
  const madeClips = (j.clips || []).length;

  const steps = h("ol", { class: "job-steps" + (compact ? " compact" : "") + (isRank || isGather ? " two" : "") }, steps_.map(([key, label], i) => {
    const state = i < at ? "done" : i === at ? (paused || queued ? "held" : "now") : "todo";
    let sub = "";
    if (key === "render" && j.clips_total && !isRank && !isGather) sub = `${madeClips}/${j.clips_total}`;
    if (key === "render" && isRank && j.options?.segments) sub = `${j.options.segments} clips`;
    return h("li", { class: `job-step ${state}` },
      h("span", { class: "job-step-dot" }, state === "done" ? "✓" : String(i + 1)),
      h("span", { class: "job-step-label" }, label, sub ? h("small", {}, " " + sub) : null));
  }));

  const meta = [];
  if (j.started && !queued) meta.push(`Started ${secs((j.now || Date.now() / 1000) - j.started)} ago`);
  if (j.eta_seconds != null && !paused) meta.push(`About ${secs(j.eta_seconds)} left`);
  if (j.picked_by === "ai") meta.push("Smart clips");

  const busy = (btn, fn) => async () => {
    btn.disabled = true;
    try { await fn(); onChange(); } catch (e) { toast(e.message); }
    btn.disabled = false;
  };
  const pauseBtn = h("button", { type: "button", class: "ghost sm" });
  if (paused || j.paused) {
    pauseBtn.textContent = "▶ Resume";
    pauseBtn.onclick = busy(pauseBtn, async () => { await post(`/api/jobs/${j.id}/resume`); toast("Resumed"); });
  } else {
    pauseBtn.textContent = "❚❚ Pause";
    pauseBtn.onclick = busy(pauseBtn, async () => { await post(`/api/jobs/${j.id}/pause`); toast("Pausing…"); });
  }
  const stopBtn = h("button", { type: "button", class: "ghost sm danger-text" }, "Stop");
  stopBtn.onclick = busy(stopBtn, async () => {
    if (!(await confirmBox(isGather || isRank ? "Stop making this video and delete what's been made so far?" : "Stop clipping this video and delete what's been made so far?", "Stop", true))) return;
    await del(`/api/jobs/${j.id}`); toast("Stopped");
  });

  return h("div", { class: `job-progress ${paused ? "is-paused" : queued ? "is-queued" : "is-running"}` },
    h("div", { class: "job-top" },
      j.thumbnail && !compact ? h("img", { class: "thumb-wide", src: j.thumbnail, alt: "", referrerpolicy: "no-referrer" }) : null,
      h("div", { class: "grow" },
        h("b", { class: "ellipsis" }, (isRank ? "🏆 Rendering: " : isGather ? "🔎 Clips for: " : j.options?.ranking_auto ? "🏆 Clips for: " : "") + (j.title || j.url)),
        h("div", { class: "muted small" }, (j.source_name ? j.source_name + " · " : "") + statusLine(j))),
      h("span", { class: "job-pct" }, `${pct}%`)),
    h("div", { class: "progress job-bar" }, h("div", { class: "progress-fill", style: { width: `${Math.max(2, pct)}%` } })),
    steps,
    h("div", { class: "job-foot" },
      h("span", { class: "muted small" }, meta.join(" · ")),
      h("div", { class: "row" }, pauseBtn, stopBtn)));
}

// Card row for a video that failed, with Retry / Dismiss.
export function failedJob(j, onChange = () => {}) {
  const retry = h("button", { type: "button", class: "primary-sm" }, "↻ Retry");
  retry.onclick = async () => {
    retry.disabled = true;
    try { await post(`/api/jobs/${j.id}/retry`); toast("Trying again. Finished parts are kept."); onChange(); }
    catch (e) { toast(e.message); retry.disabled = false; }
  };
  const dismiss = h("button", { type: "button", class: "ghost sm" }, "Dismiss");
  dismiss.onclick = async () => { await del(`/api/jobs/${j.id}`); onChange(); };
  return h("div", { class: "job-progress is-failed" },
    h("div", { class: "job-top" }, h("div", { class: "grow" },
      h("b", { class: "ellipsis" }, j.title || j.url),
      h("div", { class: "error small ellipsis-2" }, (j.source_name ? j.source_name + " · " : "") + (j.error || "Failed"))),
      h("div", { class: "row" }, retry, dismiss)));
}

// "Pause all / Resume all" control with a short summary of what's going on.
export function pauseAllButton(paused, onChange = () => {}) {
  const btn = h("button", { type: "button", class: paused ? "primary-sm" : "ghost sm" }, paused ? "▶ Resume all" : "❚❚ Pause all");
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      await post("/api/clipping/pause", { paused: !paused });
      toast(paused ? "Clipping resumed" : "Clipping paused. Videos continue from where they stopped when you resume.");
      onChange();
    } catch (e) { toast(e.message); }
    btn.disabled = false;
  };
  return btn;
}

export function clippingSummary(working) {
  const running = working.filter((j) => !["queued", "paused"].includes(j.status)).length;
  const queued = working.filter((j) => j.status === "queued").length;
  const paused = working.filter((j) => j.status === "paused").length;
  return [running && `${running} clipping`, queued && `${queued} waiting`, paused && `${paused} paused`].filter(Boolean).join(" · ");
}
