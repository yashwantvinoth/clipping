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

// Good default times for n posts a day (the PC's clock). Spread out, leaning to the afternoon/evening.
const DEFAULT_TIMES = {
  1: ["17:00"], 2: ["12:00", "18:00"], 3: ["11:00", "15:00", "19:00"], 4: ["10:00", "13:00", "16:00", "19:00"],
  5: ["09:00", "12:00", "15:00", "18:00", "21:00"], 6: ["09:00", "11:30", "14:00", "16:30", "19:00", "21:30"],
};
const defaultTimes = (n) => DEFAULT_TIMES[n] || Array.from({ length: n }, (_, i) => `${String(8 + Math.round(i * 14 / Math.max(n - 1, 1))).padStart(2, "0")}:00`);

// "How many times a day?" plus one exact time per post. Returns { el, value() → ["HH:MM", …] }.
export function timesEditor(initial = [], onChange) {
  let times = initial.length ? [...initial] : defaultTimes(2);
  const count = h("select", { class: "input", "aria-label": "Posts per day", onchange: () => {
    const n = Number(count.value);
    const d = defaultTimes(n);
    times = n <= times.length ? times.slice(0, n) : [...times, ...d.filter((t) => !times.includes(t))].slice(0, n);
    while (times.length < n) times.push(d[times.length] || "12:00");
    draw(); onChange && onChange();
  } }, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((n) => h("option", { value: n, selected: n === times.length }, `${n} time${n > 1 ? "s" : ""} a day`)));
  const list = h("div", { class: "time-list" });
  const draw = () => list.replaceChildren(...times.map((t, i) => h("label", { class: "time-item" },
    h("span", { class: "muted small" }, `Post ${i + 1}`),
    h("input", { class: "input", type: "time", value: t, required: true, oninput: (e) => { times[i] = e.target.value; onChange && onChange(); } }))));
  draw();
  const el = h("div", { class: "stack times-editor" },
    field("How many times a day should it post?", count),
    h("div", { class: "field" }, h("span", { class: "field-label" }, "At what time exactly?"), list,
      h("span", { class: "hint" }, "Times are on your PC's clock (where ZofaxClipping runs). Each video goes up at exactly one of these times.")));
  return { el, value: () => times.filter(Boolean) };
}

// The niche list. Only “Ranking videos” for now; more niches come later.
export function nichePicker(ch, meta, onSaved) {
  const niches = Object.entries(meta.niches);
  let chosen = ch.niche || (niches.length === 1 ? niches[0][0] : null);
  const themeIn = h("input", { class: "input", value: ch.theme || "", maxlength: 80, placeholder: "Empty = every subject" });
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
    themeBox.replaceChildren(...(n ? [field(h("span", {}, n.theme_label, " ", h("span", { class: "pill" }, "optional")), themeIn,
      "Leave it empty for a channel about everything: each Short gets a different subject, and the Autopilot makes more of the subjects that do best. Or pick one subject to stick to."),
      h("div", { class: "chips" },
        h("button", { type: "button", class: "chip", onclick: () => { themeIn.value = ""; } }, "✦ Every subject"),
        meta.themes.map((t) => h("button", { type: "button", class: "chip", onclick: () => { themeIn.value = t; } }, t)))] : []));
  };
  drawCards();
  const times = timesEditor(ch.post_times || []);
  const err = h("p", { class: "error", hidden: true });
  const save = h("button", { class: "primary", onclick: async () => {
    if (!chosen) { err.textContent = "Choose a niche."; err.hidden = false; return; }
    const t = times.value();
    if (!t.length || new Set(t).size !== t.length) { err.textContent = "Give each post its own time."; err.hidden = false; return; }
    save.disabled = true;
    try {
      await put(`/api/autopilot/${ch.id}`, { niche: chosen, theme: themeIn.value.trim(), post_times: t });
      closeModal(); toast(`${ch.name}: saved. Posts ${t.length}× a day at ${t.join(", ")}`);
      onSaved && onSaved(ch.id);
    } catch (e) { err.textContent = e.message; err.hidden = false; }
    save.disabled = false;
  } }, "Save");
  modal(h("div", { class: "stack niche-picker" },
    h("div", { class: "row" }, avatar(ch.avatar, ch.name), h("div", { class: "grow" }, h("h2", {}, ch.niche ? "Channel settings" : "Set up this channel"),
      h("div", { class: "muted small" }, ch.name))),
    h("p", { class: "muted small" }, "The niche decides what kind of videos the Autopilot makes for this channel."),
    cards, themeBox,
    h("h3", { class: "picker-sub" }, "When to post"), times.el, err,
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
