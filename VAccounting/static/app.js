"use strict";
/* VAccounting frontend — vanilla JS single-page app. No build step, no dependencies. */

// ---------------------------------------------------------------- helpers
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const USD = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const money = (n) => { n = Number(n || 0); return `<span class="${n < 0 ? "neg" : ""}">${USD.format(n)}</span>`; };
const moneyTxt = (n) => USD.format(Number(n || 0));
const r2 = (n) => Math.round((n + Number.EPSILON) * 100) / 100;
const pad = (n) => String(n).padStart(2, "0");
const isoDate = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const today = () => isoDate(new Date());
const addDays = (iso, n) => { const d = new Date(iso + "T00:00:00"); d.setDate(d.getDate() + n); return isoDate(d); };
const fmtDate = (iso) => { if (!iso) return ""; const [y, m, d] = iso.slice(0, 10).split("-"); return `${m}/${d}/${y}`; };
const badge = (st) => `<span class="badge ${esc(st)}">${esc({ open: "Open", partial: "Partial", overdue: "Overdue", paid: "Paid", void: "Void" }[st] || st)}</span>`;
const S = { user: null, company: null, accounts: [], customers: [], vendors: [], items: [], projects: [], taxRates: [] };
const can = { write: () => S.user && S.user.role !== "viewer", admin: () => S.user && S.user.role === "admin" };

async function api(method, path, body) {
  const res = await fetch("/api" + path, {
    method, credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-Requested-With": "vaccounting" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = {};
  try { data = await res.json(); } catch (_) { /* non-JSON */ }
  if (res.status === 401 && S.user) { S.user = null; showAuth(); throw new Error("Your session expired. Please sign in again."); }
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}
function toast(msg, err) {
  const t = document.createElement("div");
  t.className = "toast" + (err ? " err" : "");
  t.textContent = msg;
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), err ? 6000 : 3200);
}
function exportCSV(name, head, rows) {
  const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const csv = [head, ...rows].map((r) => r.map(q).join(",")).join("\r\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob(["\ufeff" + csv], { type: "text/csv" }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
const opts = (arr, val, label, sel, blank) =>
  (blank ? `<option value="">${esc(blank)}</option>` : "") +
  arr.map((x) => `<option value="${esc(x[val])}" ${String(x[val]) === String(sel ?? "") ? "selected" : ""}>${esc(typeof label === "function" ? label(x) : x[label])}</option>`).join("");
const F = (label, name, val = "", extra = "", type = "text") =>
  `<label class="f"><span>${esc(label)}</span><input type="${type}" name="${name}" value="${esc(val)}" ${extra}></label>`;
const FS = (label, name, optionsHtml, extra = "") => `<label class="f"><span>${esc(label)}</span><select name="${name}" ${extra}>${optionsHtml}</select></label>`;
const acctLabel = (a) => `${a.code} · ${a.name}`;
const acct = {
  revenue: () => S.accounts.filter((a) => a.type === "revenue" && a.active),
  expense: () => S.accounts.filter((a) => (a.type === "expense" || (a.type === "asset" && ["fixed", "other"].includes(a.subtype))) && a.active),
  bank: () => S.accounts.filter((a) => a.subtype === "bank" && a.active),
  pay: () => S.accounts.filter((a) => ["bank", "creditcard"].includes(a.subtype) && a.active),
  all: () => S.accounts.filter((a) => a.active),
};
const formData = (form) => {
  const o = {};
  new FormData(form).forEach((v, k) => { o[k] = v; });
  $$("input[type=checkbox]", form).forEach((c) => { o[c.name] = c.checked; });
  return o;
};

// ---------------------------------------------------------------- modal
let modalState = null;
function closeModal() { const o = $(".overlay"); if (o) o.remove(); modalState = null; }
function modal({ title, body, submit = "Save", wide = false, onSubmit, onOpen, danger = false }) {
  closeModal();
  const o = document.createElement("div");
  o.className = "overlay";
  o.innerHTML = `<form class="modal ${wide ? "wide" : ""}" novalidate role="dialog" aria-modal="true" aria-label="${esc(title)}">
    <div class="hd"><h2>${esc(title)}</h2><button type="button" class="x" data-act="close-modal" aria-label="Close">×</button></div>
    <div class="bd"><div class="alert hidden" id="m-err" role="alert" style="margin-bottom:14px"></div>${body}</div>
    ${onSubmit ? `<div class="ft"><button type="button" class="btn" data-act="close-modal">Cancel</button><button class="btn ${danger ? "danger" : "primary"}" type="submit">${esc(submit)}</button></div>` : ""}
  </form>`;
  document.body.appendChild(o);
  const form = $("form", o);
  modalState = { form };
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!onSubmit) return;
    const btn = $("button[type=submit]", form);
    btn.disabled = true;
    try { await onSubmit(form, formData(form)); }
    catch (err) { const m = $("#m-err"); m.textContent = err.message; m.classList.remove("hidden"); m.scrollIntoView({ block: "nearest" }); btn.disabled = false; }
  });
  o.addEventListener("mousedown", (e) => { if (e.target === o) closeModal(); });
  const first = $("input:not([type=hidden]), select, textarea", form);
  if (first) first.focus();
  if (onOpen) onOpen(form);
  return form;
}
function confirmBox(title, message, label = "Confirm", danger = true) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); } };
    modal({ title, body: `<p style="margin:0">${esc(message)}</p>`, submit: label, danger, onSubmit: async () => { closeModal(); finish(true); } });
    const obs = new MutationObserver(() => { if (!$(".overlay")) { finish(false); obs.disconnect(); } });
    obs.observe(document.body, { childList: true });
  });
}

