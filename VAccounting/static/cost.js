"use strict";
/* Cost side of the business: products & stock (moving-average cost) and projects (job costing) */

const KIND_LABEL = { service: "Service", inventory: "Stocked product", nonstock: "Non-stock product" };
const qtyTxt = (n) => String(Math.round(n * 1000) / 1000);

// ---------------------------------------------------------------- products & stock
page(/^\/products$/, async (m, q) => {
  const list = await api("GET", `/items?q=${encodeURIComponent(q.q || "")}`);
  LAST.products = list;
  const stocked = list.filter((i) => i.kind === "inventory" && i.active), value = stocked.reduce((a, i) => a + i.value, 0), low = stocked.filter((i) => i.low).length;
  LAST.productsCsv = { file: "products.csv", head: ["Name", "SKU", "Type", "Sale price", "Cost", "On hand", "Avg cost", "Value"], rows: list.map((i) => [i.name, i.sku, KIND_LABEL[i.kind], i.sale_price, i.cost, i.kind === "inventory" ? i.qty : "", i.kind === "inventory" ? i.avg_cost : "", i.kind === "inventory" ? i.value : ""]) };
  return pageTop("Products & stock", "What you sell, what it costs you, and what is on the shelf.",
    `<button class="btn" data-act="csv" data-name="productsCsv">Export CSV</button>${can.write() ? '<button class="btn primary" data-act="new-item">New product</button>' : ""}`) +
    `<div class="grid c3" style="margin-bottom:18px"><div class="panel kpi"><div class="t">Inventory value</div><div class="v">${USD.format(value)}</div><div class="s">${stocked.length} stocked product${stocked.length === 1 ? "" : "s"} · moving-average cost</div></div>
      <div class="panel kpi"><div class="t">Low stock</div><div class="v ${low ? "neg" : ""}">${low}</div><div class="s">at or below the reorder point</div></div>
      <div class="panel kpi"><div class="t">Products and services</div><div class="v">${list.filter((i) => i.active).length}</div><div class="s"><a href="#/reports/product-profit">See margins by product</a></div></div></div>
    <div style="margin-bottom:14px">${searchBar("#/products", q.q, {}, "Search name or SKU")}</div>
    <div class="panel">${table([
      { label: "Product", f: (i) => `${esc(i.name)}${i.sku ? ` <span class="muted">${esc(i.sku)}</span>` : ""}${i.active ? "" : ' <span class="badge void">Inactive</span>'}` },
      { label: "Type", f: (i) => `<span class="muted">${KIND_LABEL[i.kind]}</span>` }, { label: "Price", m: 1, f: (i) => money(i.sale_price) }, { label: "Cost", m: 1, f: (i) => (i.kind === "service" ? "—" : money(i.kind === "inventory" ? i.avg_cost : i.cost)) },
      { label: "On hand", m: 1, f: (i) => (i.kind === "inventory" ? `${i.low ? '<span class="badge overdue">low</span> ' : ""}${qtyTxt(i.qty)}` : "—") },
      { label: "Stock value", m: 1, f: (i) => (i.kind === "inventory" ? money(i.value) : "—") },
      { label: "", f: (i) => (can.write() ? `<button class="btn sm" data-act="edit-item" data-id="${i.id}">Edit</button> ${i.kind === "inventory" ? `<button class="btn sm" data-act="adjust-item" data-id="${i.id}">Adjust stock</button> ` : ""}` : "") + (i.kind === "inventory" ? `<button class="btn sm" data-act="item-history" data-id="${i.id}">History</button>` : "") },
    ], list, { empty: q.q ? "No products match." : "No products yet. Add what you sell to get quick invoicing and automatic cost tracking." })}</div>`;
});
function itemModal(it) {
  const inv0 = !it || it.kind === "inventory";
  modal({
    title: it ? `Edit ${it.name}` : "New product or service", wide: true,
    body: `<div data-live="item-kind"><div class="grid">${F("Name", "name", it ? it.name : "", "required")}${F("SKU (optional)", "sku", it ? it.sku : "")}
      ${FS("Type", "kind", Object.entries(KIND_LABEL).map(([k, l]) => `<option value="${k}" ${(it ? it.kind : "inventory") === k ? "selected" : ""}>${l}</option>`).join(""))}
      ${F("Sale price", "sale_price", it ? it.sale_price : "", 'step="0.01" min="0" placeholder="0.00"', "number")}${F("Usual purchase cost", "cost", it ? it.cost : "", 'step="0.01" min="0" placeholder="0.00"', "number")}
      <label class="check" style="align-self:end"><input type="checkbox" name="taxable" ${!it || it.taxable ? "checked" : ""}> Charge sales tax</label>
      ${FS("Income account", "income_account_id", opts(acct.revenue(), "id", acctLabel, it ? it.income_account_id : (acct.revenue().find((a) => a.code === "4000") || {}).id))}
      <div class="inv-only ${inv0 ? "" : "hidden"}">${F("Reorder when stock reaches", "reorder_point", it ? it.reorder_point : "", 'step="any" min="0"', "number")}</div>
      <div class="span2"><label class="f"><span>Description</span><textarea name="description" style="min-height:56px">${esc(it ? it.description : "")}</textarea></label></div>
      <div class="inv-only ${inv0 ? "" : "hidden"}">${FS("Cost of goods sold account", "cogs_account_id", opts(S.accounts.filter((a) => a.subtype === "cogs" && a.active), "id", acctLabel, it ? it.cogs_account_id : "", "Default (5000)"))}</div>
      <div class="inv-only ${inv0 ? "" : "hidden"}">${FS("Inventory asset account", "asset_account_id", opts(S.accounts.filter((a) => a.subtype === "inventory" && a.active), "id", acctLabel, it ? it.asset_account_id : "", "Default (1200)"))}</div>
      ${it ? `<label class="check span2"><input type="checkbox" name="active" ${it.active ? "checked" : ""}> Active (shows in invoice and bill pickers)</label>` : ""}</div>
      <p class="muted inv-only ${inv0 ? "" : "hidden"}" style="margin:12px 0 0">Stocked products track quantity and cost. Receive stock by entering a bill with this product; selling it on an invoice moves its average cost to Cost of Goods Sold automatically.</p></div>`,
    onSubmit: async (f, d) => {
      d.taxable = !!d.taxable;
      if (it) { if (d.active === undefined) d.active = true; await api("PUT", `/items/${it.id}`, d); } else await api("POST", "/items", d);
      closeModal(); toast("Product saved"); await loadRefs(); route();
    },
  });
}
LIVE["item-kind"] = (t) => { if (t.name === "kind") $$(".inv-only").forEach((e) => e.classList.toggle("hidden", t.value !== "inventory")); };
ACT["new-item"] = () => itemModal(null);
ACT["edit-item"] = (el) => itemModal(LAST.products.find((i) => String(i.id) === el.dataset.id));
ACT["adjust-item"] = (el) => {
  const it = LAST.products.find((i) => String(i.id) === el.dataset.id);
  modal({
    title: `Adjust stock — ${it.name}`, submit: "Post adjustment",
    body: `<p style="margin-top:0">On hand <strong>${qtyTxt(it.qty)}</strong> · average cost <strong>${moneyTxt(it.avg_cost)}</strong> · value ${moneyTxt(it.value)}</p>
      <div class="grid">${F("Date", "date", today(), "required", "date")}${FS("Reason", "reason", '<option value="count">Count correction</option><option value="writeoff">Damaged or lost</option><option value="opening">Opening stock (offset to Owner\'s Equity)</option>')}
      ${F("Quantity change (+ add, − remove)", "qty_change", "", 'required step="any" placeholder="e.g. 12 or -3"', "number")}${F("Unit cost (for additions)", "unit_cost", "", `step="0.01" min="0" placeholder="${it.avg_cost || it.cost || "0.00"}"`, "number")}
      <div class="span2">${F("Note", "memo")}</div></div>
      <p class="muted" style="margin:12px 0 0">Posts a journal entry so the books and the stock count stay in agreement. Additions use the unit cost you enter (default: current average cost); removals use the current average cost.</p>`,
    onSubmit: async (f, d) => { await api("POST", `/items/${it.id}/adjust`, d); closeModal(); toast("Stock adjusted"); await loadRefs(); route(); },
  });
};
ACT["item-history"] = async (el) => {
  const it = LAST.products.find((i) => String(i.id) === el.dataset.id), mv = await api("GET", `/items/${it.id}/moves`);
  modal({ title: `Stock history — ${it.name}`, wide: true, body: table([{ label: "Date", f: (x) => fmtDate(x.date) }, { label: "Source", f: (x) => esc(x.ref || x.source) + (x.reversed ? ' <span class="badge void">undone</span>' : "") + (x.memo ? ` <span class="muted">${esc(x.memo)}</span>` : "") },
    { label: "Quantity", m: 1, f: (x) => `<span class="${x.qty < 0 ? "neg" : ""}">${x.qty > 0 ? "+" : ""}${qtyTxt(x.qty)}</span>` }, { label: "Cost value", m: 1, f: (x) => money(x.value) }], mv, { empty: "No stock movements yet." }) });
};

