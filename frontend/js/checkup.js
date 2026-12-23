// "Check everything": runs the PC's health check and shows what's fine and what to fix.
import { get } from "./api.js";
import { closeModal, h, modal } from "./ui.js";

const ICON = { ok: "✅", info: "ℹ️", warn: "⚠️", error: "❌" };
const HEAD = {
  ok: "Everything looks good", info: "Everything works", warn: "Working, with a few things to look at",
  error: "Something needs fixing",
};

export function openCheckup() {
  const body = h("div", { class: "stack" }, h("p", { class: "muted" }, "Checking the engine, your channels, and whether clips can be found on TikTok and YouTube… (up to a minute)"),
    h("div", { class: "check-wait" }));
  modal(h("div", { class: "stack" }, h("h2", {}, "Check everything"), body,
    h("button", { class: "ghost", onclick: closeModal }, "Close")));
  get("/api/checkup").then((r) => {
    const rows = r.checks.map((c) => h("div", { class: `check-row ${c.level}` },
      h("span", { class: "check-ico" }, ICON[c.level]),
      h("div", { class: "check-txt" }, h("b", {}, c.title), c.detail ? h("div", { class: "muted small" }, c.detail) : null),
      c.fix ? h("a", { class: "button ghost sm", href: c.fix, onclick: () => closeModal() }, "Fix") : null));
    const n = r.summary;
    body.replaceChildren(
      h("div", { class: `check-head ${r.level}` }, `${ICON[r.level]} ${HEAD[r.level]}`),
      h("p", { class: "muted small" }, `${n.ok} fine · ${n.warn} to look at · ${n.error} to fix`),
      h("div", { class: "check-list" }, rows));
  }).catch((e) => body.replaceChildren(h("p", { class: "error" }, `Couldn't run the check: ${e.message}`)));
}
