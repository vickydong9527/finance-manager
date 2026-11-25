"use strict";
/* Several sets of books (companies, family) under one login, plus the family pages:
   home, spending, income, transfers, budget, accounts & net worth */

// ---------------------------------------------------------------- switching and creating books
LIVE["book-switch"] = (t, ev) => {
  if (ev && ev.type === "input") return;
  if (t.value === "__new__") { t.value = S.book.id; newBookModal(); return; }
  if (String(t.value) !== String(S.book.id)) switchBook(t.value);
};
LIVE["nb-kind"] = (t) => { if (t.name === "kind") $$(".nb-biz").forEach((e) => e.classList.toggle("hidden", t.value !== "business")); };
function newBookModal() {
  modal({
    title: "New books", submit: "Create books",
    body: `<div data-live="nb-kind"><div class="grid">${FS("What are these books for?", "kind", '<option value="business">A business or company</option><option value="household">My family or personal money</option>')}
      <div>${F("Name", "name", "", 'required placeholder="e.g. Second Company LLC, or Our Family"')}</div>
      <div class="nb-biz">${F("State (2 letters)", "state", "", 'maxlength="2" placeholder="MA"')}</div><div class="nb-biz">${F("Sales tax rate (%)", "default_tax_rate", "", 'step="0.001" min="0" max="30" placeholder="0"', "number")}</div></div>
      <p class="muted" style="margin:14px 0 0">Every set of books is completely separate: its own accounts, customers, entries and reports. You use the same login for all of them and can invite different people to each. Switch between them from the menu on the left.</p></div>`,
    onSubmit: async (f, d) => { const r = await api("POST", "/books", d); closeModal(); toast(`Created “${r.name}”`); await switchBook(r.id); },
  });
}
ACT["new-book"] = newBookModal;

// ---------------------------------------------------------------- spending dialog (family wording, simpler fields)
function spendingModal() {
  modal({
    title: "Add spending", submit: "Save",
    body: `<div class="grid">${F("Date", "date", today(), "required", "date")}${F("Amount", "amount", "", 'required placeholder="0.00"', "number").replace("<input", '<input step="0.01" min="0.01"')}
      ${F("Where / who", "payee", "", 'placeholder="e.g. Grocery store"')}${FS("Category", "account_id", opts(S.accounts.filter((a) => a.type === "expense" && a.active), "id", "name", "", "Choose a category…"), "required")}
      ${FS("Paid with", "pay_account_id", opts(acct.pay(), "id", (a) => `${a.name}${a.subtype === "creditcard" ? " (card)" : ""}`))}${F("Note", "memo")}</div>`,
    onSubmit: async (f, d) => { await api("POST", "/expenses", d); closeModal(); toast("Spending saved"); route(); },
  });
}

// ---------------------------------------------------------------- family home
const monthNav = (base, ym, thisMonth) => `<div class="row"><a class="btn sm" href="#/${base}?month=${shiftMonth(ym, -1)}" aria-label="Previous month">‹</a><h2 style="min-width:150px;text-align:center">${esc(longMonth(ym))}</h2>${ym < thisMonth ? `<a class="btn sm" href="#/${base}?month=${shiftMonth(ym, 1)}" aria-label="Next month">›</a>` : '<span class="btn sm" style="visibility:hidden">›</span>'}</div>`;
const progressBar = (pct, label) => `<div class="track" role="img" aria-label="${esc(label)}"><b style="width:${Math.min(100, pct || 0)}%;background:${pct >= 100 ? "var(--neg)" : pct >= 85 ? "var(--amber)" : "var(--accent)"}"></b></div>`;

