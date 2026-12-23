import { del, get, post, withToken } from "../api.js";
import { refreshBadges } from "../app.js";
import { avatar, badge, confirmBox, dur, empty, h, num, seg, toast, when } from "../ui.js";

const TABS = [["pending", "To review"], ["scheduled", "Scheduled"], ["posted", "Posted"], ["failed", "Failed"], ["rejected", "Rejected"]];

export async function render(root, params) {
  let tab = params.get("tab") || "pending";
  const body = h("div");
  const accounts = await get("/api/accounts");
  root.replaceChildren(seg(TABS, tab, (t) => { tab = t; history.replaceState(null, "", "#queue?tab=" + t); load(); }), body);

  async function load() {
    body.replaceChildren(h("div", { class: "loading" }, "Loading…"));
    if (tab === "pending" || tab === "rejected") return loadClips(tab);
    return loadPosts(tab);
  }

  async function loadClips(status) {
    const { items, total } = await get(`/api/clips?status=${status}&limit=60`);
    if (!items.length) {
      body.replaceChildren(status === "pending"
        ? empty("All caught up", "Videos the Autopilot makes show up here for you to check before they're posted (when “Check videos before posting” is on).", h("a", { class: "button", href: "#home" }, "Open Autopilot"))
        : empty("Nothing rejected", null));
      return;
    }
    body.replaceChildren(
      h("p", { class: "muted small" }, `${total} clip${total === 1 ? "" : "s"}`),
      h("div", { class: "review-grid" }, items.map((c) => status === "pending" ? reviewCard(c) : rejectedCard(c))));
  }

  function reviewCard(c) {
    const chosen = new Set(c.account_ids && c.account_ids.length ? c.account_ids : []);
    const title = h("input", { class: "input", value: c.title || "", maxlength: 150, "aria-label": "Title" });
    const caption = h("textarea", { class: "input", rows: 3, "aria-label": "Caption" }, c.caption || "");
    const chips = h("div", { class: "chips" }, accounts.length
      ? accounts.map((a) => {
        const chip = h("button", { type: "button", class: "chip" + (chosen.has(a.id) ? " on" : ""), "aria-pressed": String(chosen.has(a.id)),
          onclick: () => { chosen.has(a.id) ? chosen.delete(a.id) : chosen.add(a.id); chip.classList.toggle("on"); chip.setAttribute("aria-pressed", String(chosen.has(a.id))); } },
        avatar(a.avatar, a.name), h("span", {}, a.name), badge(a.platform));
        return chip;
      })
      : h("a", { href: "#accounts", class: "link small" }, "Link an account to post clips →"));
    const card = h("article", { class: "card review" },
      h("video", { src: withToken(c.video), poster: withToken(c.thumb_url), controls: true, playsinline: true, preload: "none" }),
      h("div", { class: "review-body" },
        h("div", { class: "muted small" }, (c.source_name ? c.source_name + " · " : "") + (c.editable ? `${dur(c.duration)} · ranking video` : `${dur(c.duration)} · from “${c.video_title || "video"}”`)),
        h("label", { class: "field" }, h("span", { class: "field-label" }, "Title"), title),
        h("label", { class: "field" }, h("span", { class: "field-label" }, "Caption & hashtags"), caption),
        h("div", { class: "field" }, h("span", { class: "field-label" }, "Post to"), chips),
        c.editable ? h("a", { class: "button ghost sm edit-studio", href: `#rank?job=${c.job_id}` }, "✎ Edit in video editor") : null,
        h("div", { class: "row wrap" },
          h("button", { class: "primary-sm grow", onclick: () => approve(false) }, "Approve & schedule"),
          h("button", { class: "ghost", onclick: () => approve(true) }, "Post now"),
          h("button", { class: "ghost danger-text", onclick: reject }, "Reject")),
        h("details", { class: "small" }, h("summary", { class: "muted" }, c.editable ? "Clips in this video" : "Transcript"), h("p", { class: "muted pre" }, c.transcript || "(no speech)"))));

    async function approve(now) {
      if (!chosen.size) return toast("Pick at least one account");
      try {
        await post(`/api/clips/${c.id}/approve`, { account_ids: [...chosen], title: title.value, caption: caption.value, when: now ? Date.now() / 1000 : null });
        if (now) post("/api/automation/run");
        toast(now ? "Posting now" : "Scheduled");
        card.remove(); refreshBadges();
      } catch (e) { toast(e.message); }
    }
    async function reject() {
      await post(`/api/clips/${c.id}/reject`);
      card.remove(); refreshBadges(); toast("Rejected");
    }
    return card;
  }

  function rejectedCard(c) {
    const card = h("article", { class: "card review compact" },
      h("img", { class: "thumb-tall", src: withToken(c.thumb_url), alt: "" }),
      h("div", { class: "review-body" }, h("b", {}, c.title), h("div", { class: "muted small" }, c.source_name || ""),
        h("button", { class: "ghost", onclick: async () => { await post(`/api/clips/${c.id}/restore`); card.remove(); refreshBadges(); toast("Moved back to review"); } }, "Move back to review")));
    return card;
  }

  async function loadPosts(status) {
    const posts = await get(`/api/posts?status=${status === "scheduled" ? "upcoming" : status}`);
    if (!posts.length) {
      body.replaceChildren(empty({ scheduled: "Nothing scheduled", posted: "Nothing posted yet", failed: "No failed posts" }[status],
        status === "scheduled" ? "Approve clips and they'll be spread out over the day here." : null));
      return;
    }
    body.replaceChildren(h("ul", { class: "card list post-list" }, posts.map((p) => postRow(p, status))));
  }

  function postRow(p, status) {
    const row = h("li", { class: "list-row" },
      p.thumb_url ? h("img", { class: "thumb-sm", src: withToken(p.thumb_url), alt: "" }) : h("span", { class: "thumb-sm" }),
      h("div", { class: "grow" },
        h("div", { class: "ellipsis" }, p.title),
        h("div", { class: "muted small" }, badge(p.platform), " ", p.account_name, " · ",
          status === "scheduled" ? (p.status === "scheduled" ? when(p.scheduled_at) : p.status === "posting" ? "Uploading…" : "Processing on " + p.platform)
            : status === "posted" ? when(p.posted_at) : (p.error || "Failed")),
        p.privacy === "private" || p.privacy === "SELF_ONLY" ? h("div", { class: "small warn-text" }, "Posted as private. The platform hasn't approved your developer app yet.") : null,
        p.privacy === "draft" ? h("div", { class: "small muted" }, "In your TikTok drafts. Open TikTok to post it.") : null,
        p.privacy === "scheduled" ? h("div", { class: "small muted" }, "Uploaded early. YouTube makes it public at the time above.") : null),
      status === "posted" ? h("div", { class: "post-stats" }, h("b", {}, num(p.views)), h("span", { class: "muted small" }, "views")) : null,
      h("div", { class: "row" }, ...actions(p, status)));
    return row;

    function actions(p, status) {
      if (status === "scheduled" && p.status === "scheduled") return [
        h("button", { class: "ghost sm", onclick: async () => { await post(`/api/posts/${p.id}/now`); toast("Posting now"); setTimeout(load, 1500); } }, "Post now"),
        h("button", { class: "ghost sm danger-text", onclick: async () => { if (await confirmBox("Remove this from the schedule? The clip goes back to Review.", "Remove", true)) { await del(`/api/posts/${p.id}`); row.remove(); refreshBadges(); } } }, "Remove")];
      if (status === "posted") return [
        p.url ? h("a", { class: "button ghost sm", href: p.url, target: "_blank", rel: "noopener" }, "Open") : null,
        h("button", { class: "ghost sm danger-text", title: "Use this if you deleted the video on the platform", onclick: async () => {
          if (await confirmBox("Mark this as deleted? Use this if you deleted the video on the platform. It's removed from your Posted list and stats (the clip itself stays in ZofaxClipping).", "Mark as deleted", true)) {
            await post(`/api/posts/${p.id}/deleted`); row.remove(); toast("Marked as deleted");
          }
        } }, "Mark as deleted")].filter(Boolean);
      if (status === "failed") return [
        h("button", { class: "ghost sm", onclick: async () => { await post(`/api/posts/${p.id}/retry`); toast("Will retry now"); row.remove(); } }, "Retry"),
        h("button", { class: "ghost sm danger-text", onclick: async () => { await del(`/api/posts/${p.id}`); row.remove(); } }, "Dismiss")];
      return [];
    }
  }

  await load();
  const t = setInterval(() => { if (tab === "scheduled") load().catch(() => {}); }, 15000);
  return () => clearInterval(t);
}

