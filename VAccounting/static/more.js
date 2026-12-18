"use strict";
/* Estimates, recurring schedules, attachments, tax rates, CSV import, year-end close, budgets, sales tax payments */

// ---------------------------------------------------------------- attachments
const fmtSize = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1048576).toFixed(1)} MB`);
async function attachPanel(entity, id) {
  const list = await api("GET", `/attachments?entity=${entity}&id=${id}`);
  return `<div class="panel no-print" style="margin-top:20px;max-width:860px"><div class="hd"><h3>Attachments</h3>${can.write() ? `<label class="btn sm" style="cursor:pointer">Add file<input type="file" multiple hidden data-live="att-upload" data-entity="${entity}" data-id="${id}"></label>` : ""}</div>
    ${list.length ? table([{ label: "File", f: (a) => `<a href="#" data-act="att-dl" data-id="${a.id}" data-name="${esc(a.filename)}">${esc(a.filename)}</a>` }, { label: "Size", m: 1, f: (a) => fmtSize(a.size) }, { label: "Added", f: (a) => esc(a.created_at.slice(0, 10)) },
      { label: "", f: (a) => (can.write() ? `<button class="btn sm danger" data-act="att-del" data-id="${a.id}">Remove</button>` : "") }], list)
      : `<div class="muted" style="padding:18px">No files yet. Attach receipts, contracts or PDFs (up to 5 MB each).</div>`}</div>`;
}
LIVE["att-upload"] = (t, ev) => {
  if (ev && ev.type === "input") return;
  const files = Array.from(t.files); t.value = "";
  (async () => { let count=0; for(const f of files) { try {
    if(f.size>5*1024*1024) throw new Error("Files are limited to 5 MB");
    const data=await new Promise((resolve,reject)=>{const rd=new FileReader();rd.onload=()=>resolve(String(rd.result).split(",")[1]);rd.onerror=reject;rd.readAsDataURL(f);});
    await api("POST","/attachments",{entity:t.dataset.entity,entity_id:t.dataset.id,filename:f.name,mime:f.type,data});count++;
  } catch(err){toast(`${f.name}: ${err.message||"Upload failed"}`,true);} } if(count){toast(`${count} file(s) added`);route();} })();
};
ACT["att-dl"] = async (el) => {
  const res = await fetch(`/api/attachments/${el.dataset.id}/download`, { credentials: "same-origin", headers: bookHdr() });
  if (!res.ok) throw new Error("Could not download the file");
  const a = document.createElement("a"); a.href = URL.createObjectURL(await res.blob()); a.download = el.dataset.name; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
ACT["att-del"] = async (el) => {
  if (!(await confirmBox("Remove file", "This permanently deletes the attachment.", "Remove"))) return;
  await api("DELETE", `/attachments/${el.dataset.id}`); toast("File removed"); route();
};
ACT["expense-files"] = async (el) => modal({ title: "Receipts and files", body: (await attachPanel("expense", el.dataset.id)).replace("max-width:860px", "max-width:none").replace("margin-top:20px", "margin-top:0") });

// ---------------------------------------------------------------- estimates
const EST_LABEL = { draft: "Draft", sent: "Sent", accepted: "Accepted", declined: "Declined", expired: "Expired", converted: "Invoiced" };
const EST_CLASS = { draft: "", sent: "open", accepted: "paid", declined: "void", expired: "overdue", converted: "paid" };
const estBadge = (s) => `<span class="badge ${EST_CLASS[s]}">${EST_LABEL[s] || s}</span>`;
page(/^\/estimates$/, async (m, q) => {
  const list = await api("GET", `/estimates?${new URLSearchParams({ status: q.status || "", q: q.q || "" })}`);
  LAST.estimates = { file: "estimates.csv", head: ["Number", "Customer", "Issued", "Valid until", "Total", "Status"], rows: list.map((e) => [e.number, e.customer_name, e.issue_date, e.expiry_date, e.total, e.status]) };
  const seg = `<div class="seg">${[["", "All"], ["draft", "Draft"], ["sent", "Sent"], ["accepted", "Accepted"], ["declined", "Declined"], ["expired", "Expired"], ["converted", "Invoiced"]].map(([k, l]) => `<a href="#/estimates?${new URLSearchParams({ ...(k ? { status: k } : {}), ...(q.q ? { q: q.q } : {}) })}" class="${(q.status || "") === k ? "on" : ""}">${l}</a>`).join("")}</div>`;
  return pageTop("Estimates", "Quote first, invoice later: accepted estimates convert to invoices in one click.", `<button class="btn" data-act="csv" data-name="estimates">Export CSV</button>${can.write() ? '<a class="btn primary" href="#/estimates/new">New estimate</a>' : ""}`) +
    `<div class="row wrap spread" style="margin-bottom:14px">${seg}${searchBar("#/estimates", q.q, q.status ? { status: q.status } : {}, "Search number or customer")}</div>
    <div class="panel">${table([{ label: "Number", f: (e) => `<a href="#/estimates/${e.id}">${esc(e.number)}</a>` }, { label: "Customer", f: (e) => esc(e.customer_name) }, { label: "Issued", f: (e) => fmtDate(e.issue_date) },
      { label: "Valid until", f: (e) => fmtDate(e.expiry_date) }, { label: "Total", m: 1, f: (e) => money(e.total) }, { label: "Status", f: (e) => estBadge(e.status) }], list, { href: (e) => `#/estimates/${e.id}`, empty: "No estimates yet." })}</div>`;
});
page(/^\/estimates\/(\d+)$/, async (m) => {
  const d = await api("GET", `/estimates/${m[1]}`), co = S.company, done = d.status === "converted";
  const w = can.write();
  const acts = `<a class="btn" href="#/estimates">Back</a><button class="btn" data-act="print">Print / PDF</button>` + (w ? `${!done && d.status !== "accepted" ? `<a class="btn" href="#/estimates/${d.id}/edit">Edit</a>` : ""}
    ${d.status === "draft" ? `<button class="btn" data-act="est-status" data-id="${d.id}" data-status="sent">Mark as sent</button>` : ""}${["sent", "expired"].includes(d.status) ? `<button class="btn" data-act="est-status" data-id="${d.id}" data-status="declined">Declined</button><button class="btn" data-act="est-status" data-id="${d.id}" data-status="accepted">Accepted</button>` : ""}
    ${!done && !d.job_id && d.status !== "declined" ? `<button class="btn" data-act="est-job" data-id="${d.id}">Create job</button>` : ""}${d.job_id ? `<a class="btn" href="#/projects/${d.job_id}">View job</a>` : ""}${!done ? `<button class="btn primary" data-act="est-convert" data-id="${d.id}">Convert to invoice</button><button class="btn danger" data-act="est-del" data-id="${d.id}">Delete</button>` : `<a class="btn primary" href="#/invoices/${d.invoice_id}">View invoice</a>`}` : "");
  return pageTop(`Estimate ${d.number}`, estBadge(d.status), acts) + `<div class="doc"><div class="head"><div><div class="title">Estimate</div><div style="margin-top:14px"><strong>${esc(co.legal_name || co.name)}</strong><br>${addrLines(co)}${co.email ? `<br>${esc(co.email)}` : ""}${co.phone ? `<br>${esc(co.phone)}` : ""}</div></div>
    <div style="text-align:right"><table class="meta" style="margin-left:auto"><tr><td>Estimate #</td><td>${esc(d.number)}</td></tr><tr><td>Issued</td><td>${fmtDate(d.issue_date)}</td></tr><tr><td>Valid until</td><td>${fmtDate(d.expiry_date)}</td></tr></table></div></div>
    <div style="margin-bottom:24px"><div class="muted">Prepared for</div><strong>${esc(d.customer_name)}</strong><br>${addrLines(d, "customer_")}${d.customer_email ? `<br>${esc(d.customer_email)}` : ""}</div>
    <table class="items"><thead><tr><th>Description</th><th class="m">Qty</th><th class="m">Rate</th><th class="m">Amount</th></tr></thead><tbody>${d.items.map((i) => `<tr><td>${esc(i.description)}</td><td class="m">${i.qty}</td><td class="m">${money(i.unit_price)}</td><td class="m">${money(i.amount)}</td></tr>`).join("")}</tbody></table>
    <div class="totals"><div><span>Subtotal</span><span class="num">${money(d.subtotal)}</span></div>${d.tax ? `<div><span>Sales tax (${d.tax_rate}%)</span><span class="num">${money(d.tax)}</span></div>` : ""}<div class="due"><span>Estimated total</span><span class="num">${money(d.total)}</span></div></div>
    ${d.notes ? `<p style="margin-top:28px;white-space:pre-wrap">${esc(d.notes)}</p>` : ""}<p class="muted" style="margin-top:20px">This is an estimate, not an invoice. Prices are valid until the date above.</p></div>${await attachPanel("estimate", d.id)}`;
});
page(/^\/estimates\/(new|(\d+)\/edit)$/, (m, q) => salesDocForm("estimate", m, q));
ACT["est-status"] = async (el) => { await api("POST", `/estimates/${el.dataset.id}/status`, { status: el.dataset.status }); toast("Estimate updated"); route(); };
ACT["est-convert"] = async (el) => {
  if (!(await confirmBox("Convert to invoice", "Creates an invoice dated today with the same lines and posts it to your books.", "Create invoice", false))) return;
  const r = await api("POST", `/estimates/${el.dataset.id}/convert`, {}); toast("Invoice created"); location.hash = `#/invoices/${r.invoice_id}`;
};
ACT["est-del"] = async (el) => { if (!(await confirmBox("Delete estimate", "This cannot be undone.", "Delete"))) return; await api("DELETE", `/estimates/${el.dataset.id}`); toast("Estimate deleted"); location.hash = "#/estimates"; };

