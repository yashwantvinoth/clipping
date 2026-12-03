import { auth, get, post, put } from "../api.js";
import { badge, copy, field, h, toast, toggle } from "../ui.js";

const GB = (b) => (b / 1e9).toFixed(b >= 1e10 ? 0 : 1) + " GB";

async function pushState() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) return { supported: false };
  const reg = await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.getSubscription();
  return { supported: true, reg, sub, permission: Notification.permission };
}

const MODELS = [["tiny", "Tiny: fastest, rough captions"], ["base", "Base: fast, good (default)"], ["small", "Small: slower, better"],
  ["medium", "Medium: slow, great"], ["large-v3", "Large: slowest, best (GPU recommended)"]];

export async function render(root, params) {
  const [s, notif, styles, store, dl, sched, upd] = await Promise.all([
    get("/api/settings"), get("/api/notifications?limit=1"), get("/api/caption-styles"), get("/api/storage"), get("/api/downloader"),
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
        "Also used as the sign-in return address for TikTok and Instagram."),
      s.public_url ? h("div", { class: "row" }, h("code", { class: "code grow" }, s.public_url), h("button", { class: "ghost sm", onclick: () => copy(s.public_url) }, "Copy")) : null),

    h("section", { class: "card stack" }, h("h2", {}, "Posting schedule"),
      toggle(!!s.smart_schedule, set("smart_schedule"), "Smart schedule: post at the best times for views"),
      h("p", { class: "hint" }, "Starts with the typical best hours for each platform, then learns your own best hours from your stats (after about 12 posts). The daily limits and gap below still apply."),
      sched.accounts.length ? h("ul", { class: "list small" }, sched.accounts.map((a) => h("li", { class: "list-row" },
        h("span", { class: "grow" }, badge(a.platform), " ", a.name),
        h("span", { class: "mono" }, a.hours.map(hourLabel).join(" · ")),
        h("span", { class: "tag" + (a.source === "learned" ? " tag-you" : "") }, a.source === "learned" ? "Learned" : "Typical")))) : null,
      toggle(!!s.tiktok_min_60, set("tiktok_min_60"), "When auto-posting, only send clips of 1 minute or more to TikTok"),
      h("p", { class: "hint" }, "TikTok's Creator Rewards only pays for videos over 1 minute. Shorter clips still go to YouTube and Instagram."),
      h("p", { class: "muted small" }, "With smart schedule off, approved clips are spread out within these hours:"),
      h("div", { class: "grid-2" },
        field("Minutes between posts (per account)", num("posting_gap_minutes", { min: 0, max: 1440 })),
        field("Default hashtags", text("default_hashtags")),
        field("Post from", hours("posting_start_hour")),
        field("Post until", hours("posting_end_hour"))),
      h("div", { class: "grid-3" },
        field("YouTube posts / day", num("daily_cap_youtube", { min: 0, max: 50 }), "Free API limit is about 6"),
        field("TikTok posts / day", num("daily_cap_tiktok", { min: 0, max: 50 })),
        field("Instagram posts / day", num("daily_cap_instagram", { min: 0, max: 50 }), "Instagram allows 50"))),

    h("section", { class: "card stack" }, h("h2", {}, "Automation"),
      toggle(!!s.automation_enabled, async (v) => { await post("/api/automation", { enabled: v }); toast(v ? "Automation on" : "Automation paused"); }, "Watch channels and post automatically"),
      h("div", { class: "grid-3" },
        field("Check channels every (minutes)", num("poll_minutes", { min: 2, max: 240 })),
        field("Skip videos shorter than (min)", num("min_video_minutes", { min: 0, max: 60, step: 0.5 })),
        field("Skip videos longer than (min)", num("max_video_minutes", { min: 5, max: 1440 }))),
      h("button", { class: "ghost", onclick: async () => { await post("/api/automation/run"); toast("Checking channels and posting now…"); } }, "Run now")),

    h("section", { class: "card stack" }, h("h2", {}, "Caption quality"),
      field("Speech recognition model", h("select", { class: "input", disabled: locked.has("whisper_model"), onchange: (e) => set("whisper_model")(e.target.value) },
        MODELS.map(([v, l]) => h("option", { value: v, selected: s.whisper_model === v }, l))), "Bigger models are downloaded the first time they're used.")),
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

  // ---- captions
  sections.splice(4, 0, h("section", { class: "card stack" }, h("h2", {}, "Captions"),
    h("div", { class: "caption-styles" }, Object.entries(styles).map(([k, label]) => h("button", {
      type: "button", class: "cap-style cap-" + k + (s.caption_style === k ? " on" : ""), "data-style": k,
      onclick: (e) => { document.querySelectorAll(".cap-style").forEach((b) => b.classList.toggle("on", b === e.currentTarget)); set("caption_style")(k); },
    }, h("span", { class: "cap-preview" }, "THIS IS ", h("span", { class: "cap-hl" }, "HUGE")), h("span", { class: "small" }, label)))),
    toggle(!!s.title_card, set("title_card"), "Show the clip's hook title at the top for the first few seconds"),
    h("p", { class: "hint" }, "Applies to new clips. Each channel can override this in its settings.")));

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
    [["claude-opus-5-5", "Claude Opus 5.5: best picks (default)"], ["claude-sonnet-5-5", "Claude Sonnet 5.5: cheaper"], ["claude-haiku-5-5", "Claude Haiku 5.5: cheapest"]]
      .map(([v, l]) => h("option", { value: v, selected: s.ai_model === v }, l)));
  sections.splice(5, 0, h("section", { class: "card stack" }, h("h2", {}, "Smart clips (AI)"),
    h("p", { class: "muted small" }, "Optional. With an Anthropic API key, Claude reads each transcript, picks the most viral moments and writes the titles, captions and hashtags. "
      + "Without a key, the free built-in picker is used. Roughly a few cents per hour of video with Opus, less with Sonnet or Haiku."),
    field("Anthropic API key", aiKey, "Get one at console.anthropic.com → API keys. Stored only on your PC."),
    field("Model", aiModel),
    toggle(!!s.ai_enabled, set("ai_enabled"), "Use Smart clips when a key is set"),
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
