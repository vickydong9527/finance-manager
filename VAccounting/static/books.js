"use strict";
/* Accounting pages: chart of accounts, journal, reports, settings */

const TYPE_TITLES = { asset: "Assets", liability: "Liabilities", equity: "Equity", revenue: "Revenue", expense: "Expenses" };
const fyStart = () => {
  const t = new Date(), m = S.company.fiscal_year_start || 1;
  return `${t.getMonth() + 1 >= m ? t.getFullYear() : t.getFullYear() - 1}-${pad(m)}-01`;
};

// ---------------------------------------------------------------- chart of accounts
function accountModal(a) {
  modal({
    title: a ? `Edit ${a.name}` : "New account",
    body: `<div class="grid">${F("Account number", "code", a ? a.code : "", `required maxlength="10" ${a && a.is_system ? "readonly" : ""}`)}${F("Name", "name", a ? a.name : "", "required")}
      ${a ? "" : FS("Type", "type", Object.entries(TYPE_TITLES).map(([k, v]) => `<option value="${k}">${v}</option>`).join(""))}
      ${a && !a.is_system ? `<label class="check"><input type="checkbox" name="active" ${a.active ? "checked" : ""}> Active</label>` : ""}</div>
      ${a && a.is_system ? '<p class="muted" style="margin-bottom:0">System accounts are used by invoices, bills and sales tax, so they can be renamed but not removed.</p>' : ""}`,
    onSubmit: async (f, d) => {
      if (a) { if (d.active === undefined) d.active = true; await api("PUT", `/accounts/${a.id}`, d); } else await api("POST", "/accounts", d);
      closeModal(); toast("Account saved"); await refreshAll();
    },
  });
}
ACT["new-account"] = () => accountModal(null);
ACT["edit-account"] = (el) => accountModal(S.accounts.find((a) => String(a.id) === el.dataset.id));
page(/^\/accounts$/, async () => {
  S.accounts = await api("GET", "/accounts");
  return pageTop("Chart of accounts", "Balances are lifetime, from the general ledger.", can.write() ? '<button class="btn primary" data-act="new-account">New account</button>' : "") +
    `<div class="stack">${Object.entries(TYPE_TITLES).map(([t, title]) => {
      const list = S.accounts.filter((a) => a.type === t), total = list.filter((a) => a.active).reduce((s, a) => s + a.balance, 0);
      return `<div class="panel"><div class="hd"><h2>${title}</h2><span class="num">${money(total)}</span></div>${table([
        { label: "No.", f: (a) => esc(a.code) }, { label: "Account", f: (a) => `<a href="#/reports/ledger?account_id=${a.id}&start=${fyStart()}">${esc(a.name)}</a>${a.active ? "" : ' <span class="badge void">Inactive</span>'}` },
        { label: "Balance", m: 1, f: (a) => money(a.balance) }, { label: "", f: (a) => (can.write() ? `<button class="btn sm" data-act="edit-account" data-id="${a.id}">Edit</button>` : "") }], list)}</div>`;
    }).join("")}</div>`;
});

// ---------------------------------------------------------------- journal
const jeRow = () => `<tr class="je-line"><td><select name="account_id" aria-label="Account">${opts(acct.all(), "id", acctLabel, "", "Account…")}</select></td>
  <td style="width:140px"><input type="number" name="debit" step="0.01" min="0" placeholder="Debit" aria-label="Debit"></td><td style="width:140px"><input type="number" name="credit" step="0.01" min="0" placeholder="Credit" aria-label="Credit"></td>
  <td style="width:34px"><button type="button" class="x" data-act="je-rm" aria-label="Remove line">×</button></td></tr>`;