// ---------------------------------------------------------------- recurring
page(/^\/recurring$/, async () => {
  const list = await api("GET", "/recurring"); LAST.recurring = list;
  return pageTop("Recurring", "Invoices and bills that create themselves on a schedule.", can.write() ? '<button class="btn" data-act="rec-run">Run due items now</button>' : "") +
    `<div class="panel">${table([
      { label: "Schedule", f: (r) => `<strong>${esc(r.party)}</strong><div class="muted" style="font-size:12px">${r.kind === "invoice" ? "Invoice" : "Bill"}${r.name ? " · " + esc(r.name) : ""}</div>` },
      { label: "Repeats", f: (r) => FREQ_LABEL[r.frequency] }, { label: "Amount", m: 1, f: (r) => (r.total === null ? "—" : money(r.total)) },
      { label: "Next", f: (r) => (r.active ? fmtDate(r.next_date) : '<span class="muted">paused</span>') + (r.end_date ? `<div class="muted" style="font-size:12px">until ${fmtDate(r.end_date)}</div>` : "") },
      { label: "Created", m: 1, f: (r) => r.runs },
      { label: "", f: (r) => (r.last_error ? `<span class="badge overdue" title="${esc(r.last_error)}">needs attention</span> ` : "") + (can.write() ? `<button class="btn sm" data-act="rec-toggle" data-id="${r.id}">${r.active ? "Pause" : "Resume"}</button> <button class="btn sm danger" data-act="rec-del" data-id="${r.id}">Delete</button>` : "") },
    ], list, { empty: "No recurring items yet. Choose “Repeat this invoice” when you create an invoice." })}</div>
    ${list.some((r) => r.last_error) ? `<div class="alert warn" style="margin-top:14px">${list.filter((r) => r.last_error).map((r) => `<div><strong>${esc(r.party)}:</strong> ${esc(r.last_error)}</div>`).join("")}</div>` : ""}
    <p class="muted" style="max-width:70ch;margin-top:16px">The server checks every 10 minutes and creates anything that is due, including periods missed while it was off. Each created invoice or bill is a normal document you can edit or void.</p>`;
});
ACT["rec-run"] = async () => { const r = await api("POST", "/recurring/run", {}); toast(r.created ? `Created ${r.created} document${r.created === 1 ? "" : "s"}` : "Nothing is due right now"); route(); };
ACT["rec-toggle"] = async (el) => { const r = LAST.recurring.find((x) => String(x.id) === el.dataset.id); await api("PUT", `/recurring/${r.id}`, { active: !r.active, end_date: r.end_date }); route(); };
ACT["rec-del"] = async (el) => { if (!(await confirmBox("Delete schedule", "Documents already created are kept.", "Delete"))) return; await api("DELETE", `/recurring/${el.dataset.id}`); route(); };

