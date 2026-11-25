"use strict";
/* Cash & daily sales: record cash/card sales, track the cash drawer, deposits to the bank, and drawer counts */

const METHOD_LABEL = { cash: "Cash", card: "Card", check: "Check", other: "Other" };
const METHOD_CLASS = { cash: "paid", card: "open", check: "partial", other: "" };
const methodBadge = (m) => `<span class="badge ${METHOD_CLASS[m]}">${METHOD_LABEL[m] || m}</span>`;
const CASH = { drawer: 0, undeposited: 0 };

page(/^\/cash$/, async (m, q) => {
  const tab = q.tab === "drawer" ? "drawer" : "sales";
  const tabs = `<div class="tabs">${[["sales", "Daily sales"], ["drawer", "Cash drawer & deposits"]].map(([k, l]) => `<a href="#/cash?tab=${k}" class="${k === tab ? "on" : ""}">${l}</a>`).join("")}</div>`;
  if (tab === "sales") return pageTop("Cash & daily sales", "Record every cash or card sale as income, right when it happens.", can.write() ? '<button class="btn primary" data-act="sale-new">Record a sale</button>' : "") + tabs + (await salesTab(q));
  return pageTop("Cash & daily sales", "Where the cash is, what was deposited, and whether it adds up.", can.write() ? '<button class="btn" data-act="count-new">Count the drawer</button><button class="btn primary" data-act="dep-new">Make a deposit</button>' : "") + tabs + (await drawerTab());
});

// ---- daily sales tab
async function salesTab(q) {
  const t = new Date(), start = q.start || isoDate(new Date(t.getFullYear(), t.getMonth(), 1)), end = q.end || today();
  const r = await api("GET", `/cash/sales?${new URLSearchParams({ start, end, method: q.method || "" })}`);
  LAST.cashsales = { file: "daily-sales.csv", head: ["Date", "Description", "Method", "Sales", "Sales tax", "Total", "Entered by", "Status"], rows: r.sales.map((s) => [s.date, s.memo, s.method, s.amount, s.tax, s.total, s.entered_by, s.voided ? "void" : ""]) };
  const seg = `<div class="seg">${[["", "All"], ...Object.entries(METHOD_LABEL)].map(([k, l]) => `<a href="#/cash?${new URLSearchParams({ tab: "sales", start, end, ...(k ? { method: k } : {}) })}" class="${(q.method || "") === k ? "on" : ""}">${l}</a>`).join("")}</div>`;
  return `<div class="grid c4" style="margin-bottom:18px">${[["Cash", r.totals.cash], ["Card", r.totals.card], ["Check", r.totals.check], ["Total received", r.total]].map(([l, v]) => `<div class="panel kpi"><div class="t">${l}</div><div class="v">${USD.format(v)}</div>${l === "Total received" ? `<div class="s">includes ${moneyTxt(r.tax)} sales tax</div>` : ""}</div>`).join("")}</div>
    <form data-form="list-search" data-base="#/cash" class="row wrap controls" style="margin-bottom:14px"><input type="hidden" name="tab" value="sales">${q.method ? `<input type="hidden" name="method" value="${esc(q.method)}">` : ""}${seg}
      <label class="row muted">From <input type="date" name="start" value="${esc(start)}" style="width:auto"></label><label class="row muted">To <input type="date" name="end" value="${esc(end)}" style="width:auto"></label><button class="btn">Filter</button><button type="button" class="btn" data-act="csv" data-name="cashsales">Export CSV</button></form>
    <div class="panel">${table([
      { label: "Date", f: (s) => fmtDate(s.date) }, { label: "Description", f: (s) => esc(s.memo || "Daily sales") }, { label: "Method", f: (s) => methodBadge(s.method) },
      { label: "Sales", m: 1, f: (s) => money(s.amount) }, { label: "Tax", m: 1, f: (s) => (s.tax ? money(s.tax) : "—") }, { label: "Total", m: 1, f: (s) => (s.voided ? `<s class="muted">${moneyTxt(s.total)}</s>` : money(s.total)) },
      { label: "Entered by", f: (s) => `<span class="muted">${esc(s.entered_by || "")}</span>` },
      { label: "", f: (s) => (s.voided ? '<span class="badge void">Void</span>' : can.write() ? `<button class="btn sm danger" data-act="sale-void" data-id="${s.id}">Void</button>` : "") },
    ], r.sales, { empty: "No sales recorded in this period." })}</div>
    <p class="muted" style="max-width:75ch;margin-top:14px">Cash sales land in the Cash on Hand account. Card and check sales wait in Undeposited Funds until you deposit them. Everything here counts as income and sales tax is set aside for you automatically. For invoices customers pay in cash, choose Cash as the method when you record the payment.</p>`;
}
LIVE["sale-calc"] = () => {
  const f = $(".overlay form"); if (!f) return;
  const net = parseFloat(f.amount.value) || 0, tax = r2(net * (parseFloat(f.tax_rate.value) || 0) / 100);
  $("#sale-total").innerHTML = `<span class="muted">Sales tax ${moneyTxt(tax)}</span> · <strong>Customer pays ${moneyTxt(net + tax)}</strong>`;
};
ACT["sale-new"] = () => modal({
  title: "Record a sale", submit: "Record sale",
  body: `<div data-live="sale-calc"><div class="grid">${F("Date", "date", today(), "required", "date")}${FS("Paid by", "method", Object.entries(METHOD_LABEL).map(([k, l]) => `<option value="${k}">${l}</option>`).join(""))}
    ${F("Sales amount (before tax)", "amount", "", 'required step="0.01" min="0.01" placeholder="0.00"', "number")}${F("Sales tax rate (%)", "tax_rate", S.company.default_tax_rate, 'step="0.001" min="0" max="30"', "number")}
    ${FS("Income account", "account_id", opts(acct.revenue(), "id", acctLabel, (acct.revenue().find((a) => a.code === "4000") || {}).id))}${F("Description", "memo", "", 'placeholder="e.g. Saturday counter sales"')}</div>
    <div id="sale-total" style="margin-top:14px;text-align:right"></div></div>`,
  onSubmit: async (f, d) => { await api("POST", "/cash/sales", d); closeModal(); toast("Sale recorded"); route(); },
  onOpen: () => LIVE["sale-calc"](),
});
ACT["sale-void"] = async (el) => {
  if (!(await confirmBox("Void sale", "This reverses the sale in your books. Voided sales are flagged for review on the drawer page.", "Void sale"))) return;
  await api("POST", `/cash/sales/${el.dataset.id}/void`); toast("Sale voided"); route();
};