LIVE["je-calc"] = () => {
  let d = 0, c = 0;
  $$(".je-line").forEach((r) => { d += parseFloat($("[name=debit]", r).value) || 0; c += parseFloat($("[name=credit]", r).value) || 0; });
  const diff = r2(d - c), el = $("#je-diff");
  if (!el) return;
  el.innerHTML = `<span>Debits ${moneyTxt(d)} · Credits ${moneyTxt(c)}</span><strong class="${diff ? "neg" : ""}">${diff ? "Out of balance by " + moneyTxt(Math.abs(diff)) : "Balanced"}</strong>`;
};
ACT["je-add"] = () => { $("#je-lines").insertAdjacentHTML("beforeend", jeRow()); };
ACT["je-rm"] = (el) => { if ($$(".je-line").length > 2) { el.closest("tr").remove(); LIVE["je-calc"](); } };
function journalModal() {
  modal({
    title: "New journal entry", wide: true, submit: "Post entry",
    body: `<div data-live="je-calc"><div class="grid" style="margin-bottom:14px">${F("Date", "date", today(), "required", "date")}${F("Memo", "memo", "", "required")}</div>
      <div class="tbl-wrap"><table class="line-table"><thead><tr><th>Account</th><th class="m">Debit</th><th class="m">Credit</th><th></th></tr></thead><tbody id="je-lines">${jeRow()}${jeRow()}</tbody></table></div>
      <div class="row spread" style="margin-top:10px"><button type="button" class="btn sm" data-act="je-add">+ Add line</button><div class="row" id="je-diff" style="gap:16px"></div></div></div>`,
    onSubmit: async (f, d) => {
      const lines = $$(".je-line", f).map((r) => ({ account_id: $("[name=account_id]", r).value, debit: $("[name=debit]", r).value, credit: $("[name=credit]", r).value })).filter((l) => l.account_id || l.debit || l.credit);
      await api("POST", "/journal", { date: d.date, memo: d.memo, lines }); closeModal(); toast("Entry posted"); route();
    },
    onOpen: () => LIVE["je-calc"](),
  });
}
ACT["new-je"] = journalModal;
ACT["reverse-je"] = async (el) => {
  if (!(await confirmBox("Reverse entry", "This posts an equal and opposite entry on the original date.", "Reverse entry"))) return;
  await api("POST", `/journal/${el.dataset.id}/reverse`); toast("Entry reversed"); route();
};
const SRC = { manual: "Manual", invoice: "Invoice", bill: "Bill", expense: "Expense", invoice_payment: "Customer payment", bill_payment: "Bill payment", void: "Void / reversal", credit_memo: "Credit memo", tax_payment: "Sales tax payment", adjust: "Stock adjustment", close: "Year-end close" };
page(/^\/journal$/, async (m, q) => {
  const list = await api("GET", `/journal?${new URLSearchParams({ q: q.q || "", start: q.start || "", end: q.end || "", source: q.source || "" })}`);
  LAST.journal = { file: "journal.csv", head: ["Entry", "Date", "Memo", "Source", "Account", "Debit", "Credit"], rows: list.flatMap((e) => e.lines.map((l) => [`JE-${e.id}`, e.date, e.memo, SRC[e.source] || e.source, acctLabel(l), l.debit, l.credit])) };
  return pageTop("Journal", `${list.length} entries shown (most recent 300 max)`, `<button class="btn" data-act="csv" data-name="journal">Export CSV</button>${can.write() ? '<button class="btn primary" data-act="new-je">New journal entry</button>' : ""}`) +
    `<form data-form="list-search" data-base="#/journal" class="row wrap controls" style="margin-bottom:14px"><input type="search" name="q" value="${esc(q.q || "")}" placeholder="Search memo or account" style="max-width:260px">
      <select name="source" style="width:auto"><option value="">All sources</option>${Object.entries(SRC).map(([k, v]) => `<option value="${k}" ${q.source === k ? "selected" : ""}>${v}</option>`).join("")}</select>
      <label class="row muted">From <input type="date" name="start" value="${esc(q.start || "")}" style="width:auto"></label><label class="row muted">To <input type="date" name="end" value="${esc(q.end || "")}" style="width:auto"></label><button class="btn">Filter</button></form>
    ${list.length ? `<div class="stack">${list.map((e) => `<div class="panel"><div class="hd"><div><strong>JE-${e.id}</strong> <span class="muted">${fmtDate(e.date)} · ${esc(e.memo || "")}</span></div>
      <div class="row"><span class="badge">${esc(SRC[e.source] || e.source)}</span>${e.reversed_by ? '<span class="badge void">Reversed</span>' : ""}${e.source === "manual" && !e.reversed_by && can.write() ? `<button class="btn sm" data-act="reverse-je" data-id="${e.id}">Reverse</button>` : ""}</div></div>
      ${table([{ label: "Account", f: (l) => `<a href="#/reports/ledger?account_id=${l.account_id}&start=${fyStart()}">${esc(acctLabel(l))}</a>` }, { label: "Debit", m: 1, f: (l) => (l.debit ? money(l.debit) : "") }, { label: "Credit", m: 1, f: (l) => (l.credit ? money(l.credit) : "") }], e.lines,
        { foot: `<td>Total</td><td class="m">${moneyTxt(e.total)}</td><td class="m">${moneyTxt(e.total)}</td>` })}</div>`).join("")}</div>` : `<div class="panel"><div class="empty"><h3>No journal entries found</h3></div></div>`}`;
});

