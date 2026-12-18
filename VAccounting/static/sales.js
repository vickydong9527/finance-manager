"use strict";
/* Sales & purchases pages: invoices, bills, expenses, customers, vendors */

const LAST = {};
FORMS["list-search"] = (f, d) => {
  const p = new URLSearchParams();
  Object.entries(d).forEach(([k, v]) => { if (v) p.set(k, v); });
  location.hash = `${f.dataset.base}${p.toString() ? "?" + p : ""}`;
};
ACT.csv = (el) => { const x = LAST[el.dataset.name]; if (x) exportCSV(x.file, x.head, x.rows); };
ACT.print = () => window.print();
const searchBar = (base, q, extraHidden = {}, placeholder = "Search") =>
  `<form data-form="list-search" data-base="${base}" class="row" style="min-width:240px">${Object.entries(extraHidden).map(([k, v]) => `<input type="hidden" name="${k}" value="${esc(v)}">`).join("")}<input type="search" name="q" value="${esc(q || "")}" placeholder="${placeholder}" aria-label="${placeholder}"></form>`;
const statusSeg = (base, cur, q) => `<div class="seg">${[["", "All"], ["unpaid", "Unpaid"], ["overdue", "Overdue"], ["paid", "Paid"], ["void", "Void"]].map(([k, l]) => `<a href="${base}?${new URLSearchParams({ ...(k ? { status: k } : {}), ...(q ? { q } : {}) })}" class="${(cur || "") === k ? "on" : ""}">${l}</a>`).join("")}</div>`;

// ---------------------------------------------------------------- payments
function payModal(kind, doc) {
  const accts = kind === "invoice" ? acct.receive() : acct.pay();
  modal({
    title: kind === "invoice" ? `Record payment — ${doc.number}` : `Pay bill — ${doc.number}`,
    submit: kind === "invoice" ? "Record payment" : "Record payment",
    body: `<div data-live="pay-method"><div class="grid">${F("Payment date", "date", today(), "required", "date")}${F("Amount", "amount", doc.balance.toFixed(2), 'required inputmode="decimal"', "number").replace("<input", '<input step="0.01" min="0.01"')}
      ${FS(kind === "invoice" ? "Deposit to" : "Paid from", "account_id", opts(accts, "id", acctLabel))}
      ${FS("Method", "method", ["ACH", "Check", "Card", "Cash", "Wire", "Other"].map((m) => `<option>${m}</option>`).join(""))}
      ${F("Reference (check #, confirmation)", "reference")}${F("Memo", "memo")}</div></div>
      <p class="muted" style="margin:12px 0 0">Balance due ${moneyTxt(doc.balance)}. Partial payments are fine.</p>`,
    onSubmit: async (f, d) => { await api("POST", `/${kind}s/${doc.id}/payments`, d); closeModal(); toast("Payment recorded"); route(); },
  });
}
LIVE["pay-method"] = (t) => {
  if (t.name !== "method") return;
  const sel = $(".overlay select[name=account_id]"), list = S.accounts.filter((a) => a.active);
  const want = t.value === "Cash" ? list.find((a) => a.subtype === "cash") : ["Card", "Check"].includes(t.value) ? list.find((a) => a.subtype === "undeposited") : list.find((a) => a.subtype === "bank");
  if (sel && want && [...sel.options].some((o) => o.value === String(want.id))) sel.value = want.id;
};
ACT["pay-doc"] = async (el) => { const kind = el.dataset.kind; payModal(kind, await api("GET", `/${kind}s/${el.dataset.id}`)); };
ACT["credit-invoice"] = async (el) => {
  const d = await api("GET", `/invoices/${el.dataset.id}`);
  modal({
    title: `Issue credit — ${d.number}`, submit: "Issue credit",
    body: `<div class="grid">${F("Date", "date", today(), "required", "date")}${F("Credit amount", "amount", "", "required", "number").replace("<input", `<input step="0.01" min="0.01" max="${d.balance}"`)}<div class="span2">${F("Reason", "reason", "", 'placeholder="Discount, returned goods, write-off…"')}</div></div>
      <p class="muted" style="margin:12px 0 0">Reduces the balance due by up to ${moneyTxt(d.balance)}. Revenue and sales tax are reduced in proportion to the invoice. Void the credit from the payments list to undo it.</p>`,
    onSubmit: async (f, x) => { await api("POST", `/invoices/${d.id}/credit`, x); closeModal(); toast("Credit applied"); route(); },
  });
};
ACT["void-payment"] = async (el) => {
  if (!(await confirmBox("Void payment", "This reverses the payment in the ledger and restores the balance due.", "Void payment"))) return;
  await api("POST", `/payments/${el.dataset.id}/void`); toast("Payment voided"); route();
};
ACT["void-doc"] = async (el) => {
  const kind = el.dataset.kind;
  if (!(await confirmBox(`Void ${kind}`, `Voiding posts a reversing entry and keeps the ${kind} on record as void. This cannot be undone.`, `Void ${kind}`))) return;
  await api("POST", `/${kind}s/${el.dataset.id}/void`); toast(`${kind[0].toUpperCase() + kind.slice(1)} voided`); route();
};
const payTable = (d, kind) => d.payments.length ? `<div class="panel no-print" style="margin-top:20px;max-width:860px"><div class="hd"><h3>Payments</h3></div>${table(
  [{ label: "Date", f: (p) => fmtDate(p.date) }, { label: kind === "invoice" ? "Deposited to" : "Paid from", f: (p) => esc(p.account_name) }, { label: "Method", f: (p) => esc(p.method || "") + (p.reference ? ` · ${esc(p.reference)}` : "") },
    { label: "Amount", m: 1, f: (p) => (p.voided ? `<s class="muted">${moneyTxt(p.amount)}</s>` : money(p.amount)) },
    { label: "", f: (p) => (p.voided ? '<span class="badge void">Void</span>' : can.write() ? `<button class="btn sm danger" data-act="void-payment" data-id="${p.id}">Void</button>` : "") }], d.payments)}</div>` : "";

