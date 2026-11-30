import { del, get, post, put } from "../api.js";
import { PLATFORM, avatar, badge, confirmBox, empty, field, full, h, num, toast } from "../ui.js";

const FMT = { followers: "", views_30d: "", shorts_views_90d: "", uploads_90d: "", watch_hours_365d: " h" };
const SOURCES = ["YouTube", "TikTok", "Instagram", "Clipping campaign", "Sponsor / brand deal", "Other"];

export async function render(root) {
  async function draw() {
    const r = await get("/api/monetization");
    const cur = r.currency || "$";
    const money = (n) => `${n < 0 ? "-" : ""}${cur}${Math.abs(n).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    const t = r.totals;

    root.replaceChildren(
      h("div", { class: "tiles" },
        tile(`${t.eligible_programs}/${t.total_programs || 0}`, "Programs unlocked"),
        tile(money(t.campaign_30d), "Campaign earnings, 30 days", "Estimated from views"),
        tile(money(t.logged_month), "Logged earnings, this month", `${money(t.logged_all)} all time`),
        tile(money(t.potential_monthly), "Monthly potential", "If monetized, at current views")),

      r.tips.length ? h("section", { class: "card" }, h("h2", {}, "What to do next"),
        h("ul", { class: "list" }, r.tips.map((x) => h("li", {}, h("a", { class: `tip tip-${x.level}`, href: x.href || "#money" },
          h("span", { class: "tip-icon" }, x.level === "warn" ? "!" : "→"), h("span", { class: "grow" }, x.text)))))) : null,

      h("section", { class: "stack" },
        h("div", { class: "row between" }, h("h2", { class: "section-title" }, "Progress to monetization"),
          h("button", { class: "ghost sm", onclick: async () => { await post("/api/monetization/refresh"); toast("Refreshing numbers…"); setTimeout(draw, 8000); } }, "Refresh")),
        r.accounts.length ? h("div", { class: "money-grid" }, r.accounts.map((a) => accountCard(a, money)))
          : empty("No accounts linked", "Link your YouTube, TikTok and Instagram accounts to track how close each one is to getting paid.",
            h("a", { class: "button primary-sm", href: "#accounts" }, "Link accounts"))),

      h("div", { class: "two-col" }, campaigns(r, money), earningsLog(r, money)),
      guides(r),
      estimates(r),
      h("p", { class: "hint" }, r.note));
  }

  function tile(v, label, sub) {
    return h("div", { class: "tile" }, h("span", { class: "tile-value" }, v), h("span", { class: "tile-label" }, label), sub && h("span", { class: "tile-sub muted" }, sub));
  }

  function accountCard(a, money) {
    const m = a.metrics;
    return h("article", { class: "card money-card" },
      h("div", { class: "source-head" }, avatar(a.avatar, a.name),
        h("div", { class: "grow" }, h("b", {}, a.name), h("div", { class: "small muted" }, badge(a.platform), ` · ${num(m.followers)} followers`,
          m.followers_per_day ? ` · +${num(Math.round(m.followers_per_day * 30))}/mo` : ""))),
      h("div", { class: "source-stats" },
        h("div", {}, h("b", {}, num(m.views_30d)), h("span", { class: "muted small" }, "views 30d")),
        h("div", {}, h("b", {}, num(m.posts_7d)), h("span", { class: "muted small" }, "posts 7d")),
        h("div", {}, h("b", {}, money(a.potential_monthly)), h("span", { class: "muted small" }, "potential/mo"))),
      a.programs.map((p) => program(p)),
      h("p", { class: "hint" }, m.source === "youtube_analytics" ? "Exact numbers from YouTube Analytics." :
        "Views are estimated from clips posted by ZofaxClipping. Check the platform's own dashboard for exact totals."));
  }

  function program(p) {
    const pct = Math.round(p.progress * 100);
    const status = p.eligible ? h("span", { class: "status status-ok" }, "✓ Eligible")
      : h("span", { class: "status" }, `${pct}%`, p.eta_days ? h("span", { class: "muted" }, ` · ~${eta(p.eta_days)}`) : null);
    return h("div", { class: "program" + (p.eligible ? " eligible" : "") },
      h("div", { class: "row between" }, h("b", { class: "program-name" }, p.name), status),
      h("div", { class: "progress" }, h("div", { class: "progress-fill", style: { width: `${Math.max(2, pct)}%` } })),
      h("p", { class: "small muted" }, "Unlocks: " + p.unlocks),
      h("ul", { class: "reqs" }, p.requirements.map((r) => r.any
        ? h("li", { class: "req-any" }, h("span", { class: "small muted" }, "One of:"), h("ul", { class: "reqs" }, r.any.map(reqRow)))
        : reqRow(r))),
      p.checks.length ? h("ul", { class: "checks small" }, p.checks.map((c) => h("li", {}, "☐ " + c))) : null,
      h("a", { class: "link small", href: p.url, target: "_blank", rel: "noopener" }, "Official requirements →"));
  }

  function reqRow(r) {
    const pct = Math.round(r.progress * 100);
    return h("li", { class: "req" + (r.met ? " met" : "") },
      h("div", { class: "row between" }, h("span", {}, (r.met ? "✓ " : "") + r.label),
        h("span", { class: "small mono" }, `${full(r.current)}${FMT[r.metric] || ""} / ${full(r.target)}${FMT[r.metric] || ""}`)),
      h("div", { class: "progress thin" }, h("div", { class: "progress-fill", style: { width: `${Math.max(1, pct)}%` } })),
      !r.met && r.eta_days ? h("div", { class: "small muted" }, `About ${eta(r.eta_days)} at your current pace`) : null,
      !r.met && r.eta_days === null && r.current > 0 ? h("div", { class: "small muted" }, "Not growing yet. Post more often to start moving.") : null);
  }

  const eta = (d) => d <= 1 ? "1 day" : d < 60 ? `${d} days` : d < 730 ? `${Math.round(d / 30)} months` : `${(d / 365).toFixed(1)} years`;

  function campaigns(r, money) {
    return h("section", { class: "card" }, h("h2", {}, "Campaign earnings"),
      r.campaigns.length ? h("div", { class: "table-wrap" }, h("table", { class: "data-table" },
        h("thead", {}, h("tr", {}, ["Channel", "Rate / 1K", "Views 30d", "30 days", "All time"].map((x) => h("th", {}, x)))),
        h("tbody", {}, r.campaigns.map((c) => h("tr", {}, h("td", {}, c.name), h("td", {}, money(c.rate)), h("td", {}, full(c.views_30d)),
          h("td", {}, money(c.earned_30d)), h("td", {}, money(c.earned)))))))
        : h("p", { class: "muted small" }, "Clipping for a paid campaign? Open Channels, edit the campaign's channel, and enter its pay per 1,000 views. Estimated earnings will show here."),
      h("p", { class: "hint" }, "Estimates use the views ZofaxClipping has tracked. The campaign's own dashboard decides what actually gets paid."));
  }

  function earningsLog(r, money) {
    const amount = h("input", { class: "input", type: "number", step: "0.01", placeholder: "0.00", required: true });
    const source = h("select", { class: "input" }, SOURCES.map((s) => h("option", { value: s }, s)));
    const note = h("input", { class: "input", placeholder: "Note (optional)", maxlength: 300 });
    const date = h("input", { class: "input", type: "date", value: new Date().toISOString().slice(0, 10) });
    const form = h("form", { class: "earn-form", onsubmit: async (e) => {
      e.preventDefault();
      try {
        await post("/api/earnings", { amount: Number(amount.value), source: source.value, note: note.value, at: new Date(date.value + "T12:00").getTime() / 1000 });
        toast("Logged"); draw();
      } catch (ex) { toast(ex.message); }
    } },
    h("div", { class: "grid-2" }, field(`Amount (${r.currency})`, amount), field("From", source), field("Date", date), field("Note", note)),
    h("button", { class: "primary-sm", type: "submit" }, "Add payout"));
    return h("section", { class: "card" }, h("h2", {}, "Payouts log"),
      h("p", { class: "muted small" }, "Record money you actually received (platform payouts, campaigns, sponsors) to track your real income."),
      form,
      r.earnings.length ? h("ul", { class: "list" }, r.earnings.map((e) => h("li", { class: "list-row" },
        h("div", { class: "grow" }, h("div", {}, e.source), h("div", { class: "muted small" },
          new Date(e.at * 1000).toLocaleDateString(), e.note ? ` · ${e.note}` : "")),
        h("b", { class: "mono" }, money(e.amount)),
        h("button", { class: "icon-btn", "aria-label": "Delete", onclick: async () => {
          if (await confirmBox("Delete this payout entry?", "Delete", true)) { await del(`/api/earnings/${e.id}`); draw(); }
        } }, "✕")))) : null);
  }

  function guides(r) {
    const names = { ...Object.fromEntries(Object.entries(PLATFORM).map(([k, v]) => [k, v.name])), campaigns: "Clipping campaigns" };
    return h("section", { class: "card" }, h("h2", {}, "How to get monetized"),
      Object.entries(r.guides).map(([k, steps], i) => h("details", { class: "guide", open: i === 0 },
        h("summary", {}, k === "campaigns" ? h("span", { class: "pbadge" }, names[k]) : badge(k),
          k !== "campaigns" && r.programs[k] ? h("span", { class: "muted small" }, ` · ${r.programs[k].map((p) => p.name.replace(/^.*?: /, "")).join(", ")}`) : null),
        h("ol", { class: "steps" }, steps.map((s) => h("li", {}, s))),
        r.programs[k] ? h("div", { class: "small muted" }, r.programs[k].map((p) =>
          h("div", {}, h("b", {}, p.name + ": "), p.requirements.map((q) => q.any ? q.any.map((o) => `${full(o.target)} ${o.label.toLowerCase()}`).join(" or ")
            : `${full(q.target)} ${q.label.toLowerCase()}`).join(" + ")))) : null)));
  }

  function estimates(r) {
    const inputs = Object.keys(r.rpm).map((k) => [k, h("input", { class: "input", type: "number", step: "0.01", min: 0, value: r.rpm[k] })]);
    const currency = h("input", { class: "input", value: r.currency, maxlength: 4 });
    return h("details", { class: "card guide" }, h("summary", {}, h("h2", { style: { display: "inline" } }, "Earnings estimate settings")),
      h("p", { class: "muted small" }, "Roughly what each platform pays per 1,000 views once you're monetized. Used for the “monthly potential” numbers. Typical: YouTube Shorts $0.03–0.10, TikTok Creator Rewards $0.40–1.00."),
      h("div", { class: "grid-3" }, inputs.map(([k, el]) => field(`${PLATFORM[k].name} (${r.currency} per 1K views)`, el))),
      field("Currency symbol", currency),
      h("button", { class: "ghost", onclick: async () => {
        const body = { currency: currency.value || "$" };
        for (const [k, el] of inputs) body[`rpm_${k}`] = Number(el.value || 0);
        await put("/api/settings", body); toast("Saved"); draw();
      } }, "Save estimates"));
  }

  await draw();
}