// ---------------------------------------------------------------- actions & events
const ACT = {};
document.addEventListener("click", (e) => {
  const el = e.target.closest("[data-act]");
  if (el) { e.preventDefault(); const fn = ACT[el.dataset.act]; if (fn) Promise.resolve(fn(el, e)).catch((err) => toast(err.message, true)); return; }
  const tr = e.target.closest("tr[data-href]");
  if (tr && !e.target.closest("a,button,input,select")) location.hash = tr.dataset.href;
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });
const LIVE = {};
document.addEventListener("input", (e) => { const f = e.target.closest("[data-live]"); if (f && LIVE[f.dataset.live]) LIVE[f.dataset.live](e.target, e); });
document.addEventListener("change", (e) => { const f = e.target.closest("[data-live]"); if (f && LIVE[f.dataset.live]) LIVE[f.dataset.live](e.target, e); });
const FORMS = {};
document.addEventListener("submit", async (e) => {
  const f = e.target.closest("form[data-form]");
  if (!f || f.closest(".overlay")) return;
  e.preventDefault();
  const btn = $("button[type=submit]", f);
  if (btn) btn.disabled = true;
  try { await FORMS[f.dataset.form](f, formData(f)); }
  catch (err) { toast(err.message, true); }
  finally { if (btn) btn.disabled = false; }
});
ACT["close-modal"] = () => closeModal();