// ---------------------------------------------------------------- invoices
page(/^\/invoices$/, async (m, q) => {
  const list = await api("GET", `/invoices?${new URLSearchParams({ status: q.status || "", q: q.q || "" })}`);
  LAST.invoices = { file: "invoices.csv", head: ["Number", "Customer", "Issue date", "Due date", "Total", "Balance", "Status"], rows: list.map((i) => [i.number, i.customer_name, i.issue_date, i.due_date, i.total, i.balance, i.status]) };
  const live = list.filter((i) => i.status !== "void");
  return pageTop("Invoices", `${live.length} invoices · ${moneyTxt(live.reduce((a, i) => a + i.balance, 0))} outstanding`,
    `<button class="btn" data-act="csv" data-name="invoices">Export CSV</button>${can.write() ? '<a class="btn primary" href="#/invoices/new">New invoice</a>' : ""}`) +
    `<div class="row wrap spread" style="margin-bottom:14px">${statusSeg("#/invoices", q.status, q.q)}${searchBar("#/invoices", q.q, q.status ? { status: q.status } : {}, "Search number or customer")}</div>
    <div class="panel">${table([
      { label: "Number", f: (i) => `<a href="#/invoices/${i.id}">${esc(i.number)}</a>` }, { label: "Customer", f: (i) => esc(i.customer_name) },
      { label: "Issued", f: (i) => fmtDate(i.issue_date) }, { label: "Due", f: (i) => fmtDate(i.due_date) }, { label: "Total", m: 1, f: (i) => money(i.total) },
      { label: "Balance", m: 1, f: (i) => money(i.balance) }, { label: "Status", f: (i) => badge(i.status) + (i.status === "overdue" ? ` <span class="muted" style="font-size:12px">${i.days_overdue}d</span>` : "") },
    ], list, { href: (i) => `#/invoices/${i.id}`, empty: q.q || q.status ? "No invoices match." : "No invoices yet. Create your first one." })}</div>`;
});

const addrLines = (o, p = "") => [o[p + "address"], [o[p + "city"], o[p + "state"]].filter(Boolean).join(", ") + (o[p + "zip"] ? " " + o[p + "zip"] : "")].filter((x) => x && x.trim()).map(esc).join("<br>");
page(/^\/invoices\/(\d+)$/, async (m) => {
  const d = await api("GET", `/invoices/${m[1]}`), co = S.company;
  const hasPay = d.payments.some((p) => !p.voided);
  const acts = `<a class="btn" href="#/invoices">Back</a><button class="btn" data-act="print">Print / PDF</button>` + (can.write() && d.status !== "void" ? `${!hasPay ? `<a class="btn" href="#/invoices/${d.id}/edit">Edit</a>` : ""}${d.balance > 0 ? `<button class="btn" data-act="credit-invoice" data-id="${d.id}">Issue credit</button><button class="btn primary" data-act="pay-doc" data-kind="invoice" data-id="${d.id}">Record payment</button>` : ""}${!hasPay ? `<button class="btn danger" data-act="void-doc" data-kind="invoice" data-id="${d.id}">Void</button>` : ""}` : "");
  return pageTop(`Invoice ${d.number}`, badge(d.status), acts) + `<div class="doc">
    <div class="head"><div><div class="title">Invoice</div><div style="margin-top:14px"><strong>${esc(co.legal_name || co.name)}</strong><br>${addrLines(co)}${co.email ? `<br>${esc(co.email)}` : ""}${co.phone ? `<br>${esc(co.phone)}` : ""}${co.ein ? `<br>EIN ${esc(co.ein)}` : ""}</div></div>
      <div style="text-align:right">${d.status === "void" ? '<div class="watermark">VOID</div>' : ""}<table class="meta" style="margin-left:auto"><tr><td>Invoice #</td><td>${esc(d.number)}</td></tr><tr><td>Issued</td><td>${fmtDate(d.issue_date)}</td></tr><tr><td>Due</td><td>${fmtDate(d.due_date)}</td></tr>${d.project_id ? `<tr><td>Project</td><td>${esc((S.projects.find((p) => p.id === d.project_id) || {}).name || "")}</td></tr>` : ""}</table></div></div>
    <div style="margin-bottom:24px"><div class="muted">Bill to</div><strong>${esc(d.customer_name)}</strong><br>${addrLines(d, "customer_")}${d.customer_email ? `<br>${esc(d.customer_email)}` : ""}</div>
    <table class="items"><thead><tr><th>Description</th><th class="m">Qty</th><th class="m">Rate</th><th class="m">Amount</th></tr></thead><tbody>
      ${d.items.map((i) => `<tr><td>${esc(i.description)}${i.taxable ? "" : ' <span class="muted">(non-taxable)</span>'}</td><td class="m">${i.qty}</td><td class="m">${money(i.unit_price)}</td><td class="m">${money(i.amount)}</td></tr>`).join("")}</tbody></table>
    <div class="totals"><div><span>Subtotal</span><span class="num">${money(d.subtotal)}</span></div>${d.tax ? `<div><span>Sales tax (${d.tax_rate}%)</span><span class="num">${money(d.tax)}</span></div>` : ""}
      <div><span>Total</span><span class="num">${money(d.total)}</span></div>${d.paid ? `<div><span>Paid</span><span class="num">−${money(d.paid)}</span></div>` : ""}<div class="due"><span>Balance due</span><span class="num">${money(d.balance)}</span></div></div>
    ${invoiceJobBlock(d)}${d.notes ? `<p style="margin-top:28px;white-space:pre-wrap">${esc(d.notes)}</p>` : ""}${co.invoice_footer ? `<p class="muted" style="margin-top:20px">${esc(co.invoice_footer)}</p>` : ""}</div>${payTable(d, "invoice")}${await attachPanel("invoice", d.id)}`;
});

