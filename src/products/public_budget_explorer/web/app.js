import { $, action, api as call, busy, el, say, showUser } from "/static/common.js";
import { changeBars, full, rankedBars, short, useCurrency, widthOf, yearColumns } from "./charts.js";

const api = (path, ...rest) => call("/public-budget-explorer" + path, ...rest);
const VIEWS = ["overview", "compare", "ask", "lines", "budgets"], PAGE = 50, POLL_MS = 1500, BARS = 20;
const NAMES = { fiscal_year: "Year", source_row: "Row in file", a: "Before", b: "After" };
const forms = { b: $("b-form"), c: $("c-form"), l: $("l-form") };
let budgets = [], budget = null, overview = null, lines = [], history = [], timer = 0;

// Only the newest of several requests for one place is drawn, so an old answer cannot replace a newer one.
const asked = {};
async function newest(place, request) { const mine = (asked[place] = (asked[place] ?? 0) + 1), data = await request; return mine === asked[place] ? data : null; }

const fail = (e) => say(e.message, true);
const plural = (n, one) => `${n.toLocaleString()} ${one}${n === 1 ? "" : "s"}`;
const choices = (select, values, chosen) => select.replaceChildren(...values.map((v) => { const [value, text] = Array.isArray(v) ? v : [v, v]; return el("option", { value, textContent: String(text), selected: String(value) === String(chosen) }); }));
const params = (form, more = {}) => { const q = new URLSearchParams(more); for (const [k, v] of new FormData(form)) if (v.trim()) q.set(k, v.trim()); return q; };

function table(columns, rows, amounts) {
  const show = (v, i) => (amounts.includes(i) ? (v === null ? "no figure" : full(v)) : v === null || v === "" ? "–" : String(v));
  const title = (c) => NAMES[c] ?? c[0].toUpperCase() + c.slice(1);
  return el("div", { className: "scroll" }, el("table", {}, el("thead", {}, el("tr", {}, ...columns.map((c, i) => el("th", { scope: "col", className: amounts.includes(i) ? "num" : "", textContent: title(c) })))),
    el("tbody", {}, ...rows.map((r) => el("tr", {}, ...r.map((v, i) => el("td", { className: amounts.includes(i) ? "num" : "", textContent: show(v, i) })))))));
}
const folded = (text, ...nodes) => el("details", {}, el("summary", { textContent: text }), ...nodes);
const LINE = ["source_row", "fiscal_year", "department", "program", "category", "kind", "budgeted", "actual"];
const lineTable = (rows) => table(LINE, rows.map((r) => LINE.map((c) => r[c])), [6, 7]);

