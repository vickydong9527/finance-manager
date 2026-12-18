"use strict";
/* Workers & 1099, change orders, customer job statement, phone receipt entry, year-end package */

// ------------------------------------------------------------------ workers & 1099
const W_BADGE = { file_1099: ["overdue", "File a 1099-NEC"], needs_w9: ["overdue", "W-9 / TIN missing"], near: ["partial", "Close to $600"], ok: ["open", "Below $600"], exempt: ["paid", "Corporation (usually exempt)"] };
const wBadge = (s) => `<span class="badge ${(W_BADGE[s] || ["open", s])[0]}">${esc((W_BADGE[s] || ["", s])[1])}</span>`;
const ENTITY_LABEL = { individual: "Individual / sole proprietor", llc: "LLC", partnership: "Partnership", corporation: "Corporation" };

page(/^\/workers$/, async (m, q) => {
  const yr = Number(q.year) || new Date().getFullYear();
  const r = await api("GET", `/workers?year=${yr}`), sm = r.summary;
  const years = [yr + 1, yr, yr - 1, yr - 2].filter((v, i, a) => a.indexOf(v) === i && v <= new Date().getFullYear() + 1);
  return pageTop("Workers & 1099", "Everyone you pay by the job. Keep their W-9 on file; at $600 a year you owe them a 1099-NEC.",
    `<select data-live="workers-year" aria-label="Year">${years.map((y) => `<option ${y === yr ? "selected" : ""}>${y}</option>`).join("")}</select><a class="btn" href="#/reports/1099?year=${yr}">1099 list</a>` +
    (can.write() ? `<button class="btn" data-act="year-end" data-year="${yr}">Year-end package (Excel)</button><button class="btn primary" data-act="new-worker">Add worker</button>` : "")) +
    `<div class="grid c4" style="margin-bottom:18px">
      <div class="panel kpi"><div class="t">Workers</div><div class="v">${sm.count}</div></div>
      <div class="panel kpi"><div class="t">Paid in ${yr}</div><div class="v">${USD.format(sm.total_paid)}</div></div>
      <div class="panel kpi"><div class="t">1099s to file</div><div class="v">${sm.to_file}</div><div class="s">paid $600 or more</div></div>
      <div class="panel kpi"><div class="t">Missing W-9</div><div class="v ${sm.missing_w9 ? "neg" : ""}">${sm.missing_w9}</div><div class="s">get it before you pay more</div></div></div>
    <div class="panel">${table([
      { label: "Worker", f: (w) => `<a href="#/workers/${w.id}?year=${yr}">${esc(w.name)}</a>${w.phone ? `<div class="muted" style="font-size:12px">${esc(w.phone)}</div>` : ""}` },
      { label: "W-9", f: (w) => (w.w9_on_file ? `<span class="badge paid">on file</span>` : '<span class="badge open">missing</span>') },
      { label: "Paid in " + yr, m: 1, f: (w) => money(w.paid) }, { label: "of it cash", m: 1, f: (w) => (w.cash ? money(w.cash) : "—") }, { label: "Jobs", m: 1, f: (w) => w.jobs || "—" },
      { label: "1099 status", f: (w) => wBadge(w.status) },
    ], r.workers, { href: (w) => `#/workers/${w.id}?year=${yr}`, empty: "No workers yet. Add one here, or just pay a worker from a job and they are added for you." })}</div>
    <p class="muted" style="font-size:13px;margin-top:14px">Payments by check, transfer and cash all count toward the $600. Payments by credit card do not (the card company reports those). This page tracks the facts; the 1099 forms themselves are filed by you or your accountant.</p>`;
});
LIVE["workers-year"] = (t) => { location.hash = `#/workers?year=${t.value}`; };

const workerForm = (w = {}) => `<div class="grid">${F("Name", "name", w.name || "", "required")}${F("Phone", "phone", w.phone || "")}
  ${F("SSN or EIN (from their W-9)", "tax_id", w.tin || w.tax_id || "", 'placeholder="123-45-6789" autocomplete="off"')}${FS("Type", "entity_type", Object.entries(ENTITY_LABEL).map(([k, l]) => `<option value="${k}" ${(w.entity_type || "individual") === k ? "selected" : ""}>${l}</option>`).join(""))}
  <label class="check"><input type="checkbox" name="w9_on_file" ${w.w9_on_file ? "checked" : ""}> W-9 received</label>${F("W-9 date", "w9_date", w.w9_date || "", "", "date")}
  <div class="span2">${F("Street address", "address", w.address || "")}</div>${F("City", "city", w.city || "")}${F("State", "state", w.state || "", 'maxlength="2"')}${F("ZIP", "zip", w.zip || "")}${F("Email", "email", w.email || "", "", "email")}
  <div class="span2">${F("Notes", "notes", w.notes || "")}</div></div>`;
ACT["new-worker"] = () => modal({ title: "Add a worker", body: workerForm(), wide: true, onSubmit: async (f, d) => { const r = await api("POST", "/workers", d); closeModal(); await loadRefs(); toast("Worker added"); location.hash = `#/workers/${r.id}`; } });
ACT["edit-worker"] = async (el) => {
  const w = await api("GET", `/workers/${el.dataset.id}`);
  modal({ title: `Edit ${w.name}`, body: workerForm(w), wide: true, onSubmit: async (f, d) => { await api("PUT", `/workers/${w.id}`, d); closeModal(); await loadRefs(); toast("Saved"); route(); } });
};

page(/^\/workers\/(\d+)$/, async (m, q) => {
  const yr = Number(q.year) || new Date().getFullYear();
  const w = await api("GET", `/workers/${m[1]}?year=${yr}`);
  const addr = [w.address, [w.city, w.state].filter(Boolean).join(", ") + (w.zip ? " " + w.zip : "")].filter((x) => x && x.trim()).map(esc).join("<br>");
  return pageTop(w.name, `${ENTITY_LABEL[w.entity_type] || ""} · ${wBadge(w.status)}`, `<a class="btn" href="#/workers?year=${yr}">Back</a>${can.write() ? `<button class="btn" data-act="edit-worker" data-id="${w.id}">Edit / W-9</button>` : ""}`) +
    `<div class="grid c4" style="margin-bottom:18px">
      <div class="panel kpi"><div class="t">Paid in ${yr}</div><div class="v">${USD.format(w.paid)}</div><div class="s">${w.paid >= 600 ? "over the $600 line" : USD.format(Math.max(0, 600 - w.paid)) + " until $600"}</div></div>
      <div class="panel kpi"><div class="t">Paid in cash</div><div class="v">${USD.format(w.cash)}</div></div>
      <div class="panel kpi"><div class="t">W-9</div><div class="v" style="font-size:18px">${w.w9_on_file ? "On file" : "Missing"}</div><div class="s">${w.w9_date ? fmtDate(w.w9_date) : ""}</div></div>
      <div class="panel kpi"><div class="t">SSN / EIN</div><div class="v" style="font-size:18px">${w.tin ? esc(w.tin) : "Missing"}</div></div></div>
    <div class="grid" style="align-items:start;margin-bottom:18px">
      <div class="panel"><div class="hd"><h2>Contact</h2></div><div class="bd">${addr || '<span class="muted">No address yet</span>'}${w.phone ? `<br>${esc(w.phone)}` : ""}${w.email ? `<br>${esc(w.email)}` : ""}${w.notes ? `<p class="muted">${esc(w.notes)}</p>` : ""}</div></div>
      <div class="panel"><div class="hd"><h2>By job</h2></div>${table([{ label: "Job", f: (x) => esc(x.job) }, { label: "Paid", m: 1, f: (x) => money(x.amount) }], w.by_job, { empty: "No payments in " + yr })}</div></div>
    <div class="panel"><div class="hd"><h2>Payments in ${yr}</h2></div>${table([
      { label: "Date", f: (x) => fmtDate(x.date) }, { label: "Job", f: (x) => (x.project_id ? `<a href="#/projects/${x.project_id}">${esc(x.project_name)}</a>` : "—") },
      { label: "How paid", f: (x) => esc(x.method) }, { label: "Note", f: (x) => esc(x.memo || "") }, { label: "Amount", m: 1, f: (x) => (x.voided ? `<s>${money(x.amount)}</s>` : money(x.amount)) },
    ], w.payments, { empty: "No payments in " + yr })}</div>`;
});

// ------------------------------------------------------------------ change orders (used on the job page)
function changesPanel(p) {
  const w = can.write();
  return `<div class="panel" style="margin-bottom:18px"><div class="hd"><h2>Change orders</h2><span class="row">${p.changes.length ? `<span class="muted">original ${USD.format(p.original_contract)} · now ${USD.format(p.contract)}</span>` : ""}${w ? `<button class="btn sm" data-act="add-change" data-id="${p.id}">Add change</button>` : ""}</span></div>${table([
    { label: "Date", f: (x) => fmtDate(x.date) }, { label: "What changed", f: (x) => `${esc(x.label)}${x.reason ? `<div class="muted" style="font-size:12px">${esc(x.reason)}</div>` : ""}` },
    { label: "Amount", m: 1, f: (x) => `<span class="${x.amount < 0 ? "neg" : ""}">${x.amount > 0 ? "+" : ""}${money(x.amount)}</span>` },
    { label: "Status", f: (x) => (x.status === "approved" ? '<span class="badge paid">approved</span>' : '<span class="badge partial">waiting for customer</span>') },
    { label: "", f: (x) => (w ? `${x.status === "pending" ? `<button class="btn sm primary" data-act="approve-change" data-id="${x.id}">Approved</button> ` : ""}<button class="btn sm" data-act="del-change" data-id="${x.id}">Remove</button>` : "") },
  ], p.changes, { empty: "No changes. When the customer adds or removes work, record it here so the contract and the paper trail stay right." })}</div>`;
}
ACT["add-change"] = (el) => modal({
  title: "Add a change order",
  body: `<div class="grid">${F("What changed", "label", "", 'required placeholder="e.g. Add kitchen island"')}${F("Date", "date", today(), "required", "date")}
    ${F("Amount (use − to remove work)", "amount", "", 'required step="0.01"', "number")}${FS("Customer agreed?", "status", '<option value="approved">Yes, approved</option><option value="pending">Not yet</option>')}
    <div class="span2">${F("Reason / who asked", "reason", "", 'placeholder="e.g. Customer asked on site, Dec 10"')}</div>
    <label class="check span2"><input type="checkbox" name="add_step" checked> Add a payment step for this extra work</label></div>`,
  onSubmit: async (f, d) => { await api("POST", `/projects/${el.dataset.id}/changes`, d); closeModal(); toast("Change recorded"); route(); },
});
ACT["approve-change"] = async (el) => { await api("POST", `/changes/${el.dataset.id}/approve`, {}); toast("Contract updated"); route(); };
ACT["del-change"] = async (el) => { if (!(await confirmBox("Remove this change?", "If it was approved, the contract goes back by that amount.", "Remove"))) return; await api("DELETE", `/changes/${el.dataset.id}`); route(); };

// ------------------------------------------------------------------ estimate -> job
const STEP_PRESETS = {
  "30-40-30": [["Deposit", "deposit", 30], ["Progress payment", "progress", 40], ["Final payment", "final", 30]],
  "50-50": [["Deposit", "deposit", 50], ["Final payment", "final", 50]],
  "33-33-34": [["Deposit", "deposit", 33], ["Progress payment", "progress", 33], ["Final payment", "final", 34]],
  none: [],
};
ACT["est-job"] = (el) => modal({
  title: "Customer said yes: create the job",
  body: `<p style="margin-top:0">This makes a job with the contract amount from the estimate and a payment schedule. Nothing is booked as income until you bill a step.</p>
    <div class="grid">${F("Start date", "start_date", "", "", "date")}${FS("Payment steps", "preset", '<option value="30-40-30">30% deposit · 40% progress · 30% final</option><option value="50-50">50% deposit · 50% final</option><option value="33-33-34">Thirds</option><option value="none">I will add steps later</option>')}</div>`,
  submit: "Create job",
  onSubmit: async (f, d) => {
    const steps = STEP_PRESETS[d.preset].map(([label, kind, percent]) => ({ label, kind, percent }));
    const r = await api("POST", `/estimates/${el.dataset.id}/to-job`, { start_date: d.start_date || null, steps });
    closeModal(); await loadRefs(); toast("Job created"); location.hash = `#/projects/${r.project_id}`;
  },
});

// ------------------------------------------------------------------ customer-facing job statement (print / save as PDF)
page(/^\/projects\/(\d+)\/statement$/, async (m) => {
  const p = await api("GET", `/projects/${m[1]}`), co = S.company;
  const owed = p.invoices.filter((i) => !i.voided && i.status !== "void" && i.balance > 0).reduce((s, i) => s + i.balance, 0);
  return pageTop(`Statement: ${p.name}`, "", `<a class="btn" href="#/projects/${p.id}">Back</a><button class="btn primary" data-act="print">Print / PDF</button>`) + `<div class="doc">
    <div class="head"><div><div class="title">Job statement</div><div style="margin-top:14px"><strong>${esc(co.legal_name || co.name)}</strong><br>${addrLines(co)}${co.phone ? `<br>${esc(co.phone)}` : ""}${co.email ? `<br>${esc(co.email)}` : ""}</div></div>
      <div style="text-align:right"><table class="meta" style="margin-left:auto"><tr><td>Date</td><td>${fmtDate(today())}</td></tr><tr><td>Job</td><td>${esc(p.name)}</td></tr>${p.address ? `<tr><td>Site</td><td>${esc(p.address)}</td></tr>` : ""}<tr><td>Done</td><td>${p.percent_complete}%</td></tr></table></div></div>
    <div style="margin-bottom:22px"><div class="muted">Prepared for</div><strong>${esc(p.customer_name || "")}</strong></div>
    <table class="items"><thead><tr><th>Contract</th><th class="m">Amount</th></tr></thead><tbody>
      <tr><td>Original contract</td><td class="m">${money(p.original_contract)}</td></tr>
      ${p.changes.filter((x) => x.status === "approved").map((x) => `<tr><td>Change order ${fmtDate(x.date)}: ${esc(x.label)}</td><td class="m">${x.amount > 0 ? "+" : ""}${money(x.amount)}</td></tr>`).join("")}
      <tr><td><strong>Current contract total</strong></td><td class="m"><strong>${money(p.contract)}</strong></td></tr></tbody></table>
    <table class="items" style="margin-top:18px"><thead><tr><th>Payment schedule</th><th>Status</th><th class="m">Amount</th><th class="m">Paid</th></tr></thead><tbody>
      ${p.milestones.map((x) => `<tr><td>${esc(x.label)}${x.invoice_no ? ` <span class="muted">(${esc(x.invoice_no)})</span>` : ""}${x.due_date && !x.billed ? ` <span class="muted">due ${fmtDate(x.due_date)}</span>` : ""}</td><td>${x.status === "planned" || x.status === "overdue" ? "to be billed" : x.status}</td><td class="m">${money(x.amount)}</td><td class="m">${x.billed ? money(x.paid) : "—"}</td></tr>`).join("") || '<tr><td colspan="4" class="muted">No payment schedule.</td></tr>'}</tbody></table>
    <div class="totals" style="margin-top:20px"><div><span>Contract total</span><span class="num">${money(p.contract)}</span></div><div><span>Billed to date</span><span class="num">${money(p.billed)}</span></div><div><span>Paid to date</span><span class="num">−${money(p.collected)}</span></div>
      ${p.retainage_held ? `<div><span>Retainage held (${p.retainage_pct}%)</span><span class="num">${money(p.retainage_held)}</span></div>` : ""}<div><span>Still to be billed</span><span class="num">${money(p.to_bill)}</span></div><div class="due"><span>Due now</span><span class="num">${money(owed)}</span></div></div>
    ${p.progress.length ? `<p class="muted" style="margin-top:22px">Latest progress: ${p.progress[0].percent}% complete as of ${fmtDate(p.progress[0].date)}${p.progress[0].note ? " — " + esc(p.progress[0].note) : ""}.</p>` : ""}
    ${co.invoice_footer ? `<p class="muted" style="margin-top:20px">${esc(co.invoice_footer)}</p>` : ""}</div>`;
});

// job context block printed under an invoice (called from the invoice page)
function invoiceJobBlock(d) {
  const j = d.job;
  if (!j) return "";
  return `<div style="margin-top:26px;border-top:1px solid var(--rule);padding-top:14px"><div class="muted" style="margin-bottom:6px">Job summary — ${esc(j.name)}${j.address ? ", " + esc(j.address) : ""}</div>
    <table class="items"><tbody><tr><td>Original contract</td><td class="m">${money(j.original_contract)}</td></tr>${j.changes ? `<tr><td>Change orders</td><td class="m">${j.changes > 0 ? "+" : ""}${money(j.changes)}</td></tr>` : ""}
    <tr><td><strong>Contract total</strong></td><td class="m"><strong>${money(j.contract)}</strong></td></tr><tr><td>Billed to date (including this invoice)</td><td class="m">${money(j.billed)}</td></tr>
    <tr><td>Paid to date</td><td class="m">${money(j.collected)}</td></tr><tr><td>Remaining to be billed</td><td class="m">${money(j.to_bill)}</td></tr>${j.retainage_held ? `<tr><td>Retainage held (${j.retainage_pct}%)</td><td class="m">${money(j.retainage_held)}</td></tr>` : ""}</tbody></table></div>`;
}

// ------------------------------------------------------------------ phone receipt entry
const SNAP = { job: "", pay: "", cat: "" };
page(/^\/snap$/, async () => {
  const home = isHome();
  const exp = acct.expense(), pay = acct.pay();
  if (!SNAP.pay) SNAP.pay = String((pay.find((a) => a.subtype === "creditcard") || pay[0] || {}).id || "");
  const recent = (await api("GET", "/expenses?limit=6").catch(() => [])).slice(0, 6);
  return pageTop("Snap a receipt", "Take a photo, type the amount, done. Works on your phone.") + `<div class="snap"><form data-form="snap" class="stack" autocomplete="off">
    <label class="snap-photo"><input type="file" name="photo" accept="image/*" capture="environment"><span>📷 Take photo of receipt</span></label>
    <div id="snap-preview" class="muted"></div>
    ${F("Amount", "amount", "", 'required inputmode="decimal" step="0.01" min="0.01" placeholder="0.00" class="snap-amount"', "number")}
    ${F("Paid to", "payee", "", 'list="snap-payees" placeholder="Store or person"')}<datalist id="snap-payees">${S.vendors.map((v) => `<option value="${esc(v.name)}">`).join("")}</datalist>
    ${FS("What for", "account_id", opts(exp, "id", acctLabel, SNAP.cat, "Choose…"), "required")}
    ${FS("Paid with", "pay_account_id", opts(pay, "id", acctLabel, SNAP.pay), "required")}
    ${home ? "" : projectSel(SNAP.job)}${F("Date", "date", today(), "required", "date")}${F("Note", "memo", "", 'placeholder="optional"')}
    <button class="btn primary snap-go" type="submit">Save receipt</button></form>
    ${recent.length ? `<h2 style="margin:22px 0 8px">Just saved</h2>${recent.map((e) => `<div class="snap-recent"><span>${fmtDate(e.date)} · ${esc(e.payee_name || e.category)}</span><strong>${money(e.amount)}</strong></div>`).join("")}` : ""}</div>`;
});
LIVE["snap-photo"] = () => {};
document.addEventListener("change", (e) => {
  const inp = e.target.closest(".snap-photo input");
  if (!inp) return;
  const f = inp.files[0];
  $("#snap-preview").textContent = f ? `Photo ready: ${f.name} (${Math.round(f.size / 1024)} KB)` : "";
});
// shrink big phone photos (often 4-8 MB) to a sharp 1600 px JPEG so they fit the 5 MB limit
async function shrinkPhoto(file) {
  if (!file || !file.type.startsWith("image/") || /heic|heif/i.test(file.type + file.name)) return file;
  try {
    const bmp = await createImageBitmap(file), k = Math.min(1, 1600 / Math.max(bmp.width, bmp.height));
    const cv = document.createElement("canvas"); cv.width = Math.round(bmp.width * k); cv.height = Math.round(bmp.height * k);
    cv.getContext("2d").drawImage(bmp, 0, 0, cv.width, cv.height);
    const blob = await new Promise((r) => cv.toBlob(r, "image/jpeg", 0.82));
    return blob ? new File([blob], file.name.replace(/\.\w+$/, "") + ".jpg", { type: "image/jpeg" }) : file;
  } catch (e) { return file; }
}
const fileToB64 = (file) => new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(String(r.result).split(",")[1]); r.onerror = rej; r.readAsDataURL(file); });
FORMS.snap = async (f, d) => {
  const photo = f.querySelector("input[name=photo]").files[0];
  delete d.photo;
  const body = Object.assign({}, d, { project_id: d.project_id || null });
  const r = await api("POST", "/expenses", body);
  let note = "Receipt saved";
  if (photo) {
    try {
      const small = await shrinkPhoto(photo);
      await api("POST", "/attachments", { entity: "expense", entity_id: r.id, filename: small.name || "receipt.jpg", mime: small.type, data: await fileToB64(small) });
    } catch (e) { note = "Saved, but the photo could not be attached: " + e.message; }
  }
  SNAP.job = d.project_id || ""; SNAP.pay = d.pay_account_id; SNAP.cat = d.account_id;
  toast(note); route();
};