const projectSel = (sel) => FS("Project (optional)", "project_id", opts(S.projects.filter((p) => p.status === "active" || String(p.id) === String(sel)), "id", "name", sel, "— none —"));
const itemLabel = (i) => i.name + (i.kind === "inventory" ? ` · ${i.qty} in stock` : "");
const FREQ_LABEL = { weekly: "Every week", biweekly: "Every 2 weeks", monthly: "Every month", quarterly: "Every quarter", yearly: "Every year" };
const nextPeriod = (iso, freq) => {
  const d = new Date(iso + "T00:00:00");
  if (freq === "weekly" || freq === "biweekly") { d.setDate(d.getDate() + (freq === "weekly" ? 7 : 14)); return isoDate(d); }
  const n = { monthly: 1, quarterly: 3, yearly: 12 }[freq], day = d.getDate();
  d.setDate(1); d.setMonth(d.getMonth() + n);
  d.setDate(Math.min(day, new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate()));
  return isoDate(d);
};

const lineRowInv = (it = {}) => `<tr class="line"><td style="min-width:150px"><select name="item_id" data-live="item-pick" aria-label="Product">${opts(S.items.filter((i) => i.active || String(i.id) === String(it.item_id)), "id", itemLabel, it.item_id, "Custom line")}</select></td>
  <td style="min-width:170px"><input type="text" name="description" value="${esc(it.description || "")}" placeholder="Description" aria-label="Description"></td>
  <td style="width:76px"><input type="number" name="qty" value="${it.qty ?? 1}" min="0" step="any" aria-label="Quantity"></td>
  <td style="width:104px"><input type="number" name="unit_price" value="${it.unit_price ?? ""}" min="0" step="any" placeholder="0.00" aria-label="Unit price"></td>
  <td style="width:210px"><select name="account_id" aria-label="Income account">${opts(acct.revenue(), "id", acctLabel, it.account_id || (acct.revenue().find((a) => a.code === "4100") || {}).id)}</select></td>
  <td style="width:44px;text-align:center"><input type="checkbox" name="taxable" ${it.taxable === false ? "" : "checked"} aria-label="Taxable"></td>
  <td class="m line-amt" style="width:100px;padding-top:12px">$0.00</td><td style="width:30px"><button type="button" class="x" data-act="rm-line" aria-label="Remove line">×</button></td></tr>`;
ACT["rm-line"] = (el) => { const tb = el.closest("tbody"); if (tb.children.length > 1) { el.closest("tr").remove(); LIVE["doc-calc"](tb); } };
ACT["add-line-inv"] = () => { $("#lines").insertAdjacentHTML("beforeend", lineRowInv()); const rows = $$("#lines tr"); $("select", rows[rows.length - 1]).focus(); };
ACT["add-line-bill"] = () => { $("#lines").insertAdjacentHTML("beforeend", lineRowBill()); const rows = $$("#lines tr"); $("select", rows[rows.length - 1]).focus(); };
ACT["quick-contact"] = (el) => contactModal(el.dataset.kind, null, async (id) => { await loadRefs(); const sel = $(`#doc-form [name=${el.dataset.kind}_id]`); sel.innerHTML = opts(S[el.dataset.kind + "s"].filter((c) => c.active), "id", "name", id, "Select…"); LIVE["doc-calc"](sel); });

LIVE["item-pick"] = (t) => {
  const row = t.closest("tr"), item = S.items.find((i) => String(i.id) === t.value);
  if (item) {
    const d = $("[name=description]", row);
    if (!d.value || d.dataset.auto) { d.value = item.name; d.dataset.auto = "1"; }
    $("[name=unit_price]", row).value = item.sale_price || "";
    if (item.income_account_id) $("[name=account_id]", row).value = item.income_account_id;
    $("[name=taxable]", row).checked = item.taxable;
  }
  LIVE["doc-calc"](t);
};
LIVE["tax-preset"] = (t) => { const f = $("#doc-form"), r = S.taxRates.find((x) => String(x.id) === t.value); if (r) f.tax_rate.value = r.rate; LIVE["doc-calc"](t); };
LIVE["doc-calc"] = (t) => {
  const f = $("#doc-form"); if (!f) return;
  const kind = f.dataset.kind;
  if (kind !== "bill") {
    const cust = S.customers.find((c) => String(c.id) === f.customer_id.value);
    if (t.name === "due_date") f.dataset.dueTouched = "1";
    if ((t.name === "customer_id" || t.name === "issue_date") && !f.dataset.dueTouched && f.issue_date.value) f.due_date.value = addDays(f.issue_date.value, kind === "estimate" ? 30 : cust ? cust.terms_days : S.company.default_terms);
    if (t.name === "customer_id" && !f.dataset.id && cust) {
      const tr = S.taxRates.find((x) => x.id === cust.tax_rate_id);
      f.tax_rate.value = tr ? tr.rate : S.company.default_tax_rate;
      if (f.tax_preset) f.tax_preset.value = tr ? tr.id : "";
    }
    const exempt = cust && cust.tax_exempt;
    $("#exempt-note").classList.toggle("hidden", !exempt);
    let sub = 0, taxable = 0;
    $$(".line", f).forEach((r) => {
      const amt = r2((parseFloat($("[name=qty]", r).value) || 0) * (parseFloat($("[name=unit_price]", r).value) || 0));
      $(".line-amt", r).textContent = moneyTxt(amt); sub += amt;
      if ($("[name=taxable]", r).checked && !exempt) taxable += amt;
    });
    const tax = r2(taxable * (parseFloat(f.tax_rate.value) || 0) / 100);
    $("#t-sub").textContent = moneyTxt(sub); $("#t-tax").textContent = moneyTxt(tax); $("#t-total").textContent = moneyTxt(sub + tax);
  } else {
    if (t.name === "due_date") f.dataset.dueTouched = "1";
    const v = S.vendors.find((c) => String(c.id) === f.vendor_id.value);
    if ((t.name === "vendor_id" || t.name === "bill_date") && !f.dataset.dueTouched && f.bill_date.value) f.due_date.value = addDays(f.bill_date.value, v ? v.terms_days : 30);
    let sub = 0;
    $$(".line", f).forEach((r) => { sub += r2(parseFloat($("[name=amount]", r).value) || 0); });
    $("#t-total").textContent = moneyTxt(sub);
  }
};

