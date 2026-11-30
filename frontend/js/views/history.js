import { get, withToken } from "../api.js";
import { PLATFORM, badge, empty, h, seg } from "../ui.js";

// Categories shown as filter chips (value = one or more server "kind"s).
const CATS = [
  ["source", "Channels"], ["account", "Accounts"], ["clip,job", "Clips"], ["post", "Posts"], ["stats", "Stats"],
  ["money", "Money"], ["settings", "Settings"], ["automation", "Automation"], ["security", "Security"], ["general", "Other"],
];
const CAT_LABEL = { source: "Channel", account: "Account", clip: "Clip", clips: "Clip", job: "Clipping", post: "Post", stats: "Stats",
  money: "Money", settings: "Settings", automation: "Automation", security: "Security", general: "Other" };
const RANGES = [["", "All time"], ["1", "Today"], ["7", "7 days"], ["30", "30 days"], ["custom", "Custom"]];

export async function render(root, params) {
  const f = {
    q: params.get("q") || "", kind: params.get("kind") || "", actor: params.get("actor") || "", level: params.get("level") || "",
    platform: params.get("platform") || "", range: params.get("range") || "", from: params.get("from") || "", to: params.get("to") || "",
  };
  let oldest = null, debounce;

  const search = h("input", { class: "input", type: "search", placeholder: "Search history (e.g. a channel, account, clip title)…", value: f.q,
    oninput: () => { clearTimeout(debounce); debounce = setTimeout(() => { f.q = search.value.trim(); reload(); }, 300); } });
  const chips = h("div", { class: "chips" }, CATS.map(([val, label]) => {
    const on = f.kind.split(",").some((k) => k && val.split(",").includes(k));
    const chip = h("button", { type: "button", class: "chip filter-chip" + (on ? " on" : ""), "aria-pressed": String(on), "data-kind": val,
      onclick: () => { chip.classList.toggle("on"); chip.setAttribute("aria-pressed", String(chip.classList.contains("on")));
        f.kind = [...chips.querySelectorAll(".chip.on")].map((c) => c.dataset.kind).join(","); reload(); } },
    h("span", {}, label), h("span", { class: "chip-count", "data-count": val }));
    return chip;
  }));
  const platformSel = h("select", { class: "input", "aria-label": "Platform", onchange: (e) => { f.platform = e.target.value; reload(); } },
    h("option", { value: "" }, "All platforms"),
    ...Object.entries(PLATFORM).map(([k, p]) => h("option", { value: k, selected: f.platform === k }, p.name)));
  const fromIn = h("input", { class: "input", type: "date", value: f.from, "aria-label": "From", onchange: (e) => { f.from = e.target.value; reload(); } });
  const toIn = h("input", { class: "input", type: "date", value: f.to, "aria-label": "To", onchange: (e) => { f.to = e.target.value; reload(); } });
  const custom = h("div", { class: "row", hidden: f.range !== "custom" }, fromIn, h("span", { class: "muted" }, "to"), toIn);
  const count = h("span", { class: "muted small" });
  const exportBtn = h("a", { class: "button ghost sm", download: "" }, "Export CSV");
  const clearBtn = h("button", { class: "link sm", onclick: () => { location.hash = "#history"; } }, "Clear filters");
  const list = h("div", { class: "history" });
  const more = h("button", { class: "ghost", onclick: () => load(true) }, "Load older");

  root.replaceChildren(
    h("section", { class: "card stack filters" },
      search,
      h("div", { class: "field" }, h("span", { class: "field-label" }, "Category"), chips),
      h("div", { class: "filter-row" },
        h("div", { class: "field" }, h("span", { class: "field-label" }, "Who"),
          seg([["", "Everyone"], ["you", "You"], ["system", "Automatic"]], f.actor, (v) => { f.actor = v; reload(); })),
        h("div", { class: "field" }, h("span", { class: "field-label" }, "Type"),
          seg([["", "All"], ["error", "Errors"], ["warn", "Warnings"]], f.level, (v) => { f.level = v; reload(); })),
        h("div", { class: "field" }, h("span", { class: "field-label" }, "Platform"), platformSel)),
      h("div", { class: "field" }, h("span", { class: "field-label" }, "When"),
        seg(RANGES, f.range, (v) => { f.range = v; custom.hidden = v !== "custom"; reload(); }), custom),
      h("div", { class: "row between wrap" }, count, h("div", { class: "row" }, clearBtn, exportBtn))),
    list, more);

  function query(extra = {}) {
    const q = new URLSearchParams();
    if (f.q) q.set("q", f.q);
    if (f.kind) q.set("kind", f.kind);
    if (f.actor) q.set("actor", f.actor);
    if (f.level) q.set("level", f.level);
    if (f.platform) q.set("platform", f.platform);
    const day0 = new Date(); day0.setHours(0, 0, 0, 0);
    if (f.range && f.range !== "custom") q.set("since", String(day0.getTime() / 1000 - (Number(f.range) - 1) * 86400));
    if (f.range === "custom") {
      if (f.from) q.set("since", String(new Date(f.from + "T00:00").getTime() / 1000));
      if (f.to) q.set("until", String(new Date(f.to + "T00:00").getTime() / 1000 + 86400));
    }
    for (const [k, v] of Object.entries(extra)) q.set(k, v);
    return q;
  }

  function syncUrl() {
    const q = new URLSearchParams();
    for (const k of ["q", "kind", "actor", "level", "platform", "range", "from", "to"]) if (f[k]) q.set(k, f[k]);
    history.replaceState(null, "", "#history" + (q.toString() ? "?" + q : ""));
  }

  function reload() { syncUrl(); load(false); }

  let lastDay = null;
  async function load(append) {
    const q = query({ limit: 60 });
    if (append && oldest) q.set("before", oldest);
    const data = await get("/api/history?" + q);
    exportBtn.href = withToken("/api/history/export?" + query());
    count.textContent = `${data.total.toLocaleString()} event${data.total === 1 ? "" : "s"}`;
    clearBtn.hidden = !Object.values(f).some(Boolean);
    chips.querySelectorAll("[data-count]").forEach((el) => {
      const n = el.dataset.count.split(",").reduce((a, k) => a + (data.counts[k] || 0) + (k === "clip" ? data.counts.clips || 0 : 0), 0);
      el.textContent = n ? n.toLocaleString() : "";
    });
    if (!append) { list.replaceChildren(); lastDay = null; }
    if (!data.items.length && !append) {
      list.append(empty("Nothing found", Object.values(f).some(Boolean) ? "Try removing a filter or searching for something else." : "Everything you and ZofaxClipping do shows up here."));
    }
    let group = list.lastElementChild && list.lastElementChild.classList.contains("day-group") ? list.lastElementChild.querySelector("ul") : null;
    for (const r of data.items) {
      const d = new Date(r.at * 1000);
      const key = d.toDateString();
      if (key !== lastDay) {
        lastDay = key;
        group = h("ul", { class: "list" });
        list.append(h("section", { class: "card day-group" }, h("h2", {}, dayLabel(d)), group));
      }
      group.append(row(r, d));
    }
    if (data.items.length) oldest = data.items[data.items.length - 1].id;
    more.hidden = data.items.length < 60;
  }

  function row(r, d) {
    let detail = null;
    if (r.detail) {
      try {
        const obj = JSON.parse(r.detail);
        detail = h("details", { class: "small" }, h("summary", { class: "muted" }, "Details"),
          h("dl", { class: "kv" }, Object.entries(obj).flatMap(([k, v]) => [h("dt", {}, k.replace(/_/g, " ")),
            h("dd", {}, typeof v === "object" && v !== null ? JSON.stringify(v) : String(v))])));
      } catch { detail = h("p", { class: "muted small" }, r.detail); }
    }
    return h("li", { class: `log log-${r.level} hrow` },
      h("span", { class: "dot" }),
      h("div", { class: "grow" },
        h("div", {}, r.message),
        h("div", { class: "meta" },
          h("span", { class: "muted small" }, d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })),
          h("span", { class: `tag ${r.actor === "you" ? "tag-you" : "tag-auto"}` }, r.actor === "you" ? "You" : "Auto"),
          h("span", { class: "tag" }, CAT_LABEL[r.kind] || r.kind),
          r.platform ? badge(r.platform) : null),
        detail));
  }

  function dayLabel(d) {
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const diff = Math.round((today - new Date(d.toDateString())) / 86400000);
    if (diff === 0) return "Today";
    if (diff === 1) return "Yesterday";
    return d.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric", year: d.getFullYear() === today.getFullYear() ? undefined : "numeric" });
  }

  await load(false);
}