// ---------------------------------------------------------------- auth
async function boot() {
  try {
    const st = await api("GET", "/status");
    if (st.user) { S.user = st.user; S.company = st.company; await loadRefs(); showShell(); }
    else showAuth(st.setup_required);
  } catch (err) { $("#app").innerHTML = `<div class="spinner">Cannot reach the server: ${esc(err.message)}</div>`; }
}
async function loadRefs() {
  const [accounts, contacts, company, items, projects, taxRates] = await Promise.all([api("GET", "/accounts"), api("GET", "/contacts"), api("GET", "/company"), api("GET", "/items"), api("GET", "/projects"), api("GET", "/tax-rates")]);
  S.accounts = accounts; S.company = company; S.items = items; S.projects = projects; S.taxRates = taxRates.filter((t) => t.active);
  S.customers = contacts.filter((c) => c.kind === "customer");
  S.vendors = contacts.filter((c) => c.kind === "vendor");
}
function showAuth(setup) {
  const art = `<div class="art"><div class="brand" style="padding:0;font-size:26px">VAccounting</div>
    <div><h1>Know where your money stands.</h1><p style="margin:16px 0 28px">Invoices, bills, expenses and a real double-entry ledger — built for US small businesses.</p>
    <div class="ledger-lines"><div><span>Receivables</span><span>$18,420.00</span></div><div><span>Payables</span><span>($6,115.40)</span></div><div><span>Net position</span><span>$12,304.60</span></div></div></div>
    <small style="color:#7f95a0">US GAAP-style chart of accounts · sales tax · 1099 tracking</small></div>`;
  const form = setup
    ? `<form data-form="setup" class="stack"><h2>Set up your company</h2><p class="muted" style="margin:0">Create the first admin account. You can invite your team later.</p>
        ${F("Company name", "company_name", "", "required autofocus")}
        <div class="grid">${F("Your name", "name", "", "required")}${F("State (2 letters)", "state", "", 'maxlength="2" placeholder="MA"')}</div>
        ${F("Email", "email", "", "required autocomplete=username", "email")}${F("Password (8+ characters)", "password", "", "required minlength=8 autocomplete=new-password", "password")}
        <button class="btn primary" style="width:100%;justify-content:center">Create company</button></form>`
    : `<form data-form="login" class="stack"><h2>Sign in</h2>
        ${F("Email", "email", "", "required autofocus autocomplete=username", "email")}${F("Password", "password", "", "required autocomplete=current-password", "password")}
        <button class="btn primary" style="width:100%;justify-content:center">Sign in</button></form>`;
  $("#app").innerHTML = `<div class="auth">${art}<div class="form">${form}</div></div>`;
}
FORMS.login = async (f, d) => { const r = await api("POST", "/auth/login", d); S.user = r.user; S.company = r.company; await loadRefs(); showShell(); };
FORMS.setup = async (f, d) => { const r = await api("POST", "/auth/setup", d); S.user = r.user; S.company = r.company; await loadRefs(); location.hash = "#/dashboard"; showShell(); };
ACT.logout = async () => { await api("POST", "/auth/logout").catch(() => {}); S.user = null; location.hash = ""; boot(); };

// ---------------------------------------------------------------- shell & router
const NAV = [
  ["Overview", [["dashboard", "Dashboard"]]],
  ["Sales", [["estimates", "Estimates"], ["invoices", "Invoices"], ["customers", "Customers"], ["products", "Products & stock"]]],
  ["Purchases", [["bills", "Bills"], ["expenses", "Expenses"], ["vendors", "Vendors"]]],
  ["Accounting", [["projects", "Projects"], ["accounts", "Chart of accounts"], ["banking", "Banking"], ["journal", "Journal"], ["recurring", "Recurring"], ["reports", "Reports"]]],
  ["Company", [["settings", "Settings"]]],
];
function showShell() {
  $("#app").innerHTML = `<div class="shell"><aside class="side" id="side"><div class="brand">VAccounting<small>${esc(S.company.name)}</small></div>
    <nav class="nav">${NAV.map(([t, items]) => `<div class="nav-group"><div class="nav-title">${t}</div>${items.map(([k, l]) => `<a href="#/${k}" data-nav="${k}">${l}</a>`).join("")}</div>`).join("")}</nav>
    <div class="me"><div>${esc(S.user.name)}</div><div class="muted" style="margin-bottom:6px">${esc(S.user.role)}</div><button data-act="logout">Sign out</button></div></aside>
    <main class="main" id="main"></main></div>`;
  route();
}
ACT["toggle-menu"] = () => $("#side").classList.toggle("open");
window.addEventListener("hashchange", () => { if (S.user) route(); });