async function salesDocForm(kind, m, q) {
  if (!can.write()) return `<div class="alert">Your role is read-only.</div>`;
  const est = kind === "estimate", base = `#/${kind}s`;
  const doc = m[2] ? await api("GET", `/${kind}s/${m[2]}`) : null;
  const cid = doc ? doc.customer_id : q.customer || "", proj = doc ? doc.project_id : q.project || "";
  const dueVal = doc ? (est ? doc.expiry_date : doc.due_date) : "";
  const label = est ? "estimate" : "invoice";
  after(() => LIVE["doc-calc"]($("#doc-form [name=issue_date]")));
  return pageTop(doc ? `Edit ${doc.number}` : `New ${label}`, "", `<a class="btn" href="${doc ? base + "/" + doc.id : base}">Cancel</a>`) +
    `<form id="doc-form" data-form="salesdoc" data-kind="${kind}" data-id="${doc ? doc.id : ""}" data-live="doc-calc" ${doc ? 'data-due-touched="1"' : ""} class="panel" novalidate><div class="bd stack">
    <div class="grid c4"><div style="grid-column:span 2"><label class="f"><span>Customer</span><select name="customer_id" required>${opts(S.customers.filter((c) => c.active || String(c.id) === String(cid)), "id", "name", cid, "Select…")}</select></label>
      <button type="button" class="btn link" style="margin-top:4px" data-act="quick-contact" data-kind="customer">+ New customer</button></div>
      ${F("Issue date", "issue_date", doc ? doc.issue_date : today(), "required", "date")}${F(est ? "Valid until" : "Due date", "due_date", dueVal, "required", "date")}</div>
    <div class="tbl-wrap"><table class="line-table"><thead><tr><th>Product</th><th>Description</th><th class="m">Qty</th><th class="m">Rate</th><th>Income account</th><th title="Charge sales tax on this line">Tax</th><th class="m">Amount</th><th></th></tr></thead><tbody id="lines">${(doc ? doc.items : [{}]).map(lineRowInv).join("")}</tbody></table></div>
    <button type="button" class="btn sm" style="align-self:flex-start" data-act="add-line-inv">+ Add line</button>
    <div class="grid c3">${projectSel(proj)}${!doc && !est ? `${FS("Repeat this invoice", "repeat", `<option value="">Does not repeat</option>${Object.entries(FREQ_LABEL).map(([k, l]) => `<option value="${k}">${l}</option>`).join("")}`)}${F("Stop repeating after (optional)", "repeat_end", "", "", "date")}` : ""}</div>
    <div class="grid c3" style="align-items:start"><div class="span2"><label class="f"><span>Notes shown on ${label}</span><textarea name="notes" maxlength="2000">${esc(doc ? doc.notes : "")}</textarea></label></div>
      <div class="totals-box">${S.taxRates.length ? FS("Tax rate preset", "tax_preset", opts(S.taxRates, "id", (t) => `${t.name} (${t.rate}%)`, "", "Custom rate"), 'data-live="tax-preset"') : ""}
        <label class="f" style="margin:8px 0"><span>Sales tax rate (%)</span><input type="number" name="tax_rate" value="${doc ? doc.tax_rate : S.company.default_tax_rate}" min="0" max="30" step="0.001"></label>
        <div id="exempt-note" class="muted hidden" style="font-size:12px">Customer is tax-exempt: no tax is charged.</div>
        <div><span>Subtotal</span><span class="num" id="t-sub">$0.00</span></div><div><span>Sales tax</span><span class="num" id="t-tax">$0.00</span></div><div class="grand"><span>Total</span><span class="num" id="t-total">$0.00</span></div></div></div>
    <div class="row" style="justify-content:flex-end"><button class="btn primary">${doc ? "Save changes" : est ? "Create estimate" : "Create invoice"}</button></div></div></form>`;
}
page(/^\/invoices\/(new|(\d+)\/edit)$/, (m, q) => salesDocForm("invoice", m, q));
FORMS.salesdoc = async (f, d) => {
  const kind = f.dataset.kind, id = f.dataset.id;
  const items = $$(".line", f).map((r) => ({ item_id: $("[name=item_id]", r).value || null, description: $("[name=description]", r).value, qty: $("[name=qty]", r).value, unit_price: $("[name=unit_price]", r).value, account_id: $("[name=account_id]", r).value, taxable: $("[name=taxable]", r).checked }))
    .filter((i) => i.description.trim() || parseFloat(i.unit_price) || i.item_id);
  const body = { customer_id: d.customer_id, issue_date: d.issue_date, tax_rate: d.tax_rate, notes: d.notes, items, project_id: d.project_id || null };
  if (kind === "estimate") body.expiry_date = d.due_date; else body.due_date = d.due_date;
  const path = `/${kind}s`;
  const r = id ? await api("PUT", `${path}/${id}`, body) : await api("POST", path, body);
  if (kind === "invoice" && !id && d.repeat) {
    try {
      const start = nextPeriod(d.issue_date, d.repeat);
      await api("POST", "/recurring", { kind: "invoice", frequency: d.repeat, start_date: start, end_date: d.repeat_end || null, payload: { customer_id: body.customer_id, tax_rate: body.tax_rate, notes: body.notes, items, project_id: body.project_id } });
      toast(`Invoice created. The next one is scheduled for ${fmtDate(start)}.`);
    } catch (err) { toast(`Invoice saved, but the repeat schedule failed: ${err.message}`, true); }
  } else toast(id ? `${kind[0].toUpperCase() + kind.slice(1)} updated` : `${kind[0].toUpperCase() + kind.slice(1)} created`);
  await loadRefs(); location.hash = `#/${kind}s/${r.id}`;
};