// Budgets
async function loadBudgets(older = false) {
  const page = await api(`/budgets?limit=${PAGE}` + (older ? `&before=${budgets.at(-1).id}` : ""));
  budgets = older ? [...budgets, ...page] : page;
  $("older").hidden = page.length < PAGE;
}
async function choose(id) {
  const ready = budgets.filter((b) => b.status === "ready");
  budget = ready.find((b) => b.id === id) ?? ready[0] ?? null;
  $("picker").hidden = !ready.length;
  choices($("budget"), ready.map((b) => [b.id, b.name]), budget?.id);
  $("answer").replaceChildren(); $("ask-form").reset(); clearTimeout(timer); newest("answer");
  overview = budget && await api(`/budgets/${budget.id}/overview`);
  if (!budget) return;
  useCurrency(budget.currency);
  const years = [...new Set(overview.years.map((y) => y.fiscal_year))], last = years.at(-1);
  choices(forms.b.elements.year, years, last);
  choices(forms.c.elements.year_from, years, years.at(-2) ?? last); choices(forms.c.elements.year_to, years, last);
  choices(forms.c.elements.department, [["", "All departments"], ...overview.departments], "");
  choices(forms.l.elements.department, [["", "All"], ...overview.departments], ""); choices(forms.l.elements.year, [["", "All"], ...years], "");
}
function drawBudgets() {
  $("budgets").replaceChildren(...budgets.map((b) => {
    const details = el("div"), state = { reading: "Reading the file…", failed: "Could not be read" }[b.status] ?? plural(b.line_count, "line");
    const about = action("Details", (e) => busy(e.target, "Loading…", async () => {
      const d = await api(`/budgets/${b.id}`);
      details.replaceChildren(...[d.error, ...d.notes].filter(Boolean).map((n) => el("p", { textContent: n })), ...(d.rejected.length ? [el("p", { textContent: `${plural(d.rejected_count, "row")} left out${d.rejected_count > d.rejected.length ? `. The first ${d.rejected.length}:` : ":"}` }), table(["row", "reason"], d.rejected.map((r) => [r.row, r.reason]), [])] : []), ...(d.error || d.notes.length || d.rejected.length ? [] : [el("p", { textContent: "Every row was loaded." })]));
    }), "link");
    const remove = action("Delete", (e) => { if (confirm(`Delete “${b.name}” and its questions?`)) busy(e.target, "Deleting…", async () => { await api(`/budgets/${b.id}`, "DELETE"); await loadBudgets(); await choose(budget?.id); drawBudgets(); return "Deleted."; }); }, "link");
    return el("li", {}, el("strong", { textContent: b.name }), el("p", { className: "soft", textContent: `${state}, ${b.currency}. Added ${new Date(b.created_at).toLocaleDateString()} by ${b.created_by}` }),
      el("div", { className: "links" }, b.status === "ready" && action("Open", (e) => busy(e.target, "Loading…", async () => { await choose(b.id); location.hash = "overview"; }), "link"), b.status !== "reading" && about, remove), details);
  }));
  if (!budgets.length) $("budgets").append(el("li", { className: "soft", textContent: "No budgets yet. Load a file, or the invented example." }));
}
async function added(started) {
  let b = await started;
  await loadBudgets(); drawBudgets();
  while (b.status === "reading") { await new Promise((r) => setTimeout(r, POLL_MS)); b = await api(`/budgets/${b.id}`); }
  await loadBudgets(); drawBudgets();
  if (b.status === "failed") throw new Error(b.error);
  await choose(b.id); location.hash = "overview";
  return b.rejected_count ? `${plural(b.line_count, "line")} loaded. ${plural(b.rejected_count, "row")} left out: see Budgets, Details.` : `${plural(b.line_count, "line")} loaded.`;
}
$("upload").onsubmit = (e) => { e.preventDefault(); const form = e.target; busy(e.submitter, "Reading the file…", async () => { const text = await added(api("/budgets", "POST", new FormData(form))); form.reset(); return text; }); };
$("example").onclick = (e) => busy(e.target, "Loading…", () => added(api("/budgets/example", "POST")));
$("older").onclick = (e) => busy(e.target, "Loading…", async () => { await loadBudgets(true); drawBudgets(); });

// Overview
function drawOverview() {
  const spend = overview.years.filter((y) => y.kind === "expense"), last = spend.at(-1), income = overview.years.filter((y) => y.kind === "revenue").at(-1);
  const closed = spend.filter((y) => y.budgeted !== null && y.lines_with_actual === y.lines).at(-1);
  const tile = (label, value, note) => el("div", {}, el("p", { textContent: label }), el("strong", { textContent: value }), el("p", { textContent: note }));
  $("tiles").replaceChildren(...[last?.budgeted != null && tile(`Planned spending, ${last.fiscal_year}`, short(last.budgeted), plural(last.lines, "budget line")),
    income?.budgeted != null && tile(`Planned revenue, ${income.fiscal_year}`, short(income.budgeted), plural(income.lines, "budget line")),
    closed && tile(`Actual against budget, ${closed.fiscal_year}`, (closed.actual > closed.budgeted ? "+" : "") + short(closed.actual - closed.budgeted), closed.actual > closed.budgeted ? "Spent more than planned" : "Spent no more than planned")].filter(Boolean));
  const box = $("years-chart");
  if (!spend.length) box.replaceChildren(el("p", { textContent: "This budget has no expense lines." }));
  else box.replaceChildren(el("div", { className: "legend" }, el("span", { textContent: "Budgeted" }), el("span", { className: "actual", textContent: "Actual" })), yearColumns(spend, widthOf(box)), folded("Show as a table", table(["fiscal_year", "budgeted", "actual"], spend.map((y) => [y.fiscal_year, y.budgeted, y.actual]), [1, 2])));
}
async function drawBreakdown() {
  const box = $("breakdown"), q = params(forms.b), rows = await newest("breakdown", api(`/budgets/${budget.id}/breakdown?${q}`));
  if (!rows) return;
  const year = overview.years.find((y) => y.fiscal_year === Number(q.get("year")) && y.kind === q.get("kind"));
  if (!rows.length) return box.replaceChildren(el("p", { textContent: `There are no ${q.get("measure")} ${q.get("kind")} figures for ${q.get("year")}.` }));
  box.replaceChildren(...[q.get("measure") === "actual" && year?.lines_with_actual < year?.lines && el("p", { className: "note", textContent: `Lines without actual figures: ${(year.lines - year.lines_with_actual).toLocaleString()} of ${year.lines.toLocaleString()}. Sums may be too low.` }), rankedBars(rows.slice(0, BARS), widthOf(box)), rows.length > BARS && el("p", { className: "soft", textContent: `The chart shows the largest ${BARS} of ${rows.length}.` }), folded("Show as a table", table([q.get("group"), "amount"], rows.map((r) => [r.name, r.amount]), [1]))].filter(Boolean));
}