async function householdHome(q) {
  const o = await api("GET", `/household/home${q.month ? "?month=" + encodeURIComponent(q.month) : ""}`);
  const hour = new Date().getHours(), first = (S.user.name || "").split(" ")[0] || "there";
  const greet = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  const thisMonth = today().slice(0, 7), prevName = MONTHS_LONG[Number(shiftMonth(o.month, -1).slice(5)) - 1];
  const empty = !o.series.some((s) => s.revenue || s.expense) && !o.money.length;
  const tile = (label, value, cur, prev, goodUp, extra) => `<div class="panel kpi"><div class="t">${label}</div><div class="v ${value < 0 ? "neg" : ""}">${USD.format(value)}</div><div class="cmp">${cur === null ? "" : `<span>${deltaHtml(cur, prev, goodUp)} <span class="muted">vs ${prevName}</span></span>`}${extra ? `<span class="muted">${extra}</span>` : ""}</div></div>`;
  const spendTotal = o.categories.reduce((a, c) => a + c.amount, 0), lvl = { warn: "!", info: "i", bad: "!" };
  const group = (title, list, owed) => (list.length ? `<div class="nw-group"><div class="muted nw-title">${title}</div>${list.map((a) => `<a class="owe-row" href="#/reports/ledger?account_id=${a.id}&start=${fyStart()}"><span>${esc(a.name)}</span><span class="num">${money(a.balance)}</span></a>`).join("")}</div>` : "");
  return pageTop(`${greet}, ${first}`, `${esc(S.company.name)} · ${new Date().toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric", year: "numeric" })}`,
    can.write() ? `<button class="btn" data-act="new-expense">Add spending</button><button class="btn" data-act="new-income">Add income</button><a class="btn primary" href="#/transfers?new=1">Move money</a>` : "") +
    (empty ? `<div class="panel" style="margin-bottom:20px"><div class="empty"><h3>Your family books are empty</h3><p>Add your accounts first (checking, savings, cards), then record income and spending. Or explore with sample data.</p><div class="row" style="justify-content:center"><a class="btn primary" href="#/money">Set up accounts</a>${can.admin() ? `<button class="btn" data-act="load-demo">Load sample data</button>` : ""}</div></div></div>` : "") +
    `<div class="stack"><div class="row spread wrap">${monthNav("dashboard", o.month, thisMonth)}<span class="muted" style="font-size:13px">${o.partial ? `So far this month (through ${fmtDate(o.through)}).` : "Full month."}</span></div>
    <div class="owner-tiles">${tile("Income", o.income, o.income, o.prev.income, true)}${tile("Spending", o.spending, o.spending, o.prev.spending, false)}
      ${tile("Kept (income − spending)", o.saved, o.saved, o.prev.saved, true, o.savings_rate === null ? "" : `${o.savings_rate}% of income`)}${tile("Net worth", o.net_worth, null, 0, true, `${moneyTxt(o.assets)} owned − ${moneyTxt(o.owe)} owed`)}</div>
    <div class="grid" style="align-items:start">
      <div class="panel"><div class="hd"><h2>Where the money went</h2><a href="#/reports/spending">Details</a></div><div class="bd">${o.categories.length ? o.categories.slice(0, 8).map((c) => `<div class="bar-row"><span>${esc(c.name)}</span><span class="num">${moneyTxt(c.amount)} <span class="muted">· ${((c.amount / spendTotal) * 100).toFixed(0)}%</span></span><div class="track"><b style="width:${(c.amount / o.categories[0].amount) * 100}%"></b></div></div>`).join("") : '<div class="muted">No spending recorded this month.</div>'}</div></div>
      <div class="panel"><div class="hd"><h2>Budget this month</h2><a href="#/budget">${can.write() ? "Edit budget" : "Open"}</a></div><div class="bd">${o.budget.length ? o.budget.map((b) => `<div class="bar-row"><span>${esc(b.name)}</span><span class="num ${b.pct >= 100 ? "neg" : ""}">${moneyTxt(b.spent)} <span class="muted">of ${moneyTxt(b.budget)}</span></span>${progressBar(b.pct, `${b.name} ${b.pct}% of budget`)}</div>`).join("") : '<div class="muted">No budget yet. <a href="#/budget">Set monthly limits</a> for the categories you want to watch.</div>'}</div></div></div>
    <div class="panel"><div class="hd"><h2>Needs your attention</h2><span class="muted">${o.watch.length ? o.watch.length + " item" + (o.watch.length === 1 ? "" : "s") : ""}</span></div>
      ${o.watch.length ? o.watch.map((w) => `<a class="attn ${w.level}" href="${esc(w.link || "#/dashboard")}"><i>${lvl[w.level] || "i"}</i><span>${esc(w.text)}</span><b>›</b></a>`).join("") : '<div class="bd"><span style="color:var(--accent)">✓</span> All clear.</div>'}</div>
    <div class="grid" style="align-items:start">
      <div class="panel"><div class="hd"><h2>Your accounts</h2><a href="#/money">Manage</a></div><div class="bd">${group("Cash and bank", o.money)}${group("Credit cards (owed)", o.cards, true)}${group("Loans (owed)", o.loans, true)}${group("Property and investments", o.things)}${o.money.length || o.cards.length || o.loans.length || o.things.length ? "" : '<div class="muted">No accounts yet.</div>'}</div></div>
      <div class="panel"><div class="hd"><h2>Recent activity</h2></div>${o.recent.length ? `<div class="feed">${o.recent.map((r) => `<div><span class="muted">${fmtDate(r.date).slice(0, 5)}</span><span class="row spread"><span>${esc(r.memo || r.source)}</span><span class="num ${r.source === "expense" ? "" : r.source === "income" ? "pos" : "muted"}">${r.source === "expense" ? "−" : r.source === "income" ? "+" : ""}${moneyTxt(r.amount)}</span></span></div>`).join("")}</div>` : '<div class="bd muted">Nothing yet.</div>'}</div></div>
    <div class="panel"><div class="hd"><h2>Last 6 months</h2><div class="legend"><span><i style="background:#17624f"></i>Income</span><span><i style="background:#9aa8ae"></i>Spending</span></div></div><div class="bd">${barChart(o.series)}</div></div></div>`;
}

// ---------------------------------------------------------------- income
function incomeModal() {
  modal({
    title: "Add income", submit: "Save income",
    body: `<div class="grid">${F("Date", "date", today(), "required", "date")}${F("Amount", "amount", "", 'required placeholder="0.00"', "number").replace("<input", '<input step="0.01" min="0.01"')}
      ${FS("Kind of income", "account_id", opts(acct.revenue(), "id", "name"))}${FS("Deposited to", "deposit_account_id", opts(S.accounts.filter((a) => ["bank", "cash"].includes(a.subtype) && a.active), "id", "name"))}
      ${F("From whom", "payer", "", 'placeholder="e.g. Employer payroll"')}${F("Note", "memo")}</div>`,
    onSubmit: async (f, d) => { await api("POST", "/income", d); closeModal(); toast("Income saved"); await loadRefs(); route(); },
  });
}
ACT["new-income"] = incomeModal;
ACT["void-move"] = async (el) => {
  if (!(await confirmBox("Void this entry", "A reversing entry is posted. The original stays on record as voided.", "Void"))) return;
  await api("POST", `/journal/${el.dataset.id}/reverse`); toast("Voided"); route();
};
page(/^\/income$/, async (m, q) => {
  const t = new Date(), start = q.start || isoDate(new Date(t.getFullYear(), t.getMonth(), 1)), end = q.end || today();
  const r = await api("GET", `/income?${new URLSearchParams({ start, end })}`);
  LAST.income = { file: "income.csv", head: ["Date", "From", "Kind", "Deposited to", "Amount", "Status"], rows: r.entries.map((e) => [e.date, e.memo, e.source_name, e.deposit_name, e.amount, e.reversed_by ? "void" : ""]) };
  if (q.new && can.write()) after(incomeModal);
  return pageTop("Income", `${moneyTxt(r.total)} in this period`, `<button class="btn" data-act="csv" data-name="income">Export CSV</button>${can.write() ? '<button class="btn primary" data-act="new-income">Add income</button>' : ""}`) +
    `<form data-form="list-search" data-base="#/income" class="row wrap controls" style="margin-bottom:14px"><label class="row muted">From <input type="date" name="start" value="${esc(start)}" style="width:auto"></label><label class="row muted">To <input type="date" name="end" value="${esc(end)}" style="width:auto"></label><button class="btn">Filter</button></form>
    <div class="panel">${table([{ label: "Date", f: (e) => fmtDate(e.date) }, { label: "From", f: (e) => esc(e.memo || "") }, { label: "Kind", f: (e) => esc(e.source_name || "") }, { label: "Deposited to", f: (e) => esc(e.deposit_name || "") },
      { label: "Amount", m: 1, f: (e) => (e.reversed_by ? `<s class="muted">${moneyTxt(e.amount)}</s>` : money(e.amount)) },
      { label: "", f: (e) => (e.reversed_by ? '<span class="badge void">Void</span>' : can.write() ? `<button class="btn sm danger" data-act="void-move" data-id="${e.id}">Void</button>` : "") }], r.entries, { empty: "No income recorded in this period." })}</div>`;
});

// ---------------------------------------------------------------- transfers (also used by companies)
function transferModal() {
  const list = S.accounts.filter((a) => ["asset", "liability"].includes(a.type) && a.active), label = (a) => `${a.name}${a.type === "liability" ? " (owed)" : ""}`;
  const banks = list.filter((a) => ["bank", "cash"].includes(a.subtype));
  modal({
    title: "Move money", submit: "Save transfer",
    body: `<div class="grid">${FS("From", "from_account_id", opts(banks.length ? banks : list, "id", label))}${FS("To", "to_account_id", opts(list, "id", label, list.length > 1 ? list[1].id : ""))}
      ${F("Amount", "amount", "", 'required placeholder="0.00"', "number").replace("<input", '<input step="0.01" min="0.01"')}${F("Date", "date", today(), "required", "date")}<div class="span2">${F("Note", "memo", "", 'placeholder="e.g. Monthly savings, or paying the credit card"')}</div></div>
      <p class="muted" style="margin:12px 0 0">Moving money between your own accounts is not income or spending. To pay a credit card, move money from your bank account to the card.</p>`,
    onSubmit: async (f, d) => { await api("POST", "/transfers", d); closeModal(); toast("Transfer saved"); await loadRefs(); route(); },
  });
}
ACT["new-transfer"] = transferModal;
page(/^\/transfers$/, async (m, q) => {
  const t = new Date(), start = q.start || isoDate(new Date(t.getFullYear(), t.getMonth() - 2, 1)), end = q.end || today();
  const r = await api("GET", `/transfers?${new URLSearchParams({ start, end })}`);
  if (q.new && can.write()) after(transferModal);
  return pageTop("Transfers", "Money moved between your own accounts", can.write() ? '<button class="btn primary" data-act="new-transfer">Move money</button>' : "") +
    `<form data-form="list-search" data-base="#/transfers" class="row wrap controls" style="margin-bottom:14px"><label class="row muted">From <input type="date" name="start" value="${esc(start)}" style="width:auto"></label><label class="row muted">To <input type="date" name="end" value="${esc(end)}" style="width:auto"></label><button class="btn">Filter</button></form>
    <div class="panel">${table([{ label: "Date", f: (e) => fmtDate(e.date) }, { label: "From", f: (e) => esc(e.from_name || "") }, { label: "To", f: (e) => esc(e.to_name || "") }, { label: "Note", f: (e) => esc((e.memo || "").split(" — ")[1] || "") },
      { label: "Amount", m: 1, f: (e) => (e.reversed_by ? `<s class="muted">${moneyTxt(e.amount)}</s>` : money(e.amount)) },
      { label: "", f: (e) => (e.reversed_by ? '<span class="badge void">Void</span>' : can.write() ? `<button class="btn sm danger" data-act="void-move" data-id="${e.id}">Void</button>` : "") }], r.entries, { empty: "No transfers in this period." })}</div>`;
});

// ---------------------------------------------------------------- monthly budget
ACT["edit-month-budget"] = async () => {
  const r = await api("GET", "/budgets");
  modal({
    title: "Monthly budget", wide: true, submit: "Save budget",
    body: `<p class="muted" style="margin-top:0">How much do you want to spend per month in each category? Leave blank for no limit.</p><div class="tbl-wrap" style="max-height:55vh;overflow:auto"><table class="line-table"><thead><tr><th>Category</th><th class="m">Per month</th></tr></thead><tbody>${r.accounts.filter((a) => a.type === "expense").map((a) => `<tr><td>${esc(a.name)}</td><td style="width:170px"><input type="number" step="1" min="0" data-acc="${a.id}" value="${a.amount ? Math.round((a.amount / 12) * 100) / 100 : ""}" placeholder="0" aria-label="Monthly budget for ${esc(a.name)}"></td></tr>`).join("")}</tbody></table></div>`,
    onSubmit: async (f) => { await api("PUT", "/budgets", { year: r.year, items: $$("[data-acc]", f).map((i) => ({ account_id: i.dataset.acc, amount: (parseFloat(i.value) || 0) * 12 })) }); closeModal(); toast("Budget saved"); route(); },
  });
};
page(/^\/budget$/, async (m, q) => {
  const b = await api("GET", `/household/budget${q.month ? "?month=" + encodeURIComponent(q.month) : ""}`), thisMonth = today().slice(0, 7);
  return pageTop("Budget", "Spending against your monthly limits", can.write() ? '<button class="btn primary" data-act="edit-month-budget">Edit budget</button>' : "") +
    `<div class="stack"><div class="row spread wrap">${monthNav("budget", b.month, thisMonth)}<span class="num">${b.total_budget ? `${moneyTxt(b.total_spent)} spent of ${moneyTxt(b.total_budget)} budgeted` : `${moneyTxt(b.total_spent)} spent`}</span></div>
    ${b.categories.length ? `<div class="panel"><div class="bd">${b.categories.map((c) => `<div class="bar-row"><span><strong>${esc(c.name)}</strong></span><span class="num">${c.budget ? `<span class="${c.remaining < 0 ? "neg" : ""}">${moneyTxt(c.spent)}</span> <span class="muted">of ${moneyTxt(c.budget)} · ${c.remaining < 0 ? `${moneyTxt(-c.remaining)} over` : `${moneyTxt(c.remaining)} left`}</span>` : `${moneyTxt(c.spent)} <span class="muted">· no limit</span>`}</span>${c.budget ? progressBar(c.pct, `${c.name} ${c.pct}% of budget`) : '<div class="track"><b style="width:0"></b></div>'}</div>`).join("")}</div></div>`
      : '<div class="panel"><div class="empty"><h3>No spending or budget yet</h3><p>Set monthly limits for the categories you want to keep an eye on.</p></div></div>'}</div>`;
});

// ---------------------------------------------------------------- accounts & net worth
const ACCOUNT_KINDS = { checking: ["Checking or savings account", "asset", "bank"], cash: ["Cash wallet", "asset", "cash"], card: ["Credit card", "liability", "creditcard"], loan: ["Loan or mortgage", "liability", "other"], property: ["Home, car or other property", "asset", "fixed"], invest: ["Investments or retirement", "asset", "other"] };
function nextCode(type) {
  const base = type === "asset" ? 1000 : 2000, used = S.accounts.filter((a) => a.type === type).map((a) => parseInt(a.code, 10)).filter((n) => n >= base && n < base + 1000);
  return String(used.length ? Math.max(...used) + 10 : base);
}
ACT["new-account-simple"] = () => modal({
  title: "Add an account", submit: "Add account",
  body: `<div class="grid">${FS("What kind?", "kind", Object.entries(ACCOUNT_KINDS).map(([k, v]) => `<option value="${k}">${v[0]}</option>`).join(""))}${F("Name", "name", "", 'required placeholder="e.g. Chase Checking"')}
    ${F("Balance today", "opening", "", 'step="0.01" min="0" placeholder="0.00"', "number")}${F("As of", "date", today(), "", "date")}</div>
    <p class="muted" style="margin:12px 0 0">For a card or loan, enter the amount you owe. The starting balance is recorded against “Opening Balance Equity”, not as income.</p>`,
  onSubmit: async (f, d) => {
    const [, type, subtype] = ACCOUNT_KINDS[d.kind], r = await api("POST", "/accounts", { code: nextCode(type), name: d.name, type, subtype });
    const amt = parseFloat(d.opening) || 0, eq = S.accounts.find((a) => a.type === "equity" && a.subtype === "equity");
    if (amt > 0 && eq) {
      const asset = type === "asset";
      await api("POST", "/journal", { date: d.date, memo: `Opening balance — ${d.name}`, lines: [{ account_id: r.id, debit: asset ? amt : 0, credit: asset ? 0 : amt }, { account_id: eq.id, debit: asset ? 0 : amt, credit: asset ? amt : 0 }] });
    }
    closeModal(); toast("Account added"); await loadRefs(); route();
  },
});
page(/^\/money$/, async () => {
  S.accounts = await api("GET", "/accounts");
  const act = S.accounts.filter((a) => a.active && (a.balance !== 0 || ["bank", "cash", "creditcard"].includes(a.subtype))), pick = (f) => act.filter(f);
  const groups = [["Cash and bank", pick((a) => a.type === "asset" && ["bank", "cash"].includes(a.subtype)), false], ["Property and investments", pick((a) => a.type === "asset" && !["bank", "cash"].includes(a.subtype)), false],
    ["Credit cards", pick((a) => a.subtype === "creditcard"), true], ["Loans", pick((a) => a.type === "liability" && a.subtype !== "creditcard"), true]];
  const owned = groups.slice(0, 2).flatMap((g) => g[1]).reduce((a, x) => a + x.balance, 0), owe = groups.slice(2).flatMap((g) => g[1]).reduce((a, x) => a + x.balance, 0);
  return pageTop("Accounts & net worth", "Everything you own, everything you owe", `<a class="btn" href="#/accounts">Rename categories & accounts</a>${can.write() ? '<button class="btn primary" data-act="new-account-simple">Add an account</button>' : ""}`) +
    `<div class="grid c3" style="margin-bottom:18px"><div class="panel kpi"><div class="t">You own</div><div class="v">${USD.format(owned)}</div></div><div class="panel kpi"><div class="t">You owe</div><div class="v">${USD.format(owe)}</div></div><div class="panel kpi tile-profit"><div class="t">Net worth</div><div class="v ${owned - owe < 0 ? "neg" : ""}">${USD.format(owned - owe)}</div></div></div>
    <div class="stack">${groups.map(([title, list, owed]) => `<div class="panel"><div class="hd"><h2>${title}</h2><span class="num">${money(list.reduce((a, x) => a + x.balance, 0))}</span></div>${table([{ label: "Account", f: (a) => `<a href="#/reports/ledger?account_id=${a.id}&start=${fyStart()}">${esc(a.name)}</a>` }, { label: owed ? "Owed" : "Balance", m: 1, f: (a) => money(a.balance) }], list, { empty: "None yet." })}</div>`).join("")}</div>`;
});