// ---------------------------------------------------------------- bills
page(/^\/bills$/, async (m, q) => {
  const list = await api("GET", `/bills?${new URLSearchParams({ status: q.status || "", q: q.q || "" })}`);
  LAST.bills = { file: "bills.csv", head: ["Number", "Vendor", "Vendor ref", "Bill date", "Due date", "Total", "Balance", "Status"], rows: list.map((i) => [i.number, i.vendor_name, i.vendor_ref, i.bill_date, i.due_date, i.total, i.balance, i.status]) };
  const live = list.filter((i) => i.status !== "void");
  return pageTop("Bills", `${live.length} bills · ${moneyTxt(live.reduce((a, i) => a + i.balance, 0))} to pay`,
    `<button class="btn" data-act="csv" data-name="bills">Export CSV</button>${can.write() ? '<a class="btn primary" href="#/bills/new">Enter bill</a>' : ""}`) +
    `<div class="row wrap spread" style="margin-bottom:14px">${statusSeg("#/bills", q.status, q.q)}${searchBar("#/bills", q.q, q.status ? { status: q.status } : {}, "Search vendor or bill #")}</div>
    <div class="panel">${table([
      { label: "Bill", f: (i) => `<a href="#/bills/${i.id}">${esc(i.number)}</a>` }, { label: "Vendor", f: (i) => esc(i.vendor_name) }, { label: "Vendor ref", f: (i) => esc(i.vendor_ref || "") },
      { label: "Bill date", f: (i) => fmtDate(i.bill_date) }, { label: "Due", f: (i) => fmtDate(i.due_date) }, { label: "Total", m: 1, f: (i) => money(i.total) }, { label: "Balance", m: 1, f: (i) => money(i.balance) },
      { label: "Status", f: (i) => badge(i.status) },
    ], list, { href: (i) => `#/bills/${i.id}`, empty: q.q || q.status ? "No bills match." : "No bills yet. Enter one when a vendor sends an invoice." })}</div>`;
});
page(/^\/bills\/(\d+)$/, async (m) => {
  const d = await api("GET", `/bills/${m[1]}`);
  const hasPay = d.payments.some((p) => !p.voided);
  const acts = `<a class="btn" href="#/bills">Back</a>` + (can.write() && d.status !== "void" ? `${!hasPay ? `<a class="btn" href="#/bills/${d.id}/edit">Edit</a>` : ""}${d.balance > 0 ? `<button class="btn primary" data-act="pay-doc" data-kind="bill" data-id="${d.id}">Pay bill</button>` : ""}${!hasPay ? `<button class="btn danger" data-act="void-doc" data-kind="bill" data-id="${d.id}">Void</button>` : ""}` : "");
  return pageTop(`Bill ${d.number}`, badge(d.status), acts) + `<div class="doc"><div class="head"><div><div class="title">Bill</div><div style="margin-top:14px"><span class="muted">From</span><br><strong>${esc(d.vendor_name)}</strong></div></div>
    <div style="text-align:right">${d.status === "void" ? '<div class="watermark">VOID</div>' : ""}<table class="meta" style="margin-left:auto"><tr><td>Bill #</td><td>${esc(d.number)}</td></tr>${d.vendor_ref ? `<tr><td>Vendor ref</td><td>${esc(d.vendor_ref)}</td></tr>` : ""}<tr><td>Bill date</td><td>${fmtDate(d.bill_date)}</td></tr><tr><td>Due</td><td>${fmtDate(d.due_date)}</td></tr></table></div></div>
    <table class="items"><thead><tr><th>Description</th><th>Category</th><th class="m">Amount</th></tr></thead><tbody>${d.items.map((i) => `<tr><td>${esc(i.description)}${i.qty ? ` <span class="muted">× ${i.qty}</span>` : ""}</td><td>${esc(i.account_name)}</td><td class="m">${money(i.amount)}</td></tr>`).join("")}</tbody></table>
    <div class="totals"><div><span>Total</span><span class="num">${money(d.total)}</span></div>${d.paid ? `<div><span>Paid</span><span class="num">−${money(d.paid)}</span></div>` : ""}<div class="due"><span>Balance due</span><span class="num">${money(d.balance)}</span></div></div>
    ${d.notes ? `<p style="margin-top:24px;white-space:pre-wrap">${esc(d.notes)}</p>` : ""}</div>${payTable(d, "bill")}${await attachPanel("bill", d.id)}`;
});
const billItemRow = (it = {}) => {
  const item = it.item_id ? S.items.find((x) => x.id === it.item_id) : null, inv = item && item.kind === "inventory";
  const accts = inv ? S.accounts.filter((a) => a.id === item.asset_account_id) : acct.expense();
  return `<tr class="line"><td style="min-width:150px"><select name="item_id" data-live="bill-item-pick" aria-label="Product">${opts(S.items.filter((i) => i.kind !== "service" && (i.active || i.id === it.item_id)), "id", itemLabel, it.item_id, "Expense line")}</select></td>
  <td style="min-width:170px"><input type="text" name="description" value="${esc(it.description || "")}" placeholder="Description" aria-label="Description"></td>
  <td style="width:76px"><input type="number" name="qty" value="${it.qty ?? ""}" min="0" step="any" placeholder="Qty" aria-label="Quantity received" ${inv ? "" : "disabled"}></td>
  <td style="width:230px"><select name="account_id" aria-label="Category" ${inv ? "disabled" : ""}>${opts(accts, "id", acctLabel, it.account_id, inv ? "" : "Category…")}</select></td>
  <td style="width:120px"><input type="number" name="amount" value="${it.amount ?? ""}" min="0" step="0.01" placeholder="0.00" aria-label="Amount"></td><td style="width:30px"><button type="button" class="x" data-act="rm-line" aria-label="Remove line">×</button></td></tr>`;
};
const lineRowBill = billItemRow;
LIVE["bill-item-pick"] = (t) => {
  const row = t.closest("tr"), item = S.items.find((i) => String(i.id) === t.value), inv = item && item.kind === "inventory";
  const d = $("[name=description]", row);
  if (item && (!d.value || d.dataset.auto)) { d.value = item.name; d.dataset.auto = "1"; }
  const q = $("[name=qty]", row), sel = $("[name=account_id]", row);
  q.disabled = !inv; if (!inv) q.value = "";
  sel.disabled = !!inv;
  sel.innerHTML = inv ? opts(S.accounts.filter((a) => a.id === item.asset_account_id), "id", acctLabel, item.asset_account_id) : opts(acct.expense(), "id", acctLabel, "", "Category…");
  LIVE["doc-calc"](t);
};
page(/^\/bills\/(new|(\d+)\/edit)$/, async (m, q) => {
  if (!can.write()) return `<div class="alert">Your role is read-only.</div>`;
  const b = m[2] ? await api("GET", `/bills/${m[2]}`) : null;
  after(() => LIVE["doc-calc"]($("#doc-form [name=bill_date]")));
  return pageTop(b ? `Edit ${b.number}` : "Enter bill", "", `<a class="btn" href="${b ? "#/bills/" + b.id : "#/bills"}">Cancel</a>`) +
    `<form id="doc-form" data-form="bill" data-kind="bill" data-id="${b ? b.id : ""}" data-live="doc-calc" ${b ? 'data-due-touched="1"' : ""} class="panel" novalidate><div class="bd stack">
    <div class="grid c4"><div><label class="f"><span>Vendor</span><select name="vendor_id" required>${opts(S.vendors.filter((c) => c.active || (b && c.id === b.vendor_id)), "id", "name", b ? b.vendor_id : "", "Select…")}</select></label>
      <button type="button" class="btn link" style="margin-top:4px" data-act="quick-contact" data-kind="vendor">+ New vendor</button></div>
      ${F("Bill date", "bill_date", b ? b.bill_date : today(), "required", "date")}${F("Due date", "due_date", b ? b.due_date : "", "required", "date")}${F("Vendor's invoice #", "vendor_ref", b ? b.vendor_ref || "" : "")}</div>
    <div class="tbl-wrap"><table class="line-table"><thead><tr><th>Product</th><th>Description</th><th class="m">Qty</th><th>Category</th><th class="m">Amount</th><th></th></tr></thead><tbody id="lines">${(b ? b.items : [{}]).map(billItemRow).join("")}</tbody></table></div>
    <button type="button" class="btn sm" style="align-self:flex-start" data-act="add-line-bill">+ Add line</button>
    <p class="muted" style="margin:0;font-size:13px">Choosing a stocked product adds the quantity to inventory at the amount you enter (average cost). Its cost reaches the P&amp;L when it is sold.</p>
    <div class="grid c3" style="align-items:start"><div class="span2"><div class="grid">${projectSel(b ? b.project_id : q.project || "")}</div><label class="f" style="margin-top:12px"><span>Notes</span><textarea name="notes" maxlength="2000">${esc(b ? b.notes : "")}</textarea></label></div>
      <div class="totals-box"><div class="grand"><span>Total</span><span class="num" id="t-total">$0.00</span></div></div></div>
    <div class="row" style="justify-content:flex-end"><button class="btn primary">${b ? "Save changes" : "Save bill"}</button></div></div></form>`;
});
FORMS.bill = async (f, d) => {
  const items = $$(".line", f).map((r) => ({ item_id: $("[name=item_id]", r).value || null, description: $("[name=description]", r).value, qty: $("[name=qty]", r).value, account_id: $("[name=account_id]", r).value, amount: $("[name=amount]", r).value }))
    .filter((i) => i.description.trim() || parseFloat(i.amount) || i.item_id);
  const body = { vendor_id: d.vendor_id, bill_date: d.bill_date, due_date: d.due_date, vendor_ref: d.vendor_ref, notes: d.notes, items, project_id: d.project_id || null };
  const r = f.dataset.id ? await api("PUT", `/bills/${f.dataset.id}`, body) : await api("POST", "/bills", body);
  toast(f.dataset.id ? "Bill updated" : "Bill saved");
  await loadRefs(); location.hash = `#/bills/${r.id}`;
};

