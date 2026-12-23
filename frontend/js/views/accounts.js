import { del, get, openExternal, patch, post, put } from "../api.js";
import { refreshBadges } from "../app.js";
import { connectYouTube, listChannels, nichePicker } from "../channels.js";
import { PLATFORM, avatar, closeModal, confirmBox, copy, field, h, modal, num, seg, toast } from "../ui.js";

const KEYS = {
  youtube: [["google_client_id", "Client ID"], ["google_client_secret", "Client secret"]],
  tiktok: [["tiktok_client_key", "Client key"], ["tiktok_client_secret", "Client secret"]],
  instagram: [["instagram_app_id", "Instagram app ID"], ["instagram_app_secret", "Instagram app secret"]],
};
const NOTES = {
  youtube: "Until Google approves your app (a free audit), YouTube makes every upload private. You can switch them to public yourself in YouTube Studio.",
  tiktok: "Until TikTok approves your app, posts go up as “Only me”. You can choose Drafts instead, then tap Post in TikTok.",
  instagram: "Needs a Business or Creator Instagram account. Works for your own account right away.",
};

export async function render(root) {
  let channelMeta = { channels: [], niches: {}, themes: [] };
  async function draw() {
    const [accounts, platforms, settings, meta] = await Promise.all([get("/api/accounts"), get("/api/platforms"), get("/api/settings"), listChannels()]);
    channelMeta = meta;
    root.replaceChildren(...Object.keys(PLATFORM).filter((p) => p !== "twitch").map((p) => section(p, platforms[p], accounts.filter((a) => a.platform === p), settings)));
    refreshBadges();
  }

  function section(p, info, accts, settings) {
    const link = p === "youtube"
      ? h("button", { class: "primary-sm", onclick: () => connectYouTube(() => draw()) }, accts.length ? "+ Connect another channel" : "Connect a channel")
      : h("button", { class: "primary-sm", onclick: () => start(p, info) }, accts.length ? "+ Link another" : "Link account");
    return h("section", { class: "card" },
      h("div", { class: "card-head" }, h("h2", {}, h("span", { class: `pdot p-${p}` }), PLATFORM[p].name),
        info.configured ? link : h("button", { class: "ghost sm", onclick: () => setup(p, info, settings) }, "Set up")),
      !info.configured ? h("p", { class: "muted small" }, `To post to ${PLATFORM[p].name}, first add your free developer app keys. Tap Set up for step-by-step help.`) : null,
      accts.length ? h("ul", { class: "list" }, accts.map((a) => row(a))) : info.configured ? h("p", { class: "muted small" }, "No accounts linked yet.") : null,
      info.configured ? h("div", { class: "row" }, h("button", { class: "link sm", onclick: () => setup(p, info, settings) }, "Developer app settings")) : null,
      p === "youtube" && info.configured ? h("p", { class: "hint" }, "Connect as many channels as you like: on different Google accounts, or several channels (brand accounts) on the same one. "
        + "Google asks which channel each time you connect.") : null,
      h("p", { class: "hint" }, NOTES[p]));
  }

  function row(a) {
    const kids = [avatar(a.avatar, a.name),
      h("div", { class: "grow" }, h("b", {}, a.name, a.handle ? h("span", { class: "muted" }, " " + a.handle) : null),
        h("div", { class: "muted small" }, `${num(a.followers)} followers · ${num(a.posts)} posts · ${num(a.views)} views`),
        a.status === "reauth" ? h("div", { class: "small error" }, "Needs re-linking: " + (a.error || "access expired")) : null,
        a.platform === "youtube" ? nicheLine(a) : null,
        a.private_posts ? h("div", { class: "small warn-text" }, `${a.private_posts} post${a.private_posts > 1 ? "s" : ""} went up private (app not approved yet)`) : null)];
    const actions = h("div", { class: "row wrap" });
    if (a.platform === "tiktok") {
      actions.append(seg([["direct", "Post"], ["draft", "Drafts"]], (a.data || {}).mode || "direct", async (m) => {
        await patch(`/api/accounts/${a.id}`, { mode: m }); toast(m === "draft" ? "Clips will go to your TikTok drafts" : "Clips will be posted directly");
      }));
    }
    if (a.status === "reauth") actions.append(h("button", { class: "primary-sm", onclick: () => start(a.platform, { configured: true }) }, "Re-link"));
    actions.append(
      h("button", { class: "ghost sm", onclick: async () => { try { await post(`/api/accounts/${a.id}/refresh`); toast("Updated"); draw(); } catch (e) { toast(e.message); } } }, "Refresh"),
      h("button", { class: "ghost sm danger-text", onclick: async () => {
        if (await confirmBox(`Unlink ${a.name}? Scheduled posts to it are cancelled. Already-posted clips stay up.`, "Unlink", true)) { await del(`/api/accounts/${a.id}`); draw(); }
      } }, "Unlink"));
    return h("li", { class: "account-row" }, h("div", { class: "row grow-row" }, ...kids), actions);
  }

  function nicheLine(a) {
    const ch = channelMeta.channels.find((c) => c.id === a.id);
    if (!ch) return null;
    return h("div", { class: "small" }, ch.niche
      ? [h("span", { class: "pill" }, ch.niche_name), " ", ch.theme, " · ", h("a", { class: "link", href: `#home?channel=${a.id}` }, ch.enabled ? "Autopilot on →" : "Autopilot off →")]
      : h("button", { class: "link sm warn-text", onclick: () => nichePicker(ch, channelMeta, () => draw()) }, "Choose this channel's niche →"));
  }

  function igTokenBox() {
    const input = h("input", { class: "input", type: "password", autocomplete: "off", placeholder: "EAA… or IGAA…" });
    const igId = h("input", { class: "input", inputmode: "numeric", placeholder: "Instagram account ID (optional, e.g. 1784…)" });
    const fbId = h("input", { class: "input", placeholder: "Meta App ID (optional)" });
    const fbSecret = h("input", { class: "input", type: "password", autocomplete: "off", placeholder: "Meta App secret (optional)" });
    const msg = h("p", { class: "small", style: "color: var(--danger, #ff5d5d)", hidden: true });
    const btn = h("button", { type: "button", class: "primary-sm", onclick: async () => {
      if (!input.value.trim()) return toast("Paste the token first");
      btn.disabled = true; msg.hidden = true;
      try {
        if (fbId.value.trim() || fbSecret.value.trim()) {
          await put("/api/settings", { facebook_app_id: fbId.value.trim(), ...(fbSecret.value.trim() ? { facebook_app_secret: fbSecret.value.trim() } : {}) });
        }
        const r = await post("/api/accounts/instagram/token", { token: input.value.trim(), ig_user_id: igId.value.trim() || null });
        toast(`Linked ${r.name}`); closeModal(); draw();
      } catch (e) { msg.textContent = e.message; msg.hidden = false; toast(e.message); }
      btn.disabled = false;
    } }, "Link with token");
    return h("div", { class: "field" }, h("span", { class: "field-label" }, "Quick link: paste an access token"),
      h("p", { class: "hint" }, "In Meta's dashboard: Instagram use case → API setup → 2. Generate access tokens → Generate token next to your account. "
        + "Paste the token (starts with EAA or IGAA). For EAA tokens, also enter the Instagram account ID shown under your account, and "
        + "(optional) your Meta app's App ID + App secret from App settings → Basic so the token lasts 60 days and renews itself."),
      input, igId, h("div", { class: "grid-2" }, fbId, fbSecret),
      msg, h("div", { class: "row end" }, btn));
  }

  function verifyBox(settings) {
    const status = h("div", { class: "small muted" });
    const refresh = async () => {
      const files = await get("/api/verify-files");
      status.replaceChildren(...(files.length ? files.map((f) => h("div", {}, "✓ Serving ", h("a", { class: "link", href: f.url, target: "_blank", rel: "noopener" }, f.name))) : ["No verification file yet."]));
    };
    const input = h("input", { type: "file", accept: ".txt,.html", hidden: true, onchange: async () => {
      const file = input.files[0];
      if (!file) return;
      try {
        const r = await post("/api/verify-files", { name: file.name, content: (await file.text()).trim() });
        toast("Uploaded. Now click Verify in TikTok."); refresh();
      } catch (e) { toast(e.message); }
      input.value = "";
    } });
    refresh();
    return h("div", { class: "field" }, h("span", { class: "field-label" }, "Verify your address (TikTok “URL properties”)"),
      h("p", { class: "hint" }, `In TikTok: URL properties → add a URL prefix → enter ${settings.public_url || "your https address"}/ → download the file. Upload it here, then click Verify in TikTok.`),
      h("div", { class: "row" }, h("button", { type: "button", class: "ghost sm", onclick: () => input.click() }, "Upload verification file"), input),
      status);
  }

  async function start(p, info) {
    try {
      const { url } = await post(`/api/oauth/${p}/start`);
      openExternal(url);
      modal(h("div", { class: "stack" }, h("h2", {}, `Linking ${PLATFORM[p].name}…`),
        h("p", { class: "muted" }, "Finish signing in on the page that opened. Then come back here."),
        h("button", { class: "primary", onclick: () => { closeModal(); draw(); } }, "I'm done")));
    } catch (e) { toast(e.message); }
  }

  function setup(p, info, settings) {
    const inputs = KEYS[p].map(([k, label]) => [k, h("input", { class: "input", type: k.includes("secret") ? "password" : "text", autocomplete: "off",
      placeholder: k.includes("secret") && settings[k] ? "•••••• (saved, type to replace)" : "", value: !k.includes("secret") ? settings[k] || "" : "" }), label]);
    const steps = {
      youtube: ["Go to console.cloud.google.com and create a project (free).", "Search for and enable “YouTube Data API v3”, then also enable “YouTube Analytics API” (for exact monetization numbers).",
        "☰ → APIs & Services → OAuth consent screen → Get started: name it, Audience External. Then Audience → add your Google account as a test user, and click Publish app (so access doesn't expire after 7 days).",
        "Clients (or Credentials) → Create client → Web application. Under Authorized redirect URIs, add the address below. Copy the Client ID and secret it shows.", "Paste the Client ID and secret here."],
      tiktok: ["Go to developers.tiktok.com, log in and create an app.", "Add the products “Login Kit” and “Content Posting API” (turn on Direct Post).",
        "Add the scopes user.info.basic, user.info.stats, video.publish, video.upload, video.list.", "Set the redirect URI below (it must be https).", "Paste the Client key and secret here."],
      instagram: ["Switch your Instagram to a Professional (Business or Creator) account in the Instagram app.", "Go to developers.facebook.com → My Apps → Create app → Other → Business.",
        "Add the “Instagram” product → API setup with Instagram login. Add your Instagram account as a tester and accept the invite in Instagram (Settings → Website permissions → Apps).",
        "Under “Set up Instagram business login”, add the redirect URI below.", "Paste the Instagram app ID and secret here (not the Facebook app ID)."],
    }[p];
    const err = h("p", { class: "error", hidden: true });
    modal(h("form", { class: "stack", onsubmit: async (e) => {
      e.preventDefault();
      const body = {};
      for (const [k, el] of inputs) if (el.value.trim()) body[k] = el.value.trim();
      try { await put("/api/settings", body); closeModal(); toast("Saved"); draw(); } catch (ex) { err.textContent = ex.message; err.hidden = false; }
    } },
    h("h2", {}, `Set up ${PLATFORM[p].name}`),
    h("ol", { class: "steps" }, steps.map((s) => h("li", {}, s))),
    h("div", { class: "field" }, h("span", { class: "field-label" }, "Redirect URI"),
      h("div", { class: "row" }, h("code", { class: "code grow" }, info.redirect_uri), h("button", { type: "button", class: "ghost sm", onclick: () => copy(info.redirect_uri) }, "Copy"))),
    p === "tiktok" ? verifyBox(settings) : null,
    p === "instagram" ? igTokenBox() : null,
    info.needs_https ? h("p", { class: "small warn-text" }, `${PLATFORM[p].name} only accepts https addresses. Set up phone access in Settings first, so this becomes an https address.`) : null,
    inputs.map(([, el, label]) => field(label, el)),
    err,
    h("div", { class: "row end" }, h("button", { type: "button", class: "ghost", onclick: closeModal }, "Cancel"), h("button", { class: "primary-sm", type: "submit" }, "Save"))));
  }

  await draw();
  const onFocus = () => draw().catch(() => {});
  window.addEventListener("focus", onFocus);
  return () => window.removeEventListener("focus", onFocus);
}

