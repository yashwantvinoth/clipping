import { openCheckup } from "../checkup.js";
import { auth, get, openExternal, post, put } from "../api.js";
import { badge, closeModal, copy, field, h, modal, toast, toggle } from "../ui.js";

const GB = (b) => (b / 1e9).toFixed(b >= 1e10 ? 0 : 1) + " GB";

async function pushState() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) return { supported: false };
  const reg = await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.getSubscription();
  return { supported: true, reg, sub, permission: Notification.permission };
}

export async function render(root, params) {
  const [s, notif, store, dl, sched, upd] = await Promise.all([
    get("/api/settings"), get("/api/notifications?limit=1"), get("/api/storage"), get("/api/downloader"),
    get("/api/schedule/hours"), get("/api/app-update"),
  ]);
  const hourLabel = (hr) => new Date(2000, 0, 1, hr).toLocaleTimeString([], { hour: "numeric" });
  const locked = new Set(s.env_locked || []);
  const changes = {};
  const set = (k) => (v) => { changes[k] = v; dirty(); };
  const saveBtn = h("button", { class: "primary save-bar-btn", disabled: true, onclick: save }, "Save changes");
  const bar = h("div", { class: "save-bar", hidden: true }, h("span", {}, "You have unsaved changes"), saveBtn);
  function dirty() { saveBtn.disabled = false; bar.hidden = false; }

  const num = (k, attrs = {}) => h("input", { class: "input", type: "number", value: s[k], disabled: locked.has(k), oninput: (e) => set(k)(e.target.value), ...attrs });
  const text = (k, attrs = {}) => h("input", { class: "input", value: s[k] || "", disabled: locked.has(k), oninput: (e) => set(k)(e.target.value), ...attrs });
  const hours = (k) => h("select", { class: "input", onchange: (e) => set(k)(e.target.value) },
    Array.from({ length: 25 }, (_, i) => h("option", { value: i, selected: +s[k] === i }, i === 24 ? "Midnight (end)" : new Date(2000, 0, 1, i).toLocaleTimeString([], { hour: "numeric" }))));

  const pw = h("input", { class: "input", type: "password", autocomplete: "new-password", placeholder: s.access_token ? "•••••• (set, type to change)" : "Choose a password", disabled: locked.has("access_token"),
    oninput: (e) => set("access_token")(e.target.value) });

  const sections = [
    h("section", { class: "card stack", id: "security" }, h("h2", {}, "Password"),
      h("p", { class: "muted small" }, "Anyone who can reach ZofaxClipping needs this password. Set one before connecting your phone."),
      field("Password", pw)),

    h("section", { class: "card stack", id: "access" }, h("h2", {}, "Phone access"),
      h("p", { class: "muted small" }, "Your iPhone needs a secure (https) address for this PC. The free, permanent option is Tailscale Funnel:"),
      h("ol", { class: "steps small" },
        h("li", {}, "Install Tailscale on this PC (tailscale.com/download) and sign in."),
        h("li", {}, "Open Command Prompt and run: ", h("code", { class: "code" }, "tailscale funnel --bg 8000")),
        h("li", {}, "It prints an address like https://your-pc.tail1234.ts.net. Paste it below and save."),
        h("li", {}, "On your iPhone, open that address in Safari, tap Share → Add to Home Screen.")),
      field("Public address", text("public_url", { placeholder: "https://your-pc.tail1234.ts.net", inputmode: "url" }),
        "Lets your iPhone reach ZofaxClipping from anywhere."),
      s.public_url ? h("div", { class: "row" }, h("code", { class: "code grow" }, s.public_url), h("button", { class: "ghost sm", onclick: () => copy(s.public_url) }, "Copy")) : null),

    h("section", { class: "card stack" }, h("h2", {}, "Posting schedule"),
      toggle(!!s.smart_schedule, set("smart_schedule"), "Smart schedule: post at the best times for views"),
      h("p", { class: "hint" }, "Starts with the typical best hours for each platform, then learns your own best hours from your stats (after about 12 posts). The daily limits and gap below still apply."),
      sched.accounts.length ? h("ul", { class: "list small" }, sched.accounts.map((a) => h("li", { class: "list-row" },
        h("span", { class: "grow" }, badge(a.platform), " ", a.name),
        h("span", { class: "mono" }, a.hours.map(hourLabel).join(" · ")),
        h("span", { class: "tag" + (a.source === "learned" ? " tag-you" : "") }, a.source === "learned" ? "Learned" : "Typical")))) : null,
      h("p", { class: "muted small" }, "With smart schedule off, approved clips are spread out within these hours:"),
      h("div", { class: "grid-2" },
        field("Minutes between posts (per account)", num("posting_gap_minutes", { min: 0, max: 1440 })),
        field("Default hashtags", text("default_hashtags")),
        field("Post from", hours("posting_start_hour")),
        field("Post until", hours("posting_end_hour"))),
      h("div", { class: "grid-2" },
        field("YouTube posts / day (per channel)", num("daily_cap_youtube", { min: 0, max: 50 }), "Free API limit is about 6. Channels with their own posting times use those instead."))),

    h("section", { class: "card stack" }, h("h2", {}, "Posting"),
      toggle(!!s.automation_enabled, async (v) => { await post("/api/automation", { enabled: v }); toast(v ? "Posting on" : "Posting paused"); }, "Post scheduled videos (master switch)"),
      h("p", { class: "hint" }, "Off pauses everything that runs by itself: the Autopilot and scheduled posts. Turn the Autopilot itself on or off on the Autopilot page."),
      h("button", { class: "ghost", onclick: async () => { await post("/api/automation/run"); toast("Posting anything that's due now…"); } }, "Post due videos now")),
  ];

  // ---- notifications
  const pushBox = h("div", { class: "stack" });
  async function drawPush() {
    const st = await pushState().catch(() => ({ supported: false }));
    const isIOS = /iPhone|iPad/.test(navigator.userAgent);
    const standalone = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone;
    let body;
    if (!st.supported) {
      body = h("p", { class: "muted small" }, isIOS && !standalone
        ? "On iPhone, add ZofaxClipping to your Home Screen first (Share → Add to Home Screen), open it from there, then come back here."
        : "This browser can't receive push notifications. The Windows app shows pop-ups automatically.");
    } else if (st.sub) {
      body = h("div", { class: "row wrap" }, h("span", { class: "status status-ok" }, "✓ On for this device"),
        h("button", { class: "ghost sm", onclick: async () => { await post("/api/push/test"); toast("Test sent"); } }, "Send test"),
        h("button", { class: "ghost sm danger-text", onclick: async () => {
          await post("/api/push/unsubscribe", st.sub.toJSON()); await st.sub.unsubscribe(); toast("Turned off"); drawPush();
        } }, "Turn off"));
    } else {
      body = h("button", { class: "primary-sm", onclick: async () => {
        try {
          if (location.protocol !== "https:" && location.hostname !== "localhost" && location.hostname !== "127.0.0.1") {
            return toast("Notifications need your secure (https) address. Set up phone access first.");
          }
          const perm = await Notification.requestPermission();
          if (perm !== "granted") return toast("Notifications were blocked. Allow them in your phone's settings.");
          const { key } = await get("/api/push/key");
          const raw = Uint8Array.from(atob(key.replace(/-/g, "+").replace(/_/g, "/") + "==".slice(0, (4 - key.length % 4) % 4)), (c) => c.charCodeAt(0));
          const sub = await st.reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: raw });
          await post("/api/push/subscribe", sub.toJSON());
          toast("Notifications on"); drawPush();
        } catch (e) { toast("Couldn't turn on notifications: " + e.message); }
      } }, "Turn on notifications for this device");
    }
    pushBox.replaceChildren(body, h("p", { class: "hint" }, `${notif.devices} device${notif.devices === 1 ? "" : "s"} receiving notifications.`));
  }
  drawPush();
  const off = new Set(notif.off || []);
  sections.splice(2, 0, h("section", { class: "card stack", id: "notifications" }, h("h2", {}, "Notifications"),
    h("p", { class: "muted small" }, "Get a ping on your phone (and a pop-up on Windows) when something happens."),
    pushBox,
    h("div", { class: "stack" }, Object.entries(notif.kinds).map(([k, label]) => toggle(!off.has(k), async (v) => {
      v ? off.delete(k) : off.add(k);
      await put("/api/settings", { notify_off: [...off] });
    }, label)))));

  // ---- credit
  const tmpl = h("input", { class: "input", value: s.credit_template || "", oninput: (e) => set("credit_template")(e.target.value) });
  sections.splice(5, 0, h("section", { class: "card stack" }, h("h2", {}, "Credit & copyright"),
    h("p", { class: "muted small" }, "Credit the original creator on every clip. It's good practice and many clipping campaigns require it, but it does "
      + "not give you the right to repost someone's content. For real protection, clip creators who allow it (clipping campaigns or "
      + "permission) and add your own value: captions, commentary, edits."),
    toggle(!!s.credit_overlay, set("credit_overlay"), "Show “Credit: Creator” on the video"),
    toggle(!!s.credit_in_caption, set("credit_in_caption"), "Add a credit line to the post description"),
    toggle(!!s.credit_link, set("credit_link"), "Include a link to the original video"),
    field("Credit line", tmpl, "{creator} is replaced with the channel's name.")));

  // ---- smart clips (AI)
  const aiKey = h("input", { class: "input", type: "password", autocomplete: "off", placeholder: s.anthropic_api_key ? "•••••• (saved, type to replace)" : "sk-ant-…",
    oninput: (e) => set("anthropic_api_key")(e.target.value) });
  const aiModel = h("select", { class: "input", onchange: (e) => set("ai_model")(e.target.value) },
    [["claude-opus-5-5", "Claude Opus 5.5: best ideas (default)"], ["claude-sonnet-5-5", "Claude Sonnet 5.5: cheaper"], ["claude-haiku-5-5", "Claude Haiku 5.5: cheapest"]]
      .map(([v, l]) => h("option", { value: v, selected: s.ai_model === v }, l)));
  sections.splice(5, 0, h("section", { class: "card stack" }, h("h2", {}, "Claude (optional)"),
    h("p", { class: "muted small" }, "With an Anthropic API key, Claude writes the Autopilot's ranking topics for your niche (learning from which of your videos did well) "
      + "and gives every clip a short on-screen name. Without a key, built-in topic ideas and the clips' own titles are used. A few cents a day."),
    field("Anthropic API key", aiKey, "Get one at console.anthropic.com → API keys. Stored only on your PC."),
    field("Model", aiModel),
    toggle(!!s.ai_enabled, set("ai_enabled"), "Use Claude when a key is set"),
    h("button", { class: "ghost", onclick: async (e) => {
      e.target.disabled = true; e.target.textContent = "Testing…";
      try { const r = await post("/api/ai/test"); toast(`Works! Example title: “${r.title}”`); }
      catch (ex) { toast(ex.message); }
      e.target.disabled = false; e.target.textContent = "Test (save the key first)";
    } }, "Test (save the key first)")));

  // ---- storage
  const used = h("div", { class: "source-stats" },
    h("div", {}, h("b", {}, GB(store.clips_bytes)), h("span", { class: "muted small" }, "clips")),
    h("div", {}, h("b", {}, GB(store.models_bytes)), h("span", { class: "muted small" }, "AI models")),
    h("div", {}, h("b", {}, GB(store.disk_free)), h("span", { class: "muted small" }, "free on disk")));
  sections.push(h("section", { class: "card stack" }, h("h2", {}, "Storage"), used,
    field("Delete clip videos after (days)", num("keep_days", { min: 0, max: 365 }),
      "Only videos you no longer need (posted, rejected or unused). Clips waiting for review or scheduled are never deleted. Thumbnails and stats are kept. 0 = never."),
    h("button", { class: "ghost", onclick: async () => {
      const r = await post("/api/storage/cleanup", { days: Number(s.keep_days ?? 14) });
      toast(r.cleaned ? `Freed ${GB(r.freed_bytes)}` : "Nothing to clean up yet");
    } }, "Clean up now"),
    h("p", { class: "hint" }, "Data folder: " + store.data_dir)));

  // ---- app updates
  const updMsg = h("p", { class: "muted small" }, `You're on version ${upd.version}${upd.quick_update_code ? " (installed by quick update)" : ""}.`);
  const updBtn = h("button", { class: "primary-sm", hidden: true, onclick: async () => {
    updBtn.disabled = true; updBtn.textContent = "Updating…";
    try {
      const r = await post("/api/app-update/apply");
      toast(r.message);
      if (r.updated) setTimeout(() => location.reload(), 12000);
      else updBtn.disabled = false;
    } catch (e) { toast(e.message); updBtn.disabled = false; updBtn.textContent = "Update now"; }
  } }, "Update now");
  const installerLink = h("a", { class: "link small", href: upd.installer_url, target: "_blank", rel: "noopener", hidden: true }, "Download the full installer →");
  sections.splice(sections.length, 0, h("section", { class: "card stack", id: "updates" }, h("h2", {}, "App updates"),
    updMsg,
    upd.can_self_update ? toggle(!!s.auto_update_app, set("auto_update_app"), "Install updates automatically (checks every 30 minutes, only when nothing is being clipped or posted)")
      : h("p", { class: "hint" }, "Automatic updates work in the installed Windows app."),
    h("div", { class: "row wrap" },
      h("button", { class: "ghost", onclick: async (e) => {
        e.target.disabled = true;
        try {
          const r = await post("/api/app-update/check");
          const l = r.latest;
          if (!l.available) { updMsg.textContent = `You're on the newest version (${r.version}).`; updBtn.hidden = true; installerLink.hidden = true; }
          else if (l.needs_installer) { updMsg.textContent = `Version ${l.version} is available but needs the full installer (it adds new parts).`; installerLink.hidden = false; updBtn.hidden = true; }
          else { updMsg.textContent = `Version ${l.version} is available: ${l.message}`; updBtn.hidden = !r.can_self_update; }
        } catch (ex) { toast(ex.message); }
        e.target.disabled = false;
      } }, "Check for updates"),
      updBtn),
    installerLink,
    h("p", { class: "hint" }, "Quick updates download just the app's code (a few MB) and restart it in seconds. If an update ever fails to start, the app goes back to the installed version automatically.")));

  // ---- downloader
  sections.push(h("section", { class: "card stack" }, h("h2", {}, "Video downloader"),
    h("p", { class: "muted small" }, `Version ${dl.current}. YouTube changes often, and an old downloader stops working. Keep this on so it updates itself daily.`),
    toggle(!!s.auto_update_downloader, set("auto_update_downloader"), "Update automatically"),
    h("button", { class: "ghost", onclick: async (e) => {
      e.target.disabled = true;
      try { const r = await post("/api/downloader/update"); toast(r.updated ? `Updated to ${r.latest}` : `Up to date (${r.current})`); }
      catch (ex) { toast(ex.message); }
      e.target.disabled = false;
    } }, "Check for updates now")));

  if (s.desktop && "start_with_windows" in s) {
    sections.push(h("section", { class: "card stack" }, h("h2", {}, "Windows"),
      toggle(!!s.start_with_windows, set("start_with_windows"), "Start ZofaxClipping when Windows starts"),
      h("p", { class: "muted small" }, "Closing the window keeps ZofaxClipping running in the system tray (near the clock). It also stops the PC from going to sleep while automation is on.")));
  }
  sections.push(h("section", { class: "card stack" }, h("h2", {}, "This device"),
    h("p", { class: "muted small" }, `ZofaxClipping version ${window.ZOFAX_VERSION || "?"}`),
    h("button", { class: "ghost", onclick: () => { auth.clear(); location.reload(); } }, "Sign out on this device")));

  sections.unshift(h("section", { class: "card stack", id: "checkup" }, h("h2", {}, "Check everything"),
    h("p", { class: "muted small" }, "Tests the background engine, each channel's connection and plan, and whether clips can be found on TikTok and YouTube, and tells you what to fix."),
    h("button", { class: "primary", onclick: openCheckup }, "🩺 Run the check")));
  const wipeBox = h("section", { class: "card stack danger-zone", id: "wipe" });
  sections.push(wipeBox);
  drawWipe(wipeBox);

  root.replaceChildren(...sections, bar);
  if (params.get("section")) setTimeout(() => document.getElementById(params.get("section"))?.scrollIntoView({ behavior: "smooth" }), 100);

  async function save() {
    saveBtn.disabled = true;
    try {
      await put("/api/settings", changes);
      if (changes.access_token) auth.set(changes.access_token);
      for (const k of Object.keys(changes)) delete changes[k];
      bar.hidden = true; toast("Saved");
    } catch (e) { toast(e.message); saveBtn.disabled = false; }
  }
}