// ---------------------------------------------------------------- expenses
function expenseModal() {
  if (isHome()) return spendingModal();
  modal({
    title: "Add expense", submit: "Save expense", wide: true,
    body: `<div class="grid">${F("Date", "date", today(), "required", "date")}${F("Amount", "amount", "", 'required inputmode="decimal" placeholder="0.00"', "number").replace("<input", '<input step="0.01" min="0.01"')}
      ${FS("Vendor (optional)", "vendor_id", opts(S.vendors.filter((v) => v.active), "id", "name", "", "— none —"))}${F("Or payee name", "payee", "", 'placeholder="e.g. Amazon"')}
      ${FS("Category", "account_id", opts(acct.expense(), "id", acctLabel, "", "Choose a category…"), "required")}${FS("Paid from", "pay_account_id", opts(acct.pay(), "id", acctLabel))}
      ${F("Reference", "reference")}${F("Memo", "memo")}${projectSel("")}</div>`,
    onSubmit: async (f, d) => { d.project_id = d.project_id || null; await api("POST", "/expenses", d); closeModal(); toast("Expense saved"); route(); },
  });
}
ACT["new-expense"] = expenseModal;
ACT["void-expense"] = async (el) => {
  if (!(await confirmBox("Void expense", "A reversing entry will be posted and the expense stays on record as void.", "Void expense"))) return;
  await api("POST", `/expenses/${el.dataset.id}/void`); toast("Expense voided"); route();
};
page(/^\/expenses$/, async (m, q) => {
  const start = q.start || "", end = q.end || "";
  const list = await api("GET", `/expenses?${new URLSearchParams({ q: q.q || "", start, end })}`);
  LAST.expenses = { file: "expenses.csv", head: ["Date", "Payee", "Category", "Paid from", "Amount", "Memo", "Status"], rows: list.map((e) => [e.date, e.payee_name, e.category, e.paid_from, e.amount, e.memo, e.voided ? "void" : ""]) };
  const total = list.filter((e) => !e.voided).reduce((a, e) => a + e.amount, 0);
  if (q.new && can.write()) after(expenseModal);
  return pageTop(isHome() ? "Spending" : "Expenses", `${moneyTxt(total)} in this view`, `<button class="btn" data-act="csv" data-name="expenses">Export CSV</button>${can.write() ? `<button class="btn primary" data-act="new-expense">${isHome() ? "Add spending" : "Add expense"}</button>` : ""}`) +
    `<form data-form="list-search" data-base="#/expenses" class="row wrap controls" style="margin-bottom:14px"><input type="search" name="q" value="${esc(q.q || "")}" placeholder="Search payee, category, memo" style="max-width:280px"><label class="row muted">From <input type="date" name="start" value="${esc(start)}" style="width:auto"></label><label class="row muted">To <input type="date" name="end" value="${esc(end)}" style="width:auto"></label><button class="btn">Filter</button></form>
    <div class="panel">${table([
      { label: "Date", f: (e) => fmtDate(e.date) }, { label: "Payee", f: (e) => esc(e.payee_name || "—") }, { label: "Category", f: (e) => esc(e.category) }, { label: "Paid from", f: (e) => esc(e.paid_from) },
      { label: "Memo", f: (e) => esc(e.memo || "") }, { label: "Amount", m: 1, f: (e) => (e.voided ? `<s class="muted">${moneyTxt(e.amount)}</s>` : money(e.amount)) },
      { label: "", f: (e) => `<button class="btn sm" data-act="expense-files" data-id="${e.id}">Files</button> ` + (e.voided ? '<span class="badge void">Void</span>' : can.write() ? `<button class="btn sm danger" data-act="void-expense" data-id="${e.id}">Void</button>` : "") },
    ], list, { empty: "No expenses found." })}</div>`;
});