// Comparison
async function drawComparison() {
  const box = $("comparison"), q = params(forms.c), from = q.get("year_from"), to = q.get("year_to");
  if (from === to) return box.replaceChildren(el("p", { textContent: "Choose two different years." }));
  const c = await newest("comparison", api(`/budgets/${budget.id}/comparison?${q}`));
  if (!c) return;
  const t = c.total;
  if (!t) return box.replaceChildren(el("p", { textContent: `The years cannot be compared. ${c.warnings.join(" ")}` }));
  const status = { both: "", new: "new", ended: "ended" }, percent = (v) => (v === null ? "" : `${v}%`);
  box.replaceChildren(...[el("p", { textContent: `The total went from ${full(t.a)} to ${full(t.b)}, a change of ${full(t.change)}${t.percent === null ? "" : ` (${t.percent}%)`}. ${c.note}` }), ...c.warnings.map((w) => el("p", { className: "note", textContent: w })),
    changeBars(c.rows.slice(0, BARS), from, to, widthOf(box)), c.groups > BARS && el("p", { className: "soft", textContent: `The chart shows the ${BARS} largest changes of ${c.groups}.` }),
    folded("Show as a table", table([q.get("group"), from, to, "change", "percent", "status"], c.rows.map((r) => [r.name, r.a, r.b, r.change, percent(r.percent), status[r.status]]), [1, 2, 3]))].filter(Boolean));
}