const ROUTES = [];
const page = (re, fn) => ROUTES.push([re, fn]);
async function route() {
  const raw = location.hash.replace(/^#/, "") || "/dashboard";
  const [path, qs] = raw.split("?");
  const q = Object.fromEntries(new URLSearchParams(qs || ""));
  const main = $("#main");
  if (!main) return;
  closeModal();
  const side = $("#side"); if (side) side.classList.remove("open");
  const seg = path.split("/")[1];
  $$("[data-nav]").forEach((a) => a.classList.toggle("on", a.dataset.nav === seg));
  for (const [re, fn] of ROUTES) {
    const m = path.match(re);
    if (m) {
      main.innerHTML = `<div class="spinner">Loading…</div>`;
      try {
        const html = await fn(m, q);
        if (typeof html === "string" && (location.hash.replace(/^#/, "") || "/dashboard") === raw) main.innerHTML = html;
        if (window.__after) { const f = window.__after; window.__after = null; f(); }
        window.scrollTo(0, 0);
      }
      catch (err) { main.innerHTML = `<div class="alert">${esc(err.message)}</div>`; }
      return;
    }
  }
  main.innerHTML = `<div class="empty"><h3>Page not found</h3><a href="#/dashboard">Back to dashboard</a></div>`;
}
const pageTop = (title, sub, actions = "") => `<div class="topbar"><div class="row"><button class="btn menu-btn sm" data-act="toggle-menu" aria-label="Menu">☰</button><div><h1>${esc(title)}</h1>${sub ? `<div class="sub">${sub}</div>` : ""}</div></div><div class="row wrap actions">${actions}</div></div>`;
const after = (fn) => { window.__after = fn; };
async function refreshAll() { await loadRefs(); route(); }

// generic list table
function table(cols, data, { href, empty = "Nothing here yet.", foot, cls = "" } = {}) {
  if (!data.length) return `<div class="empty"><h3>${esc(empty)}</h3></div>`;
  return `<div class="tbl-wrap"><table class="${href ? "click" : ""} ${cls}"><thead><tr>${cols.map((c) => `<th class="${c.m ? "m" : ""}">${esc(c.label)}</th>`).join("")}</tr></thead><tbody>
    ${data.map((r) => `<tr class="${r.voided || r.status === "void" ? "void" : ""}" ${href ? `data-href="${esc(href(r))}"` : ""}>${cols.map((c) => `<td class="${c.m ? "m" : ""}">${c.f(r)}</td>`).join("")}</tr>`).join("")}</tbody>${foot ? `<tfoot><tr>${foot}</tr></tfoot>` : ""}</table></div>`;
}

// ---------------------------------------------------------------- dashboard
function barChart(series) {
  const W = 760, H = 240, L = 54, B = 28, T = 10, R = 8;
  const max = Math.max(1, ...series.flatMap((s) => [s.revenue, s.expense]));
  const nice = (() => { const p = 10 ** Math.floor(Math.log10(max)); const m = max / p; return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * p; })();
  const iw = W - L - R, ih = H - T - B, g = iw / series.length, bw = Math.min(16, g * 0.32);
  const y = (v) => T + ih - (v / nice) * ih;
  const short = (v) => (v >= 1000 ? `$${v / 1000}k` : `$${v}`);
  let s = `<svg class="chart" viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Revenue and expenses by month">`;
  for (let i = 0; i <= 4; i++) { const v = (nice / 4) * i; s += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="#e8ebe4"/><text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${short(v)}</text>`; }
  series.forEach((m, i) => {
    const cx = L + g * i + g / 2, lab = new Date(m.month + "-02").toLocaleString("en-US", { month: "short" });
    s += `<rect x="${cx - bw - 1}" y="${y(m.revenue)}" width="${bw}" height="${Math.max(0, T + ih - y(m.revenue))}" fill="#17624f" rx="2"><title>${lab} revenue ${moneyTxt(m.revenue)}</title></rect>`;
    s += `<rect x="${cx + 1}" y="${y(m.expense)}" width="${bw}" height="${Math.max(0, T + ih - y(m.expense))}" fill="#9aa8ae" rx="2"><title>${lab} expenses ${moneyTxt(m.expense)}</title></rect>`;
    s += `<text x="${cx}" y="${H - 8}" text-anchor="middle">${lab}</text>`;
  });
  return s + "</svg>";
}
page(/^\/dashboard$/, async () => {
  const d = await api("GET", "/dashboard");
  const empty = !d.series.some((s) => s.revenue || s.expense) && !d.ar && !d.ap && !d.cash;
  const dueRows = (arr, kind) => arr.length ? arr.map((x) => `<div class="row spread" style="padding:7px 0;border-bottom:1px solid var(--rule-soft)"><div><a href="#/${kind}/${x.id}">${esc(x.number)}</a> <span class="muted">${esc(x.customer_name || x.vendor_name)}</span><div class="muted" style="font-size:12px">${x.status === "overdue" ? `<span class="neg">${x.days_overdue} days overdue</span>` : "Due " + fmtDate(x.due_date)}</div></div><div class="num">${money(x.balance)}</div></div>`).join("") : `<div class="muted" style="padding:10px 0">Nothing due in the next 14 days.</div>`;
  const maxExp = Math.max(1, ...d.top_expenses.map((e) => e.amount));
  const lowStock = (d.low_stock || []).length ? `<div class="alert warn"><strong>Low stock:</strong> ${d.low_stock.map((i) => `<a href="#/products">${esc(i.name)}</a> (${i.qty} left)`).join(", ")}</div>` : "";
  return pageTop("Dashboard", `Fiscal year to date since ${fmtDate(d.ytd.since)}`, can.write() ? `<a class="btn" href="#/expenses?new=1">Add expense</a><a class="btn" href="#/bills/new">Enter bill</a><a class="btn primary" href="#/invoices/new">New invoice</a>` : "") +
    (empty ? `<div class="panel" style="margin-bottom:20px"><div class="empty"><h3>Your books are empty</h3><p>Create your first customer and invoice, or explore with sample data.</p>${can.admin() ? `<button class="btn" data-act="load-demo">Load sample data</button>` : ""}</div></div>` : "") +
    `<div class="stack">${lowStock}<div class="hero"><div class="panel cash"><div class="label">Cash in bank</div><div class="big">${USD.format(d.cash)}</div>
      <div class="ruled">${d.cash_accounts.map((a) => `<div><span>${esc(a.name)}</span><span class="num">${money(a.balance)}</span></div>`).join("")}<div class="net"><span>Receivable − payable</span><span class="num">${money(d.ar - d.ap)}</span></div></div></div>
      <div class="kpis">
        <div class="panel kpi"><div class="t">Owed to you</div><div class="v">${USD.format(d.ar)}</div><div class="s">${d.ar_overdue ? `<span class="neg">${moneyTxt(d.ar_overdue)} overdue</span>` : "Nothing overdue"} · ${d.ar_count} open</div></div>
        <div class="panel kpi"><div class="t">You owe</div><div class="v">${USD.format(d.ap)}</div><div class="s">${d.ap_overdue ? `<span class="neg">${moneyTxt(d.ap_overdue)} overdue</span>` : "Nothing overdue"} · ${d.ap_count} open</div></div>
        <div class="panel kpi"><div class="t">This month · net income</div><div class="v ${d.month.net < 0 ? "neg" : ""}">${USD.format(d.month.net)}</div><div class="s">${moneyTxt(d.month.revenue)} revenue · ${moneyTxt(d.month.expense)} expenses</div></div>
        <div class="panel kpi"><div class="t">Year to date · net income</div><div class="v ${d.ytd.net < 0 ? "neg" : ""}">${USD.format(d.ytd.net)}</div><div class="s">${moneyTxt(d.ytd.revenue)} revenue · Sales tax owed ${moneyTxt(d.sales_tax_payable)}</div></div>
      </div></div>
      <div class="cols-2"><div class="panel"><div class="hd"><h2>Revenue and expenses</h2><div class="legend"><span><i style="background:#17624f"></i>Revenue</span><span><i style="background:#9aa8ae"></i>Expenses</span></div></div><div class="bd">${barChart(d.series)}</div></div>
      <div class="panel"><div class="hd"><h2>Top expenses YTD</h2></div><div class="bd">${d.top_expenses.length ? d.top_expenses.map((e) => `<div class="bar-row"><span>${esc(e.name)}</span><span class="num">${moneyTxt(e.amount)}</span><div class="track"><b style="width:${(e.amount / maxExp) * 100}%"></b></div></div>`).join("") : `<div class="muted">No expenses recorded yet.</div>`}</div></div></div>
      <div class="cols-2" style="grid-template-columns:1fr 1fr"><div class="panel"><div class="hd"><h2>Customer invoices due soon</h2><a href="#/invoices?status=unpaid">View all</a></div><div class="bd">${dueRows(d.invoices_due, "invoices")}</div></div>
      <div class="panel"><div class="hd"><h2>Bills to pay soon</h2><a href="#/bills?status=unpaid">View all</a></div><div class="bd">${dueRows(d.bills_due, "bills")}</div></div></div></div>`;
});
ACT["load-demo"] = async () => { await api("POST", "/demo"); toast("Sample data loaded"); await refreshAll(); };