// ---------------------------------------------------------------- projects
function projectModal(p) {
  modal({
    title: p ? `Edit ${p.name}` : "New project",
    body: `<div class="grid">${F("Project name", "name", p ? p.name : "", "required")}${FS("Customer (optional)", "customer_id", opts(S.customers.filter((c) => c.active || (p && c.id === p.customer_id)), "id", "name", p ? p.customer_id : "", "— none —"))}
      ${F("Budget for costs", "budget", p && p.budget ? p.budget : "", 'step="0.01" min="0" placeholder="0.00"', "number")}${FS("Status", "status", ["active", "completed"].map((x) => `<option value="${x}" ${p && p.status === x ? "selected" : ""}>${x[0].toUpperCase() + x.slice(1)}</option>`).join(""))}
      <div class="span2"><label class="f"><span>Notes</span><textarea name="notes">${esc(p ? p.notes : "")}</textarea></label></div></div>`,
    onSubmit: async (f, d) => { p ? await api("PUT", `/projects/${p.id}`, d) : await api("POST", "/projects", d); closeModal(); toast("Project saved"); await loadRefs(); route(); },
  });
}
ACT["new-project"] = () => projectModal(null);
ACT["edit-project"] = (el) => projectModal(S.projects.find((p) => String(p.id) === el.dataset.id));
ACT["del-project"] = async (el) => {
  if (!(await confirmBox("Delete project", "Only projects without transactions can be deleted.", "Delete"))) return;
  await api("DELETE", `/projects/${el.dataset.id}`); toast("Project deleted"); await loadRefs(); location.hash = "#/projects";
};
const marginTxt = (m) => (m === null || m === undefined ? "—" : `${m}%`);
page(/^\/projects$/, async () => {
  const list = await api("GET", "/projects"); S.projects = list;
  return pageTop("Projects", "Tag invoices, bills and expenses to a project to see what each job really earns.", can.write() ? '<button class="btn primary" data-act="new-project">New project</button>' : "") +
    `<div class="panel">${table([
      { label: "Project", f: (p) => `<a href="#/projects/${p.id}">${esc(p.name)}</a>` }, { label: "Customer", f: (p) => esc(p.customer_name || "") }, { label: "Status", f: (p) => `<span class="badge ${p.status === "active" ? "open" : "paid"}">${p.status}</span>` },
      { label: "Revenue", m: 1, f: (p) => money(p.revenue) }, { label: "Cost", m: 1, f: (p) => money(p.cost) }, { label: "Profit", m: 1, f: (p) => money(p.profit) }, { label: "Margin", m: 1, f: (p) => marginTxt(p.margin) },
    ], list, { href: (p) => `#/projects/${p.id}`, empty: "No projects yet. Create one, then pick it on invoices, bills and expenses." })}</div>`;
});
page(/^\/projects\/(\d+)$/, async (m) => {
  const p = await api("GET", `/projects/${m[1]}`);
  const used = p.budget ? Math.min(100, (p.cost / p.budget) * 100) : 0;
  return pageTop(p.name, [p.customer_name, `<span class="badge ${p.status === "active" ? "open" : "paid"}">${p.status}</span>`].filter(Boolean).join(" · "),
    `<a class="btn" href="#/projects">Back</a>${can.write() ? `<a class="btn" href="#/invoices/new?project=${p.id}${p.customer_id ? "&customer=" + p.customer_id : ""}">New invoice</a><a class="btn" href="#/bills/new?project=${p.id}">Enter bill</a><button class="btn" data-act="edit-project" data-id="${p.id}">Edit</button><button class="btn danger" data-act="del-project" data-id="${p.id}">Delete</button>` : ""}`) +
    `<div class="grid c4" style="margin-bottom:18px"><div class="panel kpi"><div class="t">Revenue</div><div class="v">${USD.format(p.revenue)}</div></div><div class="panel kpi"><div class="t">Cost</div><div class="v">${USD.format(p.cost)}</div><div class="s">${moneyTxt(p.cogs)} product · ${moneyTxt(p.bills_cost)} bills · ${moneyTxt(p.expenses_cost)} expenses</div></div>
      <div class="panel kpi"><div class="t">Profit</div><div class="v ${p.profit < 0 ? "neg" : ""}">${USD.format(p.profit)}</div></div><div class="panel kpi"><div class="t">Margin</div><div class="v">${marginTxt(p.margin)}</div></div></div>
    ${p.budget ? `<div class="panel" style="margin-bottom:18px"><div class="bd"><div class="row spread"><strong>Cost against budget</strong><span class="num ${p.cost > p.budget ? "neg" : ""}">${moneyTxt(p.cost)} of ${moneyTxt(p.budget)}</span></div><div class="bar-row" style="padding-bottom:0"><div class="track"><b style="width:${used}%;${p.cost > p.budget ? "background:var(--neg)" : ""}"></b></div></div></div></div>` : ""}
    ${p.notes ? `<p style="white-space:pre-wrap">${esc(p.notes)}</p>` : ""}
    <div class="stack"><div class="panel"><div class="hd"><h2>Invoices</h2></div>${table([{ label: "Number", f: (d) => `<a href="#/invoices/${d.id}">${esc(d.number)}</a>` }, { label: "Date", f: (d) => fmtDate(d.issue_date) }, { label: "Total", m: 1, f: (d) => money(d.total) }, { label: "Status", f: (d) => badge(d.status) }], p.invoices, { empty: "No invoices on this project." })}</div>
      <div class="panel"><div class="hd"><h2>Bills</h2></div>${table([{ label: "Number", f: (d) => `<a href="#/bills/${d.id}">${esc(d.number)}</a>` }, { label: "Vendor", f: (d) => esc(d.vendor_name) }, { label: "Date", f: (d) => fmtDate(d.bill_date) }, { label: "Total", m: 1, f: (d) => money(d.total) }, { label: "Status", f: (d) => badge(d.status) }], p.bills, { empty: "No bills on this project." })}</div>
      <div class="panel"><div class="hd"><h2>Expenses</h2></div>${table([{ label: "Date", f: (e) => fmtDate(e.date) }, { label: "Payee", f: (e) => esc(e.payee_name) }, { label: "Category", f: (e) => esc(e.category) }, { label: "Amount", m: 1, f: (e) => (e.voided ? `<s class="muted">${moneyTxt(e.amount)}</s>` : money(e.amount)) }], p.expenses, { empty: "No expenses on this project." })}</div></div>
    ${await attachPanel("project", p.id)}`;
});