// ---------------------------------------------------------------- reports
const REPORTS = [["pnl", "Profit & Loss", "range"], ["balance-sheet", "Balance Sheet", "asof"], ["cash-flow", "Cash Flow", "range"], ["budget", "Budget vs Actual", "fy"], ["product-profit", "Product Margins", "range"], ["project-profit", "Projects", "none"], ["inventory", "Inventory", "none"],
  ["trial-balance", "Trial Balance", "asof"], ["ar-aging", "A/R Aging", "asof"], ["ap-aging", "A/P Aging", "asof"], ["sales-tax", "Sales Tax", "range"], ["1099", "1099 Vendors", "year"], ["ledger", "General Ledger", "ledger"]];
FORMS["report-ctl"] = (f, d) => {
  const p = new URLSearchParams();
  Object.entries(d).forEach(([k, v]) => { if (v) p.set(k, v); });
  location.hash = `#/reports/${f.dataset.id}?${p}`;
};
function presets(id) {
  const t = new Date(), y = t.getFullYear(), mo = t.getMonth();
  const first = (yy, mm) => isoDate(new Date(yy, mm, 1)), last = (yy, mm) => isoDate(new Date(yy, mm + 1, 0));
  const qs = Math.floor(mo / 3) * 3, fy = fyStart(), fyY = +fy.slice(0, 4), fyM = +fy.slice(5, 7) - 1;
  return [["This month", first(y, mo), last(y, mo)], ["Last month", first(y, mo - 1), last(y, mo - 1)], ["This quarter", first(y, qs), last(y, qs + 2)], ["Year to date", fy, today()], ["Last fiscal year", first(fyY - 1, fyM), isoDate(new Date(fyY, fyM, 0))]]
    .map(([l, s, e]) => `<a class="btn sm" href="#/reports/${id}?start=${s}&end=${e}">${l}</a>`).join("");
}
function reportCell(c, v, r, q) {
  if (v === undefined || v === null) return "";
  if (c.type === "money") return money(v);
  if (c.type === "int") return String(v);
  if (c.type === "date") return fmtDate(v);
  if (c.key === "label" && r.account_id) return `<a href="#/reports/ledger?account_id=${r.account_id}&start=${q.start || fyStart()}&end=${q.end || today()}">${esc(v)}</a>`;
  return esc(v);
}
page(/^\/reports(?:\/([\w-]+))?$/, async (m, q) => {
  const id = m[1] || "pnl", def = REPORTS.find((r) => r[0] === id);
  if (!def) return `<div class="alert">Unknown report.</div>`;
  const kind = def[2];
  q.start = q.start || (kind === "range" || kind === "ledger" ? fyStart() : ""); q.end = q.end || today(); q.year = q.year || (kind === "fy" ? fyStart().slice(0, 4) : String(new Date().getFullYear()));
  const tabs = `<div class="tabs">${REPORTS.map(([k, l]) => `<a href="#/reports/${k}" class="${k === id ? "on" : ""}">${l}</a>`).join("")}</div>`;
  const ctl = `<form data-form="report-ctl" data-id="${id}" class="row wrap controls" style="margin-bottom:16px">
    ${kind === "range" || kind === "ledger" ? `<label class="row muted">From <input type="date" name="start" value="${esc(q.start)}" style="width:auto"></label><label class="row muted">To <input type="date" name="end" value="${esc(q.end)}" style="width:auto"></label>` : ""}
    ${kind === "asof" ? `<label class="row muted">As of <input type="date" name="end" value="${esc(q.end)}" style="width:auto"></label>` : ""}
    ${kind === "year" ? `<label class="row muted">Year <input type="number" name="year" value="${esc(q.year)}" style="width:100px" min="2000" max="2100"></label>` : ""}
    ${kind === "fy" ? `<label class="row muted">Fiscal year starting <input type="number" name="year" value="${esc(q.year)}" style="width:100px" min="2000" max="2100"></label>` : ""}
    ${kind === "ledger" ? `<select name="account_id" style="width:auto;max-width:300px" aria-label="Account">${opts(S.accounts, "id", acctLabel, q.account_id, "Choose account…")}</select>` : ""}
    ${kind === "none" ? "" : '<button class="btn primary">Run report</button>'}${kind === "range" ? `<span class="row" style="gap:6px">${presets(id)}</span>` : ""}</form>`;
  if (kind === "ledger" && !q.account_id) return pageTop("Reports", "", "") + tabs + ctl + `<div class="panel"><div class="empty"><h3>Choose an account</h3><p>Pick an account to see every posting and its running balance.</p></div></div>`;
  const r = await api("GET", `/reports/${id}?${new URLSearchParams({ start: q.start, end: q.end, year: q.year, account_id: q.account_id || "" })}`);
  const extra = id === "sales-tax" ? await taxPaymentsPanel() : "";
  const cols = r.columns, n = cols.length;
  const csvRows = r.rows.filter((x) => x._k !== "header").map((x) => cols.map((c) => x[c.key] ?? ""));
  LAST.report = { file: `${r.title.replace(/[^\w]+/g, "_")}.csv`, head: cols.map((c) => c.label), rows: csvRows };
  const body = r.rows.map((x) => x._k === "header" ? `<tr class="k-header"><td colspan="${n}">${esc(x.label)}</td></tr>` : `<tr class="k-${x._k || "item"}">${cols.map((c) => `<td class="${c.type === "money" || c.type === "int" ? "m" : ""}">${reportCell(c, x[c.key], x, q)}</td>`).join("")}</tr>`).join("");
  return pageTop(r.title, esc(r.subtitle), `${id === "budget" && can.write() ? `<button class="btn" data-act="edit-budget" data-year="${esc(q.year)}">Edit budget</button>` : ""}${id === "sales-tax" && can.write() ? '<button class="btn primary" data-act="tax-pay">Record tax payment</button>' : ""}<button class="btn" data-act="csv" data-name="report">Export CSV</button><button class="btn" data-act="print">Print</button>`) + tabs + ctl +
    (r.balanced === false ? `<div class="alert" style="margin-bottom:14px">This report does not balance. Please check recent journal entries.</div>` : "") +
    `<div class="panel">${r.rows.some((x) => x._k === "item") ? `<div class="tbl-wrap"><table><thead><tr>${cols.map((c) => `<th class="${c.type === "money" || c.type === "int" ? "m" : ""}">${esc(c.label)}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table></div>` : `<div class="empty"><h3>No data for this period</h3></div>`}</div>${extra}`;
});

// ---------------------------------------------------------------- settings
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const SETTING_TABS = [["company", "Company", "admin"], ["taxrates", "Sales tax rates", "admin"], ["users", "Team", "admin"], ["import", "Import", "admin"], ["yearend", "Year-end", "admin"], ["security", "Password", ""], ["data", "Data", "admin"], ["audit", "Activity log", "admin"]];
function userModal(u) {
  modal({
    title: u ? `Edit ${u.name}` : "Invite team member",
    body: `<div class="grid">${F("Name", "name", u ? u.name : "", "required")}${u ? F("Email", "email", u.email, "readonly") : F("Email", "email", "", "required", "email")}
      ${FS("Role", "role", [["admin", "Admin — everything"], ["accountant", "Accountant — create and edit transactions"], ["viewer", "Viewer — read only"]].map(([k, l]) => `<option value="${k}" ${u && u.role === k ? "selected" : k === "viewer" && !u ? "selected" : ""}>${l}</option>`).join(""))}
      ${F(u ? "Reset password (optional)" : "Temporary password", "password", "", `${u ? "" : "required"} minlength="8" autocomplete="new-password"`, "password")}
      ${u ? `<label class="check"><input type="checkbox" name="active" ${u.active ? "checked" : ""}> Can sign in</label>` : ""}</div>`,
    onSubmit: async (f, d) => {
      if (u) { d.active = d.active !== false; if (!d.password) delete d.password; await api("PUT", `/users/${u.id}`, d); } else await api("POST", "/users", d);
      closeModal(); toast("Team updated"); route();
    },
  });
}
ACT["new-user"] = () => userModal(null);
ACT["edit-user"] = (el) => userModal(LAST.users.find((u) => String(u.id) === el.dataset.id));
FORMS.company = async (f, d) => { S.company = await api("PUT", "/company", d); $(".brand small").textContent = S.company.name; toast("Company settings saved"); };
FORMS.password = async (f, d) => {
  if (d.new_password !== d.confirm) throw new Error("New passwords do not match");
  await api("POST", "/auth/password", { current_password: d.current_password, new_password: d.new_password }); f.reset(); toast("Password changed");
};
page(/^\/settings$/, async (m, q) => {
  const tabs = SETTING_TABS.filter((t) => !t[2] || can.admin());
  const tab = tabs.find((t) => t[0] === q.tab) ? q.tab : tabs[0][0], c = S.company;
  let body = "";
  if (tab === "company") {
    body = `<form data-form="company" class="panel" novalidate><div class="bd stack"><div class="grid">${F("Company name", "name", c.name, "required")}${F("Legal name", "legal_name", c.legal_name)}${F("EIN", "ein", c.ein, 'placeholder="12-3456789"')}${F("Email", "email", c.email, "", "email")}
      <div class="span2">${F("Street address", "address", c.address)}</div>${F("City", "city", c.city)}<div class="grid" style="--cols:2">${F("State", "state", c.state, 'maxlength="2"')}${F("ZIP", "zip", c.zip)}</div>${F("Phone", "phone", c.phone)}${F("Website", "website", c.website)}</div>
      <h3>Accounting defaults</h3><div class="grid c3">${FS("Fiscal year starts in", "fiscal_year_start", MONTHS.map((n, i) => `<option value="${i + 1}" ${c.fiscal_year_start === i + 1 ? "selected" : ""}>${n}</option>`).join(""))}
      ${F("Default sales tax rate (%)", "default_tax_rate", c.default_tax_rate, 'step="0.001" min="0" max="30"', "number")}${F("Default payment terms (days)", "default_terms", c.default_terms, 'min="0"', "number")}
      ${F("Invoice prefix", "invoice_prefix", c.invoice_prefix, 'maxlength="10"')}${F("Bill prefix", "bill_prefix", c.bill_prefix, 'maxlength="10"')}${F("Lock books through", "lock_date", c.lock_date, "", "date")}</div>
      <p class="muted" style="margin:0">Transactions dated on or before the lock date cannot be added, changed or voided — use it after filing taxes or closing a period. Clear it to unlock.</p>
      <label class="f"><span>Invoice footer</span><textarea name="invoice_footer" maxlength="500">${esc(c.invoice_footer)}</textarea></label>
      <div class="row" style="justify-content:flex-end"><button class="btn primary">Save settings</button></div></div></form>`;
  } else if (tab === "users") {
    LAST.users = await api("GET", "/users");
    body = `<div class="panel"><div class="hd"><h2>Team</h2><button class="btn primary" data-act="new-user">Invite team member</button></div>${table([
      { label: "Name", f: (u) => esc(u.name) + (u.id === S.user.id ? ' <span class="muted">(you)</span>' : "") }, { label: "Email", f: (u) => esc(u.email) }, { label: "Role", f: (u) => esc(u.role) },
      { label: "Status", f: (u) => (u.active ? '<span class="badge paid">Active</span>' : '<span class="badge void">Disabled</span>') }, { label: "", f: (u) => `<button class="btn sm" data-act="edit-user" data-id="${u.id}">Edit</button>` }], LAST.users)}</div>`;
  } else if (tab === "taxrates") {
    body = await taxRatesTab();
  } else if (tab === "import") {
    body = importTab();
  } else if (tab === "yearend") {
    body = await yearEndTab(q);
  } else if (tab === "security") {
    body = `<form data-form="password" class="panel" style="max-width:480px"><div class="bd stack"><h2>Change password</h2>${F("Current password", "current_password", "", "required autocomplete=current-password", "password")}${F("New password (8+ characters)", "new_password", "", "required minlength=8 autocomplete=new-password", "password")}${F("Confirm new password", "confirm", "", "required autocomplete=new-password", "password")}<button class="btn primary">Update password</button></div></form>`;
  } else if (tab === "data") {
    body = `<div class="stack" style="max-width:640px"><div class="panel"><div class="bd"><h2>Back up your books</h2><p class="muted">Download a complete copy of the database (SQLite). Keep backups somewhere safe and off this machine. The server also saves a daily copy in <code>data/backups</code> and keeps the last 14.</p><a class="btn primary" href="/api/backup" download>Download backup</a></div></div>
      <div class="panel"><div class="bd"><h2>Sample data</h2><p class="muted">Fills an empty company with example customers, invoices, bills and expenses so you can explore the reports. Only works before you have recorded any transactions.</p><button class="btn" data-act="load-demo">Load sample data</button></div></div></div>`;
  } else {
    const log = await api("GET", "/audit");
    body = `<div class="panel"><div class="hd"><h2>Activity log</h2><span class="muted">Latest 300 events</span></div>${table([{ label: "When", f: (a) => esc(a.ts) }, { label: "Who", f: (a) => esc(a.user_name || "") }, { label: "Action", f: (a) => esc(a.action) }, { label: "Detail", f: (a) => esc(a.detail || "") }], log)}</div>`;
  }
  return pageTop("Settings", "") + `<div class="tabs">${tabs.map(([k, l]) => `<a href="#/settings?tab=${k}" class="${k === tab ? "on" : ""}">${l}</a>`).join("")}</div>` + body;
});