// ---- drawer tab
const DEP_STATUS = { confirmed: ["paid", "On bank statement"], waiting: ["open", "Waiting for statement"], missing: ["overdue", "Not on statement"], voided: ["void", "Void"] };
async function drawerTab() {
  const r = await api("GET", "/cash/summary");
  Object.assign(CASH, { drawer: r.drawer, undeposited: r.undeposited });
  const lc = r.last_count;
  return (r.alerts.length ? `<div class="alert warn" style="margin-bottom:16px">${r.alerts.map((a) => `<div>${esc(a)}</div>`).join("")}</div>` : "") +
    `<div class="grid c3" style="margin-bottom:18px"><div class="panel kpi"><div class="t">Cash that should be in the drawer</div><div class="v ${r.drawer < 0 ? "neg" : ""}">${USD.format(r.drawer)}</div><div class="s">sales and payments in cash, minus deposits and cash paid out</div></div>
      <div class="panel kpi"><div class="t">Card & check receipts not yet deposited</div><div class="v">${USD.format(r.undeposited)}</div><div class="s">waiting in Undeposited Funds</div></div>
      <div class="panel kpi"><div class="t">Last drawer count</div><div class="v ${lc && lc.difference < 0 ? "neg" : ""}">${lc ? (lc.difference === 0 ? "Matched" : (lc.difference > 0 ? "+" : "") + USD.format(lc.difference)) : "—"}</div><div class="s">${lc ? `${fmtDate(lc.date)} · counted ${moneyTxt(lc.counted)}` : "Never counted"}</div></div></div>
    <div class="stack"><div class="panel"><div class="hd"><h2>Deposits to the bank</h2><a href="#/banking">Import bank statement</a></div>${table([
      { label: "Date", f: (d) => fmtDate(d.date) }, { label: "From", f: (d) => (d.source === "cash" ? "Cash drawer" : "Card / check receipts") + (d.memo ? ` <span class="muted">· ${esc(d.memo)}</span>` : "") }, { label: "Deposited to", f: (d) => esc(d.bank_name) },
      { label: "Amount", m: 1, f: (d) => (d.status === "voided" ? `<s class="muted">${moneyTxt(d.amount)}</s>` : money(d.amount)) }, { label: "Fee", m: 1, f: (d) => (d.fee ? money(d.fee) : "—") },
      { label: "Bank check", f: (d) => `<span class="badge ${DEP_STATUS[d.status][0]}">${DEP_STATUS[d.status][1]}</span>` },
      { label: "", f: (d) => (d.status !== "voided" && can.write() ? `<button class="btn sm danger" data-act="dep-void" data-id="${d.id}">Void</button>` : "") },
    ], r.deposits, { empty: "No deposits yet. When you take cash to the bank, record it here." })}</div>
    <div class="panel"><div class="hd"><h2>Drawer counts</h2></div>${table([
      { label: "Date", f: (k) => fmtDate(k.date) }, { label: "Books said", m: 1, f: (k) => money(k.expected) }, { label: "Counted", m: 1, f: (k) => money(k.counted) },
      { label: "Difference", m: 1, f: (k) => (k.difference === 0 ? '<span class="muted">matched</span>' : money(k.difference)) }, { label: "Books", f: (k) => (k.adjusted ? '<span class="badge paid">adjusted</span>' : k.difference ? '<span class="badge partial">not adjusted</span>' : "") },
      { label: "Note", f: (k) => esc(k.note || "") }, { label: "Counted by", f: (k) => `<span class="muted">${esc(k.counted_by || "")}</span>` },
    ], r.counts, { empty: "No counts yet. Counting the drawer regularly is the best check that every cash sale was recorded." })}</div></div>
    <p class="muted" style="max-width:75ch;margin-top:14px">“On bank statement” appears once an imported bank statement line is matched to the deposit (Banking → Import CSV). A deposit that stays unmatched for more than 5 days is flagged.</p>`;
}
LIVE["dep-source"] = (t) => { if (t.name === "source") { const f = t.closest("form"); f.amount.value = Math.max(0, t.value === "cash" ? CASH.drawer : CASH.undeposited).toFixed(2); } };
ACT["dep-new"] = () => modal({
  title: "Make a deposit", submit: "Record deposit",
  body: `<div data-live="dep-source"><div class="grid">${FS("Deposit from", "source", `<option value="cash">Cash drawer (${moneyTxt(CASH.drawer)})</option><option value="undeposited">Card / check receipts (${moneyTxt(CASH.undeposited)})</option>`)}${F("Date", "date", today(), "required", "date")}
    ${F("Amount deposited", "amount", Math.max(0, CASH.drawer).toFixed(2), 'required step="0.01" min="0.01"', "number")}${F("Processor fee (card deposits)", "fee", "", 'step="0.01" min="0" placeholder="0.00"', "number")}
    ${FS("Deposit to", "account_id", opts(acct.bank(), "id", acctLabel))}${F("Deposit slip / reference", "memo")}</div></div>
    <p class="muted" style="margin:12px 0 0">Enter the gross amount taken from the drawer or receipts. If the card processor keeps a fee, enter it and only the net reaches the bank. You cannot deposit more than is recorded; if the bank got more, record the missing sales first.</p>`,
  onSubmit: async (f, d) => { await api("POST", "/cash/deposits", d); closeModal(); toast("Deposit recorded"); route(); },
});
ACT["dep-void"] = async (el) => {
  if (!(await confirmBox("Void deposit", "The money goes back to the drawer or undeposited funds in your books.", "Void deposit"))) return;
  await api("POST", `/cash/deposits/${el.dataset.id}/void`); toast("Deposit voided"); route();
};
LIVE["count-calc"] = () => {
  const f = $(".overlay form"); if (!f) return;
  const v = parseFloat(f.counted.value), diff = isNaN(v) ? null : r2(v - CASH.drawer);
  $("#count-diff").innerHTML = diff === null ? "" : diff === 0 ? '<strong style="color:var(--accent)">Matches the books.</strong>' : `<strong class="neg">${diff < 0 ? "Short" : "Over"} by ${moneyTxt(Math.abs(diff))}</strong>`;
};
ACT["count-new"] = () => modal({
  title: "Count the cash drawer", submit: "Save count",
  body: `<div data-live="count-calc"><p style="margin-top:0">The books say there should be <strong>${moneyTxt(CASH.drawer)}</strong> in the drawer. Count the cash without looking at that number first, then enter what you counted.</p>
    <div class="grid">${F("Count date", "date", today(), "required", "date")}${F("Cash counted", "counted", "", 'required step="0.01" min="0" placeholder="0.00"', "number")}<div class="span2">${F("Note", "note", "", 'placeholder="e.g. End of day, counted with Maria"')}</div>
    <label class="check span2"><input type="checkbox" name="adjust" checked> Adjust the books to match the count (the difference is recorded in Cash Over/Short)</label></div><div id="count-diff" style="margin-top:12px"></div></div>`,
  onSubmit: async (f, d) => {
    const r = await api("POST", "/cash/counts", { ...d, adjust: !!d.adjust }); closeModal();
    toast(r.difference === 0 ? "Drawer matches the books" : `${r.difference < 0 ? "Short" : "Over"} by ${moneyTxt(Math.abs(r.difference))}${r.adjusted ? " — books adjusted" : ""}`); route();
  },
});
