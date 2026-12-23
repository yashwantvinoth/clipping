// Autopilot: the control room for an automated ranking Shorts channel.
import { del, get, patch, post, put, withToken } from "../api.js";
import { refreshBadges } from "../app.js";
import { clippingSummary, failedJob, jobProgress, pauseAllButton } from "../progress.js";
import { avatar, badge, confirmBox, field, h, num, toast, toggle, when } from "../ui.js";

// A topic title as it appears on the video: two lines, key words in colour.
export function titleView(title, highlight = [], cls = "") {
  const marks = new Set(highlight.flatMap((p) => String(p).split(/\s+/)).map((w) => w.replace(/\W/g, "").toLowerCase()).filter(Boolean));
  return h("div", { class: "ap-title " + cls }, String(title || "").split("\n").map((line) =>
    h("div", {}, line.split(" ").flatMap((w, i) => [i ? " " : "", marks.has(w.replace(/\W/g, "").toLowerCase()) ? h("span", { class: "hl" }, w) : w]))));
}

export async function render(root, params) {
  let timer, editing = false;
  const open = {};  // which foldable sections are open, kept across refreshes
  const sharedLink = params.get("link");

  async function draw() {
    const [o, accounts] = await Promise.all([get("/api/autopilot"), get("/api/accounts")]);
    const c = o.config;
    const kids = [];

    // ---------------------------------------------------------------- hero
    const on = c.enabled;
    const st = !on ? "Off" : o.clipping_paused ? "Paused" : "Running";
    kids.push(h("section", { class: `card ap-hero ${on ? "is-on" : "is-off"}` },
      h("div", { class: "ap-hero-top" },
        h("div", { class: "grow" },
          h("div", { class: "ap-kicker" }, "Ranking channel autopilot"),
          h("div", { class: "ap-state", role: "status" }, h("span", { class: "ap-dot" }), st),
          h("p", { class: "muted small" }, on ? (o.status.message || "Starting…")
            : "Finds a viral topic, collects the best clips, ranks them, renders the video and posts it. All on your PC.")),
        h("div", { class: "ap-switch" }, toggle(on, async (v) => {
          try { await put("/api/autopilot", { enabled: v }); toast(v ? "Autopilot on. It starts the first video now." : "Autopilot off"); }
          catch (e) { toast(e.message); }
          refreshBadges(); draw();
        }, on ? "On" : "Off"))),
      h("div", { class: "ap-review" },
        toggle(c.review, async (v) => {
          await put("/api/autopilot", { review: v });
          toast(v ? "You'll check each video in Review before it's posted" : "Videos will post by themselves on the smart schedule");
          draw();
        }, "Check videos before posting"),
        h("span", { class: "hint" }, c.review ? "Each finished video waits in Review. Approve it, or edit it in the video editor first."
          : "Finished videos go straight onto the posting schedule.")),
      h("div", { class: "tiles ap-tiles" },
        tile("Made today", `${o.made_today}/${c.per_day}`),
        tile("To check", num(o.to_review), "#queue", o.to_review ? "accent" : ""),
        tile("Scheduled", num(o.upcoming.length), "#queue?tab=scheduled"),
        tile("Topics ready", num(o.queued.length)))));

    if (!o.setup.ready) {
      kids.push(h("a", { class: "banner warn", href: "#setup" },
        h("div", {}, h("b", {}, "Set up and warm up your channel first. "),
          `${o.setup.left} step${o.setup.left === 1 ? "" : "s"} left: niche, warm-up, branding and connecting it. Takes about 2 days for a new channel.`),
        h("span", {}, "Open guide →")));
    }
    if (!accounts.some((a) => a.platform === "youtube")) {
      kids.push(h("a", { class: "banner danger", href: "#accounts" }, h("div", {}, h("b", {}, "No YouTube channel connected. "),
        "The Autopilot needs one to post to."), h("span", {}, "Connect →")));
    }

    // ---------------------------------------------------------------- making now
    if (o.making.length || o.clipping_paused) {
      kids.push(h("section", { class: "card", id: "clipping-now" },
        h("div", { class: "card-head" },
          h("div", {}, h("h2", {}, "Making now"), h("div", { class: "muted small" }, o.clipping_paused ? "Paused" : clippingSummary(o.making))),
          pauseAllButton(o.clipping_paused, () => draw().catch(() => {}))),
        o.making.length ? o.making.map((j) => jobProgress(j, { onChange: () => draw().catch(() => {}), compact: true }))
          : h("p", { class: "muted small" }, "Paused. Resume to continue from where it stopped.")));
    }
    if (o.failed.length) {
      kids.push(h("section", { class: "card" },
        h("div", { class: "card-head" }, h("h2", {}, "Didn't finish"), h("span", { class: "muted small" }, "Last 3 days")),
        o.failed.map((j) => failedJob(j, () => draw().catch(() => {})))));
    }

    // ---------------------------------------------------------------- plan
    kids.push(planCard(o, accounts));

    // ---------------------------------------------------------------- topics
    kids.push(topicsCard(o));

    // ---------------------------------------------------------------- recent + upcoming
    kids.push(h("div", { class: "two-col" },
      h("section", { class: "card" },
        h("div", { class: "card-head" }, h("h2", {}, "Recently made"), h("a", { class: "link", href: "#perf" }, "Performance")),
        o.recent.length ? h("ul", { class: "list" }, o.recent.map(recentRow)) : h("p", { class: "muted" }, "Nothing yet.")),
      h("section", { class: "card" },
        h("div", { class: "card-head" }, h("h2", {}, "Up next"), h("a", { href: "#queue?tab=scheduled", class: "link" }, "All")),
        o.upcoming.length ? h("ul", { class: "list" }, o.upcoming.map((p) => h("li", { class: "list-row" },
          p.thumb_url ? h("img", { class: "thumb-sm", src: withToken(p.thumb_url), alt: "" }) : h("span", { class: "thumb-sm" }),
          h("div", { class: "grow" }, h("div", { class: "ellipsis" }, p.title), h("div", { class: "muted small" }, badge(p.platform), " ", p.account_name)),
          h("span", { class: "small nowrap" }, p.status === "scheduled" ? when(p.scheduled_at) : "Posting…"))))
          : h("p", { class: "muted" }, c.review ? "Nothing scheduled. Approve videos in Review to fill the schedule." : "Nothing scheduled yet."))));

    if (!editing) root.replaceChildren(...kids);
  }

  function tile(label, value, href, cls = "") {
    return h(href ? "a" : "div", { class: `tile ${cls}`, href }, h("span", { class: "tile-value" }, value), h("span", { class: "tile-label" }, label));
  }

  function planCard(o, accounts) {
    const c = o.config;
    const val = { ...c };
    const niche = h("input", { class: "input", value: c.niche, maxlength: 80, placeholder: "e.g. Instant regret moments",
      onfocus: () => (editing = true), onblur: () => (editing = false), oninput: () => (val.niche = niche.value) });
    const sel = (key, opts, fmt) => h("select", { class: "input", onchange: (e) => { val[key] = Number(e.target.value); editing = true; } },
      opts.map((x) => h("option", { value: x, selected: Number(c[key]) === x }, fmt(x))));
    const chosen = new Set(c.account_ids.length ? c.account_ids : o.accounts);
    const chips = h("div", { class: "chips" }, accounts.length ? accounts.map((a) => {
      const chip = h("button", { type: "button", class: "chip" + (chosen.has(a.id) ? " on" : ""), onclick: () => {
        chosen.has(a.id) ? chosen.delete(a.id) : chosen.add(a.id); chip.classList.toggle("on"); editing = true;
      } }, avatar(a.avatar, a.name), h("span", {}, a.name), badge(a.platform));
      return chip;
    }) : h("a", { class: "link small", href: "#accounts" }, "Connect your channel →"));
    const tags = h("input", { class: "input", value: c.hashtags, maxlength: 300, onfocus: () => (editing = true), onblur: () => (editing = false),
      oninput: () => (val.hashtags = tags.value) });
    const save = h("button", { class: "primary-sm", onclick: async () => {
      save.disabled = true;
      try {
        await put("/api/autopilot", { niche: val.niche.trim(), per_day: val.per_day, clips: val.clips, clip_seconds: val.clip_seconds,
          hashtags: val.hashtags, account_ids: [...chosen] });
        toast("Saved"); editing = false; draw();
      } catch (e) { toast(e.message); }
      save.disabled = false;
    } }, "Save plan");
    return h("details", { class: "card ap-plan", open: open.plan ?? !c.niche, ontoggle: (e) => (open.plan = e.target.open) },
      h("summary", { class: "card-head" }, h("h2", {}, "Your channel's plan"),
        h("span", { class: "muted small" }, c.niche ? `${c.niche} · ${c.per_day}/day · ${c.clips} clips` : "Pick a niche to start")),
      h("div", { class: "stack" },
        field("Niche", niche, "What every video is about. Pick one with lots of viral short clips."),
        h("div", { class: "chips" }, o.niches.map((n) => h("button", { type: "button", class: "chip", onclick: () => { niche.value = n; val.niche = n; editing = true; } }, n))),
        h("div", { class: "grid-3" },
          field("Videos per day", sel("per_day", [1, 2, 3, 4, 5], (x) => `${x} a day`)),
          field("Clips per video", sel("clips", [4, 5, 6], (x) => `${x} clips${x === 5 ? " (best)" : ""}`), "4 to 6 works best."),
          field("Each clip plays", sel("clip_seconds", [4, 5, 7, 10], (x) => `up to ${x}s`), "Short keeps people watching.")),
        h("div", { class: "field" }, h("span", { class: "field-label" }, "Post to"), chips),
        field("Hashtags", tags),
        h("div", { class: "row end" }, save)));
  }

  function topicsCard(o) {
    const title = h("input", { class: "input", maxlength: 90, placeholder: "Ranking funniest instant regret moments",
      onfocus: () => (editing = true), onblur: () => (editing = false) });
    const hl = h("input", { class: "input", maxlength: 60, placeholder: "Words to colour, e.g. instant regret (optional)",
      onfocus: () => (editing = true), onblur: () => (editing = false) });
    const links = h("textarea", { class: "input", rows: 2, placeholder: "Optional: TikTok / YouTube / Instagram links of clips to use, one per line. Empty = the Autopilot finds them.",
      onfocus: () => (editing = true), onblur: () => (editing = false) }, sharedLink || "");
    const add = h("button", { class: "primary-sm", onclick: async () => {
      if (title.value.trim().length < 3) return toast("Write a topic first");
      add.disabled = true;
      try {
        await post("/api/autopilot/topics", { title: title.value.trim(), highlight: hl.value.trim() ? [hl.value.trim()] : null,
          links: links.value.split(/\s+/).filter((u) => /^https?:\/\//.test(u)) });
        toast("Added to the front of the queue"); editing = false; draw();
      } catch (e) { toast(e.message); }
      add.disabled = false;
    } }, "Add topic");
    const gen = h("button", { class: "ghost sm", onclick: async () => {
      gen.disabled = true; gen.textContent = "Thinking…";
      try { const r = await post("/api/autopilot/topics/generate"); toast(`Added ${r.added} topics`); draw(); }
      catch (e) { toast(e.message); gen.disabled = false; gen.textContent = "✨ Suggest topics"; }
    } }, "✨ Suggest topics");
    return h("section", { class: "card", id: "topics" },
      h("div", { class: "card-head" }, h("div", {}, h("h2", {}, "Topic queue"),
        h("div", { class: "muted small" }, "The topic is the most important part. The Autopilot makes these in order and writes more when it runs low.")), gen),
      h("details", { class: "ap-add", open: open.add ?? !!sharedLink, ontoggle: (e) => (open.add = e.target.open) }, h("summary", { class: "link small" }, "+ Add your own topic"),
        h("div", { class: "stack" }, title, hl, links, h("div", { class: "row end" }, add))),
      o.queued.length ? h("ul", { class: "list" }, o.queued.map((t) => topicRow(t))) : h("p", { class: "muted" }, "No topics yet. Tap “Suggest topics”, or add your own."));
  }

  function topicRow(t) {
    const make = h("button", { class: "ghost sm", onclick: async () => {
      make.disabled = true;
      try { await post(`/api/autopilot/topics/${t.id}/make`); toast("Making it now"); draw(); } catch (e) { toast(e.message); make.disabled = false; }
    } }, "▶ Make now");
    const remove = h("button", { class: "icon-btn danger-text", "aria-label": "Delete topic", onclick: async () => {
      await del(`/api/autopilot/topics/${t.id}`); draw();
    } }, "✕");
    const linksIn = h("textarea", { class: "input", rows: 2, onfocus: () => (editing = true), onblur: () => (editing = false) }, (t.links || []).join("\n"));
    const saveLinks = h("button", { class: "ghost sm", onclick: async () => {
      try { await patch(`/api/autopilot/topics/${t.id}`, { links: linksIn.value.split(/\s+/).filter(Boolean) }); toast("Saved"); editing = false; draw(); }
      catch (e) { toast(e.message); }
    } }, "Save links");
    return h("li", { class: "topic-row" },
      h("div", { class: "grow" }, titleView(t.title, t.highlight),
        h("div", { class: "muted small" }, [t.origin === "ai" ? "by Claude" : t.origin === "you" ? "your topic" : "suggested",
          t.links?.length ? `${t.links.length} clip link${t.links.length > 1 ? "s" : ""}` : `search: “${t.query}”`].join(" · ")),
        h("details", { class: "small" }, h("summary", { class: "muted" }, "Use my own clips"), linksIn, h("div", { class: "row end" }, saveLinks))),
      h("div", { class: "row" }, make, remove));
  }

  function recentRow(t) {
    const status = { made: "✓ Made", failed: "Failed", making: "Making…" }[t.status];
    return h("li", { class: "list-row" },
      h("div", { class: "grow" }, h("div", { class: "ellipsis" }, t.title_line),
        h("div", { class: "muted small" + (t.status === "failed" ? " error" : "") }, t.status === "failed" ? (t.note || "Failed") : status)),
      t.status === "made" && t.ranking_job_id ? h("a", { class: "button ghost sm", href: `#rank?job=${t.ranking_job_id}` }, "✎ Edit") : null,
      t.status === "failed" ? h("button", { class: "ghost sm", onclick: async () => {
        const ok = await confirmBox("Put this topic back in the queue to try again?", "Try again");
        if (!ok) return;
        await del(`/api/autopilot/topics/${t.id}`);
        await post("/api/autopilot/topics", { title: t.title_line, highlight: t.highlight, links: t.links }).catch((e) => toast(e.message));
        draw();
      } }, "↻") : null);
  }

  await draw();
  if (sharedLink) setTimeout(() => document.getElementById("topics")?.scrollIntoView({ behavior: "smooth" }), 200);
  timer = setInterval(() => { if (!editing && !document.querySelector("#modal[open]")) draw().catch(() => {}); }, 4000);
  return () => clearInterval(timer);
}