// Questions
const ORDER = { largest: "largest first", smallest: "smallest first" };
function describe(q) {
  const filters = [...q.departments, ...q.programs, ...q.categories];
  return [["Calculation", { total: "Sum", rank: "Sum for each group", variance: "Actual minus budgeted for each group", compare: "Two years for each group", trend: "Sum for each year" }[q.shape]],
    !["total", "trend"].includes(q.shape) && ["Groups", q.group], ["Lines", q.kind], q.shape !== "variance" && ["Amount", q.measure], ["Years", q.years.join(", ")], ["Only", filters.join(", ") || "no filter"], q.order && ["Order", ORDER[q.order]]].filter(Boolean);
}
function drawAnswer(a) {
  const t = a.table;
  $("answer").replaceChildren(...[el("small", { textContent: `${a.question} (asked by ${a.asked_by})` }),
    a.status === "working" ? el("p", { className: "note", textContent: "The AI is reading your question. This can take a minute." }) : el("p", { className: "lead", textContent: a.text }),
    ...a.warnings.map((w) => el("p", { className: "note", textContent: w })),
    t && t.rows.length > 0 && t.named && table(t.columns, t.rows, t.columns.map((_, i) => i).slice(1)),
    a.check && el("p", { className: a.check.ok ? "" : "bad" }, el("strong", { textContent: a.check.ok ? "Total checked. " : "Total not confirmed. " }), a.check.message),
    a.assumptions.length > 0 && el("p", { className: "soft", textContent: `Assumed: ${a.assumptions.join(" ")}` }),
    a.method === "ai" && a.query && el("p", { className: "soft", textContent: "The AI chose what to calculate. Check below that it understood your question." }),
    a.query && folded("What was calculated", el("dl", {}, ...describe(a.query).flatMap(([k, v]) => [el("dt", { textContent: k }), el("dd", { textContent: v })]))),
    a.lines.length > 0 && folded(`Source lines (${a.line_count.toLocaleString()})`, a.line_count > a.lines.length && el("p", { className: "soft", textContent: `The first ${a.lines.length}.` }), lineTable(a.lines))].filter(Boolean));
  clearTimeout(timer);
  if (a.status === "working") timer = setTimeout(() => newest("answer", api(`/questions/${a.id}`)).then((next) => next && drawAnswer(next)).catch(fail), POLL_MS);
}
async function ask(question) {
  $("question").value = question;
  const answer = await newest("answer", api(`/budgets/${budget.id}/questions`, "POST", { question, use_ai: $("use-ai").checked }));
  if (answer) drawAnswer(answer);
  $("answer").focus({ preventScroll: true });
  await drawHistory();
}
async function drawHistory(older = false) {
  const page = await api(`/budgets/${budget.id}/questions?limit=10` + (older ? `&before=${history.at(-1).id}` : ""));
  history = older ? [...history, ...page] : page;
  $("h-more").hidden = page.length < 10;
  $("history").replaceChildren(...history.map((q) => el("li", {}, action(q.question, (e) => busy(e.target, "Loading…", async () => { const answer = await newest("answer", api(`/questions/${q.id}`)); if (answer) drawAnswer(answer); $("answer").scrollIntoView({ block: "center" }); }), "link"), " ",
    action("Delete", (e) => busy(e.target, "Deleting…", async () => { await api(`/questions/${q.id}`, "DELETE"); await drawHistory(); }), "link"))));
  if (!history.length) $("history").append(el("li", { className: "soft", textContent: "None yet. The newest 200 are kept." }));
}
function drawSuggestions() {
  const years = [...new Set(overview.years.map((y) => y.fiscal_year))], last = years.at(-1), before = years.at(-2);
  const spender = overview.departments[0];
  const list = [spender && `How much was budgeted for ${spender} in ${last}?`, `Top 3 departments by budget in ${last}`, before && `What changed between ${before} and ${last}?`, before && `Which department was over budget in ${before}?`].filter(Boolean);
  $("suggestions").replaceChildren(...list.map((q) => action(q, (e) => busy(e.target, "Calculating…", () => ask(q)))));
}
$("ask-form").onsubmit = (e) => { e.preventDefault(); busy(e.submitter, "Calculating…", () => ask($("question").value)); };
$("h-more").onclick = (e) => busy(e.target, "Loading…", () => drawHistory(true));

// Lines
async function drawLines(more = false) {
  const page = await newest("lines", api(`/budgets/${budget.id}/lines?${params(forms.l, { limit: PAGE, ...(more && { after: lines.at(-1).id }) })}`));
  if (!page) return;
  lines = more ? [...lines, ...page] : page;
  $("l-more").hidden = page.length < PAGE;
  $("lines").replaceChildren(lines.length ? lineTable(lines) : el("p", { textContent: "No lines match." }));
}
$("l-more").onclick = (e) => busy(e.target, "Loading…", () => drawLines(true));

async function show() {
  let view = VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "overview";
  if (!budget) view = "budgets";
  for (const v of VIEWS) $(`${v}-view`).hidden = v !== view;
  for (const a of document.querySelectorAll("nav a")) if (a.hash === `#${view}`) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  if (view === "overview") { drawOverview(); await drawBreakdown(); }
  if (view === "compare") await drawComparison();
  if (view === "ask") { drawSuggestions(); await drawHistory(); }
  if (view === "lines") await drawLines();
  if (view === "budgets") drawBudgets();
}
for (const [form, draw] of [[forms.b, drawBreakdown], [forms.c, drawComparison]]) form.onchange = () => draw().catch(fail);
let typing = 0;
forms.l.oninput = () => { clearTimeout(typing); typing = setTimeout(() => drawLines().catch(fail), 300); };
for (const form of Object.values(forms)) form.onsubmit = (e) => e.preventDefault();
$("budget").onchange = (e) => choose(e.target.value).then(show).catch(fail);
addEventListener("hashchange", () => show().catch(fail));
let width = innerWidth, resizing = 0;
addEventListener("resize", () => { clearTimeout(resizing); resizing = setTimeout(() => { if (innerWidth !== width && ["", "#overview", "#compare"].includes(location.hash)) show().catch(fail); width = innerWidth; }, 200); });
say("Loading…");
showUser().then(async () => {
  const codes = await api("/currencies");
  choices($("upload").elements.currency, codes.map((c) => [c.code, c.sign === c.code ? c.code : `${c.code} (${c.sign})`]), "USD");
  await loadBudgets(); await choose(); await show();
}).then(() => say(""), fail);
