"use strict";
/* Home: the business owner's one-screen picture. Plain words, comparisons, and what needs attention. */

const METHOD_COLORS = { cash: "#17624f", card: "#2a5a8c", check: "#b7791f", transfer: "#6b8ba4", other: "#9aa8ae" };
const METHOD_NAMES = { cash: "Cash", card: "Card", check: "Check", transfer: "Bank transfer", other: "Other" };
const ACTION_LABEL = { invoice_create: "Created invoice", invoice_update: "Edited invoice", invoice_void: "Voided invoice", bill_create: "Entered bill", bill_update: "Edited bill", bill_void: "Voided bill",
  expense_create: "Added expense", expense_void: "Voided expense", payment_create: "Recorded a payment", payment_void: "Voided a payment", cash_sale: "Recorded a sale", cash_sale_void: "Voided a sale",
  cash_deposit: "Made a deposit", cash_deposit_void: "Voided a deposit", cash_count: "Counted the drawer", journal_create: "Made a manual journal entry", journal_reverse: "Reversed a journal entry",
  reconcile: "Reconciled a bank account", reconcile_undo: "Undid a bank reconciliation", bank_import: "Imported a bank statement", sales_tax_payment: "Paid sales tax", year_end_close: "Closed the year",
  credit_memo: "Gave a customer credit", import: "Imported data", user_create: "Added a team member", user_update: "Changed a team member", company_update: "Changed company settings", estimate_convert: "Turned an estimate into an invoice",
  budget_save: "Saved the budget", attachment_add: "Attached a file", attachment_delete: "Removed an attachment", estimate_create: "Created estimate", recurring_create: "Set up a repeating item", recurring_run: "Created repeating items",
  contact_create: "Added a contact", contact_update: "Edited a contact", contact_deactivate: "Deactivated a contact", contact_delete: "Deleted a contact", item_create: "Added a product", item_update: "Edited a product", item_delete: "Deleted a product",
  stock_adjust: "Adjusted stock", project_create: "Created a project", account_create: "Added an account", account_update: "Edited an account", bank_match: "Matched a bank transaction", bank_unmatch: "Unmatched a bank transaction",
  bank_auto_match: "Auto-matched bank transactions", bank_line_add: "Added a bank transaction", bank_line_delete: "Deleted a bank transaction", bank_create_entry: "Recorded a bank transaction", demo_data: "Loaded sample data", password_change: "Changed a password", setup: "Set up the company" };
const MONTHS_LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