// ---------------------------------------------------------------- customers & vendors
function contactModal(kind, c, onDone) {
  const cust = kind === "customer";
  modal({
    title: `${c ? "Edit" : "New"} ${kind}`, wide: true,
    body: `<div class="grid">${F("Name", "name", c ? c.name : "", "required")}${F("Email", "email", c ? c.email : "", "", "email")}${F("Phone", "phone", c ? c.phone : "")}${F("Payment terms (days)", "terms_days", c ? c.terms_days : S.company.default_terms, 'min="0"', "number")}
      <div class="span2">${F("Street address", "address", c ? c.address : "")}</div>${F("City", "city", c ? c.city : "")}<div class="grid" style="--cols:2">${F("State", "state", c ? c.state : "", 'maxlength="2"')}${F("ZIP", "zip", c ? c.zip : "")}</div>
      ${cust ? `<label class="check"><input type="checkbox" name="tax_exempt" ${c && c.tax_exempt ? "checked" : ""}> Tax-exempt (no sales tax)</label>${FS("Default sales tax rate", "tax_rate_id", opts(S.taxRates, "id", (t) => `${t.name} (${t.rate}%)`, c && c.tax_rate_id, "Company default"))}`
        : `${F("Tax ID (EIN / SSN)", "tax_id", c ? c.tax_id : "", 'placeholder="12-3456789"')}<label class="check"><input type="checkbox" name="is_1099" ${c && c.is_1099 ? "checked" : ""}> Track for 1099 reporting</label>`}
      <div class="span2"><label class="f"><span>Notes</span><textarea name="notes">${esc(c ? c.notes : "")}</textarea></label></div>
      ${c ? `<label class="check span2"><input type="checkbox" name="active" ${c.active ? "checked" : ""}> Active</label>` : ""}</div>`,
    onSubmit: async (f, d) => {
      if (!c) d.kind = kind; else if (d.active === undefined) d.active = true;
      const r = c ? await api("PUT", `/contacts/${c.id}`, d) : await api("POST", "/contacts", d);
      closeModal(); toast(`${kind[0].toUpperCase() + kind.slice(1)} saved`); if (onDone) await onDone(c ? c.id : r.id); else await refreshAll();
    },
  });
}
ACT["new-contact"] = (el) => contactModal(el.dataset.kind);
ACT["edit-contact"] = async (el) => contactModal(el.dataset.kind, await api("GET", `/contacts/${el.dataset.id}`), async () => { await loadRefs(); route(); });
ACT["del-contact"] = async (el) => {
  if (!(await confirmBox("Delete contact", "If this contact has transactions it will be deactivated instead of deleted.", "Delete"))) return;
  const r = await api("DELETE", `/contacts/${el.dataset.id}`); toast(r.deactivated ? "Contact deactivated (has history)" : "Contact deleted");
  await loadRefs(); location.hash = `#/${el.dataset.kind}s`;
};
page(/^\/(customers|vendors)$/, async (m, q) => {
  const kind = m[1].slice(0, -1), label = kind === "customer" ? "Customers" : "Vendors";
  const list = await api("GET", `/contacts?${new URLSearchParams({ kind, q: q.q || "" })}`);
  LAST[m[1]] = { file: `${m[1]}.csv`, head: ["Name", "Email", "Phone", "Terms", "Balance", "Overdue", "Active"], rows: list.map((c) => [c.name, c.email, c.phone, c.terms_days, c.balance, c.overdue, c.active ? "yes" : "no"]) };
  return pageTop(label, `${list.filter((c) => c.active).length} active`, `<button class="btn" data-act="csv" data-name="${m[1]}">Export CSV</button>${can.write() ? `<button class="btn primary" data-act="new-contact" data-kind="${kind}">New ${kind}</button>` : ""}`) +
    `<div style="margin-bottom:14px">${searchBar("#/" + m[1], q.q, {}, "Search name or email")}</div><div class="panel">${table([
      { label: "Name", f: (c) => `<a href="#/${m[1]}/${c.id}">${esc(c.name)}</a>${c.active ? "" : ' <span class="badge void">Inactive</span>'}` }, { label: "Email", f: (c) => esc(c.email || "") },
      { label: "Terms", f: (c) => `Net ${c.terms_days}` + (c.tax_exempt ? ' · <span class="muted">tax-exempt</span>' : "") + (c.is_1099 ? ' · <span class="muted">1099</span>' : "") },
      { label: kind === "customer" ? "Owes you" : "You owe", m: 1, f: (c) => money(c.balance) }, { label: "Overdue", m: 1, f: (c) => (c.overdue ? `<span class="neg">${moneyTxt(c.overdue)}</span>` : "—") },
    ], list, { href: (c) => `#/${m[1]}/${c.id}`, empty: `No ${m[1]} yet.` })}</div>`;
});
page(/^\/(customers|vendors)\/(\d+)$/, async (m) => {
  const kind = m[1].slice(0, -1), c = await api("GET", `/contacts/${m[2]}`), inv = kind === "customer";
  const acts = `<a class="btn" href="#/${m[1]}">Back</a>` + (can.write() ? `<button class="btn" data-act="edit-contact" data-kind="${kind}" data-id="${c.id}">Edit</button><button class="btn danger" data-act="del-contact" data-kind="${kind}" data-id="${c.id}">Delete</button>
    <a class="btn primary" href="#/${inv ? "invoices/new?customer=" + c.id : "bills/new"}">${inv ? "New invoice" : "Enter bill"}</a>` : "");
  return pageTop(c.name, [c.email, c.phone].filter(Boolean).map(esc).join(" · ") || `Net ${c.terms_days}`, acts) +
    `<div class="grid c3" style="margin-bottom:20px"><div class="panel kpi"><div class="t">${inv ? "Owes you" : "You owe"}</div><div class="v">${USD.format(c.balance)}</div></div><div class="panel kpi"><div class="t">Overdue</div><div class="v ${c.overdue ? "neg" : ""}">${USD.format(c.overdue)}</div></div>
      <div class="panel kpi"><div class="t">Terms</div><div class="v">Net ${c.terms_days}</div><div class="s">${[c.tax_exempt ? "Tax-exempt" : "", c.is_1099 ? "1099 vendor · TIN " + (c.tax_id || "missing") : ""].filter(Boolean).join(" · ") || "&nbsp;"}</div></div></div>
    ${c.address || c.city ? `<p class="muted">${addrLines(c)}</p>` : ""}${c.notes ? `<p style="white-space:pre-wrap">${esc(c.notes)}</p>` : ""}
    <div class="panel"><div class="hd"><h2>${inv ? "Invoices" : "Bills"}</h2></div>${table([
      { label: "Number", f: (d) => `<a href="#/${inv ? "invoices" : "bills"}/${d.id}">${esc(d.number)}</a>` }, { label: "Date", f: (d) => fmtDate(d.issue_date || d.bill_date) }, { label: "Due", f: (d) => fmtDate(d.due_date) },
      { label: "Total", m: 1, f: (d) => money(d.total) }, { label: "Balance", m: 1, f: (d) => money(d.balance) }, { label: "Status", f: (d) => badge(d.status) }], c.documents, { href: (d) => `#/${inv ? "invoices" : "bills"}/${d.id}`, empty: "No transactions yet." })}</div>`;
});
