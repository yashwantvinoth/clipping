import { MORE_ROUTES, icon } from "../app.js";
import { h } from "../ui.js";

export async function render(root) {
  root.replaceChildren(h("nav", { class: "card list more-list" }, MORE_ROUTES.map(([key, r]) =>
    h("a", { class: "list-row more-row", href: "#" + key }, icon(r.icon), h("span", { class: "grow" }, r.title),
      h("span", { class: "nav-badge", hidden: true, "data-badge": key }), h("span", { class: "chev" }, "›")))),
    h("p", { class: "hint", style: { textAlign: "center" } }, `ZofaxClipping v${window.ZOFAX_VERSION || "?"}`));
}