function deltaHtml(cur, prev, goodUp) {
  if (!prev && !cur) return '<span class="muted">—</span>';
  if (!prev) return '<span class="muted">new</span>';
  const pct = ((cur - prev) / Math.abs(prev)) * 100;
  if (Math.abs(pct) < 0.5) return '<span class="muted">no change</span>';
  const good = pct > 0 === goodUp;
  return `<span class="delta ${good ? "good" : "bad"}">${pct > 0 ? "▲" : "▼"} ${Math.abs(pct).toFixed(0)}%</span>`;
}
const shiftMonth = (ym, n) => { const [y, m] = ym.split("-").map(Number), d = new Date(y, m - 1 + n, 1); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}`; };
const longMonth = (ym) => { const [y, m] = ym.split("-").map(Number); return `${MONTHS_LONG[m - 1]} ${y}`; };

page(/^\/dashboard$/, async (m, q) => {
  if (isHome()) return householdHome(q);
  const o = await api("GET", `/owner${q.month ? "?month=" + encodeURIComponent(q.month) : ""}`);
  const hour = new Date().getHours(), first = (S.user.name || "").split(" ")[0] || "there";
  const greet = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  const thisMonth = today().slice(0, 7), prevYm = shiftMonth(o.month, -1), nextYm = shiftMonth(o.month, 1), shortPrev = MONTHS_LONG[Number(prevYm.slice(5)) - 1], lyLabel = `${MONTHS_LONG[Number(o.month.slice(5)) - 1].slice(0, 3)} ${Number(o.month.slice(0, 4)) - 1}`;
  const empty = !o.series.some((s) => s.revenue || s.expense) && !o.ar_total && !o.ap_total && !o.cash.total;
  const total = Object.values(o.methods).reduce((a, b) => a + b, 0);
  const TILE_HELP = { received: "Cash, card, check and transfer payments that came in", revenue: "What you earned from sales, before costs", spending: "Everything you spent, including the cost of what you sold", labor: "Salaries, wages and payroll costs", profit: "Sales minus spending" };
  const tiles = o.metrics.map((mt) => `<div class="panel kpi ${mt.key === "profit" ? "tile-profit" : ""}" title="${esc(TILE_HELP[mt.key])}"><div class="t">${esc(mt.label)}</div><div class="v ${mt.key === "profit" && mt.cur < 0 ? "neg" : ""}">${USD.format(mt.cur)}</div>
    <div class="cmp"><span>${deltaHtml(mt.cur, mt.prev, mt.good_up)} <span class="muted">vs ${shortPrev}</span></span><span>${deltaHtml(mt.cur, mt.ly, mt.good_up)} <span class="muted">vs ${lyLabel}</span></span></div></div>`).join("");
  const owedRows = (list, kind) => list.length ? list.map((x) => `<a class="owe-row" href="#/${kind}/${x.id}"><span><strong>${esc(x.name)}</strong>${x.od ? `<div class="neg" style="font-size:12px">${USD.format(x.od)} overdue${x.days ? ` · ${x.days} days late` : ""}</div>` : x.next_due ? `<div class="muted" style="font-size:12px">next due ${fmtDate(x.next_due)}</div>` : ""}</span><span class="num">${USD.format(x.bal)}</span></a>`).join("") : '<div class="muted" style="padding:10px 0">Nobody. All settled.</div>';
  const lvl = { warn: "!", info: "i", bad: "!" };
  return pageTop(`${greet}, ${first}`, `${esc(S.company.name)} · ${new Date().toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric", year: "numeric" })}`,
    can.write() ? `<a class="btn" href="#/cash">Record a sale</a><a class="btn" href="#/expenses?new=1">Add expense</a><a class="btn primary" href="#/invoices/new">New invoice</a>` : "") +
    (empty ? `<div class="panel" style="margin-bottom:20px"><div class="empty"><h3>Your books are empty</h3><p>Start by recording a sale or creating your first invoice. Or explore with sample data.</p>${can.admin() ? `<button class="btn" data-act="load-demo">Load sample data</button>` : ""}</div></div>` : "") +
    `<div class="stack"><div class="row spread wrap"><div class="row"><a class="btn sm" href="#/dashboard?month=${prevYm}" aria-label="Previous month">‹</a><h2 style="min-width:150px;text-align:center">${esc(o.label)}</h2>${o.month < thisMonth ? `<a class="btn sm" href="#/dashboard?month=${nextYm}" aria-label="Next month">›</a>` : '<span class="btn sm" style="visibility:hidden">›</span>'}</div>
      <span class="muted" style="font-size:13px">${o.partial ? `So far this month (through ${fmtDate(o.through)}). Comparisons use the same days of the earlier months.` : "Full month."}</span></div>
    <div class="owner-tiles">${tiles}</div>
    <div class="grid" style="align-items:stretch">
      <div class="panel"><div class="hd"><h2>Money you have</h2></div><div class="bd"><div class="big-num">${USD.format(o.cash.total)}</div><div class="ruled">
        <div><span>In the bank</span><span class="num">${money(o.cash.bank)}</span></div><div><span><a href="#/cash?tab=drawer">Cash drawer</a> <span class="muted">(should be)</span></span><span class="num">${money(o.cash.drawer)}</span></div>
        ${o.cash.undeposited ? `<div><span>Card & check receipts, not deposited yet</span><span class="num">${money(o.cash.undeposited)}</span></div>` : ""}<div class="net"><span>Owed to you minus what you owe</span><span class="num">${money(o.ar_total - o.ap_total)}</span></div></div></div></div>
      <div class="panel"><div class="hd"><h2>How the money came in</h2><a href="#/reports/receipts">Details</a></div><div class="bd">${total ? `<div class="big-num">${USD.format(total)}</div>
        <div class="stackbar" role="img" aria-label="Money received by method">${Object.entries(o.methods).filter(([, v]) => v > 0).map(([k, v]) => `<b style="width:${(v / total) * 100}%;background:${METHOD_COLORS[k]}" title="${METHOD_NAMES[k]} ${moneyTxt(v)}"></b>`).join("")}</div>
        <div class="ruled" style="margin-top:12px">${Object.entries(o.methods).filter(([, v]) => v > 0).map(([k, v]) => `<div><span><i class="swatch" style="background:${METHOD_COLORS[k]}"></i>${METHOD_NAMES[k]}</span><span class="num">${moneyTxt(v)} <span class="muted">· ${((v / total) * 100).toFixed(0)}%</span></span></div>`).join("")}</div>` : '<div class="muted">No money received in this month yet.</div>'}</div></div></div>
    <div class="panel"><div class="hd"><h2>Needs your attention</h2><span class="muted">${o.watch.length ? o.watch.length + " item" + (o.watch.length === 1 ? "" : "s") : ""}</span></div>
      ${o.watch.length ? o.watch.map((w) => `<a class="attn ${w.level}" href="${esc(w.link || "#/dashboard")}"><i>${lvl[w.level] || "i"}</i><span>${esc(w.text)}</span><b>›</b></a>`).join("") : '<div class="bd"><span style="color:var(--accent)">✓</span> All clear. Nothing needs your attention right now.</div>'}</div>
    ${o.jobs && o.jobs.length ? `<div class="panel"><div class="hd"><h2>Jobs in progress</h2><a href="#/projects">All jobs</a></div>${table([
      { label: "Job", f: (j) => `<a href="#/projects/${j.id}">${esc(j.name)}</a>` }, { label: "Contract", m: 1, f: (j) => (j.contract ? money(j.contract) : "—") },
      { label: "Billed", m: 1, f: (j) => money(j.billed) }, { label: "Collected", m: 1, f: (j) => money(j.collected) },
      { label: "Costs", m: 1, f: (j) => `<span class="${j.budget && j.cost > j.budget ? "neg" : ""}">${money(j.cost)}</span>` }, { label: "Done", m: 1, f: (j) => (j.contract ? j.percent + "%" : "—") },
    ], o.jobs, { href: (j) => `#/projects/${j.id}` })}</div>` : ""}
    <div class="grid" style="align-items:start">
      <div class="panel"><div class="hd"><h2>Who owes you</h2><span class="num">${money(o.ar_total)}${o.ar_overdue ? ` <span class="neg" style="font-size:13px">· ${USD.format(o.ar_overdue)} overdue</span>` : ""}</span></div><div class="bd owe-list">${owedRows(o.owed, "customers")}</div></div>
      <div class="panel"><div class="hd"><h2>Who you owe</h2><span class="num">${money(o.ap_total)}${o.ap_overdue ? ` <span class="neg" style="font-size:13px">· ${USD.format(o.ap_overdue)} overdue</span>` : ""}</span></div><div class="bd owe-list">${owedRows(o.owe, "vendors")}</div></div></div>
    <div class="cols-2"><div class="panel"><div class="hd"><h2>Last 6 months</h2><div class="legend"><span><i style="background:#17624f"></i>Sales</span><span><i style="background:#9aa8ae"></i>Spending</span></div></div><div class="bd">${barChart(o.series)}</div></div>
      <div class="panel"><div class="hd"><h2>Latest changes</h2><a href="#/settings?tab=audit">Full log</a></div>${o.activity.length ? `<div class="feed">${o.activity.map((a) => `<div><span class="muted">${esc(a.ts.slice(5, 16).replace("-", "/"))}</span><span><strong>${esc(a.user_name || "system")}</strong> ${esc(ACTION_LABEL[a.action] || a.action.replace(/_/g, " "))}${a.detail ? ` <span class="muted">· ${esc(a.detail)}</span>` : ""}</span></div>`).join("")}</div>` : '<div class="bd muted">Nothing yet.</div>'}</div></div></div>`;
});
