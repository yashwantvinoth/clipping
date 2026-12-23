// Performance: the two numbers that decide whether a Short gets pushed, for every Autopilot video.
import { get, post, withToken } from "../api.js";
import { empty, h, num, toast, when } from "../ui.js";

export async function render(root) {
  async function draw() {
    const p = await get("/api/autopilot/performance");
    const s = p.summary;
    const refresh = h("button", { class: "ghost sm", onclick: async () => {
      refresh.disabled = true; refresh.textContent = "Refreshing…";
      try { await post("/api/stats/refresh"); toast("Updated"); draw(); } catch (e) { toast(e.message); refresh.disabled = false; }
    } }, "↻ Refresh stats");
    const pct = (v) => (v == null ? "–" : `${Math.round(v)}%`);
    const kids = [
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
              h("div", { class: "muted small" }, when(r.posted_at), " · ", `${Math.round(r.duration || 0)}s long`),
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
