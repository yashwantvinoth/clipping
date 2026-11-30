import { get, post, withToken } from "../api.js";
import { stackedBars } from "../chart.js";
import { avatar, badge, empty, full, h, num, seg, toast, when } from "../ui.js";

const SERIES = [
  { key: "youtube", label: "YouTube", cls: "s1" },
  { key: "tiktok", label: "TikTok", cls: "s2" },
  { key: "instagram", label: "Instagram", cls: "s3" },
];

export async function render(root) {
  let days = 30;
  const body = h("div", { class: "stack-lg" });
  root.replaceChildren(h("div", { class: "row between wrap" },
    seg([[7, "7 days"], [30, "30 days"], [90, "90 days"]], days, (d) => { days = d; load(); }),
    h("button", { class: "ghost sm", onclick: async () => { await post("/api/stats/refresh"); toast("Fetching latest numbers…"); setTimeout(load, 6000); } }, "Refresh numbers")), body);

  async function load() {
    const s = await get(`/api/stats?days=${days}`);
    const totalPosts = Object.values(s.platforms).reduce((a, p) => a + p.posts, 0);
    if (!totalPosts && !s.accounts.length) {
      body.replaceChildren(empty("No stats yet", "Once clips are posted, views, likes and follower growth show up here. Numbers update every few hours."));
      return;
    }
    const followers = s.accounts.reduce((a, x) => a + (x.followers || 0), 0);
    const gained = s.accounts.reduce((a, x) => a + (x.followers_gained || 0), 0);
    const totals = Object.values(s.platforms).reduce((a, p) => ({ views: a.views + p.views, likes: a.likes + p.likes }), { views: 0, likes: 0 });

    body.replaceChildren(
      h("div", { class: "tiles" },
        tile(num(s.period_views), `Views, last ${days} days`),
        tile(num(totals.views), "Views, all time"),
        tile(num(followers), "Followers", gained ? `${gained > 0 ? "+" : ""}${num(gained)} in ${days} days` : null),
        tile(num(s.posts_in_period), `Clips posted, last ${days} days`)),
      h("section", { class: "card" }, h("h2", {}, "Views per day"),
        stackedBars(s.daily, SERIES, { title: `Views gained per day, by platform, last ${days} days`, width: Math.min(body.clientWidth || 640, 1000) - 34 })),
      bestTime(s),
      h("section", { class: "card" }, h("h2", {}, "By platform"),
        table(["Platform", "Clips", "Views", "Likes", "Comments", "Avg views"],
          SERIES.filter((x) => s.platforms[x.key]).map((x) => { const p = s.platforms[x.key]; return [badge(x.key), full(p.posts), full(p.views), full(p.likes), full(p.comments), full(Math.round(p.views / (p.posts || 1)))]; }),
          "Nothing posted yet.")),
      h("section", { class: "card" }, h("h2", {}, "Top clips"),
        s.top.length ? h("ol", { class: "list top-list" }, s.top.map((p, i) => h("li", { class: "list-row" },
          h("span", { class: "rank" }, i + 1),
          p.thumb_url ? h("img", { class: "thumb-sm", src: withToken(p.thumb_url), alt: "" }) : h("span", { class: "thumb-sm" }),
          h("div", { class: "grow" }, h("div", { class: "ellipsis" }, p.title), h("div", { class: "muted small" }, badge(p.platform), " ", p.account_name, " · ", when(p.posted_at))),
          h("div", { class: "post-stats" }, h("b", {}, num(p.views)), h("span", { class: "muted small" }, `${num(p.likes)} likes`)),
          p.url ? h("a", { class: "button ghost sm", href: p.url, target: "_blank", rel: "noopener" }, "Open") : null)))
          : h("p", { class: "muted" }, "Nothing posted yet.")),
      h("div", { class: "two-col" },
        h("section", { class: "card" }, h("h2", {}, "Best channels to clip"),
          table(["Channel", "Clips", "Views", "Avg"], s.sources.map((x) => [x.name, full(x.posts), full(x.views), full(x.avg_views)]), "No posted clips yet.")),
        h("section", { class: "card" }, h("h2", {}, "Your accounts"),
          s.accounts.length ? h("ul", { class: "list" }, s.accounts.map((a) => h("li", { class: "list-row" }, avatar(a.avatar, a.name),
            h("div", { class: "grow" }, h("div", {}, a.name), h("div", { class: "muted small" }, badge(a.platform), ` ${num(a.posts)} clips · ${num(a.views)} views`)),
            h("div", { class: "post-stats" }, h("b", {}, num(a.followers)), h("span", { class: "muted small" }, a.followers_gained ? `${a.followers_gained > 0 ? "+" : ""}${num(a.followers_gained)}` : "followers")))))
            : h("p", { class: "muted" }, "No accounts linked."))),
      h("p", { class: "hint" }, "Stats are fetched from each platform every 3 hours. Private posts (from developer apps that aren't approved yet) usually show few or no views."));
  }
  function bestTime(s) {
    const any = s.hours.some((x) => x.posts);
    if (!any) return null;
    const label = (hr) => new Date(2000, 0, 1, hr).toLocaleTimeString([], { hour: "numeric" });
    const rows = s.hours.map((x) => ({ date: label(x.hour), avg: x.avg_views }));
    const b = s.best_hours[0];
    return h("section", { class: "card" }, h("h2", {}, "Best time to post"),
      b ? h("p", {}, `Clips posted around `, h("b", {}, label(b.hour)), ` get the most views (${num(b.avg_views)} on average`,
        b.vs_avg >= 1.2 ? `, ${b.vs_avg}× your usual` : "", `). Try setting your posting hours around then in Settings.`)
        : h("p", { class: "muted small" }, "Post at a few different times of day to find your best hours."),
      stackedBars(rows, [{ key: "avg", label: "Average views", cls: "s1" }], { title: "Average views by hour posted", height: 160,
        width: Math.min(body.clientWidth || 640, 1000) - 34, label: (r) => r.date, tooltipTitle: (r) => `Posted around ${r.date}` }),
      h("p", { class: "hint" }, "Based on the hour each clip was posted (your PC's time zone)."));
  }
  const tile = (v, l, sub) => h("div", { class: "tile" }, h("span", { class: "tile-value" }, v), h("span", { class: "tile-label" }, l), sub && h("span", { class: "tile-sub" }, sub));
  function table(head, rows, emptyText) {
    if (!rows.length) return h("p", { class: "muted" }, emptyText);
    return h("div", { class: "table-wrap" }, h("table", { class: "data-table" }, h("thead", {}, h("tr", {}, head.map((x) => h("th", {}, x)))),
      h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => h("td", {}, c)))))));
  }
  await load();
}