// ---------------------------------------------------------------- sales tax payments
async function taxPaymentsPanel() {
  const r = await api("GET", "/sales-tax/payments");
  return `<div class="panel" style="margin-top:20px"><div class="hd"><h2>Sales tax payments</h2><span>Owed to the state now: <strong class="num">${money(r.balance)}</strong></span></div>${table([
    { label: "Date", f: (p) => fmtDate(p.date) }, { label: "Memo", f: (p) => esc(p.memo || "") }, { label: "Amount", m: 1, f: (p) => (p.reversed_by ? `<s class="muted">${moneyTxt(p.amount)}</s>` : money(p.amount)) },
    { label: "", f: (p) => (p.reversed_by ? '<span class="badge void">Reversed</span>' : can.write() ? `<button class="btn sm danger" data-act="tax-pay-rev" data-id="${p.id}">Reverse</button>` : "") }], r.payments, { empty: "No payments recorded yet." })}</div>`;
}
ACT["tax-pay"] = async () => {
  const r = await api("GET", "/sales-tax/payments");
  modal({
    title: "Record sales tax payment", submit: "Record payment",
    body: `<div class="grid">${F("Payment date", "date", today(), "required", "date")}${F("Amount", "amount", Math.max(0, r.balance).toFixed(2), 'step="0.01" min="0.01" required', "number")}${FS("Paid from", "account_id", opts(acct.bank(), "id", acctLabel))}${F("Memo", "memo", "", 'placeholder="e.g. Q3 sales tax return"')}</div>
      <p class="muted" style="margin:12px 0 0">Reduces what you owe the state (Sales Tax Payable) and your bank balance. Currently owed: ${moneyTxt(r.balance)}.</p>`,
    onSubmit: async (f, d) => { await api("POST", "/sales-tax/payments", d); closeModal(); toast("Payment recorded"); route(); },
  });
};
ACT["tax-pay-rev"] = async (el) => { if (!(await confirmBox("Reverse payment", "Posts an equal and opposite entry on the original date.", "Reverse"))) return; await api("POST", `/journal/${el.dataset.id}/reverse`); toast("Payment reversed"); route(); };

