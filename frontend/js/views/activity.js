import { get } from "../api.js";
import { ago, empty, h, seg } from "../ui.js";

export async function render(root) {
  let level = "", oldest = null;
  const list = h("ul", { class: "card list" });
  const more = h("button", { class: "ghost", onclick: () => load(true) }, "Load more");
  root.replaceChildren(seg([["", "All"], ["error", "Errors"], ["warn", "Warnings"]], level, (l) => { level = l; load(false); }), list, more);

  async function load(append) {
    const q = new URLSearchParams({ limit: 50 });
    if (level) q.set("level", level);
    if (append && oldest) q.set("before", oldest);
    const rows = await get("/api/activity?" + q);
    if (!append) list.replaceChildren();
    if (!rows.length && !append) list.replaceChildren(empty("Nothing here", "Everything ZofaxClipping does is logged here."));
    rows.forEach((a) => list.append(h("li", { class: `log log-${a.level}` }, h("span", { class: "dot" }),
      h("div", { class: "grow" }, h("div", {}, a.message), h("div", { class: "muted small" }, `${ago(a.at)} · ${new Date(a.at * 1000).toLocaleString()}`)))));
    if (rows.length) oldest = rows[rows.length - 1].id;
    more.hidden = rows.length < 50;
  }
  await load(false);
}
