// Setup guide, per channel: niche, warm-up, branding, description. After that the Autopilot does the rest.
import { get, openExternal, put } from "../api.js";
import { refreshBadges } from "../app.js";
import { channelSwitcher, connectYouTube, listChannels, nichePicker, pickChannel } from "../channels.js";
import { copy, empty, h } from "../ui.js";

const STUDIO = "https://studio.youtube.com";

export async function render(root, params) {
  let brandName = "", email = "";
  async function draw() {
    const meta = await listChannels();
    const ch = pickChannel(meta.channels, params);
    if (!ch) {
      root.replaceChildren(empty("Connect a YouTube channel first", "Each channel has its own setup guide. Connect one (new or old), choose its niche, then follow the steps here.",
        meta.youtube_ready ? h("button", { class: "primary-sm", onclick: () => connectYouTube((id) => { location.hash = `#setup?channel=${id || ""}`; draw(); }) }, "+ Connect a YouTube channel")
          : h("a", { class: "button primary-sm", href: "#accounts" }, "Set up YouTube first →")));
      return;
    }
    const base = `/api/autopilot/${ch.id}`;
    const [s, ap] = await Promise.all([get(`${base}/setup`), get(base)]);
    brandName = brandName || s.brand_name; email = email || s.email;
    const kit = await get(`${base}/brand?name=${encodeURIComponent(brandName)}&email=${encodeURIComponent(email)}`);
    const done = s.done;
    const mark = (key, v = true) => async () => { await put(`${base}/setup`, { done: { [key]: v } }); refreshBadges(); draw(); };
    const doneBtn = (key, label = "Done ✓") => done[key]
      ? h("button", { class: "ghost sm", onclick: mark(key, false) }, "Undo")
      : h("button", { class: "primary-sm", onclick: mark(key) }, label);
    const total = s.required.length, left = s.left;
    const step = (key, title, body, { disabled = false, optional = false } = {}) =>
      h("li", { class: "card guide-step" + (done[key] ? " done" : "") + (disabled ? " locked" : "") + (optional ? " optional" : ""), "data-step": key },
        h("div", { class: "gs-head" }, h("span", { class: "gs-num" }), h("h3", {}, title), optional ? h("span", { class: "pill" }, "optional") : null),
        h("div", { class: "gs-body stack" }, body));

    const reload = () => { brandName = ""; draw(); };
    const pick = (v) => async () => { await put(`${base}/setup`, { channel: v }); refreshBadges(); draw(); };

    // branding
    const nameIn = h("input", { class: "input", value: brandName || kit.name, maxlength: 80 });
    const emailIn = h("input", { class: "input", type: "email", value: email, placeholder: "Optional: an email for the description", maxlength: 120 });
    const refresh = h("button", { class: "ghost sm", onclick: async () => {
      brandName = nameIn.value.trim(); email = emailIn.value.trim();  // name is typed in the Brand step
      await put(`${base}/setup`, { brand_name: brandName, email }); draw();
    } }, "Update description");

    const steps = [
      step("niche", "Pick the channel's niche", [
        h("p", {}, "The single most important choice. Ranking videos are one of the most viral formats on Shorts: a topic, then 4 to 6 viral clips about it, counted down."),
        ap.config.niche ? h("p", {}, h("b", {}, ch.niche_name), " · ", ap.config.theme || "Every subject (the best performers get more videos)")
          : h("p", { class: "muted small" }, "Not chosen yet."),
        h("p", { class: "muted small" }, "Stick to one subject, or leave it open and each Short gets a different subject. You can change it later."),
        h("button", { class: done.niche ? "ghost sm" : "primary-sm", onclick: () => nichePicker(ch, meta, reload) }, done.niche ? "Change niche" : "Choose niche")]),

      step("channel", "Use an old channel, or start a new one?", [
        h("p", {}, "An aged channel (one you've had for years, even an empty one) is better than a brand new one: it usually gets pushed straight away and needs no warm-up."),
        h("p", { class: "muted small" }, "Only use an old channel if it has no strikes or violations (you'll check that in step 5)."),
        h("div", { class: "seg" },
          h("button", { type: "button", class: s.channel === "aged" ? "on" : "", onclick: pick("aged") }, "I have an old channel"),
          h("button", { type: "button", class: s.channel === "new" ? "on" : "", onclick: pick("new") }, "New channel"))]),

      s.channel !== "aged" && step("warmup1", "Warm-up, day 1", [
        h("p", {}, "New channels that post straight away often get stuck at 0 views. Show YouTube you're a real person first:"),
        h("ul", { class: "ticks" },
          h("li", {}, "Scroll YouTube and Shorts for 30 to 60 minutes, like a normal viewer."),
          h("li", {}, "Like some videos and leave a few comments."),
          h("li", {}, "Subscribe to a few channels (anyone, it doesn't matter who).")),
        h("p", { class: "muted small" }, "Do it signed in to the channel you'll post on, on your phone or PC."),
        doneBtn("warmup1", "I did this today ✓")], { disabled: !s.channel }),

      s.channel !== "aged" && step("warmup2", "Warm-up, day 2", [
        h("p", {}, "The next day, do the same again: another 30 to 60 minutes of watching, a few likes and comments."),
        s.warmup2_after ? h("p", { class: "warn-text small" }, `Come back tomorrow (from ${new Date(s.warmup2_after * 1000).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" })}).`) : null,
        s.warmup2_after && !done.warmup2 ? null : doneBtn("warmup2", "I did day 2 ✓")], { disabled: !done.warmup1 }),

      step("eligibility", "Check the channel has no violations", [
        h("p", {}, "In YouTube Studio: Settings → Channel → Feature eligibility. “Standard features” must be enabled (it says the channel is free of Community Guidelines strikes)."),
        h("p", { class: "muted small" }, "If an old channel has a violation, start a fresh channel instead."),
        h("div", { class: "row" }, h("button", { class: "ghost sm", onclick: () => openExternal(STUDIO) }, "Open YouTube Studio ↗"), doneBtn("eligibility", "It's enabled ✓"))]),

      step("intermediate", "Intermediate features (optional for now)", [
        h("p", {}, "Needed later to get monetized: verify a phone number in the same Feature eligibility page."),
        h("p", { class: "muted small" }, "A phone number can only verify 2 channels a year, so it's fine to wait until the channel has some momentum. Verifying early may make it look more legit."),
        doneBtn("intermediate", "Verified ✓")], { optional: true }),

      step("brand", "Brand the channel (5 to 10 minutes, don't overthink it)", [
        h("p", { class: "field-label" }, "Name: something about your niche. Pick one or write your own:"),
        h("div", { class: "chips" }, kit.names.map((n) => h("button", { type: "button", class: "chip" + (n === nameIn.value ? " on" : ""), onclick: () => { nameIn.value = n; } }, n))),
        nameIn,
        h("p", { class: "field-label" }, "Profile picture: paste this into ChatGPT (or any image AI) and use what it makes:"),
        h("div", { class: "copybox" }, h("p", { class: "small" }, kit.pfp_prompt), h("button", { class: "ghost sm", onclick: () => copy(kit.pfp_prompt) }, "Copy")),
        h("p", { class: "field-label" }, "Banner"), h("p", { class: "muted small" }, kit.banner_tip),
        h("div", { class: "row" }, h("button", { class: "ghost sm", onclick: () => openExternal(STUDIO) }, "YouTube Studio → Customization ↗"),
          done.brand ? doneBtn("brand") : h("button", { class: "primary-sm", onclick: async () => {
            brandName = nameIn.value.trim();
            await put(`${base}/setup`, { brand_name: brandName, done: { brand: true } }); refreshBadges(); draw();
          } }, "Done ✓"))], { disabled: !ap.config.niche }),

      step("description", "Write the channel description", [
        h("p", {}, "This one matters a bit more: say what the channel is in the first line, add a contact email if you're comfortable, and a short copyright note."),
        h("p", { class: "muted small" }, `For “${brandName || kit.name}” (change the name in the step above).`), emailIn,
        h("div", { class: "copybox" }, h("pre", { class: "small" }, kit.description), h("div", { class: "row" }, refresh, h("button", { class: "primary-sm", onclick: () => copy(kit.description) }, "Copy"))),
        h("p", { class: "muted small" }, "Paste it in YouTube Studio → Customization → Basic info → Description."),
        doneBtn("description", "Pasted it ✓")], { disabled: !ap.config.niche }),

      step("start", "Turn on the Autopilot", [
        h("p", {}, "From here it's automatic: it picks viral topics, finds the most-viewed clips, ranks them with a two-line coloured title, renders the video and posts it at good times."),
        h("p", { class: "muted small" }, "Keep “Check videos before posting” on at first: you'll approve each video in Review, and can edit any of them in the video editor."),
        h("a", { class: "button primary-sm", href: `#home?channel=${ch.id}` }, done.start ? "Open Autopilot →" : "Go to the Autopilot →")], { optional: true }),
    ].filter(Boolean);

    let i = 0;
    const numbered = steps.map((el) => { el.querySelector(".gs-num").textContent = el.classList.contains("done") ? "✓" : String(++i); return el; });
    root.replaceChildren(
      channelSwitcher(meta.channels, ch.id, "#setup?") || "",
      h("section", { class: "card" },
        h("div", { class: "card-head" }, h("div", {}, h("h2", {}, `Set up ${ch.name}`),
          h("div", { class: "muted small" }, "You do these once per channel (about 2 days for a new one). Then the Autopilot does everything else.")),
          h("span", { class: "muted" }, `${total - left} of ${total} done`)),
        h("div", { class: "progress" }, h("div", { class: "progress-fill", style: { width: `${(total - left) / total * 100}%` } }))),
      h("ol", { class: "guide" }, numbered),
      h("section", { class: "card stack" }, h("h2", {}, "How to tell if it's working"),
        h("p", {}, "Only two numbers really matter. Both are in YouTube Studio → your Short → Analytics; ZofaxClipping shows them on the Performance page."),
        h("ul", { class: "ticks" },
          h("li", {}, h("b", {}, "Average view duration: aim for 100% or more "), "of the video's length (people watch it all and rewatch). Low? The clips weren't good enough: research better ones."),
          h("li", {}, h("b", {}, "Swipe-away rate: aim for 20% or less. "), "High? Use a stronger topic, a clear two-line title, and open with a clip that got millions of views.")),
        h("p", { class: "muted small" }, "Stuck at 0 views usually isn't a shadowban: it's the videos. Keep posting, keep improving topics and clips."),
        h("p", { class: "muted small" }, "Every clip is credited to its creator in the description. Remove any clip its owner asks you to.")));
  }

  await draw();
}