// ---------------------------------------------------------------- budgets
ACT["edit-budget"] = async (el) => {
  const r = await api("GET", `/budgets?year=${el.dataset.year}`);
  const sec = (t, title) => `<tr><td colspan="3" style="font-family:var(--serif);font-weight:600;padding-top:14px">${title}</td></tr>${r.accounts.filter((a) => a.type === t).map((a) => `<tr><td>${esc(a.code)}</td><td>${esc(a.name)}</td><td style="width:170px"><input type="number" step="0.01" min="0" data-acc="${a.id}" value="${a.amount || ""}" placeholder="0.00" aria-label="Annual budget for ${esc(a.name)}"></td></tr>`).join("")}`;
  modal({
    title: `Annual budget — fiscal year starting ${r.year}`, wide: true, submit: "Save budget",
    body: `<p class="muted" style="margin-top:0">Enter a full-year amount per account. Reports prorate it by how much of the year has passed.</p><div class="tbl-wrap" style="max-height:55vh;overflow:auto"><table class="line-table"><thead><tr><th>No.</th><th>Account</th><th class="m">Annual budget</th></tr></thead><tbody>${sec("revenue", "Revenue")}${sec("expense", "Expenses")}</tbody></table></div>`,
    onSubmit: async (f) => {
      await api("PUT", "/budgets", { year: r.year, items: $$("[data-acc]", f).map((i) => ({ account_id: i.dataset.acc, amount: i.value || 0 })) });
      closeModal(); toast("Budget saved"); route();
    },
  });
};

// ---------------------------------------------------------------- settings tabs: tax rates, import, year-end
async function taxRatesTab() {
  const list = await api("GET", "/tax-rates"); LAST.rates = list;
  return `<div class="panel"><div class="hd"><h2>Sales tax rates</h2><button class="btn primary" data-act="new-rate">Add rate</button></div>${table([
    { label: "Name", f: (r) => esc(r.name) + (r.active ? "" : ' <span class="badge void">Inactive</span>') }, { label: "Rate", m: 1, f: (r) => `${r.rate}%` }, { label: "", f: (r) => `<button class="btn sm" data-act="edit-rate" data-id="${r.id}">Edit</button> <button class="btn sm danger" data-act="del-rate" data-id="${r.id}">Delete</button>` }], list, { empty: "No saved rates. Add the rates you charge, then pick them on invoices or set one as a customer's default." })}</div>
    <p class="muted" style="max-width:70ch;margin-top:14px">You maintain these rates yourself. VAccounting does not look up rates by address, so check your state revenue department (state plus county/city) for the combined rate that applies to each customer.</p>`;
}
function rateModal(r) {
  modal({
    title: r ? "Edit sales tax rate" : "Add sales tax rate",
    body: `<div class="grid">${F("Name", "name", r ? r.name : "", 'required placeholder="e.g. Boston combined"')}${F("Rate (%)", "rate", r ? r.rate : "", 'required step="0.001" min="0" max="30"', "number")}${r ? `<label class="check"><input type="checkbox" name="active" ${r.active ? "checked" : ""}> Active</label>` : ""}</div>`,
    onSubmit: async (f, d) => { if (r) { if (d.active === undefined) d.active = true; await api("PUT", `/tax-rates/${r.id}`, d); } else await api("POST", "/tax-rates", d); closeModal(); toast("Rate saved"); await loadRefs(); route(); },
  });
}
ACT["new-rate"] = () => rateModal(null);
ACT["edit-rate"] = (el) => rateModal(LAST.rates.find((r) => String(r.id) === el.dataset.id));
ACT["del-rate"] = async (el) => { if (!(await confirmBox("Delete rate", "Customers using it fall back to the company default rate.", "Delete"))) return; await api("DELETE", `/tax-rates/${el.dataset.id}`); await loadRefs(); route(); };

