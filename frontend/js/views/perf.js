// Performance: the two numbers that decide whether a Short gets pushed, for every Autopilot video.
import { get, post, withToken } from "../api.js";
import { listChannels } from "../channels.js";
import { avatar, empty, h, num, toast, when } from "../ui.js";

export async function render(root, params) {
  let channel = Number(params.get("channel")) || null;  // null = all channels
  async function draw() {
    const [p, meta] = await Promise.all([get(`/api/performance${channel ? "?channel=" + channel : ""}`), listChannels()]);
    const chans = meta.channels;
    const s = p.summary;
    const refresh = h("button", { class: "ghost sm", onclick: async () => {
      refresh.disabled = true; refresh.textContent = "Refreshing…";
      try { await post("/api/stats/refresh"); toast("Updated"); draw(); } catch (e) { toast(e.message); refresh.disabled = false; }
    } }, "↻ Refresh stats");
    const pct = (v) => (v == null ? "–" : `${Math.round(v)}%`);
    const kids = [
      chans.length > 1 ? h("nav", { class: "chips channel-switch", "aria-label": "Channel" },
        h("button", { type: "button", class: "chip" + (!channel ? " on" : ""), onclick: () => { channel = null; draw(); } }, "All channels"),
        chans.map((c) => h("button", { type: "button", class: "chip" + (c.id === channel ? " on" : ""), onclick: () => { channel = c.id; draw(); } },
          avatar(c.avatar, c.name), h("span", {}, c.name)))) : "",
      h("div", { class: "tiles" },
        tile("Videos posted", num(s.posted)), tile("Views", num(s.views)),
        tile("Avg view duration", pct(s.avg_avd_pct), s.avg_avd_pct == null ? "" : s.avg_avd_pct >= 100 ? "good" : s.avg_avd_pct >= 80 ? "" : "bad"),
        tile("Avg swiped away", pct(s.avg_swipe), s.avg_swipe == null ? "" : s.avg_swipe <= 20 ? "good" : "bad")),
      h("section", { class: "card stack" },
        h("div", { class: "card-head" }, h("h2", {}, "What to aim for"), refresh),
        h("div", { class: "two-col" },
          h("div", { class: "target" }, h("b", {}, "Average view duration ≥ 100%"), h("p", { class: "muted small" }, p.tips.avd)),
          h("div", { class: "target" }, h("b", {}, "Swiped away ≤ 20%"), h("p", { class: "muted small" }, p.tips.swipe)))),
    ];
    if (p.subjects?.length) {
      const top = p.subjects[0].avg_views || 1;
      kids.push(h("section", { class: "card stack" }, h("div", { class: "card-head" }, h("h2", {}, "Best subjects"),
        h("span", { class: "muted small" }, "Channels without a fixed subject make more of the top ones")),
        h("ul", { class: "list subj-list" }, p.subjects.slice(0, 10).map((x) => h("li", { class: "subj-row" },
          h("span", { class: "grow ellipsis" }, x.subject),
          h("span", { class: "subj-bar" }, h("span", { style: { width: `${Math.max(4, (x.avg_views / top) * 100)}%` } })),
          h("span", { class: "small nowrap" }, `${num(x.avg_views)} avg · ${x.videos} video${x.videos > 1 ? "s" : ""}`))))));
    }
    if (!p.posts.length) {
      kids.push(empty("No posted videos yet", "Once the Autopilot's videos are live, their numbers show up here (YouTube takes about 2 days to report view duration)."));
    } else {
      kids.push(h("section", { class: "card" }, h("h2", {}, "Your videos"),
        h("ul", { class: "list perf-list" }, p.posts.map((r) => {
          const swipe = h("input", { class: "input perf-swipe", type: "number", min: 0, max: 100, step: 1, value: r.swipe_pct ?? "",
            placeholder: "–", title: "Swiped away % from YouTube Studio",
            onchange: async () => {
              await post(`/api/posts/${r.id}/swipe`, { pct: swipe.value === "" ? null : Number(swipe.value) });
              toast("Saved"); draw();
            } });
          return h("li", { class: "perf-row" },
            r.thumb_url ? h("img", { class: "thumb-tall-sm", src: withToken(r.thumb_url), alt: "" }) : h("span", { class: "thumb-tall-sm" }),
            h("div", { class: "grow" },
              h("div", { class: "ellipsis" }, r.title),
              h("div", { class: "muted small" }, !channel && chans.length > 1 && r.channel_name ? `${r.channel_name} · ` : "", r.subject ? `${r.subject} · ` : "", when(r.posted_at), " · ", `${Math.round(r.duration || 0)}s long`),
              h("div", { class: `verdict v-${r.verdict.level}` }, r.verdict.text)),
            h("div", { class: "perf-nums" },
              h("div", {}, h("b", {}, num(r.views)), h("span", { class: "muted small" }, "views")),
              h("div", {}, h("b", {}, r.avd_pct == null ? "–" : `${Math.round(r.avd_pct)}%`),
                h("span", { class: "muted small" }, r.avd == null ? "watched" : `${r.avd.toFixed(0)}s watched`)),
              h("label", {}, swipe, h("span", { class: "muted small" }, "swiped %"))),
            r.url ? h("a", { class: "button ghost sm", href: r.url, target: "_blank", rel: "noopener" }, "Open") : null);
        })),
        h("p", { class: "hint" }, "Swipe-away rate isn't available to apps yet: copy it from YouTube Studio → the Short → Analytics → “Viewed vs swiped away” to get advice on it.")));
    }
    root.replaceChildren(...kids);
  }
  function tile(label, value, cls = "") {
    return h("div", { class: `tile ${cls}` }, h("span", { class: "tile-value" }, value), h("span", { class: "tile-label" }, label));
  }
  await draw();
}
