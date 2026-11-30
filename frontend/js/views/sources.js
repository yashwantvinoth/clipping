import { del, get, patch, post } from "../api.js";
import { ago, avatar, badge, closeModal, confirmBox, empty, field, h, modal, num, seg, toast, toggle } from "../ui.js";

const LENGTHS = [["15-30", "15–30s"], ["20-60", "20–60s"], ["45-90", "45–90s"], ["61-120", "1–2 min"]];
const STATUS = { processing: "Clipping now", done: "Clipped", skipped: "Skipped", error: "Failed", waiting_live: "Waiting for stream to end", new: "Queued" };

export async function render(root) {
  let accounts = [];
  async function draw() {
    const [list, accts] = await Promise.all([get("/api/sources"), get("/api/accounts")]);
    accounts = accts;
    const add = h("button", { class: "primary-sm", onclick: () => editor() }, "+ Add channel or streamer");
    if (!list.length) {
      root.replaceChildren(empty("No channels yet",
        "Add a YouTube channel or a Twitch streamer. When they upload a video or finish a stream, ZofaxClipping clips it automatically.", add));
      return;
    }
    root.replaceChildren(h("div", { class: "row between" }, h("p", { class: "muted small" }, `Watching ${list.filter((s) => s.enabled).length} of ${list.length}`), add),
      h("div", { class: "source-grid" }, list.map(card)));
  }

  function card(s) {
    const o = s.options || {};
    const targets = accounts.filter((a) => (s.account_ids || []).includes(a.id));
    const lv = s.last_video;
    return h("article", { class: "card source" + (s.enabled ? "" : " disabled") },
      h("div", { class: "source-head" }, avatar(s.avatar, s.name),
        h("div", { class: "grow" }, h("b", { class: "ellipsis" }, s.name), h("div", { class: "small muted" }, badge(s.platform), " · checked ", ago(s.last_checked))),
        toggle(!!s.enabled, async (on) => { await patch(`/api/sources/${s.id}`, { enabled: on }); toast(on ? "Watching again" : "Paused"); draw(); })),
      h("div", { class: "source-stats" },
        stat(num(s.videos_total), "videos"), stat(num(s.clips_total), "clips"), stat(num(s.views_total), "views")),
      h("div", { class: "small" },
        h("div", {}, h("span", { class: "muted" }, "Clips: "), `${o.clips || 3} per video · ${o.min_seconds || 20}–${o.max_seconds || 60}s${o.captions === false ? " · no captions" : ""}`),
        h("div", {}, h("span", { class: "muted" }, "Posts to: "), targets.length ? targets.map((a) => a.name).join(", ") : "nothing yet (review only)"),
        h("div", {}, h("span", { class: "muted" }, "Mode: "), s.auto_approve ? "Auto-post (no review)" : "Review before posting"),
        o.campaign_rate ? h("div", {}, h("span", { class: "muted" }, "Campaign: "), `$${o.campaign_rate} per 1,000 views`) : null),
      lv ? h("div", { class: "small last-video" }, h("span", { class: "muted" }, "Latest: "), `“${lv.title || "video"}”: ${STATUS[lv.status] || lv.status}`, lv.note && lv.status !== "done" ? h("span", { class: "muted" }, ` (${lv.note})`) : null) : null,
      s.last_error ? h("div", { class: "small error" }, s.last_error) : null,
      h("div", { class: "row" },
        h("button", { class: "ghost sm", onclick: async () => { await post(`/api/sources/${s.id}/check`); toast("Checking for new videos…"); setTimeout(draw, 4000); } }, "Check now"),
        h("button", { class: "ghost sm", onclick: () => editor(s) }, "Edit"),
        h("button", { class: "ghost sm", onclick: () => history_(s) }, "History"),
        h("button", { class: "ghost sm danger-text", onclick: async () => { if (await confirmBox(`Stop watching ${s.name}? Clips already made are kept.`, "Remove", true)) { await del(`/api/sources/${s.id}`); draw(); } } }, "Remove")));
  }
  const stat = (v, l) => h("div", {}, h("b", {}, v), h("span", { class: "muted small" }, l));

  async function history_(s) {
    const vids = await get(`/api/sources/${s.id}/videos`);
    modal(h("div", { class: "stack" }, h("h2", {}, s.name),
      vids.length ? h("ul", { class: "list" }, vids.map((v) => h("li", { class: "list-row" },
        h("div", { class: "grow" }, h("div", { class: "ellipsis" }, v.title || v.url), h("div", { class: "muted small" }, `${STATUS[v.status] || v.status} · ${ago(v.updated)}${v.note && v.status !== "done" ? " · " + v.note : ""}`)))))
        : h("p", { class: "muted" }, "No new videos since you added this channel. Older videos are skipped on purpose."),
      h("button", { class: "ghost", onclick: closeModal }, "Close")));
  }

  function editor(s) {
    const o = s ? { ...s.options } : { clips: 3, min_seconds: 20, max_seconds: 60, captions: true, hashtags: null, clip_latest: false };
    const chosen = new Set(s ? s.account_ids : accounts.map((a) => a.id));
    let auto = s ? !!s.auto_approve : false;
    const url = h("input", { class: "input", placeholder: "youtube.com/@channel, @handle, or twitch.tv/name", required: true });
    let len = `${o.min_seconds}-${o.max_seconds}`;
    if (!LENGTHS.some((l) => l[0] === len)) len = "20-60";
    const count = h("input", { type: "range", min: 1, max: 10, value: o.clips });
    const countVal = h("b", {}, String(o.clips));
    count.oninput = () => (countVal.textContent = count.value);
    const tags = h("input", { class: "input", value: o.hashtags ?? "", placeholder: "Leave empty to use your default hashtags" });
    const rate = h("input", { class: "input", type: "number", min: 0, step: "0.01", value: o.campaign_rate ?? "", placeholder: "e.g. 1.50 (leave empty if not paid)" });
    let captions = o.captions !== false, latest = false;
    const capStyle = h("select", { class: "input" }, [["", "Default (from Settings)"], ["yellow", "Bold yellow"], ["brand", "Neon orange"],
      ["green", "Green pop"], ["clean", "Clean white"], ["boxed", "Boxed"]].map(([v, l]) => h("option", { value: v, selected: (o.caption_style || "") === v }, l)));
    const titleCard = h("select", { class: "input" }, [["", "Default (from Settings)"], ["on", "On"], ["off", "Off"]]
      .map(([v, l]) => h("option", { value: v, selected: (o.title_card === true ? "on" : o.title_card === false ? "off" : "") === v }, l)));
    const err = h("p", { class: "error", hidden: true });
    const save = h("button", { class: "primary", type: "submit" }, s ? "Save" : "Start watching");
    const form = h("form", { class: "stack", onsubmit: async (e) => {
      e.preventDefault(); err.hidden = true; save.disabled = true; save.textContent = s ? "Saving…" : "Finding channel…";
      const [mn, mx] = len.split("-").map(Number);
      const options = { clips: +count.value, min_seconds: mn, max_seconds: mx, captions, hashtags: tags.value.trim() || null, clip_latest: latest,
        campaign_rate: rate.value === "" ? null : Number(rate.value),
        caption_style: capStyle.value || null, title_card: titleCard.value === "" ? null : titleCard.value === "on" };
      try {
        if (s) await patch(`/api/sources/${s.id}`, { options, account_ids: [...chosen], auto_approve: auto });
        else await post("/api/sources", { url: url.value, options, account_ids: [...chosen], auto_approve: auto });
        closeModal(); toast(s ? "Saved" : "Now watching"); draw();
      } catch (ex) { err.textContent = ex.message; err.hidden = false; }
      save.disabled = false; save.textContent = s ? "Save" : "Start watching";
    } },
    h("h2", {}, s ? `Edit ${s.name}` : "Add channel or streamer"),
    !s && field("Channel or streamer", url, "YouTube channels and Twitch streamers are supported. Finished streams get clipped too."),
    field("Clip length", seg(LENGTHS, len, (v) => (len = v))),
    h("label", { class: "field" }, h("span", { class: "field-label" }, "Clips per video ", countVal), count),
    toggle(captions, (v) => (captions = v), "Animated captions"),
    h("div", { class: "grid-2" }, field("Caption style", capStyle), field("Hook title at the start", titleCard)),
    field("Hashtags", tags),
    field("Paid campaign: pay per 1,000 views", rate, "If you clip this creator for a campaign (e.g. on Whop), enter the rate to track earnings on the Monetization page."),
    h("p", { class: "hint" }, "TikTok's Creator Rewards only pays for videos over 1 minute. Pick “1–2 min” for channels you post to TikTok."),
    h("div", { class: "field" }, h("span", { class: "field-label" }, "Post clips to"),
      accounts.length ? h("div", { class: "chips" }, accounts.map((a) => {
        const chip = h("button", { type: "button", class: "chip" + (chosen.has(a.id) ? " on" : ""),
          onclick: () => { chosen.has(a.id) ? chosen.delete(a.id) : chosen.add(a.id); chip.classList.toggle("on"); } },
        avatar(a.avatar, a.name), h("span", {}, a.name), badge(a.platform));
        return chip;
      })) : h("p", { class: "muted small" }, "No accounts linked yet. Clips will wait in Review.")),
    h("div", { class: "field" }, toggle(auto, (v) => (auto = v), "Post automatically, without review"),
      h("span", { class: "hint" }, "Off (recommended): every clip waits in Review for your OK. On: clips are scheduled straight away.")),
    !s && h("div", { class: "field" }, toggle(false, (v) => (latest = v), "Also clip their latest video now"),
      h("span", { class: "hint" }, "Otherwise only videos uploaded from now on are clipped.")),
    err,
    h("div", { class: "row end" }, h("button", { type: "button", class: "ghost", onclick: closeModal }, "Cancel"), save));
    modal(form);
    if (!s) setTimeout(() => url.focus(), 50);
  }

  await draw();
  const t = setInterval(() => draw().catch(() => {}), 20000);
  return () => clearInterval(t);
}
