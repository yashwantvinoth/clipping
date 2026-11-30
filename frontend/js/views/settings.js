import { auth, get, post, put } from "../api.js";
import { copy, field, h, toast, toggle } from "../ui.js";

const MODELS = [["tiny", "Tiny: fastest, rough captions"], ["base", "Base: fast, good (default)"], ["small", "Small: slower, better"],
  ["medium", "Medium: slow, great"], ["large-v3", "Large: slowest, best (GPU recommended)"]];

export async function render(root, params) {
  const s = await get("/api/settings");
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
      h("p", { class: "muted small" }, "Approved clips are spread out so your accounts don't look spammy."),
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

  if (s.desktop && "start_with_windows" in s) {
    sections.push(h("section", { class: "card stack" }, h("h2", {}, "Windows"),
      toggle(!!s.start_with_windows, set("start_with_windows"), "Start ZofaxClipping when Windows starts"),
      h("p", { class: "muted small" }, "Closing the window keeps ZofaxClipping running in the system tray (near the clock). It also stops the PC from going to sleep while automation is on.")));
  }
  sections.push(h("section", { class: "card stack" }, h("h2", {}, "This device"),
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