// ---------------------------------------------------------------- delete everything

async function drawWipe(box) {
  const w = await get("/api/wipe");
  const st = w.state;
  const ytVideos = w.youtube.reduce((n, c) => n + c.videos, 0);
  const needRelink = w.youtube.filter((c) => c.videos && !c.can_delete);
  const kids = [h("h2", {}, "Delete everything"),
    h("p", { class: "muted small" }, "Deletes every video ZofaxClipping posted to your YouTube channels, and every clip, video, topic and "
      + "stat saved in the app, and unlinks any TikTok/Instagram accounts. Your YouTube channels, niches, posting times and settings stay. Every channel's autopilot is switched off. This can't be undone.")];
  if (st.running) {
    kids.push(h("p", {}, h("b", {}, st.step), st.total ? ` ${st.done} of ${st.total}` : ""),
      h("div", { class: "progress" }, h("div", { class: "progress-fill", style: { width: `${st.total ? (st.done / st.total) * 100 : 10}%` } })));
    box.replaceChildren(...kids);
    setTimeout(() => box.isConnected && drawWipe(box), 1500);
    return;
  }
  kids.push(h("ul", { class: "list small" },
    w.youtube.map((c) => h("li", { class: "list-row" }, badge("youtube"), h("span", { class: "grow" }, c.name),
      h("span", {}, `${c.videos} posted video${c.videos === 1 ? "" : "s"}`),
      c.videos && !c.can_delete ? h("button", { class: "ghost sm", onclick: () => relink() }, "Re-link to allow deleting") : null)),
    h("li", { class: "list-row" }, h("span", { class: "grow" }, "On this PC"),
      h("span", {}, `${w.clips} clips · ${w.jobs} videos/jobs · ${w.topics} topics · ${w.scheduled} scheduled`))));
  if (needRelink.length) {
    kids.push(h("p", { class: "small warn-text" }, "ZofaxClipping was only allowed to upload, not to delete. Re-link "
      + needRelink.map((c) => c.name).join(", ") + ": tap the button, pick that same channel at Google, and allow “Manage your YouTube videos”."));
  }
  if (w.manual.length) kids.push(manualList(w.manual, "TikTok and Instagram don't let apps delete posts. Delete these yourself in the app (open each one → ⋯ → Delete):"));
  if (w.report) {
    const r = w.report;
    kids.push(h("details", { class: "small" }, h("summary", {}, `Last time (${new Date(r.at * 1000).toLocaleString()}): deleted ${r.youtube_deleted.length} YouTube videos`
        + (r.youtube_failed.length ? `, ${r.youtube_failed.length} failed` : "")),
      r.youtube_failed.length ? h("ul", { class: "list" }, r.youtube_failed.map((p) => h("li", {}, h("a", { class: "link", href: p.url, target: "_blank", rel: "noopener" }, p.title || p.url), " ", h("span", { class: "error" }, p.error)))) : null,
      r.manual.length ? manualList(r.manual, "Still to delete by hand on TikTok / Instagram:") : null));
  }
  kids.push(h("div", { class: "row end" }, h("button", { class: "danger", onclick: () => confirmWipe(ytVideos, needRelink.length) }, "Delete everything…")));
  box.replaceChildren(...kids);

  async function relink() {
    try {
      const { url } = await post("/api/oauth/youtube/start");
      openExternal(url);
      modal(h("div", { class: "stack" }, h("h2", {}, "Re-link the channel"),
        h("p", { class: "muted" }, "On Google's page, pick the same channel and allow everything it asks, including managing your videos."),
        h("button", { class: "primary", onclick: () => { closeModal(); drawWipe(box); } }, "I'm done")));
    } catch (e) { toast(e.message); }
  }

  function confirmWipe(n, blocked) {
    const typed = h("input", { class: "input", placeholder: "Type DELETE", autocomplete: "off" });
    const yt = h("input", { type: "checkbox", checked: n > 0 && !blocked });
    const err = h("p", { class: "error", hidden: true });
    const go = h("button", { class: "danger", onclick: async () => {
      go.disabled = true;
      try {
        await post("/api/wipe", { confirm: typed.value, delete_youtube: yt.checked });
        closeModal(); toast("Deleting…"); drawWipe(box);
      } catch (e) { err.textContent = e.message; err.hidden = false; go.disabled = false; }
    } }, "Delete everything");
    modal(h("div", { class: "stack" }, h("h2", {}, "Delete everything?"),
      h("p", {}, "This deletes all clips, videos, topics and stats in ZofaxClipping and switches every autopilot off."),
      n ? h("label", { class: "row" }, yt, h("span", {}, `Also delete the ${n} video${n === 1 ? "" : "s"} it posted on YouTube (online, permanently)`)) : null,
      blocked ? h("p", { class: "small warn-text" }, "Some channels need re-linking before their videos can be deleted. Untick the box to skip YouTube, or re-link first.") : null,
      h("p", { class: "muted small" }, "Can't be undone. Type DELETE to confirm."), typed, err,
      h("div", { class: "row end" }, h("button", { class: "ghost", onclick: closeModal }, "Cancel"), go)));
    typed.focus();
  }
}

function manualList(items, label) {
  return h("div", { class: "stack" }, h("p", { class: "small" }, label),
    h("ul", { class: "list small" }, items.map((p) => h("li", { class: "list-row" }, badge(p.platform),
      h("a", { class: "link grow ellipsis", href: p.url, target: "_blank", rel: "noopener" }, p.title || p.url),
      h("span", { class: "muted" }, p.account_name || "")))),
    h("div", { class: "row" }, h("button", { class: "ghost sm", onclick: () => copy(items.map((p) => p.url).join("\n")) }, "Copy all links")));
}
