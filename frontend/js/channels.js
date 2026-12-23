// Connected YouTube channels: connecting one, choosing its niche, switching between them.
import { get, openExternal, post, put } from "./api.js";
import { avatar, closeModal, field, h, modal, toast } from "./ui.js";

let cache = null;
export async function listChannels(fresh = true) {
  if (fresh || !cache) cache = await get("/api/autopilot");
  return cache;
}

// Start Google sign-in. Google shows its account and channel chooser every time, so the same Google account can
// add each of its channels (brand accounts) one by one.
export async function connectYouTube(onDone) {
  let before;
  try {
    before = new Set((await listChannels()).channels.map((c) => c.id));
    const { url } = await post("/api/oauth/youtube/start");
    openExternal(url);
  } catch (e) { return toast(e.message); }
  const done = async () => {
    closeModal();
    const meta = await listChannels();
    const added = meta.channels.find((c) => !before.has(c.id) && !c.niche) || meta.channels.find((c) => !c.niche);
    if (added) nichePicker(added, meta, onDone);
    else onDone && onDone();
  };
  modal(h("div", { class: "stack" }, h("h2", {}, "Connecting a YouTube channel…"),
    h("p", { class: "muted" }, "Finish on the Google page that opened:"),
    h("ol", { class: "steps" },
      h("li", {}, "Pick the Google account."),
      h("li", {}, "If that account has more than one channel, Google asks which one: pick the channel you want to connect."),
      h("li", {}, "Allow ZofaxClipping to upload and read stats.")),
    h("p", { class: "hint" }, "To add another channel later (on the same or a different Google account), tap Connect again and pick it."),
    h("button", { class: "primary", onclick: done }, "I'm done")));
}

// The niche list. Only “Ranking videos” for now; more niches come later.
export function nichePicker(ch, meta, onSaved) {
  const niches = Object.entries(meta.niches);
  let chosen = ch.niche || (niches.length === 1 ? niches[0][0] : null);
  const themeIn = h("input", { class: "input", value: ch.theme || "", maxlength: 80, placeholder: "e.g. Instant regret moments" });
  const cards = h("div", { class: "niche-list", role: "radiogroup" });
  const themeBox = h("div", { class: "stack" });
  const drawCards = () => {
    cards.replaceChildren(...niches.map(([key, n]) => h("button", {
      type: "button", role: "radio", "aria-checked": String(chosen === key), class: "niche-card" + (chosen === key ? " on" : ""),
      onclick: () => { chosen = key; drawCards(); },
    }, h("span", { class: "niche-radio" }), h("span", { class: "grow" }, h("b", {}, n.name), h("span", { class: "muted small" }, n.about),
      h("span", { class: "niche-eg" }, "e.g. “", n.example, "”")))),
    h("div", { class: "niche-card soon", "aria-disabled": "true" }, h("span", { class: "niche-radio" }),
      h("span", { class: "grow" }, h("b", {}, "More niches"), h("span", { class: "muted small" }, "Coming soon."))));
    const n = meta.niches[chosen];
    themeBox.replaceChildren(...(n ? [field(n.theme_label, themeIn, "Pick a subject with endless viral short clips. You can change it later."),
      h("div", { class: "chips" }, meta.themes.map((t) => h("button", { type: "button", class: "chip", onclick: () => { themeIn.value = t; } }, t)))] : []));
  };
  drawCards();
  const err = h("p", { class: "error", hidden: true });
  const save = h("button", { class: "primary", onclick: async () => {
    if (!chosen) { err.textContent = "Choose a niche."; err.hidden = false; return; }
    if (!themeIn.value.trim()) { err.textContent = "Say what the channel is about."; err.hidden = false; themeIn.focus(); return; }
    save.disabled = true;
    try {
      await put(`/api/autopilot/${ch.id}`, { niche: chosen, theme: themeIn.value.trim() });
      closeModal(); toast(`${ch.name}: niche saved`);
      onSaved && onSaved(ch.id);
    } catch (e) { err.textContent = e.message; err.hidden = false; }
    save.disabled = false;
  } }, "Save niche");
  modal(h("div", { class: "stack niche-picker" },
    h("div", { class: "row" }, avatar(ch.avatar, ch.name), h("div", { class: "grow" }, h("h2", {}, "Choose a niche"),
      h("div", { class: "muted small" }, ch.name))),
    h("p", { class: "muted small" }, "The niche decides what kind of videos the Autopilot makes for this channel."),
    cards, themeBox, err,
    h("div", { class: "row end" }, h("button", { class: "ghost", onclick: closeModal }, "Later"), save)));
}

// A row of channel chips that links each to `${base}channel=<id>`.
export function channelSwitcher(channels, current, base) {
  if (channels.length < 2) return null;
  return h("nav", { class: "chips channel-switch", "aria-label": "Channel" }, channels.map((c) =>
    h("a", { class: "chip" + (c.id === current ? " on" : ""), href: `${base}channel=${c.id}`, "aria-current": c.id === current ? "page" : null },
      avatar(c.avatar, c.name), h("span", {}, c.name))));
}

// The channel a page should show: ?channel=, else the last one opened, else the first.
export function pickChannel(channels, params) {
  const want = Number(params.get("channel")) || Number(localStorage.getItem("zofax.channel"));
  const ch = channels.find((c) => c.id === want) || channels[0] || null;
  if (ch) localStorage.setItem("zofax.channel", String(ch.id));
  return ch;
}
