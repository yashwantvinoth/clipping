import { openCheckup } from "../checkup.js";
// Autopilot: every connected YouTube channel runs on its own, in its own niche.
// #home lists the channels; #home?channel=<id> is one channel's control room.
import { del, get, patch, post, put, withToken } from "../api.js";
import { refreshBadges } from "../app.js";
import { connectYouTube, listChannels, nichePicker, timesEditor } from "../channels.js";
import { clippingSummary, failedJob, jobProgress, pauseAllButton } from "../progress.js";
import { avatar, badge, confirmBox, empty, field, h, num, seg, toast, toggle, when } from "../ui.js";

// A topic title as it appears on the video: two lines, key words in colour.
export function titleView(title, highlight = [], cls = "") {
  const marks = new Set(highlight.flatMap((p) => String(p).split(/\s+/)).map((w) => w.replace(/\W/g, "").toLowerCase()).filter(Boolean));
  return h("div", { class: "ap-title " + cls }, String(title || "").split("\n").map((line) =>
    h("div", {}, line.split(" ").flatMap((w, i) => [i ? " " : "", marks.has(w.replace(/\W/g, "").toLowerCase()) ? h("span", { class: "hl" }, w) : w]))));
}

const go = (hash) => { location.hash = hash; };

export async function render(root, params) {
  const aid = Number(params.get("channel")) || null;
  const sharedLink = params.get("link");
  if (!aid) return renderList(root, sharedLink);
  return renderChannel(root, aid, sharedLink);
}

// ---------------------------------------------------------------- all channels

async function renderList(root, sharedLink) {
  let timer;
  const showList = sessionStorage.getItem("zofax.showList");  // "← All channels" with only one channel
  sessionStorage.removeItem("zofax.showList");
  async function draw() {
    const meta = await listChannels();
    const chans = meta.channels;
    if (chans.length === 1 && !showList && !document.querySelector("#modal[open]")) {  // one channel: go straight to it
      return go(`#home?channel=${chans[0].id}${sharedLink ? "&link=" + encodeURIComponent(sharedLink) : ""}`);
    }
    const connect = h("button", { class: "primary-sm", onclick: () => connectYouTube(openChannel) },
      chans.length ? "+ Connect another channel" : "+ Connect a YouTube channel");
    const kids = [h("section", { class: "card ap-hero is-off" },
      h("div", { class: "ap-hero-top" },
        h("div", { class: "grow" },
          h("div", { class: "ap-kicker" }, "Channel autopilot"),
          h("div", { class: "ap-state" }, chans.length ? `${chans.length} channel${chans.length > 1 ? "s" : ""}` : "No channels yet"),
          h("p", { class: "muted small" }, "Connect as many YouTube channels as you like, on one Google account or several. "
            + "Each one gets its own niche, topics and schedule, and runs by itself."))),
      h("div", { class: "row" }, meta.youtube_ready ? connect : h("a", { class: "button primary-sm", href: "#accounts" }, "Set up YouTube first →"),
        h("button", { class: "ghost sm", onclick: openCheckup }, "🩺 Check everything")))];
    if (sharedLink) {
      kids.push(h("div", { class: "banner" }, h("div", {}, h("b", {}, "Pick a channel "), "to add the shared clip to one of its topics.")));
    }
    if (!chans.length) {
      kids.push(empty("Connect your first channel",
        meta.youtube_ready ? "Sign in with Google and pick the channel. Then choose its niche, and the Autopilot takes it from there."
          : "First add your free YouTube developer app keys in Accounts → YouTube → Set up (one time)."));
    } else {
      kids.push(h("div", { class: "channel-grid" }, chans.map((ch) => channelCard(ch, meta))));
    }
    if (!document.querySelector("#modal[open]")) root.replaceChildren(...kids);
  }
  function openChannel(id) { if (id) go(`#home?channel=${id}`); else draw(); }
  function channelCard(ch, meta) {
    const href = `#home?channel=${ch.id}${sharedLink ? "&link=" + encodeURIComponent(sharedLink) : ""}`;
    const st = !ch.niche ? "Choose a niche" : !ch.enabled ? "Off" : meta.clipping_paused ? "Paused" : ch.making ? "Making a video" : "Running";
    return h("section", { class: `card ch-card ${ch.enabled ? "is-on" : "is-off"}` },
      h("a", { class: "ch-top", href }, avatar(ch.avatar, ch.name),
        h("div", { class: "grow" }, h("b", { class: "ellipsis" }, ch.name),
          h("div", { class: "muted small ellipsis" }, ch.niche ? `${ch.niche_name} · ${ch.theme || "Every subject"}` : "No niche yet")),
        h("span", { class: "ch-state" }, h("span", { class: "ap-dot" }), st)),
      ch.niche ? h("div", { class: "ch-stats muted small" },
        h("span", {}, `${ch.made_today}/${ch.per_day} today`),
        ch.post_times?.length ? h("span", {}, `posts at ${ch.post_times.join(", ")}`) : h("span", { class: "warn-text" }, "no posting times"),
        h("span", {}, `${ch.queued} topics`),
        ch.to_review ? h("a", { class: "accent", href: "#queue" }, `${ch.to_review} to check`) : null,
        ch.setup_left ? h("a", { href: `#setup?channel=${ch.id}` }, `Setup: ${ch.setup_left} left`) : null) : null,
      ch.account_status === "reauth" ? h("p", { class: "small error" }, "Needs re-linking in Accounts.") : null,
      h("div", { class: "row" },
        ch.niche ? toggle(ch.enabled, async (v) => {
          try { await put(`/api/autopilot/${ch.id}`, { enabled: v }); toast(`${ch.name}: autopilot ${v ? "on" : "off"}`); }
          catch (e) { toast(e.message); }
          refreshBadges(); draw();
        }, ch.enabled ? "On" : "Off") : h("button", { class: "primary-sm", onclick: () => nichePicker(ch, meta, openChannel) }, "Choose niche"),
        h("span", { class: "grow" }), h("a", { class: "button ghost sm", href }, "Open →")));
  }
  await draw();
  timer = setInterval(() => { if (!document.querySelector("#modal[open]")) draw().catch(() => {}); }, 5000);
  return () => clearInterval(timer);
}