// ------------------------------------------------------------------ year-end package
async function downloadFile(url, name) {
  const res = await fetch(url, { credentials: "same-origin", headers: bookHdr() });
  if (!res.ok) { let m = "Download failed"; try { m = (await res.json()).error || m; } catch (e) {} throw new Error(m); }
  const a = document.createElement("a"); a.href = URL.createObjectURL(await res.blob()); a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
ACT["year-end"] = async (el) => { const y = el.dataset.year || new Date().getFullYear() - (new Date().getMonth() < 3 ? 1 : 0); await downloadFile(`/api/export/year-end?year=${y}`, `year-end-${y}.xlsx`); toast("Year-end package downloaded"); };
function yearEndCard() {
  if (!can.write()) return "";
  const y = new Date().getFullYear() - (new Date().getMonth() < 3 ? 1 : 0);
  return `<div><h2 style="margin-bottom:10px">Hand it to your accountant</h2><div class="report-grid"><a class="report-card" href="#" data-act="year-end" data-year="${y}"><strong>Year-end package ${y} (Excel)</strong><span>Profit & loss, balance sheet, 1099 list, worker payments, jobs and the full journal in one workbook.</span></a>
    <a class="report-card" href="#/workers"><strong>Workers & 1099</strong><span>Who you paid, who has a W-9, who needs a 1099-NEC.</span></a></div></div>`;
}
