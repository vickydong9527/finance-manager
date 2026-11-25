"use strict";
/* Banking: statement import (CSV or manual), matching to the books, and month-end reconciliation */

const bankKind = (a) => (a.subtype === "bank" ? "Bank account" : "Credit card");
const MATCH_LABEL = { auto: "auto-matched", manual: "matched by you", created: "entry created" };

// ---------------------------------------------------------------- accounts overview
page(/^\/banking$/, async () => {
  const list = await api("GET", "/bank/accounts");
  return pageTop("Banking", "Bring in your statements, match them to the books, and reconcile every month.") +
    `<div class="panel">${table([
      { label: "Account", f: (a) => `<a href="#/banking/${a.id}">${esc(a.code)} · ${esc(a.name)}</a>` }, { label: "Type", f: (a) => bankKind(a) },
      { label: "Balance in books", m: 1, f: (a) => money(a.balance) },
      { label: "Last reconciled", f: (a) => (a.last_date ? `${fmtDate(a.last_date)} <span class="muted">· ${moneyTxt(a.last_balance)}</span>` : '<span class="muted">Never</span>') },
      { label: "To review", f: (a) => (a.unmatched ? `<span class="badge partial">${a.unmatched} unmatched</span>` : '<span class="muted">—</span>') },
      { label: "", f: (a) => `<a class="btn sm" href="#/banking/${a.id}">Open</a>` },
    ], list, { href: (a) => `#/banking/${a.id}`, empty: "No bank or credit card accounts. Add one in the chart of accounts." })}</div>
    <p class="muted" style="max-width:70ch;margin-top:16px">How it works: import a CSV from your bank (or type transactions in), let VAccounting match them to payments and expenses already in the books, create entries for anything missing, then check everything off against the statement until the difference is $0.00.</p>`;
});

// ---------------------------------------------------------------- account workspace
page(/^\/banking\/(\d+)$/, async (m, q) => {
  const aid = m[1];
  const info = (await api("GET", "/bank/accounts")).find((a) => String(a.id) === aid);
  if (!info) return `<div class="alert">Account not found.</div>`;
  const tab = ["transactions", "reconcile", "history"].includes(q.tab) ? q.tab : "transactions";
  const tabs = `<div class="tabs">${[["transactions", "Bank transactions"], ["reconcile", "Reconcile"], ["history", "History"]].map(([k, l]) => `<a href="#/banking/${aid}?tab=${k}" class="${k === tab ? "on" : ""}">${l}${k === "transactions" && info.unmatched ? ` <span class="badge partial">${info.unmatched}</span>` : ""}</a>`).join("")}</div>`;
  const sub = `${bankKind(info)} · balance in books ${moneyTxt(info.balance)}${info.last_date ? " · last reconciled " + fmtDate(info.last_date) : ""}`;
  if (tab === "transactions") return pageTop(`${info.code} · ${info.name}`, sub, can.write() ? `<button class="btn" data-act="bank-add" data-aid="${aid}">Add transaction</button><button class="btn" data-act="bank-automatch" data-aid="${aid}">Auto-match</button><button class="btn primary" data-act="bank-import" data-aid="${aid}">Import CSV</button>` : "") + tabs + (await txTab(aid, info, q));
  if (tab === "reconcile") return pageTop(`${info.code} · ${info.name}`, sub, "") + tabs + (await reconTab(aid, info, q));
  return pageTop(`${info.code} · ${info.name}`, sub, "") + tabs + (await historyTab(aid));
});

// ---- transactions tab
async function txTab(aid, info, q) {
  const st = q.status ?? (info.unmatched ? "unmatched" : "");
  const lines = await api("GET", `/bank/${aid}/lines?status=${st}`);
  LAST.bank = lines;
  const seg = `<div class="seg" style="margin-bottom:14px">${[["unmatched", "Needs review"], ["matched", "Matched"], ["ignored", "Ignored"], ["", "All"]].map(([k, l]) => `<a href="#/banking/${aid}?tab=transactions&status=${k}" class="${st === k ? "on" : ""}">${l}</a>`).join("")}</div>`;
  const acts = (b) => {
    if (!can.write()) return "";
    if (b.status === "matched") return `<button class="btn sm" data-act="bank-unmatch" data-id="${b.id}">Unmatch</button>`;
    if (b.status === "ignored") return `<button class="btn sm" data-act="bank-restore" data-id="${b.id}">Restore</button> <button class="btn sm danger" data-act="bank-del" data-id="${b.id}">Delete</button>`;
    return `<button class="btn sm" data-act="bank-match" data-id="${b.id}">Match</button> <button class="btn sm" data-act="bank-create" data-id="${b.id}">Create entry</button> <button class="btn sm" data-act="bank-ignore" data-id="${b.id}">Ignore</button> <button class="btn sm danger" data-act="bank-del" data-id="${b.id}" aria-label="Delete">×</button>`;
  };
  const empty = st === "unmatched" ? "Nothing needs review." : "No transactions here yet. Import a CSV or add one by hand.";
  return seg + `<div class="panel">${table([
    { label: "Date", f: (b) => fmtDate(b.date) },
    { label: "Description", f: (b) => `${esc(b.description || "—")}${b.reference ? ` <span class="muted">#${esc(b.reference)}</span>` : ""}${b.source === "manual" ? ' <span class="badge">manual</span>' : ""}` },
    { label: info.subtype === "bank" ? "Deposit / withdrawal" : "Payment / charge", m: 1, f: (b) => money(b.amount) },
    { label: "Status", f: (b) => (b.status === "matched" ? `<span class="badge paid">Matched</span> <span class="muted" style="font-size:12px">${esc(b.ledger_memo || "")} · ${MATCH_LABEL[b.match_type] || ""}</span>` : b.status === "ignored" ? '<span class="badge void">Ignored</span>' : '<span class="badge partial">Unmatched</span>') },
    { label: "", f: acts },
  ], lines, { empty })}</div>`;
}

ACT["bank-automatch"] = async (el) => {
  const r = await api("POST", `/bank/${el.dataset.aid}/auto-match`, {});
  toast(r.matched ? `Matched ${r.matched} transaction${r.matched === 1 ? "" : "s"}` : "No new matches found (same amount within 5 days)"); route();
};
ACT["bank-unmatch"] = async (el) => { await api("POST", `/bank/lines/${el.dataset.id}/unmatch`); toast("Unmatched"); route(); };
ACT["bank-ignore"] = async (el) => { await api("POST", `/bank/lines/${el.dataset.id}/ignore`, { ignored: true }); toast("Ignored"); route(); };
ACT["bank-restore"] = async (el) => { await api("POST", `/bank/lines/${el.dataset.id}/ignore`, { ignored: false }); toast("Restored"); route(); };
ACT["bank-del"] = async (el) => {
  if (!(await confirmBox("Delete bank transaction", "This removes the imported line only. Your books are not changed.", "Delete"))) return;
  await api("DELETE", `/bank/lines/${el.dataset.id}`); toast("Deleted"); route();
};
ACT["bank-add"] = (el) => modal({
  title: "Add bank transaction", submit: "Add transaction",
  body: `<div class="grid">${FS("Type", "type", '<option value="deposit">Deposit / money in</option><option value="withdrawal">Withdrawal / money out</option>')}${F("Date", "date", today(), "required", "date")}
    ${F("Amount", "amount", "", 'required placeholder="0.00"', "number").replace("<input", '<input step="0.01" min="0.01"')}${F("Check # / reference", "reference")}<div class="span2">${F("Description (as on the statement)", "description")}</div></div>`,
  onSubmit: async (f, d) => { await api("POST", `/bank/${el.dataset.aid}/lines`, d); closeModal(); toast("Transaction added"); route(); },
});
ACT["bank-match"] = async (el) => {
  const b = LAST.bank.find((x) => String(x.id) === el.dataset.id);
  const c = await api("GET", `/bank/lines/${b.id}/candidates`);
  modal({
    title: "Match to a transaction in your books", submit: "Match",
    body: `<p style="margin-top:0"><strong>${fmtDate(b.date)}</strong> · ${esc(b.description || "")} · ${money(b.amount)}</p>` + (c.length
      ? `<div class="panel">${c.map((x, i) => `<label class="check" style="padding:10px 14px;border-bottom:1px solid var(--rule-soft)"><input type="radio" name="journal_line_id" value="${x.id}" ${i === 0 ? "checked" : ""}><span>${fmtDate(x.date)} · ${esc(x.memo || "")} <span class="muted">· ${x.gap === 0 ? "same day" : x.gap + " day" + (x.gap === 1 ? "" : "s") + " apart"}</span></span></label>`).join("")}</div>`
      : `<div class="alert warn">Nothing in the books has this exact amount yet. Use <strong>Create entry</strong> to record it, or add the missing invoice payment, bill payment or expense first.</div>`),
    onSubmit: async (f, d) => { if (!d.journal_line_id) throw new Error("Choose a transaction to match"); await api("POST", `/bank/lines/${b.id}/match`, d); closeModal(); toast("Matched"); route(); },
  });
};
ACT["bank-create"] = (el) => {
  const b = LAST.bank.find((x) => String(x.id) === el.dataset.id), out = b.amount < 0;
  const order = out ? ["expense", "asset", "liability", "equity", "revenue"] : ["revenue", "asset", "liability", "equity", "expense"];
  const sel = order.map((t) => ({ t, list: S.accounts.filter((x) => x.type === t && x.active && String(x.id) !== el.dataset.aid) })).filter((g) => g.list.length)
    .map((g) => `<optgroup label="${esc(TYPE_TITLES[g.t])}">${opts(g.list, "id", acctLabel)}</optgroup>`).join("");
  modal({
    title: "Create entry from bank transaction", submit: "Create and match",
    body: `<p style="margin-top:0"><strong>${fmtDate(b.date)}</strong> · ${esc(b.description || "")} · ${money(b.amount)}</p>
      <div class="grid">${FS(out ? "Category (what was this for?)" : "Where did this money come from?", "account_id", sel, "required")}${F("Payee", "payee", b.description || "")}<div class="span2">${F("Memo", "memo")}</div></div>
      <p class="muted" style="margin-bottom:0">${out ? "Expense categories are recorded as an expense; other accounts are recorded as a journal entry (for example a transfer or owner draw)." : "Recorded as a journal entry dated the same day as the bank transaction."}</p>`,
    onSubmit: async (f, d) => { await api("POST", `/bank/lines/${b.id}/create`, d); closeModal(); toast("Entry created and matched"); await loadRefs(); route(); },
  });
};

// ---- CSV import wizard
const IMP = { aid: null, timer: null, seq: 0, built: false, ok: false };
const impMapSel = (id, label, headers, val, none = "— none —") => `<label class="f"><span>${label}</span><select id="${id}"><option value="">${none}</option>${headers.map((h, i) => `<option value="${i}" ${val === i ? "selected" : ""}>${esc(h || "Column " + (i + 1))}</option>`).join("")}</select></label>`;
function impMapping() {
  const v = (id) => $("#" + id).value;
  return { date: v("imp-date"), desc: v("imp-desc"), amount: v("imp-amount"), debit: v("imp-debit"), credit: v("imp-credit"), ref: v("imp-ref"), date_format: v("imp-fmt"), invert: $("#imp-invert").checked };
}
async function impPreview() {
  if (!$("#imp-text")) return; // dialog was closed while a preview was pending
  const csv = $("#imp-text").value, seq = ++IMP.seq, box = $("#imp-preview");
  if (!csv.trim()) { box.innerHTML = ""; $("#imp-map").classList.add("hidden"); IMP.ok = false; return; }
  try {
    const r = await api("POST", `/bank/${IMP.aid}/import`, { csv, commit: false, mapping: IMP.built ? impMapping() : undefined });
    if (seq !== IMP.seq) return;
    if (!IMP.built) {
      const m = r.mapping;
      $("#imp-map").innerHTML = `<h3 style="margin:16px 0 8px">Check the columns</h3><div class="grid c3">${impMapSel("imp-date", "Date", r.headers, m.date)}${impMapSel("imp-desc", "Description", r.headers, m.desc)}${impMapSel("imp-ref", "Reference / check #", r.headers, m.ref)}
        ${impMapSel("imp-amount", "Amount (one column)", r.headers, m.amount)}${impMapSel("imp-debit", "Money out (debit)", r.headers, m.debit)}${impMapSel("imp-credit", "Money in (credit)", r.headers, m.credit)}
        ${FS("Date format", "imp-fmt-x", [["auto", "Detect automatically"], ["%m/%d/%Y", "MM/DD/YYYY"], ["%Y-%m-%d", "YYYY-MM-DD"], ["%d/%m/%Y", "DD/MM/YYYY"]].map(([k, l]) => `<option value="${k}">${l}</option>`).join(""), 'id="imp-fmt"')}
        <label class="check" style="align-self:end"><input type="checkbox" id="imp-invert"> Flip signs (card statements that show charges as positive)</label>
        <label class="check" style="align-self:end"><input type="checkbox" id="imp-auto" checked> Auto-match after import</label></div>
        <p class="muted" style="margin:8px 0 0;font-size:13px">Use either the amount column, or the money out / money in columns.</p>`;
      $("#imp-map").classList.remove("hidden");
      IMP.built = true;
    }
    IMP.ok = r.good > 0;
    box.innerHTML = r.problem ? `<div class="alert warn" style="margin-top:12px">${esc(r.problem)}</div>` :
      `<p style="margin:14px 0 8px"><strong>${r.good}</strong> readable rows${r.duplicates ? ` · <span class="muted">${r.duplicates} already imported (will be skipped)</span>` : ""}${r.skipped ? ` · <span class="neg">${r.skipped} unreadable</span>` : ""}</p>
      <div class="panel"><div class="tbl-wrap">${table([{ label: "Date", f: (x) => (x.date ? fmtDate(x.date) : "—") }, { label: "Description", f: (x) => esc(x.description) }, { label: "Amount", m: 1, f: (x) => (x.amount === null ? "—" : money(x.amount)) },
        { label: "", f: (x) => (x.error ? `<span class="neg">${esc(x.error)}</span>` : x.dup ? '<span class="muted">duplicate</span>' : "") }], r.preview)}</div></div>${r.total > 12 ? `<p class="muted" style="font-size:13px">Showing the first 12 of ${r.total} rows.</p>` : ""}`;
  } catch (err) { if (seq === IMP.seq) { IMP.ok = false; box.innerHTML = `<div class="alert" style="margin-top:12px">${esc(err.message)}</div>`; } }
}
LIVE.imp = (t) => {
  if (t.id === "imp-file") {
    const f = t.files[0]; if (!f) return;
    const rd = new FileReader();
    rd.onload = () => { $("#imp-text").value = String(rd.result); IMP.built = false; impPreview(); };
    rd.readAsText(f);
  } else if (t.id === "imp-text") { IMP.built = false; clearTimeout(IMP.timer); IMP.timer = setTimeout(impPreview, 350); }
  else if (t.closest("#imp-map") && t.id !== "imp-auto") { clearTimeout(IMP.timer); IMP.timer = setTimeout(impPreview, 150); }
};
ACT["sample-csv"] = async (el) => {
  const res = await fetch(`/api/bank/${el.dataset.aid}/sample-csv`, { credentials: "same-origin", headers: bookHdr() });
  if (!res.ok) throw new Error("Could not build the sample file");
  const a = document.createElement("a"); a.href = URL.createObjectURL(await res.blob()); a.download = "sample-statement.csv"; a.click();
};
ACT["bank-import"] = (el) => {
  Object.assign(IMP, { aid: el.dataset.aid, built: false, ok: false, seq: 0 });
  modal({
    title: "Import bank statement (CSV)", wide: true, submit: "Import transactions",
    body: `<div data-live="imp"><div class="grid"><label class="f"><span>CSV file from your bank</span><input type="file" id="imp-file" accept=".csv,.txt,text/csv"></label>
      <div style="align-self:end"><button type="button" class="btn link" data-act="sample-csv" data-aid="${el.dataset.aid}">Download a sample CSV built from this account's books</button></div>
      <div class="span2"><label class="f"><span>Or paste the CSV text</span><textarea id="imp-text" style="min-height:90px;font-family:ui-monospace,Menlo,monospace;font-size:13px" placeholder="Date,Description,Amount&#10;11/03/2026,ACH DEPOSIT HARBORVIEW,2953.75"></textarea></label></div></div>
      <div id="imp-map" class="hidden"></div><div id="imp-preview"></div></div>`,
    onSubmit: async () => {
      clearTimeout(IMP.timer);
      if (!IMP.ok) throw new Error("Choose a file or paste CSV text with at least one readable row");
      const r = await api("POST", `/bank/${IMP.aid}/import`, { csv: $("#imp-text").value, commit: true, mapping: impMapping(), auto_match: $("#imp-auto").checked });
      closeModal(); toast(`Imported ${r.imported}${r.duplicates ? ` · ${r.duplicates} duplicates skipped` : ""}${r.matched ? ` · ${r.matched} auto-matched` : ""}`); route();
    },
  });
};

// ---- reconcile tab
const RECON = { aid: null, date: "", bal: "" };
FORMS["recon-ctl"] = (f, d) => { location.hash = `#/banking/${f.dataset.aid}?tab=reconcile&date=${encodeURIComponent(d.date)}&bal=${encodeURIComponent(d.bal)}`; };
function summaryHtml(s, info) {
  const bank = info.subtype === "bank", diff = s.difference, ready = diff === 0 && s.cleared_count > 0;
  return `<div class="ruled"><div><span>Beginning balance${s.last_date ? ` <span class="muted">(${fmtDate(s.last_date)})</span>` : ""}</span><span class="num">${money(s.begin)}</span></div>
    <div><span>${bank ? "Deposits and credits" : "Charges"} checked <span class="muted">(${bank ? s.plus_n : s.plus_n})</span></span><span class="num">${money(s.plus)}</span></div>
    <div><span>${bank ? "Withdrawals and fees" : "Payments and credits"} checked <span class="muted">(${s.minus_n})</span></span><span class="num">−${money(s.minus)}</span></div>
    <div class="net"><span>Balance of checked items</span><span class="num">${money(s.cleared_balance)}</span></div>
    <div><span>Statement ending balance</span><span class="num">${s.statement_balance === null ? '<span class="muted">enter above</span>' : money(s.statement_balance)}</span></div>
    <div style="border:0"><span><strong>Difference</strong></span><span class="num"><strong class="${diff === 0 ? "" : "neg"}" style="${diff === 0 ? "color:var(--accent)" : ""}">${diff === null ? "—" : diff === 0 ? "$0.00 — balanced" : money(diff)}</strong></span></div></div>
    ${can.write() ? `<button class="btn primary" style="width:100%;justify-content:center;margin-top:12px" data-act="recon-finish" ${ready ? "" : "disabled"}>Finish reconciliation</button>` : ""}
    ${diff !== null && diff !== 0 ? `<p class="muted" style="font-size:13px;margin:10px 0 0">Not balanced yet. Look for a transaction on the statement that is missing here, a duplicate, or an amount typed wrong.</p>` : ""}`;
}
async function reconTab(aid, info, q) {
  const date = q.date || today(), bal = q.bal ?? "";
  Object.assign(RECON, { aid, date, bal, info });
  const [lines, sum] = await Promise.all([api("GET", `/bank/${aid}/ledger?through=${date}`), api("GET", `/bank/${aid}/reconcile?${new URLSearchParams({ statement_date: date, statement_balance: bal })}`)]);
  RECON.lines = lines;
  const bank = info.subtype === "bank";
  return `<div class="cols-2" style="grid-template-columns:2fr 1fr;align-items:start">
    <div class="stack"><form data-form="recon-ctl" data-aid="${aid}" class="panel"><div class="bd row wrap" style="align-items:flex-end">${F("Statement ending date", "date", date, "required", "date")}${F("Statement ending balance", "bal", bal, 'required placeholder="0.00"', "number").replace("<input", '<input step="0.01"')}<button class="btn">Update</button></div></form>
    <div class="panel"><div class="hd"><h2>Check off what appears on your statement</h2><label class="check"><input type="checkbox" id="recon-all" data-live="recon-all" ${lines.length && lines.every((l) => l.cleared) ? "checked" : ""}> Select all</label></div>
    ${lines.length ? `<div class="tbl-wrap"><table><thead><tr><th style="width:36px"></th><th>Date</th><th>Description</th><th class="m">${bank ? "Deposit / withdrawal" : "Payment / charge"}</th></tr></thead><tbody>${lines.map((l) => `<tr><td><input type="checkbox" data-live="recon-line" data-id="${l.id}" ${l.cleared ? "checked" : ""} ${l.bank_line_id || !can.write() ? "disabled" : ""} aria-label="Cleared"></td><td>${fmtDate(l.date)}</td><td>${esc(l.memo || "")}${l.bank_line_id ? ' <span class="badge paid">matched</span>' : ""}</td><td class="m">${money(l.amount)}</td></tr>`).join("")}</tbody></table></div>` : `<div class="empty"><h3>Everything through ${fmtDate(date)} is reconciled</h3></div>`}</div></div>
    <div class="panel" style="position:sticky;top:16px"><div class="hd"><h2>Reconciliation</h2></div><div class="bd" id="recon-sum">${summaryHtml(sum, info)}</div></div></div>
    <p class="muted" style="max-width:80ch;margin-top:14px;font-size:13px">Transactions matched to an imported bank line are checked automatically. To uncheck one, unmatch it on the Bank transactions tab.</p>`;
}
async function reconRefresh() {
  const s = await api("GET", `/bank/${RECON.aid}/reconcile?${new URLSearchParams({ statement_date: RECON.date, statement_balance: RECON.bal })}`);
  $("#recon-sum").innerHTML = summaryHtml(s, RECON.info);
}
LIVE["recon-line"] = async (t, ev) => {
  if (ev && ev.type === "input") return;
  try { await api("POST", "/bank/ledger/clear", { ids: [t.dataset.id], cleared: t.checked }); await reconRefresh(); }
  catch (err) { t.checked = !t.checked; toast(err.message, true); }
  const all = $("#recon-all"); if (all) all.checked = $$("[data-live=recon-line]").every((x) => x.checked);
};
LIVE["recon-all"] = async (t, ev) => {
  if (ev && ev.type === "input") return;
  const boxes = $$("[data-live=recon-line]:not(:disabled)");
  try { await api("POST", "/bank/ledger/clear", { ids: boxes.map((b) => b.dataset.id), cleared: t.checked }); boxes.forEach((b) => { b.checked = t.checked; }); await reconRefresh(); }
  catch (err) { t.checked = !t.checked; toast(err.message, true); }
};
ACT["recon-finish"] = async () => {
  await api("POST", `/bank/${RECON.aid}/reconcile/finish`, { statement_date: RECON.date, statement_balance: RECON.bal });
  toast("Reconciliation complete"); location.hash = `#/banking/${RECON.aid}?tab=history`;
};

// ---- history tab
async function historyTab(aid) {
  const h = await api("GET", `/bank/${aid}/history`);
  return `<div class="panel">${table([
    { label: "Statement date", f: (r) => fmtDate(r.statement_date) }, { label: "Beginning balance", m: 1, f: (r) => money(r.begin_balance) }, { label: "Ending balance", m: 1, f: (r) => money(r.statement_balance) },
    { label: "Transactions", m: 1, f: (r) => r.n }, { label: "Completed", f: (r) => esc(r.created_at.slice(0, 16)) + (r.user_name ? ` <span class="muted">by ${esc(r.user_name)}</span>` : "") },
    { label: "", f: (r) => (r.latest && can.write() ? `<button class="btn sm danger" data-act="recon-undo" data-id="${r.id}">Undo</button>` : "") },
  ], h, { empty: "No completed reconciliations yet." })}</div>`;
}
ACT["recon-undo"] = async (el) => {
  if (!(await confirmBox("Undo reconciliation", "The transactions in it go back to the checklist so you can redo it. Only the most recent reconciliation can be undone.", "Undo reconciliation"))) return;
  await api("POST", `/bank/reconciliations/${el.dataset.id}/undo`); toast("Reconciliation undone"); route();
};
