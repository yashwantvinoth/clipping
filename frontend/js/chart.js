// Stacked daily bar chart (inline SVG) with legend, hover/focus tooltip and a table view.
import { h } from "./ui.js";

const NS = "http://www.w3.org/2000/svg";
const svg = (tag, attrs = {}) => {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
};

function niceMax(v) {
  if (v <= 0) return 10;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}
const fmt = (n) => n >= 1e6 ? (n / 1e6).toFixed(1).replace(/\.0$/, "") + "M" : n >= 1e3 ? (n / 1e3).toFixed(1).replace(/\.0$/, "") + "K" : String(n);
const dateLabel = (d) => new Date(d + "T00:00").toLocaleDateString([], { month: "short", day: "numeric" });

/**
 * rows: [{date, a: n, b: n}], series: [{key, label, cls}]
 */
export function stackedBars(rows, series, { title = "", height = 220, width = 640, label = null, tooltipTitle = null } = {}) {
  const lab = label || ((r) => dateLabel(r.date));
  const tipTitle = tooltipTitle || lab;
  const wrap = h("figure", { class: "chart" });
  const W = Math.max(280, Math.round(width)), H = height, padL = 40, padR = 8, padT = 10, padB = 26;
  const totals = rows.map((r) => series.reduce((s, x) => s + (r[x.key] || 0), 0));
  const max = niceMax(Math.max(...totals, 0));
  const plotW = W - padL - padR, plotH = H - padT - padB;
  const step = plotW / rows.length;
  const barW = Math.max(2, Math.min(28, step * 0.62));
  const y = (v) => padT + plotH - (v / max) * plotH;

  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": title, class: "chart-svg" });
  // grid + y labels
  for (let i = 0; i <= 4; i++) {
    const v = (max / 4) * i, yy = y(v);
    root.append(svg("line", { x1: padL, x2: W - padR, y1: yy, y2: yy, class: i === 0 ? "axis" : "grid" }));
    const t = svg("text", { x: padL - 6, y: yy + 4, class: "tick", "text-anchor": "end" });
    t.textContent = fmt(v);
    root.append(t);
  }
  // x labels: first, middle, last
  const labelIdx = new Set([0, Math.floor((rows.length - 1) / 2), rows.length - 1]);
  rows.forEach((r, i) => {
    if (!labelIdx.has(i)) return;
    const t = svg("text", { x: padL + step * i + step / 2, y: H - 8, class: "tick", "text-anchor": i === 0 ? "start" : i === rows.length - 1 ? "end" : "middle" });
    t.textContent = lab(r);
    root.append(t);
  });

  const tip = h("div", { class: "chart-tip", hidden: true });
  rows.forEach((r, i) => {
    const x = padL + step * i + (step - barW) / 2;
    const g = svg("g", { class: "bar-group", tabindex: "0" });
    let acc = 0;
    const segs = series.filter((s) => r[s.key] > 0);
    segs.forEach((s, j) => {
      const v = r[s.key];
      const top = y(acc + v), bottom = y(acc);
      const gap = j > 0 ? 2 : 0; // 2px surface gap between stacked segments
      const hgt = Math.max(bottom - top - gap, 1);
      const isTop = j === segs.length - 1;
      const rr = isTop ? Math.min(4, barW / 2, hgt) : 0;
      // rounded top only on the top segment; square at the baseline-side
      const d = `M${x},${bottom - gap} V${top + rr} Q${x},${top} ${x + rr},${top} H${x + barW - rr} Q${x + barW},${top} ${x + barW},${top + rr} V${bottom - gap} Z`;
      g.append(svg("path", { d, class: `bar ${s.cls}` }));
      acc += v;
    });
    // hit target: full column
    const hit = svg("rect", { x: padL + step * i, y: padT, width: step, height: plotH, class: "hit" });
    g.prepend(hit);
    const show = () => {
      tip.replaceChildren(
        h("div", { class: "tip-date" }, tipTitle(r)),
        series.length > 1 ? h("div", { class: "tip-row" }, h("b", {}, totals[i].toLocaleString()), h("span", { class: "muted" }, "total views")) : null,
        ...series.map((s) => h("div", { class: "tip-row" }, h("span", { class: `tip-key ${s.cls}` }), h("b", {}, (r[s.key] || 0).toLocaleString()), h("span", { class: "muted" }, s.label))));
      tip.hidden = false;
      const pct = (padL + step * i + step / 2) / W;
      tip.style.left = `${pct * 100}%`;
      tip.style.transform = `translateX(${pct > 0.6 ? "-100%" : pct < 0.2 ? "0" : "-50%"})`;
      g.classList.add("hover");
    };
    const hide = () => { tip.hidden = true; g.classList.remove("hover"); };
    g.addEventListener("pointerenter", show);
    g.addEventListener("pointerleave", hide);
    g.addEventListener("focus", show);
    g.addEventListener("blur", hide);
    root.append(g);
  });

  const legend = series.length < 2 ? h("span") : h("div", { class: "legend" }, series.map((s) => h("span", { class: "legend-item" }, h("span", { class: `legend-key ${s.cls}` }), s.label)));
  const table = h("table", { class: "data-table", hidden: true },
    h("thead", {}, h("tr", {}, h("th", {}, label ? "" : "Date"), ...series.map((s) => h("th", {}, s.label)), h("th", {}, "Total"))),
    h("tbody", {}, rows.slice().reverse().map((r, i) => h("tr", {}, h("td", {}, lab(r)), ...series.map((s) => h("td", {}, (r[s.key] || 0).toLocaleString())),
      h("td", {}, totals[rows.length - 1 - i].toLocaleString())))));
  const tbtn = h("button", { class: "link sm", type: "button", onclick: () => { table.hidden = !table.hidden; plot.hidden = !table.hidden; tbtn.textContent = table.hidden ? "Show as table" : "Show as chart"; } }, "Show as table");
  const plot = h("div", { class: "chart-plot" }, root, tip);
  wrap.append(h("div", { class: "chart-top" }, legend, tbtn), plot, table);
  return wrap;
}