// ---------------------------------------------------------------- one channel

async function renderChannel(root, aid, sharedLink) {
  let timer, editing = false, asked = false;
  const open = {};  // which foldable sections are open, kept across refreshes
  const api = `/api/autopilot/${aid}`;

  async function draw() {
    let o, accounts, meta;
    try {
      [o, accounts, meta] = await Promise.all([get(api), get("/api/accounts"), listChannels()]);
    } catch (e) {
      root.replaceChildren(empty("Channel not found", "It may have been unlinked.", h("a", { class: "button primary-sm", href: "#home" }, "All channels")));
      clearInterval(timer);
      return;
    }
    localStorage.setItem("zofax.channel", String(aid));
    const c = o.config, ch = o.channel;
    const kids = [];
    kids.push(channelBar(ch, meta));
    if (!c.niche) {
      kids.push(h("section", { class: "card stack" }, h("h2", {}, "Choose this channel's niche"),
        h("p", { class: "muted" }, "The niche decides what kind of videos the Autopilot makes for this channel."),
        h("div", { class: "row" }, h("button", { class: "primary-sm", onclick: () => nichePicker(ch, meta, () => draw()) }, "Choose niche"))));
      if (!asked && !document.querySelector("#modal[open]")) { asked = true; nichePicker(ch, meta, () => draw()); }
      if (!editing) root.replaceChildren(...kids);
      return;
    }

    // ---------------------------------------------------------------- hero
    const on = c.enabled;
    const st = !on ? "Off" : o.clipping_paused ? "Paused" : "Running";
    kids.push(h("section", { class: `card ap-hero ${on ? "is-on" : "is-off"}` },
      h("div", { class: "ap-hero-top" },
        h("div", { class: "grow" },
          h("div", { class: "ap-kicker" }, `${ch.niche_name} · ${c.theme || "Every subject"}`),
          h("div", { class: "ap-state", role: "status" }, h("span", { class: "ap-dot" }), st),
          h("p", { class: "muted small" }, on ? (ch.status || "Starting…")
            : "Finds a viral topic, collects the best clips, ranks them, renders the video and posts it. All on your PC.")),
        h("div", { class: "ap-switch" }, toggle(on, async (v) => {
          try { await put(api, { enabled: v }); toast(v ? "Autopilot on. It starts the first video now." : "Autopilot off"); }
          catch (e) { toast(e.message); }
          refreshBadges(); draw();
        }, on ? "On" : "Off"))),
      h("div", { class: "ap-review" },
        toggle(c.review, async (v) => {
          await put(api, { review: v });
          toast(v ? "You'll check each video in Review before it's posted" : "Videos will post by themselves on the smart schedule");
          draw();
        }, "Check videos before posting"),
        h("span", { class: "hint" }, c.review ? "Each finished video waits in Review. Approve it, or edit it in the video editor first."
          : "Finished videos go straight onto the posting schedule.")),
      h("div", { class: "ap-review" },
        toggle(c.early_upload, async (v) => {
          await put(api, { early_upload: v });
          toast(v ? "Videos will upload ahead of time and go public at their posting time" : "Videos will upload at their posting time");
          draw();
        }, "Upload early (PC can be off at posting time)"),
        h("span", { class: "hint" }, c.early_upload
          ? "Each video uploads as soon as it's ready, set to go public at its posting time. YouTube publishes it even if this PC is off. Once uploaded, change or delete it in YouTube Studio."
          : "Videos upload at their posting time, so this PC has to be on then.")),
      h("div", { class: "tiles ap-tiles" },
        tile("Made today", `${o.made_today}/${c.per_day}`),
        tile("To check", num(o.to_review), "#queue", o.to_review ? "accent" : ""),
        tile("Scheduled", num(o.upcoming.length), "#queue?tab=scheduled"),
        tile("Topics ready", num(o.queued.length)))));

    if (!o.setup.ready) {
      kids.push(h("a", { class: "banner warn", href: `#setup?channel=${aid}` },
        h("div", {}, h("b", {}, "Set up and warm up this channel first. "),
          `${o.setup.left} step${o.setup.left === 1 ? "" : "s"} left: warm-up, branding and description. Takes about 2 days for a new channel.`),
        h("span", {}, "Open guide →")));
    }
    if (ch.account_status === "reauth") {
      kids.push(h("a", { class: "banner danger", href: "#accounts" }, h("div", {}, h("b", {}, "This channel needs re-linking. "),
        "YouTube access expired, so nothing can be posted."), h("span", {}, "Accounts →")));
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
    kids.push(planCard(o, accounts, meta));

    // ---------------------------------------------------------------- topics
    kids.push(topicsCard(o));

    // ---------------------------------------------------------------- recent + upcoming
    kids.push(h("div", { class: "two-col" },
      h("section", { class: "card" },
        h("div", { class: "card-head" }, h("h2", {}, "Recently made"), h("a", { class: "link", href: `#perf?channel=${aid}` }, "Performance")),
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

  function channelBar(ch, meta) {
    const others = meta.channels.filter((x) => x.id !== aid);
    return h("div", { class: "ch-bar" },
      h("a", { class: "link small", href: "#home", onclick: () => sessionStorage.setItem("zofax.showList", "1") }, "← All channels"),
      h("div", { class: "row ch-bar-me" }, avatar(ch.avatar, ch.name), h("b", { class: "ellipsis" }, ch.name),
        ch.niche ? h("button", { class: "chip", title: "Change niche", onclick: () => nichePicker(ch, meta, () => draw()) }, ch.niche_name, " ✎") : null),
      others.length ? h("select", { class: "input sm", "aria-label": "Switch channel", onchange: (e) => go(`#home?channel=${e.target.value}`) },
        h("option", { value: aid, selected: true }, "Switch channel…"), others.map((x) => h("option", { value: x.id }, x.name))) : null,
      h("button", { class: "ghost sm", onclick: () => connectYouTube((id) => id && go(`#home?channel=${id}`)) }, "+ Channel"),
      h("button", { class: "ghost sm", onclick: openCheckup }, "🩺 Check everything"));
  }
  function tile(label, value, href, cls = "") {
    return h(href ? "a" : "div", { class: `tile ${cls}`, href }, h("span", { class: "tile-value" }, value), h("span", { class: "tile-label" }, label));
  }

  function planCard(o, accounts, meta) {
    const c = o.config;
    const val = { ...c };
    const niche = h("input", { class: "input", value: c.theme, maxlength: 80, placeholder: "Empty = every subject",
      onfocus: () => (editing = true), onblur: () => (editing = false), oninput: () => (val.theme = niche.value) });
    const sel = (key, opts, fmt) => h("select", { class: "input", onchange: (e) => { val[key] = Number(e.target.value); editing = true; } },
      opts.map((x) => h("option", { value: x, selected: Number(c[key]) === x }, fmt(x))));
    const tags = h("input", { class: "input", value: c.hashtags, maxlength: 300, onfocus: () => (editing = true), onblur: () => (editing = false),
      oninput: () => (val.hashtags = tags.value) });
    const save = h("button", { class: "primary-sm", onclick: async () => {
      save.disabled = true;
      try {
        const t = times.value();
        if (!t.length || new Set(t).size !== t.length) throw new Error("Give each post its own time.");
        await put(api, { theme: val.theme.trim(), post_times: t, clip_source: val.clip_source, clips: val.clips, clip_seconds: val.clip_seconds,
          hashtags: val.hashtags });
        toast("Saved"); editing = false; draw();
      } catch (e) { toast(e.message); }
      save.disabled = false;
    } }, "Save plan");
    const times = timesEditor(c.post_times, () => (editing = true));
    return h("details", { class: "card ap-plan", open: open.plan ?? !c.post_times.length, ontoggle: (e) => (open.plan = e.target.open) },
      h("summary", { class: "card-head" }, h("h2", {}, "This channel's plan"),
        h("span", { class: "muted small" }, `${c.theme || "Every subject"} · ${c.post_times.length ? c.post_times.join(", ") : "no posting times"} · ${c.clips} clips`)),
      h("div", { class: "stack" },
        field(h("span", {}, meta.niches[c.niche].theme_label, " ", h("span", { class: "pill" }, "optional")), niche,
          "Empty: a different subject for each Short, with more of the ones that do best on this channel. Or pick one subject to stick to."),
        subjectsLine(o.subjects),
        h("div", { class: "chips" }, h("button", { type: "button", class: "chip", onclick: () => { niche.value = ""; val.theme = ""; editing = true; } }, "✦ Every subject"),
          meta.themes.map((n) => h("button", { type: "button", class: "chip", onclick: () => { niche.value = n; val.theme = n; editing = true; } }, n))),
        h("div", { class: "grid-3" },
          field("Clips per video", sel("clips", [4, 5, 6], (x) => `${x} clips${x === 5 ? " (best)" : ""}`), "4 to 6 works best."),
          field("Each clip plays", sel("clip_seconds", [4, 5, 7, 10], (x) => `up to ${x}s`), "Short keeps people watching.")),
        times.el,
        field("Find clips on", seg([["tiktok", "TikTok (recommended)"], ["youtube", "YouTube Shorts"]], c.clip_source,
          (v) => { val.clip_source = v; editing = true; }),
          "TikTok has the most viral clips: the Autopilot searches TikTok hashtags for each topic and tops up with YouTube Shorts if it needs more."),
        field("Hashtags", tags),
        h("div", { class: "row end" }, save)));
  }

  function subjectsLine(subjects) {
    if (!subjects?.length) return null;
    return h("div", { class: "muted small" }, "Best subjects so far: ",
      subjects.slice(0, 5).map((x, i) => [i ? " · " : "", h("b", {}, x.subject), ` ${num(x.avg_views)} avg views`]));
  }

  function topicsCard(o) {
    const title = h("input", { class: "input", maxlength: 90, placeholder: "Ranking funniest instant regret moments",
      onfocus: () => (editing = true), onblur: () => (editing = false) });
    const hl = h("input", { class: "input", maxlength: 60, placeholder: "Words to colour, e.g. instant regret (optional)",
      onfocus: () => (editing = true), onblur: () => (editing = false) });
    const links = h("textarea", { class: "input", rows: 2, placeholder: "Optional: links of clips to use (YouTube, TikTok, Instagram…), one per line. Empty = the Autopilot finds them.",
      onfocus: () => (editing = true), onblur: () => (editing = false) }, sharedLink || "");
    const add = h("button", { class: "primary-sm", onclick: async () => {
      if (title.value.trim().length < 3) return toast("Write a topic first");
      add.disabled = true;
      try {
        await post(`${api}/topics`, { title: title.value.trim(), highlight: hl.value.trim() ? [hl.value.trim()] : null,
          links: links.value.split(/\s+/).filter((u) => /^https?:\/\//.test(u)) });
        toast("Added to the front of the queue"); editing = false; draw();
      } catch (e) { toast(e.message); }
      add.disabled = false;
    } }, "Add topic");
    const gen = h("button", { class: "ghost sm", onclick: async () => {
      gen.disabled = true; gen.textContent = "Thinking…";
      try { const r = await post(`${api}/topics/generate`); toast(`Added ${r.added} topics`); draw(); }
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
        h("div", { class: "muted small" }, [t.subject, t.origin === "ai" ? "by Claude" : t.origin === "you" ? "your topic" : "suggested",
          t.links?.length ? `${t.links.length} clip link${t.links.length > 1 ? "s" : ""}` : `search: “${t.query}”`].filter(Boolean).join(" · ")),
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
        await post(`${api}/topics`, { title: t.title_line, highlight: t.highlight, links: t.links }).catch((e) => toast(e.message));
        draw();
      } }, "↻") : null);
  }

  await draw();
  if (sharedLink) setTimeout(() => document.getElementById("topics")?.scrollIntoView({ behavior: "smooth" }), 200);
  timer = setInterval(() => { if (!editing && !document.querySelector("#modal[open]")) draw().catch(() => {}); }, 4000);
  return () => clearInterval(timer);
}