const IMP2 = { timer: null, seq: 0, ok: false };
const IMP_KINDS = { customers: "Customers", vendors: "Vendors", accounts: "Chart of accounts", opening: "Opening balances" };
function importTab() {
  IMP2.ok = false;
  return `<div class="panel" style="max-width:860px"><div class="bd stack" data-live="imp2"><h2>Import from CSV</h2><p class="muted" style="margin:0">Moving from another system or a spreadsheet? Import in this order: chart of accounts, customers and vendors, then opening balances.</p>
    <div class="grid">${FS("What are you importing?", "imp-kind", Object.entries(IMP_KINDS).map(([k, l]) => `<option value="${k}">${l}</option>`).join(""), 'id="imp-kind"')}<div style="align-self:end"><button type="button" class="btn link" data-act="imp-template">Download the CSV template</button></div>
    <label class="f"><span>CSV file</span><input type="file" id="imp2-file" accept=".csv,.txt,text/csv"></label><div></div>
    <div class="span2"><label class="f"><span>Or paste the CSV text</span><textarea id="imp2-text" style="min-height:90px;font-family:ui-monospace,Menlo,monospace;font-size:13px"></textarea></label></div></div>
    <div id="imp2-opening" class="hidden grid"><div>${F("Date (used when the file has no date column)", "imp-date", today(), 'id="imp-date"', "date")}</div><label class="check" style="align-self:end"><input type="checkbox" id="imp-plug"> Post any difference to Owner's Equity</label></div>
    <div id="imp2-preview"></div><div class="row" style="justify-content:flex-end"><button class="btn primary" id="imp2-go" data-act="imp-commit" disabled>Import</button></div></div></div>`;
}
async function imp2Preview() {
  const csv = $("#imp2-text") && $("#imp2-text").value, box = $("#imp2-preview"), seq = ++IMP2.seq;
  if (!box) return;
  const kind = $("#imp-kind").value;
  $("#imp2-opening").classList.toggle("hidden", kind !== "opening");
  if (!csv || !csv.trim()) { box.innerHTML = ""; IMP2.ok = false; $("#imp2-go").disabled = true; return; }
  try {
    const r = await api("POST", `/import/${kind}`, { csv, commit: false, plug: $("#imp-plug").checked, date: $("#imp-date").value });
    if (seq !== IMP2.seq) return;
    IMP2.ok = r.ok > 0 && !r.error_count; $("#imp2-go").disabled = !IMP2.ok;
    const heads = { customers: ["Name", "Email", "Terms"], vendors: ["Name", "Email", "Terms"], accounts: ["Number", "Name", "Type"], opening: ["Account", "Debit", "Credit"] }[kind];
    box.innerHTML = `<p style="margin:6px 0"><strong>${r.ok}</strong> ready to import${r.skipped ? ` · <span class="muted">${r.skipped} already exist (skipped)</span>` : ""}${r.error_count ? ` · <span class="neg">${r.error_count} need fixing</span>` : ""}</p>
      ${r.errors.length ? `<div class="alert">${r.errors.map((e) => `<div>${esc(e)}</div>`).join("")}${r.error_count > r.errors.length ? `<div>…and ${r.error_count - r.errors.length} more</div>` : ""}</div>` : ""}
      ${r.preview.length ? `<div class="panel">${table(heads.map((h, i) => ({ label: h, m: kind === "opening" && i > 0, f: (x) => esc(x["abc"[i]]) })), r.preview)}</div>` : ""}`;
  } catch (err) { if (seq === IMP2.seq) { IMP2.ok = false; $("#imp2-go").disabled = true; box.innerHTML = `<div class="alert">${esc(err.message)}</div>`; } }
}
LIVE.imp2 = (t) => {
  if (t.id === "imp2-file") {
    const f = t.files[0]; if (!f) return;
    const rd = new FileReader(); rd.onload = () => { $("#imp2-text").value = String(rd.result); imp2Preview(); }; rd.readAsText(f);
  } else { clearTimeout(IMP2.timer); IMP2.timer = setTimeout(imp2Preview, 300); }
};
ACT["imp-template"] = async () => {
  const res = await fetch(`/api/import/${$("#imp-kind").value}/template`, { credentials: "same-origin" });
  const a = document.createElement("a"); a.href = URL.createObjectURL(await res.blob()); a.download = `${$("#imp-kind").value}-template.csv`; a.click();
};
ACT["imp-commit"] = async () => {
  if (!IMP2.ok) return;
  const kind = $("#imp-kind").value;
  const r = await api("POST", `/import/${kind}`, { csv: $("#imp2-text").value, commit: true, plug: $("#imp-plug").checked, date: $("#imp-date").value });
  toast(`Imported ${r.imported} ${kind === "opening" ? "opening balance line(s)" : IMP_KINDS[kind].toLowerCase()}`); await loadRefs(); route();
};

