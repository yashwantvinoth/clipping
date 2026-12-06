import { get, post, withToken } from "../api.js";
import { refreshBadges } from "../app.js";
import { clippingSummary, failedJob, jobProgress, pauseAllButton } from "../progress.js";
import { ago, badge, h, num, toast, when } from "../ui.js";

export async function render(root) {
  let timer;
  async function draw() {
    const [o, accounts, sources, settings, platforms, mon] = await Promise.all([
      get("/api/overview"), get("/api/accounts"), get("/api/sources"), get("/api/settings"), get("/api/platforms"), get("/api/monetization"),
    ]);
    const steps = [
      { done: !!settings.access_token, label: "Set a password", text: "Required before your iPhone can connect.", href: "#settings" },
      { done: (settings.public_url || "").startsWith("https://"), label: "Set up phone access", text: "Gives ZofaxClipping a secure web address your iPhone can reach.", href: "#settings?section=access" },
      { done: Object.values(platforms).some((p) => p.configured), label: "Add a developer app", text: "Free keys from Google, TikTok or Meta so ZofaxClipping can post for you.", href: "#accounts" },
      { done: accounts.length > 0, label: "Link an account", text: "Connect the YouTube, TikTok or Instagram account to post to.", href: "#accounts" },
      { done: sources.length > 0, label: "Pick a channel or streamer", text: "ZofaxClipping clips their new uploads automatically.", href: "#sources" },
    ];
    const left = steps.filter((s) => !s.done).length;

    const kids = [];
    if (!o.automation_enabled) {
      kids.push(h("div", { class: "banner warn" }, h("div", {}, h("b", {}, "Automation is paused. "),
        "ZofaxClipping isn't checking channels or posting."),
        h("button", { class: "primary-sm", onclick: async () => { await post("/api/automation", { enabled: true }); toast("Resumed"); refreshBadges(); draw(); } }, "Resume")));
    }
    if (o.accounts_need_attention) {
      kids.push(h("a", { class: "banner danger", href: "#accounts" }, h("div", {}, h("b", {}, `${o.accounts_need_attention} account${o.accounts_need_attention > 1 ? "s need" : " needs"} re-linking. `), "Posts to it will fail until you do."), h("span", {}, "Fix →")));
    }
    if (o.working.length || o.clipping_paused) {
      const redraw = () => draw().catch(() => {});
      const shown = o.working.slice(0, 6);
      kids.push(h("section", { class: "card", id: "clipping-now" },
        h("div", { class: "card-head" },
          h("div", {}, h("h2", {}, "Clipping now"), h("div", { class: "muted small" }, o.clipping_paused ? "All clipping is paused" : clippingSummary(o.working))),
          pauseAllButton(o.clipping_paused, redraw)),
        o.clipping_paused ? h("p", { class: "muted small" }, "Videos stop at the next safe point and keep what's done (download, transcript, finished clips). "
          + "Resume to continue from there. Channels are still checked; new videos wait in line.") : null,
        shown.length ? h("div", {}, shown.map((j) => jobProgress(j, { onChange: redraw, compact: true }))) : h("p", { class: "muted" }, "Nothing waiting."),
        o.working.length > shown.length ? h("p", { class: "muted small" }, `+ ${o.working.length - shown.length} more waiting`) : null));
    }

    if ((o.failed || []).length) {
      kids.push(h("section", { class: "card" },
        h("div", { class: "card-head" }, h("h2", {}, "Didn't finish"), h("span", { class: "muted small" }, "Last 3 days")),
        h("div", {}, o.failed.map((j) => failedJob(j, () => draw().catch(() => {}))))));
    }
    if (left) {
      kids.push(h("section", { class: "card" },
        h("div", { class: "card-head" }, h("h2", {}, "Get set up"), h("span", { class: "muted" }, `${steps.length - left} of ${steps.length} done`)),
        h("div", { class: "progress" }, h("div", { class: "progress-fill", style: { width: `${(steps.length - left) / steps.length * 100}%` } })),
        h("ol", { class: "checklist" }, steps.map((s) => h("li", { class: s.done ? "done" : "" },
          h("a", { href: s.href }, h("span", { class: "check" }, s.done ? "✓" : ""),
            h("span", { class: "check-body" }, h("b", {}, s.label), !s.done && h("small", {}, s.text)), !s.done && h("span", { class: "chev" }, "›")))))));
    }

    kids.push(h("div", { class: "tiles" },
      tile("To review", num(o.pending_clips), "#queue", o.pending_clips ? "accent" : ""),
      tile("Scheduled", num(o.scheduled_posts), "#queue?tab=scheduled"),
      tile("Posted (7 days)", num(o.posted_week), "#queue?tab=posted"),
      tile("Total views", num(o.total_views), "#stats")));

    if (mon.accounts.length) {
      const best = mon.accounts.map((a) => {
        const next = a.programs.find((p) => !p.eligible) || a.programs[a.programs.length - 1];
        return next ? { a, p: next } : null;
      }).filter(Boolean).sort((x, y) => y.p.progress - x.p.progress).slice(0, 3);
      kids.push(h("a", { class: "card money-mini", href: "#money" },
        h("div", { class: "card-head" }, h("h2", {}, "Monetization"), h("span", { class: "link" }, "Details ›")),
        best.map(({ a, p }) => h("div", { class: "work" },
          h("div", { class: "work-top" }, h("span", { class: "ellipsis" }, badge(a.platform), " ", a.name, h("span", { class: "muted" }, " · " + p.name.replace(/^.*?: /, ""))),
            h("b", { class: "nowrap" }, p.eligible ? "✓ Eligible" : `${Math.round(p.progress * 100)}%`)),
          h("div", { class: "progress" }, h("div", { class: "progress-fill", style: { width: `${Math.max(2, p.progress * 100)}%` } }))))));
    }

    kids.push(h("div", { class: "two-col" },
      h("section", { class: "card" },
        h("div", { class: "card-head" }, h("h2", {}, "Up next"), h("a", { href: "#queue?tab=scheduled", class: "link" }, "All")),
        o.upcoming.length ? h("ul", { class: "list" }, o.upcoming.map((p) => h("li", { class: "list-row" },
          p.thumb_url ? h("img", { class: "thumb-sm", src: withToken(p.thumb_url), alt: "" }) : h("span", { class: "thumb-sm" }),
          h("div", { class: "grow" }, h("div", { class: "ellipsis" }, p.title), h("div", { class: "muted small" }, badge(p.platform), " ", p.account_name)),
          h("span", { class: "small nowrap" }, p.status === "scheduled" ? when(p.scheduled_at) : "Posting…"))))
          : h("p", { class: "muted" }, "Nothing scheduled. Approve clips in Review to fill your schedule.")),
      h("section", { class: "card" },
        h("div", { class: "card-head" }, h("h2", {}, "Recent activity"), h("a", { href: "#history", class: "link" }, "All")),
        o.activity.length ? h("ul", { class: "list" }, o.activity.map((a) => h("li", { class: `log log-${a.level}` },
          h("span", { class: "dot" }), h("div", { class: "grow" }, h("div", {}, a.message), h("div", { class: "muted small" }, ago(a.at))))))
          : h("p", { class: "muted" }, "Nothing yet."))));

    kids.push(h("a", { class: "card quick", href: "#clip" }, h("div", {}, h("h2", {}, "Clip a single video"), h("p", { class: "muted" }, "Paste any link to clip it once.")), h("span", { class: "chev" }, "›")));
    root.replaceChildren(...kids);
    refreshBadges();
  }
  function tile(label, value, href, cls = "") {
    return h("a", { class: `tile ${cls}`, href }, h("span", { class: "tile-value" }, value), h("span", { class: "tile-label" }, label));
  }
  await draw();
  // Refresh faster while something is being clipped.
  let ticks = 0;
  timer = setInterval(() => {
    ticks++;
    const busy = !!document.getElementById("clipping-now");
    if (busy || ticks % 3 === 0) draw().catch(() => {});
  }, 3000);
  return () => clearInterval(timer);
}

