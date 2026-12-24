// Bar charts for amounts in cents. Each chart is drawn at the width of its box, so text stays readable on a phone.
const SVG = "http://www.w3.org/2000/svg";
let currency = "USD";
export const useCurrency = (code) => { currency = code; };
const format = (cents, options) => new Intl.NumberFormat(undefined, { style: "currency", currency, ...options }).format(cents / 100);
export const full = (cents) => cents === null || cents === undefined ? "no figure" : format(cents, { minimumFractionDigits: cents % 100 ? 2 : 0, maximumFractionDigits: 2 });
export const short = (cents) => format(cents, { notation: "compact", minimumFractionDigits: 0, maximumFractionDigits: 1 });

function s(tag, attrs, text) {
  const n = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v);
  if (text !== undefined) n.textContent = text;
  return n;
}
function tip(node, text) {
  const box = document.getElementById("tip");
  const place = (x, y) => { box.hidden = false; box.textContent = text; box.style.left = `${Math.max(4, Math.min(x + 14, innerWidth - box.offsetWidth - 8))}px`; box.style.top = `${Math.max(4, y - box.offsetHeight - 10)}px`; };
  node.addEventListener("pointermove", (e) => place(e.clientX, e.clientY));
  node.addEventListener("pointerleave", () => { box.hidden = true; });
}
function ticks(max) {
  if (max <= 0) return [0];
  const raw = max / 4, base = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].map((m) => m * base).find((v) => v >= raw);
  const out = []; for (let v = 0; v <= max + step * 0.999; v += step) out.push(v); return out;
}
// Bars are square at the baseline and rounded at the data end.
function column(x, y0, w, h) { const r = Math.min(4, w / 2, h); return `M${x} ${y0}v${-(h - r)}q0 ${-r} ${r} ${-r}h${w - 2 * r}q${r} 0 ${r} ${r}v${h - r}z`; }
function sideways(x0, y, w, h) { const d = Math.sign(w) || 1, a = Math.abs(w), r = Math.min(4, a, h / 2); return `M${x0} ${y}h${d * (a - r)}q${d * r} 0 ${d * r} ${r}v${h - 2 * r}q0 ${r} ${-d * r} ${r}h${-d * (a - r)}z`; }
const clip = (t, n) => t.length > n ? t.slice(0, n - 1) + "\u2026" : t;

export const widthOf = (box) => Math.max(280, box.clientWidth - 32);
export function yearColumns(rows, W) {
  const H = 300, L = 70, B = 30, T = 12, marks = ticks(Math.max(0, ...rows.flatMap((r) => [r.budgeted || 0, r.actual || 0]))), top = marks.at(-1) || 1;
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Budgeted and actual spending by year. The table below has the same figures." });
  const y = (v) => H - B - v / top * (H - B - T);
  for (const t of marks) { svg.append(s("line", { x1: L, x2: W, y1: y(t), y2: y(t), stroke: t ? "var(--grid)" : "var(--axis)" }), s("text", { x: L - 8, y: y(t) + 4, "text-anchor": "end", class: "muted" }, short(t))); }
  const band = (W - L) / rows.length, bar = Math.max(3, Math.min(24, band / 2 - 4));
  rows.forEach((r, i) => {
    const mid = L + band * (i + 0.5), g = s("g", { class: "mark" });
    [["budgeted", "var(--a)", -bar - 1], ["actual", "var(--b)", 1]].forEach(([m, color, dx]) => { if (r[m] > 0) g.append(s("path", { d: column(mid + dx, y(0), bar, y(0) - y(r[m])), fill: color, class: "fill" })); });
    g.append(s("text", { x: mid, y: H - 8, "text-anchor": "middle", class: "muted" }, r.fiscal_year), s("rect", { x: mid - band / 2, y: T, width: band, height: H - T, class: "hit" }));
    tip(g, `${r.fiscal_year}\nBudgeted: ${full(r.budgeted)}\nActual: ${full(r.actual)}${r.actual !== null && r.lines_with_actual < r.lines ? "\nSome lines have no actual figure" : ""}`);
    svg.append(g);
  });
  return svg;
}
export function rankedBars(rows, W) {
  const L = W < 600 ? 115 : 250, R = 70, row = 32, max = Math.max(...rows.map((r) => r.amount), 1);
  const svg = s("svg", { viewBox: `0 0 ${W} ${rows.length * row}`, role: "img", "aria-label": "Amounts, largest first. The table below has the same figures." });
  rows.forEach((r, i) => {
    const y = i * row, w = Math.max(0, r.amount) / max * (W - L - R), g = s("g", { class: "mark" });
    g.append(s("text", { x: L - 10, y: y + 20, "text-anchor": "end" }, clip(r.name || "(not named)", W < 600 ? 16 : 34)));
    if (w > 0) g.append(s("path", { d: sideways(L, y + 6, w, 20), fill: "var(--a)", class: "fill" }));
    g.append(s("text", { x: L + w + 8, y: y + 20 }, short(r.amount)), s("rect", { x: 0, y, width: W, height: row, class: "hit" }));
    tip(g, `${r.name || "(not named)"}\n${full(r.amount)}`); svg.append(g);
  });
  svg.append(s("line", { x1: L, x2: L, y1: 0, y2: rows.length * row, stroke: "var(--axis)" }));
  return svg;
}
export function changeBars(rows, from, to, W) {
  const L = W < 600 ? 115 : 250, pad = 62, row = 32, max = Math.max(...rows.map((r) => Math.abs(r.change)), 1), mid = L + (W - L) / 2, scale = ((W - L) / 2 - pad) / max;
  const svg = s("svg", { viewBox: `0 0 ${W} ${rows.length * row}`, role: "img", "aria-label": `Change from ${from} to ${to}. The table below has the same figures.` });
  rows.forEach((r, i) => {
    const y = i * row, w = r.change * scale, g = s("g", { class: "mark" });
    g.append(s("text", { x: L - 10, y: y + 20, "text-anchor": "end" }, clip(r.name || "(not named)", W < 600 ? 16 : 34)));
    if (w) g.append(s("path", { d: sideways(mid, y + 6, w, 20), fill: w > 0 ? "var(--a)" : "var(--down)", class: "fill" }));
    g.append(s("text", { x: mid + w + (w < 0 ? -8 : 8), y: y + 20, "text-anchor": w < 0 ? "end" : "start" }, (r.change > 0 ? "+" : "") + short(r.change)), s("rect", { x: 0, y, width: W, height: row, class: "hit" }));
    tip(g, `${r.name || "(not named)"}\n${from}: ${full(r.a)}\n${to}: ${full(r.b)}\nChange: ${full(r.change)}${r.percent === null ? "" : ` (${r.percent}%)`}`); svg.append(g);
  });
  svg.append(s("line", { x1: mid, x2: mid, y1: 0, y2: rows.length * row, stroke: "var(--axis)" }));
  return svg;
}