FORMS["yearend-ctl"] = (f, d) => { location.hash = `#/settings?tab=yearend&year=${encodeURIComponent(d.year)}`; };
async function yearEndTab(q) {
  const y = await api("GET", `/year-end${q.year ? "?year=" + encodeURIComponent(q.year) : ""}`);
  const open = y.closes.filter((c) => !c.reversed_by);
  return `<div class="stack" style="max-width:820px"><div class="panel"><div class="bd stack"><h2>Close the fiscal year</h2>
    <p class="muted" style="margin:0">Closing moves the year's net income into Retained Earnings and resets revenue and expenses to zero for the new year. Profit & Loss reports for the closed year still show the full-year figures.</p>
    <form data-form="yearend-ctl" class="row" style="align-items:flex-end">${F("Fiscal year starting in", "year", y.year, 'min="2000" max="2100"', "number")}<button class="btn">Preview</button></form>
    <div class="ruled"><div><span>Period</span><span>${fmtDate(y.start)} – ${fmtDate(y.end)}</span></div><div class="net"><span>Net income to move to Retained Earnings</span><span class="num">${money(y.net_income)}</span></div></div>
    ${can.admin() ? `<label class="check"><input type="checkbox" id="ye-lock" checked> Lock the books through ${fmtDate(y.end)} afterwards</label><div><button class="btn primary" data-act="close-year" data-end="${y.end}" ${y.will_close ? "" : "disabled"}>Close ${y.year}</button></div>` : ""}
    ${y.will_close ? "" : '<p class="muted" style="margin:0">Nothing to close: no revenue or expense activity through that date.</p>'}</div></div>
    <div class="panel"><div class="hd"><h2>Closing entries</h2></div>${table([{ label: "Date", f: (c) => fmtDate(c.date) }, { label: "Entry", f: (c) => esc(c.memo) }, { label: "Status", f: (c) => (c.reversed_by ? '<span class="badge void">Reopened</span>' : '<span class="badge paid">Closed</span>') },
      { label: "", f: (c) => (!c.reversed_by && can.admin() ? `<button class="btn sm danger" data-act="reopen-year" data-id="${c.id}">Reopen</button>` : "") }], y.closes, { empty: "No years closed yet." })}</div>
    ${open.length ? '<p class="muted">To post entries into a closed year, reopen it and clear the lock date under Settings → Company.</p>' : ""}</div>`;
}
ACT["close-year"] = async (el) => {
  if (!(await confirmBox("Close fiscal year", `Post the closing entry dated ${fmtDate(el.dataset.end)}${$("#ye-lock").checked ? " and lock the books through that date" : ""}?`, "Close year", false))) return;
  const r = await api("POST", "/year-end/close", { date: el.dataset.end, lock: $("#ye-lock").checked });
  toast(`Year closed. Net income ${moneyTxt(r.net_income)} moved to Retained Earnings.`); await loadRefs(); route();
};
ACT["reopen-year"] = async (el) => { if (!(await confirmBox("Reopen year", "Reverses the closing entry. The lock date is not changed.", "Reopen"))) return; await api("POST", `/journal/${el.dataset.id}/reverse`); toast("Year reopened"); route(); };
