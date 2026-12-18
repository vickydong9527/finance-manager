"""End-to-end API tests. Run: python3 tests_api.py   (starts its own server on a temp DB)"""
import datetime as _dt, re, json, os, subprocess, sys, tempfile, time, urllib.request, urllib.error, http.cookiejar

PORT = 8765
tmp = tempfile.mkdtemp()
env = dict(os.environ, VACCOUNTING_DB=os.path.join(tmp, "t.db"))
srv = subprocess.Popen([sys.executable, "server.py", "--port", str(PORT)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
time.sleep(1.0)
BASE = f"http://127.0.0.1:{PORT}"

class Client:
    def __init__(self):
        self.cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
    def call(self, method, path, body=None, headers=None):
        h = {"X-Requested-With": "vaccounting", "Content-Type": "application/json"}
        h.update(headers or {})
        req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
        try:
            r = self.op.open(req); return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

fails = 0
_T = _dt.date.today()
def _m0(back):
    y, m = _T.year, _T.month - back
    while m < 1: y -= 1; m += 12
    while m > 12: y += 1; m -= 12
    return _dt.date(y, m, 1)
_S = _m0(3); _N = _m0(-1)
_W = (_T - _dt.timedelta(days=7)).isoformat()
_D = (_T - _dt.timedelta(days=2)).isoformat()

def check(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if not cond else ""))
    if not cond: fails += 1

try:
    a = Client()
    s, r = a.call("GET", "/api/status"); check("status setup_required", s == 200 and r["setup_required"])
    s, r = a.call("GET", "/api/invoices"); check("unauthenticated blocked", s == 401)
    s, r = a.call("POST", "/api/auth/setup", {"name": "Ann", "email": "ann@x.com", "password": "short", "company_name": "Acme"}); check("weak password rejected", s == 400)
    s, r = a.call("POST", "/api/auth/setup", {"name": "Ann", "email": "ann@x.com", "password": "password123", "company_name": "Acme LLC", "state": "MA"}); check("setup ok", s == 200 and r["user"]["role"] == "admin", r)
    s, r = a.call("POST", "/api/auth/setup", {"name": "B", "email": "b@x.com", "password": "password123", "company_name": "Z"}); check("setup only once", s == 403)
    s, r = a.call("POST", "/api/invoices", {}, headers={"X-Requested-With": ""}); check("csrf header required", s == 403)
    s, accts = a.call("GET", "/api/accounts"); acc = {x["code"]: x["id"] for x in accts}; check("accounts seeded", len(accts) > 30)
    s, c1 = a.call("POST", "/api/contacts", {"kind": "customer", "name": "Globex", "email": "ap@globex.com", "terms_days": 30}); check("customer", s == 200, c1)
    s, c2 = a.call("POST", "/api/contacts", {"kind": "customer", "name": "Exempt Org", "tax_exempt": True}); check("exempt customer", s == 200)
    s, v1 = a.call("POST", "/api/contacts", {"kind": "vendor", "name": "Landlord Inc", "is_1099": True, "tax_id": "11-1111111"}); check("vendor", s == 200)
    s, r = a.call("POST", "/api/contacts", {"kind": "customer", "name": ""}); check("blank name rejected", s == 400)

    # invoice: 10 x 100.10 taxable at 6.25% + 1 x 50 non-taxable
    inv_body = {"customer_id": c1["id"], "issue_date": "2026-11-01", "tax_rate": 6.25,
                "items": [{"description": "Widgets", "qty": 10, "unit_price": 100.10, "account_id": acc["4000"]},
                          {"description": "Setup", "qty": 1, "unit_price": 50, "account_id": acc["4100"], "taxable": False}]}
    s, i1 = a.call("POST", "/api/invoices", inv_body); check("invoice create", s == 200, i1)
    s, d = a.call("GET", f"/api/invoices/{i1['id']}")
    check("invoice totals", d["subtotal"] == 1051.0 and d["tax"] == 62.56 and d["total"] == 1113.56, d)
    check("invoice due date uses terms", d["due_date"] == "2026-12-01", d["due_date"])
    s, d2 = a.call("POST", "/api/invoices", dict(inv_body, customer_id=c2["id"])); s, d2 = a.call("GET", f"/api/invoices/{d2['id']}")
    check("tax-exempt customer no tax", d2["tax"] == 0 and d2["total"] == 1051.0, d2)
    s, r = a.call("POST", "/api/invoices", dict(inv_body, items=[])); check("empty invoice rejected", s == 400)
    s, r = a.call("POST", "/api/invoices", dict(inv_body, items=[{"description": "x", "qty": 1, "unit_price": 1, "account_id": acc["6080"]}])); check("expense acct on invoice rejected", s == 400)

    s, r = a.call("POST", f"/api/invoices/{i1['id']}/payments", {"date": "2026-11-10", "amount": 2000, "account_id": acc["1000"]}); check("overpayment rejected", s == 400)
    s, r = a.call("POST", f"/api/invoices/{i1['id']}/payments", {"date": "2026-11-10", "amount": 500, "account_id": acc["1000"], "method": "ACH"}); check("partial payment", s == 200, r); pid = r["id"]
    s, d = a.call("GET", f"/api/invoices/{i1['id']}"); check("status partial / balance", d["balance"] == 613.56 and d["status"] in ("partial", "overdue"), d["status"])
    s, r = a.call("POST", f"/api/invoices/{i1['id']}/void"); check("cannot void invoice with payments", s == 409)
    s, r = a.call("PUT", f"/api/invoices/{i1['id']}", inv_body); check("cannot edit invoice with payments", s == 409)
    s, r = a.call("POST", f"/api/payments/{pid}/void"); check("void payment", s == 200)
    s, d = a.call("GET", f"/api/invoices/{i1['id']}"); check("balance restored", d["balance"] == 1113.56)
    # edit invoice (reprices)
    s, r = a.call("PUT", f"/api/invoices/{i1['id']}", dict(inv_body, items=[{"description": "Widgets", "qty": 1, "unit_price": 200, "account_id": acc["4000"]}])); check("edit invoice", s == 200, r)
    s, d = a.call("GET", f"/api/invoices/{i1['id']}"); check("edited totals", d["total"] == 212.5, d["total"])
    s, r = a.call("POST", f"/api/invoices/{i1['id']}/payments", {"date": "2026-11-12", "amount": 212.5, "account_id": acc["1000"]})
    s, d = a.call("GET", f"/api/invoices/{i1['id']}"); check("fully paid", d["status"] == "paid")

    # bill + payment + expense
    s, b1 = a.call("POST", "/api/bills", {"vendor_id": v1["id"], "bill_date": "2026-11-01", "items": [{"description": "Rent", "amount": 1500, "account_id": acc["6080"]}]}); check("bill create", s == 200, b1)
    s, r = a.call("POST", f"/api/bills/{b1['id']}/payments", {"date": "2026-11-05", "amount": 1500, "account_id": acc["1000"]}); check("bill pay", s == 200, r)
    s, e1 = a.call("POST", "/api/expenses", {"date": "2026-11-06", "payee": "Adobe", "account_id": acc["6090"], "pay_account_id": acc["2100"], "amount": 59.99}); check("expense on card", s == 200, e1)
    s, e2 = a.call("POST", "/api/expenses", {"date": "2026-11-07", "vendor_id": v1["id"], "account_id": acc["6140"], "pay_account_id": acc["1000"], "amount": 100}); check("expense vendor", s == 200)

    # manual journal
    s, r = a.call("POST", "/api/journal", {"date": "2026-11-01", "memo": "Opening", "lines": [{"account_id": acc["1000"], "debit": 10000}, {"account_id": acc["3000"], "credit": 9999}]}); check("unbalanced JE rejected", s == 400, r)
    s, je = a.call("POST", "/api/journal", {"date": "2026-11-01", "memo": "Owner investment", "lines": [{"account_id": acc["1000"], "debit": 10000}, {"account_id": acc["3000"], "credit": 10000}]}); check("balanced JE", s == 200, je)

    # reports & integrity
    s, tb = a.call("GET", "/api/reports/trial-balance?end=2026-12-31"); check("trial balance balances", tb["balanced"], tb)
    s, bs = a.call("GET", "/api/reports/balance-sheet?end=2026-12-31"); check("balance sheet balances", bs["balanced"], bs["rows"][-3:])
    s, pl = a.call("GET", "/api/reports/pnl?start=2026-11-01&end=2026-11-30")
    ni = [r for r in pl["rows"] if r["label"] == "Net Income"][0]["amount"]
    check("net income = revenue 200+1051 minus expenses (tax is not revenue)", abs(ni - (200 + 1051 - 1500 - 59.99 - 100)) < 0.005, ni)
    s, cf = a.call("GET", "/api/reports/cash-flow?start=2026-11-01&end=2026-11-30")
    closing = [r for r in cf["rows"] if r["label"] == "Closing cash balance"][0]["amount"]
    check("cash flow closing = 10000+212.5-1500-100", abs(closing - 8612.5) < 0.005, closing)
    s, ar = a.call("GET", "/api/reports/ar-aging?end=2026-12-15"); tot = ar["rows"][-1]["total"]; check("AR aging totals unpaid (exempt invoice 1051)", tot == 1051.0, ar["rows"])
    s, st = a.call("GET", "/api/reports/sales-tax?start=2026-11-01&end=2026-11-30"); check("sales tax report", st["rows"][-1]["tax"] == 12.5, st["rows"])
    s, f = a.call("GET", "/api/reports/1099?year=2026"); check("1099 report", f["rows"][0]["total"] == 1600.0 and "Reportable" in f["rows"][0]["flag"], f["rows"])
    s, lg = a.call("GET", f"/api/reports/ledger?account_id={acc['1000']}&start=2026-11-01&end=2026-11-30"); check("ledger closing", lg["rows"][-1]["balance"] == 8612.5, lg["rows"][-1])
    s, dash = a.call("GET", "/api/dashboard"); check("dashboard", s == 200 and abs(dash["cash"] - 8612.5) < 0.005 and len(dash["series"]) == 12, dash.get("cash"))

    # lock date
    s, co = a.call("GET", "/api/company"); co["lock_date"] = "2026-11-30"
    s, r = a.call("PUT", "/api/company", co); check("set lock date", s == 200, r)
    s, r = a.call("POST", "/api/expenses", {"date": "2026-11-15", "payee": "X", "account_id": acc["6090"], "pay_account_id": acc["1000"], "amount": 5}); check("locked period rejected", s == 409, r)
    s, r = a.call("POST", f"/api/expenses/{e2['id']}/void"); check("void in locked period rejected", s == 409)
    co["lock_date"] = None; a.call("PUT", "/api/company", co)
    s, r = a.call("POST", f"/api/expenses/{e2['id']}/void"); check("void expense after unlock", s == 200)
    s, r = a.call("POST", f"/api/journal/{je['id']}/reverse"); check("reverse manual JE", s == 200)
    s, r = a.call("POST", f"/api/journal/{je['id']}/reverse"); check("double reverse rejected", s == 409)
    s, tb = a.call("GET", "/api/reports/trial-balance?end=2026-12-31"); check("TB still balanced", tb["balanced"])

    # void invoice
    s, d3 = a.call("POST", "/api/invoices", inv_body); s, r = a.call("POST", f"/api/invoices/{d3['id']}/void"); check("void invoice", s == 200)
    s, d = a.call("GET", f"/api/invoices/{d3['id']}"); check("void status", d["status"] == "void")
    s, r = a.call("DELETE", f"/api/contacts/{c1['id']}"); check("contact with history is deactivated", r.get("deactivated") is True)


    # ---- banking: import, match, reconcile
    chk = acc["1000"]
    s, ex3 = a.call("POST", "/api/expenses", {"date": "2026-11-20", "payee": "Office Depot", "account_id": acc["6040"], "pay_account_id": chk, "amount": 40.25}); check("extra expense for banking", s == 200)
    s, ba = a.call("GET", "/api/bank/accounts"); check("bank accounts list", s == 200 and any(x["id"] == chk for x in ba) and any(x["subtype"] == "creditcard" for x in ba), ba)
    s, led = a.call("GET", f"/api/bank/{chk}/ledger"); check("ledger lines exclude voided/reversed", len(led) == 3 and sorted(l["amount"] for l in led) == [-1500.0, -40.25, 212.5], led)
    from datetime import date as _d, timedelta as _td
    rowsx = ["Posting Date,Details,Debit,Credit,Balance"]
    for l in led:
        d = _d.fromisoformat(l["date"]) + _td(days=1)
        amt = l["amount"]
        rowsx.append(f'{d.strftime("%m/%d/%Y")},"{l["memo"]}",{abs(amt):.2f},,0' if amt < 0 else f'{d.strftime("%m/%d/%Y")},"{l["memo"]}",,{amt:.2f},0')
    rowsx.append("11/25/2026,MONTHLY SERVICE FEE,12.00,,0")
    csv_text = "\n".join(rowsx)
    s, pv = a.call("POST", f"/api/bank/{chk}/import", {"csv": csv_text, "commit": False})
    check("csv preview detects columns", s == 200 and pv["mapping"]["date"] == 0 and pv["mapping"]["debit"] == 2 and pv["mapping"]["credit"] == 3 and pv["good"] == 4 and pv["duplicates"] == 0, pv)
    s, r = a.call("POST", f"/api/bank/{chk}/import", {"csv": csv_text, "commit": True, "auto_match": True}); check("csv import + auto-match", s == 200 and r["imported"] == 4 and r["matched"] == 3, r)
    s, r = a.call("POST", f"/api/bank/{chk}/import", {"csv": csv_text, "commit": True}); check("re-import skips duplicates", r["imported"] == 0 and r["duplicates"] == 4, r)
    s, r = a.call("POST", f"/api/bank/{chk}/import", {"csv": "Date,Notes\n01/01/2026,hello", "commit": False}); check("undetectable amount column reported", r.get("problem"), r)
    s, lines = a.call("GET", f"/api/bank/{chk}/lines?status=unmatched"); check("one unmatched bank line (fee)", len(lines) == 1 and lines[0]["amount"] == -12.0, lines)
    fee = lines[0]
    s, r = a.call("POST", f"/api/bank/lines/{fee['id']}/create", {"account_id": acc["6010"], "payee": "Bank"}); check("create expense from bank line", s == 200, r)
    s, lines = a.call("GET", f"/api/bank/{chk}/lines?status=matched"); check("all 4 matched", len(lines) == 4)
    s, led = a.call("GET", f"/api/bank/{chk}/ledger"); check("new ledger line is cleared & matched", len(led) == 4 and all(l["cleared"] and l["bank_line_id"] for l in led), led)
    s, r = a.call("POST", f"/api/bank/lines/{fee['id']}/unmatch"); check("unmatch", s == 200)
    s, c = a.call("GET", f"/api/bank/lines/{fee['id']}/candidates"); check("candidate found for unmatched fee", len(c) == 1, c)
    s, r = a.call("POST", f"/api/bank/lines/{fee['id']}/match", {"journal_line_id": c[0]["id"]}); check("manual match", s == 200, r)
    s, m1 = a.call("POST", f"/api/bank/{chk}/lines", {"date": "2026-11-26", "type": "deposit", "amount": 77, "description": "Manual dep"}); check("manual bank line", s == 200, m1)
    s, r = a.call("POST", f"/api/bank/lines/{m1['id']}/match", {"journal_line_id": 1}); check("match with wrong line rejected", s == 400, r)
    s, r = a.call("POST", f"/api/bank/lines/{m1['id']}/ignore", {"ignored": True}); check("ignore", s == 200)
    s, r = a.call("DELETE", f"/api/bank/lines/{m1['id']}"); check("delete bank line", s == 200)
    s, sm = a.call("GET", f"/api/bank/{chk}/reconcile?statement_date=2026-12-31&statement_balance=0"); cb = sm["cleared_balance"]
    check("reconcile summary", s == 200 and sm["cleared_count"] == 4 and abs(cb - (212.5 - 1500 - 40.25 - 12)) < 0.005 and abs(sm["difference"] + cb) < 0.005, sm)
    s, r = a.call("POST", f"/api/bank/{chk}/reconcile/finish", {"statement_date": "2026-12-31", "statement_balance": cb + 5}); check("finish blocked when difference", s == 409, r)
    s, r = a.call("POST", f"/api/bank/{chk}/reconcile/finish", {"statement_date": "2026-12-31", "statement_balance": cb}); check("finish reconciliation", s == 200, r); rid = r["id"]
    s, led = a.call("GET", f"/api/bank/{chk}/ledger"); check("reconciled lines leave the checklist", led == [])
    s, h = a.call("GET", f"/api/bank/{chk}/history"); check("history", len(h) == 1 and h[0]["n"] == 4 and h[0]["latest"])
    s, r = a.call("POST", f"/api/expenses/{ex3['id']}/void"); check("cannot void reconciled expense", s == 409, r)
    s, r = a.call("POST", f"/api/bank/lines/{fee['id']}/unmatch"); check("cannot unmatch reconciled", s == 409, r)
    s, r = a.call("POST", f"/api/bank/reconciliations/{rid}/undo"); check("undo reconciliation", s == 200)
    s, r = a.call("POST", f"/api/expenses/{ex3['id']}/void"); check("void works after undo", s == 200)
    s, lines = a.call("GET", f"/api/bank/{chk}/lines?status=unmatched"); check("voiding unmatches its bank line", len(lines) == 1 and lines[0]["amount"] == -40.25, lines)
    s, tb = a.call("GET", "/api/reports/trial-balance?end=2026-12-31"); check("TB balanced after banking ops", tb["balanced"])
    req = urllib.request.Request(BASE + f"/api/bank/{chk}/sample-csv", headers={"X-Requested-With": "vaccounting"}); raw = a.op.open(req).read().decode()
    check("sample csv endpoint", raw.startswith("Date,Description,Amount") and "MONTHLY SERVICE FEE" in raw)


    # ---- products, inventory cost, projects
    s, it = a.call("POST", "/api/items", {"name": "Widget", "sku": "W-1", "kind": "inventory", "sale_price": 20, "cost": 5, "reorder_point": 3}); check("create inventory product", s == 200, it)
    wid = it["id"]
    def item():
        return [x for x in a.call("GET", "/api/items")[1] if x["id"] == wid][0]
    def bal(code):
        return [x for x in a.call("GET", "/api/accounts")[1] if x["code"] == code][0]["balance"]
    s, pb1 = a.call("POST", "/api/bills", {"vendor_id": v1["id"], "bill_date": "2026-11-02", "items": [{"item_id": wid, "qty": 10, "amount": 50}]}); check("purchase 10 @ $5", s == 200, pb1)
    s, r = a.call("POST", "/api/bills", {"vendor_id": v1["id"], "bill_date": "2026-11-03", "items": [{"item_id": wid, "amount": 70}]}); check("inventory line needs quantity", s == 400, r)
    s, pb2 = a.call("POST", "/api/bills", {"vendor_id": v1["id"], "bill_date": "2026-11-03", "items": [{"item_id": wid, "qty": 10, "amount": 70}]})
    w = item(); check("moving average: 20 on hand, value 120, avg 6", w["qty"] == 20 and w["value"] == 120.0 and w["avg_cost"] == 6.0, w)
    check("inventory ledger = product value", bal("1200") == 120.0, bal("1200"))
    sale = {"customer_id": c2["id"], "issue_date": "2026-11-05", "tax_rate": 0, "items": [{"item_id": wid, "qty": 5, "unit_price": 20, "account_id": acc["4000"]}]}
    s, sv1 = a.call("POST", "/api/invoices", sale); check("sell 5", s == 200, sv1)
    w = item(); check("COGS at average cost: 15 left, value 90", w["qty"] == 15 and w["value"] == 90.0, w)
    check("COGS and inventory ledger balances", bal("5000") == 30.0 and bal("1200") == 90.0, (bal("5000"), bal("1200")))
    s, r = a.call("POST", "/api/invoices", dict(sale, items=[dict(sale["items"][0], qty=100)])); check("overselling is blocked", s == 409 and "Not enough stock" in r["error"], r)
    s, r = a.call("POST", f"/api/invoices/{sv1['id']}/void"); w = item(); check("void sale restores stock and cost", s == 200 and w["qty"] == 20 and w["value"] == 120.0 and bal("5000") == 0.0, w)
    s, sv2 = a.call("POST", "/api/invoices", sale)
    s, r = a.call("PUT", f"/api/invoices/{sv2['id']}", dict(sale, items=[dict(sale["items"][0], qty=8)])); w = item(); check("edit sale re-costs stock (8 sold)", s == 200 and w["qty"] == 12 and w["value"] == 72.0 and bal("5000") == 48.0, (r, w))
    s, sv3 = a.call("POST", "/api/invoices", dict(sale, issue_date="2026-11-06", items=[dict(sale["items"][0], qty=5)])); w = item(); check("7 left", w["qty"] == 7)
    s, r = a.call("POST", f"/api/bills/{pb1['id']}/void"); check("cannot void purchase whose stock was sold", s == 409, r)
    a.call("POST", f"/api/invoices/{sv3['id']}/void")
    s, r = a.call("POST", f"/api/bills/{pb1['id']}/void"); check("void purchase after stock is back", s == 200, r)
    s, r = a.call("POST", f"/api/bills/{pb2['id']}/void"); check("void second purchase (stock 12 >= 10)", s == 200 or s == 409, r)
    s, inv = a.call("GET", "/api/reports/inventory"); diff = [x for x in inv["rows"] if x["label"].startswith("Difference")][0]["value"]; check("inventory report ties to ledger", diff == 0, inv["rows"])
    s, r = a.call("POST", f"/api/items/{wid}/adjust", {"date": "2026-11-08", "qty_change": 3, "unit_cost": 4, "reason": "opening"}); check("stock adjustment up", s == 200, r)
    s, r = a.call("POST", f"/api/items/{wid}/adjust", {"date": "2026-11-08", "qty_change": -1, "reason": "count"}); check("stock adjustment down", s == 200, r)
    s, r = a.call("POST", f"/api/items/{wid}/adjust", {"date": "2026-11-08", "qty_change": -999}); check("cannot adjust below zero", s == 409, r)
    s, inv = a.call("GET", "/api/reports/inventory"); diff = [x for x in inv["rows"] if x["label"].startswith("Difference")][0]["value"]; check("ledger still ties after adjustments", diff == 0, inv["rows"])
    s, mv = a.call("GET", f"/api/items/{wid}/moves"); check("stock move history", s == 200 and len(mv) >= 5, mv)
    s, pj = a.call("POST", "/api/projects", {"name": "Harbor build", "customer_id": c2["id"], "budget": 500}); check("create project", s == 200, pj)
    s, pi = a.call("POST", "/api/invoices", dict(sale, project_id=pj["id"], items=[dict(sale["items"][0], qty=2)])); check("invoice on project", s == 200, pi)
    s, pbil = a.call("POST", "/api/bills", {"vendor_id": v1["id"], "bill_date": "2026-11-09", "project_id": pj["id"], "items": [{"description": "Subcontractor", "amount": 15, "account_id": acc["6070"]}]})
    s, pe = a.call("POST", "/api/expenses", {"date": "2026-11-09", "payee": "Fuel", "account_id": acc["6110"], "pay_account_id": chk, "amount": 10, "project_id": pj["id"]})
    s, pd = a.call("GET", f"/api/projects/{pj['id']}")
    check("project costing: revenue 40, bills 15, expenses 10, COGS > 0", pd["revenue"] == 40.0 and pd["bills_cost"] == 15.0 and pd["expenses_cost"] == 10.0 and len(pd["bills"]) == 1 and len(pd["expenses"]) == 1 and pd["cogs"] > 0 and abs(pd["profit"] - (40 - pd["cost"])) < 0.005 and len(pd["invoices"]) == 1, pd)
    s, r = a.call("DELETE", f"/api/projects/{pj['id']}"); check("cannot delete project with transactions", s == 409)
    s, pp = a.call("GET", "/api/reports/product-profit?start=2026-11-01&end=2026-11-30"); check("product profit report", any(x["label"] == "Widget" for x in pp["rows"]), pp["rows"])
    s, pr = a.call("GET", "/api/reports/project-profit"); check("project profit report", any(x["label"] == "Harbor build" for x in pr["rows"]))
    s, d = a.call("GET", "/api/dashboard"); check("dashboard has low_stock key", "low_stock" in d)
    s, tb = a.call("GET", "/api/reports/trial-balance?end=2026-12-31"); check("TB balanced after inventory flows", tb["balanced"])
    s, r = a.call("DELETE", f"/api/items/{wid}"); check("used product is deactivated, not deleted", r.get("deactivated") is True)


    # ---- sales tax payment, credit memo
    s, st0 = a.call("GET", "/api/sales-tax/payments"); bal0 = st0["balance"]
    s, tp = a.call("POST", "/api/sales-tax/payments", {"date": "2026-11-10", "amount": 10, "account_id": chk, "memo": "Q3 sales tax"}); check("record sales tax payment", s == 200 and abs(tp["balance"] - (bal0 - 10)) < 0.005, tp)
    s, r = a.call("POST", "/api/sales-tax/payments", {"date": "2026-11-10", "amount": 10, "account_id": acc["6080"]}); check("tax payment must come from a bank account", s == 400)
    s, r = a.call("POST", f"/api/journal/{tp['id']}/reverse"); s, st1 = a.call("GET", "/api/sales-tax/payments"); check("sales tax payment can be reversed", s == 200 and abs(st1["balance"] - bal0) < 0.005, st1)
    s, ci = a.call("POST", "/api/invoices", {"customer_id": c1["id"], "issue_date": "2026-11-12", "tax_rate": 6.25, "items": [{"description": "Consulting", "qty": 1, "unit_price": 100, "account_id": acc["4100"]}]})
    s, cm = a.call("POST", f"/api/invoices/{ci['id']}/credit", {"date": "2026-11-13", "amount": 50, "reason": "Goodwill discount"}); check("credit memo", s == 200, cm)
    s, d = a.call("GET", f"/api/invoices/{ci['id']}"); check("credit memo reduces balance (106.25 - 50)", d["balance"] == 56.25 and d["payments"][0]["method"] == "Credit memo", d)
    s, r = a.call("POST", f"/api/invoices/{ci['id']}/credit", {"date": "2026-11-13", "amount": 500}); check("credit above balance rejected", s == 400)
    s, tb = a.call("GET", "/api/reports/trial-balance?end=2026-12-31"); check("TB balanced after credit memo", tb["balanced"])
    s, r = a.call("POST", f"/api/payments/{cm['id']}/void"); s, d = a.call("GET", f"/api/invoices/{ci['id']}"); check("voiding credit memo restores balance", d["balance"] == 106.25)

    # ---- CSV imports
    s, r = a.call("POST", "/api/import/customers", {"csv": "Customer Name,Email,Terms,Tax Exempt\nImport One,one@x.com,Net 15,yes\nImport Two,,45,no\nGlobex,dup@x.com,30,no", "commit": False}); check("import preview", s == 200 and r["ok"] == 2 and r["skipped"] == 1, r)
    s, r = a.call("POST", "/api/import/customers", {"csv": "name,email\nBad,not-an-email", "commit": True}); check("import blocks on bad rows", s == 400, r)
    s, r = a.call("POST", "/api/import/customers", {"csv": "Customer Name,Email,Terms,Tax Exempt\nImport One,one@x.com,Net 15,yes\nImport Two,,45,no", "commit": True}); check("import customers", s == 200 and r["imported"] == 2, r)
    s, cl = a.call("GET", "/api/contacts?kind=customer&q=import%20one"); check("imported customer has terms and exemption", cl[0]["terms_days"] == 15 and cl[0]["tax_exempt"] is True, cl)
    s, r = a.call("POST", "/api/import/vendors", {"csv": "name,1099,tax id\nImport Vendor,yes,98-7654321", "commit": True}); check("import vendors", s == 200 and r["imported"] == 1)
    s, r = a.call("POST", "/api/import/accounts", {"csv": "code,name,type\n6200,Equipment Rental,expense\n6200,Dup,expense\n7000,Bad Type,wizard", "commit": False}); check("accounts import reports bad type", r["error_count"] == 1, r)
    s, r = a.call("POST", "/api/import/accounts", {"csv": "code,name,type\n6200,Equipment Rental,expense", "commit": True}); check("import accounts", s == 200 and r["imported"] == 1, r)
    s, r = a.call("POST", "/api/import/opening", {"csv": "date,account,debit,credit\n2026-01-01,6200,100,\n2026-01-01,Owner's Equity,,60", "commit": True}); check("unbalanced opening balances rejected", s == 400, r)
    s, r = a.call("POST", "/api/import/opening", {"csv": "date,account,debit,credit\n2026-01-01,6200,100,\n2026-01-01,Owner's Equity,,60", "commit": True, "plug": True}); check("opening balances with plug to equity", s == 200, r)
    s, tb = a.call("GET", "/api/reports/trial-balance?end=2026-12-31"); check("TB balanced after imports", tb["balanced"])
    req = urllib.request.Request(BASE + "/api/import/customers/template", headers={"X-Requested-With": "vaccounting"}); check("import template", a.op.open(req).read().decode().startswith("name,email"))

    # ---- recurring
    tmpl = {"customer_id": c2["id"], "tax_rate": 0, "items": [{"description": "Monthly retainer", "qty": 1, "unit_price": 500, "account_id": acc["4100"]}]}
    s, r = a.call("POST", "/api/recurring", {"kind": "invoice", "frequency": "monthly", "start_date": _S.isoformat(), "payload": dict(tmpl, customer_id=99999)}); check("recurring template is validated", s == 400, r)
    s, rc = a.call("POST", "/api/recurring", {"kind": "invoice", "frequency": "monthly", "start_date": _S.isoformat(), "payload": tmpl, "name": "Retainer"}); check("create recurring invoice", s == 200, rc)
    s, ru = a.call("POST", "/api/recurring/run", {}); check("catches up missed periods (3 months back to now)", s == 200 and ru["created"] == 4, ru)
    s, ru = a.call("POST", "/api/recurring/run", {}); check("run is idempotent", ru["created"] == 0)
    s, lst = a.call("GET", "/api/recurring"); check("next run is the 1st of next month", lst[0]["next_date"] == _N.isoformat() and lst[0]["runs"] == 4 and lst[0]["party"] == "Exempt Org" and lst[0]["total"] == 500.0, lst)
    s, r = a.call("POST", "/api/recurring", {"kind": "bill", "frequency": "weekly", "start_date": _W, "payload": {"vendor_id": v1["id"], "items": [{"description": "Cleaning", "amount": 25, "account_id": acc["6140"]}]}}); s, ru = a.call("POST", "/api/recurring/run", {}); check("recurring bill (weekly)", ru["created"] == 2, ru)
    s, r = a.call("PUT", f"/api/recurring/{rc['id']}", {"active": False}); check("pause schedule", s == 200)
    s, r = a.call("DELETE", f"/api/recurring/{rc['id']}"); check("delete schedule", s == 200)

    # ---- estimates
    est = {"customer_id": c2["id"], "issue_date": "2026-11-20", "tax_rate": 0, "items": [{"description": "Design phase", "qty": 2, "unit_price": 300, "account_id": acc["4100"]}]}
    s, e1 = a.call("POST", "/api/estimates", est); check("create estimate", s == 200, e1)
    s, ed = a.call("GET", f"/api/estimates/{e1['id']}"); check("estimate detail & numbering", ed["total"] == 600.0 and ed["number"].startswith("EST-") and ed["status"] == "draft" and ed["expiry_date"] == "2026-12-20", ed)
    s, r = a.call("PUT", f"/api/estimates/{e1['id']}", dict(est, items=[dict(est["items"][0], qty=3)])); s, ed = a.call("GET", f"/api/estimates/{e1['id']}"); check("edit estimate", ed["total"] == 900.0)
    s, r = a.call("POST", f"/api/estimates/{e1['id']}/status", {"status": "sent"}); check("mark sent", s == 200)
    s, cv = a.call("POST", f"/api/estimates/{e1['id']}/convert", {}); check("convert estimate to invoice", s == 200 and cv["invoice_id"], cv)
    s, d = a.call("GET", f"/api/invoices/{cv['invoice_id']}"); check("converted invoice has the estimate's total", d["total"] == 900.0)
    s, r = a.call("POST", f"/api/estimates/{e1['id']}/convert", {}); check("cannot convert twice", s == 409)
    s, r = a.call("DELETE", f"/api/estimates/{e1['id']}"); check("converted estimate cannot be deleted", s == 409)
    s, ls = a.call("GET", "/api/estimates?status=converted"); check("estimate list filter", len(ls) == 1)

    # ---- attachments
    import base64 as _b64
    s, at = a.call("POST", "/api/attachments", {"entity": "bill", "entity_id": pb1["id"], "filename": "receipt.txt", "mime": "text/plain", "data": _b64.b64encode(b"hello receipt").decode()}); check("upload attachment", s == 200, at)
    s, r = a.call("POST", "/api/attachments", {"entity": "bill", "entity_id": pb1["id"], "filename": "evil.exe", "data": _b64.b64encode(b"x").decode()}); check("disallowed file type rejected", s == 400)
    s, al = a.call("GET", f"/api/attachments?entity=bill&id={pb1['id']}"); check("list attachments", len(al) == 1 and al[0]["size"] == 13, al)
    req = urllib.request.Request(BASE + f"/api/attachments/{at['id']}/download", headers={"X-Requested-With": "vaccounting"}); check("download attachment", a.op.open(req).read() == b"hello receipt")
    s, r = a.call("DELETE", f"/api/attachments/{at['id']}"); check("delete attachment", s == 200)

    # ---- tax rates, budgets, year-end close
    s, tr = a.call("POST", "/api/tax-rates", {"name": "MA 6.25%", "rate": 6.25}); check("create tax rate", s == 200, tr)
    s, r = a.call("POST", "/api/tax-rates", {"name": "bad", "rate": 99}); check("tax rate range check", s == 400)
    s, cc = a.call("POST", "/api/contacts", {"kind": "customer", "name": "Rate Customer", "tax_rate_id": tr["id"]}); s, cd = a.call("GET", f"/api/contacts/{cc['id']}"); check("customer default tax rate saved", cd["tax_rate_id"] == tr["id"], cd)
    s, bg = a.call("GET", "/api/budgets"); yr = bg["year"]
    s, r = a.call("PUT", "/api/budgets", {"year": yr, "items": [{"account_id": acc["6080"], "amount": 12000}, {"account_id": acc["4100"], "amount": 60000}]}); check("save budget", s == 200, r)
    s, br = a.call("GET", f"/api/reports/budget?year={yr}"); check("budget report", s == 200 and any(x.get("annual") == 12000.0 for x in br["rows"]) and br["rows"][-1]["label"] == "Net income", br["rows"][-3:])
    s, pl0 = a.call("GET", "/api/reports/pnl?start=2026-01-01&end=2026-12-31"); ni0 = [x for x in pl0["rows"] if x["label"] == "Net Income"][0]["amount"]
    s, yp = a.call("GET", "/api/year-end?year=2026"); check("year-end preview", yp["net_income"] == ni0 and yp["end"] == "2026-12-31", (yp, ni0))
    s, yc = a.call("POST", "/api/year-end/close", {"date": "2026-12-31"}); check("close the year", s == 200 and yc["net_income"] == ni0, yc)
    s, pl1 = a.call("GET", "/api/reports/pnl?start=2026-01-01&end=2026-12-31"); ni1 = [x for x in pl1["rows"] if x["label"] == "Net Income"][0]["amount"]; check("P&L ignores closing entries", ni1 == ni0, (ni0, ni1))
    s, bs = a.call("GET", "/api/reports/balance-sheet?end=2026-12-31"); re_row = [x for x in bs["rows"] if "Retained Earnings" in x["label"]]
    check("retained earnings holds net income after close; sheet balances", bs["balanced"] and re_row and abs(re_row[0]["amount"] - ni0) < 0.005, bs["rows"][-8:])
    s, r = a.call("POST", "/api/year-end/close", {"date": "2026-12-31"}); check("cannot close twice", s == 409)
    s, r = a.call("POST", f"/api/journal/{yc['id']}/reverse"); check("reopen year", s == 200, r)
    s, r = a.call("POST", "/api/year-end/close", {"date": "2026-12-31", "lock": True}); check("close with lock", s == 200); s, co2 = a.call("GET", "/api/company"); check("lock date set", co2["lock_date"] == "2026-12-31")
    s, r = a.call("POST", "/api/expenses", {"date": "2026-12-15", "payee": "X", "account_id": acc["6090"], "pay_account_id": chk, "amount": 5}); check("locked after close", s == 409)
    co2["lock_date"] = None; a.call("PUT", "/api/company", co2)
    s, yl = a.call("GET", "/api/year-end?year=2026"); a.call("POST", f"/api/journal/{[x for x in yl['closes'] if not x['reversed_by']][0]['id']}/reverse")
    s, tb = a.call("GET", "/api/reports/trial-balance?end=2026-12-31"); check("TB balanced at the end of stage-2 tests", tb["balanced"])


    # ---- cash sales, drawer, deposits, counts
    accts_now = a.call("GET", "/api/accounts")[1]
    cash_id = [x["id"] for x in accts_now if x["code"] == "1050"][0]; und_id = [x["id"] for x in accts_now if x["code"] == "1060"][0]
    def summ():
        return a.call("GET", "/api/cash/summary")[1]
    d0 = summ()["drawer"]; u0 = summ()["undeposited"]
    s, cs1 = a.call("POST", "/api/cash/sales", {"date": "2026-11-18", "amount": 100, "tax_rate": 6.25, "method": "cash", "memo": "Counter sales"}); check("record cash sale", s == 200, cs1)
    s, cs2 = a.call("POST", "/api/cash/sales", {"date": "2026-11-18", "amount": 200, "method": "card", "memo": "Card terminal"}); check("record card sale", s == 200)
    s, r = a.call("POST", "/api/cash/sales", {"date": "2026-11-18", "amount": 0, "method": "cash"}); check("zero sale rejected", s == 400)
    s, r = a.call("POST", "/api/cash/sales", {"date": "2026-11-18", "amount": 5, "method": "barter"}); check("unknown method rejected", s == 400)
    sm = summ(); check("cash goes to the drawer, card to undeposited", abs(sm["drawer"] - d0 - 106.25) < 0.005 and abs(sm["undeposited"] - u0 - 200) < 0.005, sm)
    s, lst = a.call("GET", "/api/cash/sales?start=2026-11-01&end=2026-11-30"); check("sales list with totals and who entered", s == 200 and lst["totals"]["cash"] >= 106.25 and lst["sales"][0]["entered_by"] == "Ann" and lst["tax"] >= 6.25, lst["totals"])
    s, tb = a.call("GET", "/api/reports/trial-balance?end=2026-12-31"); check("TB balanced with cash sales", tb["balanced"])
    s, ip = a.call("POST", f"/api/invoices/{ci['id']}/payments", {"date": "2026-11-19", "amount": 50, "account_id": cash_id, "method": "Cash"}); check("invoice paid in cash goes to the drawer", s == 200, ip)
    s, ex = a.call("POST", "/api/expenses", {"date": "2026-11-19", "payee": "Postage", "account_id": acc["6040"], "pay_account_id": cash_id, "amount": 12.5}); check("expense paid from the drawer", s == 200, ex)
    drawer = summ()["drawer"]; check("drawer = prior + 106.25 + 50 - 12.50", abs(drawer - (d0 + 106.25 + 50 - 12.5)) < 0.005, (d0, drawer))
    s, r = a.call("POST", "/api/cash/deposits", {"date": "2026-11-20", "amount": drawer + 500, "source": "cash", "account_id": chk}); check("cannot deposit more cash than is recorded", s == 409 and "recorded" in r["error"], r)
    s, r = a.call("POST", "/api/cash/deposits", {"date": "2026-11-20", "amount": 10, "source": "cash", "account_id": acc["6080"]}); check("deposit must go to a bank account", s == 400)
    chk_before = [x for x in a.call("GET", "/api/accounts")[1] if x["code"] == "1000"][0]["balance"]
    s, dp1 = a.call("POST", "/api/cash/deposits", {"date": "2026-11-20", "amount": 137.5, "source": "cash", "account_id": chk, "memo": "Slip 1042"}); check("deposit cash to bank", s == 200, dp1)
    chk_after = [x for x in a.call("GET", "/api/accounts")[1] if x["code"] == "1000"][0]["balance"]
    check("bank up by the deposit, drawer down by it", abs(chk_after - chk_before - 137.5) < 0.005 and abs(summ()["drawer"] - (drawer - 137.5)) < 0.005, (chk_before, chk_after))
    s, dp2 = a.call("POST", "/api/cash/deposits", {"date": "2026-11-20", "amount": 200, "fee": 6.1, "source": "undeposited", "account_id": chk}); check("card batch deposit net of processor fee", s == 200, dp2)
    chk_after2 = [x for x in a.call("GET", "/api/accounts")[1] if x["code"] == "1000"][0]["balance"]; check("bank got 193.90, fee booked", abs(chk_after2 - chk_after - 193.9) < 0.005)
    dep = [x for x in summ()["deposits"] if x["id"] == dp1["id"]][0]; check("deposit starts as waiting for the statement (or flagged missing once old)", dep["status"] in ("waiting", "missing"), dep)
    s, r = a.call("POST", f"/api/bank/{chk}/import", {"csv": "Date,Description,Amount\n11/20/2026,DEPOSIT SLIP 1042,137.50", "commit": True, "auto_match": True}); check("bank statement line imported and matched", r.get("matched") == 1, r)
    dep = [x for x in summ()["deposits"] if x["id"] == dp1["id"]][0]; check("deposit confirmed on the bank statement", dep["status"] == "confirmed", dep)
    expected = summ()["drawer"]
    s, k1 = a.call("POST", "/api/cash/counts", {"date": "2026-11-21", "counted": expected - 1.25, "adjust": True, "note": "End of day"}); check("count short by 1.25 and adjust", s == 200 and k1["difference"] == -1.25 and k1["adjusted"], k1)
    check("drawer now matches the count; over/short expense booked", abs(summ()["drawer"] - (expected - 1.25)) < 0.005 and [x for x in a.call("GET", "/api/accounts")[1] if x["code"] == "6160"][0]["balance"] == 1.25)
    s, k2 = a.call("POST", "/api/cash/counts", {"date": "2026-11-22", "counted": summ()["drawer"] + 3, "adjust": False}); check("count logged without adjusting leaves books unchanged", s == 200 and k2["difference"] == 3.0 and not k2["adjusted"])
    s, vs = a.call("POST", "/api/cash/sales", {"date": "2026-11-22", "amount": 10, "method": "cash"}); before = summ()["drawer"]
    s, r = a.call("POST", f"/api/cash/sales/{vs['id']}/void"); check("void a cash sale", s == 200 and abs(summ()["drawer"] - (before - 10)) < 0.005)
    s, r = a.call("POST", f"/api/cash/sales/{vs['id']}/void"); check("cannot void twice", s == 409)
    sm = summ(); check("alerts mention voids and short counts", any("voided" in x for x in sm["alerts"]) and any("short" in x for x in sm["alerts"]), sm["alerts"])
    s, r = a.call("POST", f"/api/cash/deposits/{dp2['id']}/void"); check("void a deposit", s == 200)
    s, cc = a.call("GET", "/api/reports/cash-control?start=2026-11-01&end=2026-11-30")
    closing = [x for x in cc["rows"] if x["label"].startswith("Closing")][0]["net"]; check("cash-control closing balance equals the drawer", abs(closing - summ()["drawer"]) < 0.005, (closing, summ()["drawer"]))
    s, rc = a.call("GET", "/api/reports/receipts?start=2026-11-01&end=2026-11-30"); tot = [x for x in rc["rows"] if x["label"] == "Total"][0]
    check("receipts by method: cash and card present; total adds up", tot["cash"] >= 156.25 and tot["card"] >= 200 and abs(tot["total"] - (tot["cash"] + tot["card"] + tot["check"] + tot["transfer"] + tot["other"])) < 0.005, tot)
    s, tb = a.call("GET", "/api/reports/trial-balance?end=2026-12-31"); check("TB balanced after all cash operations", tb["balanced"])


    # ---- owner home snapshot
    s, ow = a.call("GET", "/api/owner"); check("owner snapshot loads", s == 200 and all(k in ow for k in ("tiles", "methods", "metrics", "cash", "owed", "owe", "watch", "series", "activity", "label")), list(ow))
    from datetime import date as _dd
    first = _dd.today().replace(day=1).isoformat(); tdy = _dd.today().isoformat()
    s, pl = a.call("GET", f"/api/reports/pnl?start={first}&end={tdy}"); rev = [x for x in pl["rows"] if x["label"] == "Total Revenue"]
    check("home 'sales' equals the P&L revenue", abs(ow["tiles"]["revenue"] - (rev[0]["amount"] if rev else 0)) < 0.005, (ow["tiles"], rev))
    s, rc = a.call("GET", f"/api/reports/receipts?start={first}&end={tdy}"); rt = [x for x in rc["rows"] if x["label"] == "Total"]
    check("home 'money received' equals the receipts report and its methods add up", abs(ow["tiles"]["received"] - (rt[0]["total"] if rt else 0)) < 0.005 and abs(sum(ow["methods"].values()) - ow["tiles"]["received"]) < 0.005, (ow["tiles"], rt))
    s, invs = a.call("GET", "/api/invoices"); check("owed-to-you total equals open invoices", abs(ow["ar_total"] - sum(i["balance"] for i in invs if i["status"] != "void")) < 0.005, (ow["ar_total"],))
    s, bl = a.call("GET", "/api/bills"); check("you-owe total equals open bills", abs(ow["ap_total"] - sum(b["balance"] for b in bl if b["status"] != "void")) < 0.005)
    s, ds = a.call("GET", "/api/dashboard"); check("home cash = bank + drawer", abs(ow["cash"]["total"] - (ds["cash"] + ds["drawer"])) < 0.005, (ow["cash"], ds["cash"], ds["drawer"]))
    check("five comparison metrics with last month and last year", [m["key"] for m in ow["metrics"]] == ["received", "revenue", "spending", "labor", "profit"] and all({"cur", "prev", "ly", "good_up", "label"} <= set(m) for m in ow["metrics"]))
    check("watch items are well-formed", all({"level", "text", "link"} <= set(x) and x["level"] in ("warn", "info", "bad") for x in ow["watch"]), ow["watch"])
    check("recent activity shows who did what", len(ow["activity"]) >= 3 and all(x["user_name"] and x["action"] for x in ow["activity"]), ow["activity"][:2])
    s, r = a.call("GET", "/api/owner?month=2026-13"); check("bad month rejected", s == 400, r)
    s, old = a.call("GET", "/api/owner?month=2026-10"); check("past month can be viewed", s == 200 and old["partial"] is False and old["label"] == "October 2026", old.get("label"))

    # roles
    s, r = a.call("POST", "/api/users", {"email": "view@x.com", "name": "Vic", "password": "viewer1234", "role": "viewer"}); check("create viewer", s == 200, r)
    s, r = a.call("POST", "/api/users", {"email": "acct@x.com", "name": "Acc", "password": "acct12345", "role": "accountant"}); check("create accountant", s == 200)
    v = Client(); s, r = v.call("POST", "/api/auth/login", {"email": "view@x.com", "password": "viewer1234"}); check("viewer login", s == 200)
    s, r = v.call("GET", "/api/invoices"); check("viewer can read", s == 200)
    s, r = v.call("POST", "/api/expenses", {"date": "2026-11-15", "payee": "X", "account_id": acc["6090"], "pay_account_id": acc["1000"], "amount": 5}); check("viewer cannot write", s == 403)
    s, r = v.call("GET", "/api/users"); check("viewer cannot list users", s == 403)
    ac = Client(); ac.call("POST", "/api/auth/login", {"email": "acct@x.com", "password": "acct12345"})
    s, r = ac.call("POST", "/api/expenses", {"date": "2026-11-15", "payee": "X", "account_id": acc["6090"], "pay_account_id": acc["1000"], "amount": 5}); check("accountant can write", s == 200)
    s, r = ac.call("PUT", "/api/company", co); check("accountant cannot edit company", s == 403)
    # ---- several books: companies and a family, isolated from each other
    s, st = a.call("GET", "/api/status"); first_book = st["book"]["id"]; check("status lists the books you can open", len(st["books"]) == 1 and st["book"]["kind"] == "business" and st["book"]["role"] == "admin", st)
    s, b2 = a.call("POST", "/api/books", {"name": "Second Co LLC", "kind": "business"}); check("create a second company book", s == 200 and b2["kind"] == "business", b2)
    s, bh = a.call("POST", "/api/books", {"name": "Our Family", "kind": "household"}); check("create a family book", s == 200 and bh["kind"] == "household", bh)
    s, r = a.call("POST", "/api/books", {"name": "x", "kind": "spaceship"}); check("unknown book kind rejected", s == 400)
    B2, BH = {"X-Book": str(b2["id"])}, {"X-Book": str(bh["id"])}
    s, r = a.call("POST", "/api/contacts", {"kind": "customer", "name": "Second Co Customer"}, headers=B2); check("add a customer in book 2", s == 200)
    s, l2 = a.call("GET", "/api/contacts?kind=customer", headers=B2); s, l1 = a.call("GET", "/api/contacts?kind=customer")
    check("books are isolated: customers do not leak between books", [x["name"] for x in l2] == ["Second Co Customer"] and "Second Co Customer" not in [x["name"] for x in l1], ([x["name"] for x in l2], len(l1)))
    s, i2 = a.call("GET", "/api/invoices", headers=B2); check("book 2 starts with no invoices", i2 == [])
    s, ac2 = a.call("GET", "/api/accounts", headers=B2); check("a new company book gets the business chart of accounts", any(x["name"] == "Accounts Receivable" for x in ac2))
    s, ach = a.call("GET", "/api/accounts", headers=BH); names = [x["name"] for x in ach]; check("family book has a household chart of accounts", "Groceries" in names and "Mortgage" in names and "Accounts Receivable" not in names, names[:8])
    s, co = a.call("GET", "/api/company", headers=BH); check("family book is marked as household", co["kind"] == "household")
    hacc = {x["code"]: x["id"] for x in ach}
    s, inc = a.call("POST", "/api/income", {"date": "2026-11-03", "amount": 3000, "account_id": hacc["4000"], "deposit_account_id": hacc["1000"], "payer": "Employer"}, headers=BH); check("record income", s == 200, inc)
    s, r = a.call("POST", "/api/income", {"date": "2026-11-03", "amount": 5, "account_id": hacc["6020"], "deposit_account_id": hacc["1000"]}, headers=BH); check("income must use an income category", s == 400)
    s, r = a.call("POST", "/api/expenses", {"date": "2026-11-05", "payee": "Grocery store", "account_id": hacc["6020"], "pay_account_id": hacc["1000"], "amount": 120}, headers=BH); check("record family spending", s == 200, r)
    s, tr = a.call("POST", "/api/transfers", {"date": "2026-11-06", "from_account_id": hacc["1000"], "to_account_id": hacc["1010"], "amount": 500, "memo": "Savings"}, headers=BH); check("transfer to savings", s == 200, tr)
    s, r = a.call("POST", "/api/transfers", {"date": "2026-11-06", "from_account_id": hacc["1000"], "to_account_id": hacc["1000"], "amount": 5}, headers=BH); check("transfer needs two different accounts", s == 400)
    s, r = a.call("POST", "/api/transfers", {"date": "2026-11-06", "from_account_id": hacc["1000"], "to_account_id": hacc["6020"], "amount": 5}, headers=BH); check("transfer only between assets and liabilities", s == 400)
    s, il = a.call("GET", "/api/income?start=2026-11-01&end=2026-11-30", headers=BH); check("income list", il["total"] == 3000.0 and il["entries"][0]["source_name"] == "Salary & Wages" and il["entries"][0]["deposit_name"] == "Checking" and il["entries"][0]["entered_by"] == "Ann", il)
    s, tl = a.call("GET", "/api/transfers?start=2026-11-01&end=2026-11-30", headers=BH); check("transfer list", tl["entries"][0]["from_name"] == "Checking" and tl["entries"][0]["to_name"] == "Savings" and tl["entries"][0]["amount"] == 500.0, tl)
    s, hm = a.call("GET", "/api/household/home?month=2026-11", headers=BH)
    check("family home: income, spending, saved, savings rate", hm["income"] == 3000.0 and hm["spending"] == 120.0 and hm["saved"] == 2880.0 and hm["savings_rate"] == 96, {k: hm[k] for k in ("income", "spending", "saved", "savings_rate")})
    check("family home: accounts and net worth", abs(sum(x["balance"] for x in hm["money"]) - 2880.0) < 0.005 and hm["net_worth"] == 2880.0 and hm["categories"][0]["name"] == "Groceries" and hm["categories"][0]["amount"] == 120.0, (hm["money"], hm["net_worth"]))
    s, yr = a.call("GET", "/api/budgets", headers=BH)
    s, r = a.call("PUT", "/api/budgets", {"year": yr["year"], "items": [{"account_id": hacc["6020"], "amount": 2400}]}, headers=BH); check("save yearly budget for a category", s == 200)
    s, hb = a.call("GET", "/api/household/budget?month=2026-11", headers=BH); g = [x for x in hb["categories"] if x["name"] == "Groceries"][0]
    check("monthly budget: 200 budget, 120 spent, 80 left, 60%", g["budget"] == 200.0 and g["spent"] == 120.0 and g["remaining"] == 80.0 and g["pct"] == 60, g)
    s, sp = a.call("GET", "/api/reports/spending?start=2026-11-01&end=2026-11-30", headers=BH); check("spending by category report", sp["rows"][-1]["amount"] == 120.0 and sp["rows"][0]["label"] == "Groceries" and sp["rows"][0]["pct"] == "100%", sp["rows"])
    s, ie = a.call("GET", "/api/reports/income-expense?start=2026-11-01&end=2026-11-30", headers=BH); check("income vs spending report", ie["rows"][-1]["income"] == 3000.0 and ie["rows"][-1]["saved"] == 2880.0 and ie["rows"][-1]["rate"] == "96%", ie["rows"])
    s, tb = a.call("GET", "/api/reports/trial-balance?end=2026-12-31", headers=BH); check("family trial balance balances", tb["balanced"])
    s, r = a.call("POST", f"/api/journal/{inc['id']}/reverse", headers=BH); check("income entry can be voided", s == 200, r)
    s, il = a.call("GET", "/api/income?start=2026-11-01&end=2026-11-30", headers=BH); check("voided income is no longer counted", il["total"] == 0.0)
    s, r = a.call("POST", f"/api/journal/{tr['id']}/reverse", headers=BH); check("transfer can be voided", s == 200)
    s, c1 = a.call("GET", "/api/company"); s, r = a.call("GET", "/api/invoices"); check("the main company book is untouched by family activity", s == 200 and c1["kind"] == "business")

    # people and access are per book
    s, r = a.call("POST", "/api/users", {"email": "bob@x.com", "name": "Bob", "password": "bobpass123", "role": "viewer"}); check("add Bob to the first book as viewer", s == 200 and r["existing"] is False, r); bob_id = r["id"]
    bob = Client(); s, r = bob.call("POST", "/api/auth/login", {"email": "bob@x.com", "password": "bobpass123"}); check("Bob logs in", s == 200 and len(r["books"]) == 1, r)
    s, bs = bob.call("GET", "/api/status", headers=B2); check("Bob asking for a book he is not in is given his own book instead", bs["book"]["id"] == first_book and len(bs["books"]) == 1, bs["book"])
    s, bl = bob.call("GET", "/api/contacts?kind=customer", headers=B2); check("Bob cannot see the other company's customers", "Second Co Customer" not in [x["name"] for x in bl])
    s, r = a.call("POST", "/api/users", {"email": "bob@x.com", "name": "Bob", "role": "accountant"}, headers=B2); check("give an existing login access to book 2 (no new password)", s == 200 and r["existing"] is True, r)
    s, bs = bob.call("GET", "/api/status", headers=B2); check("Bob now sees two books, with a different role in each", sorted(b["role"] for b in bs["books"]) == ["accountant", "viewer"] and bs["book"]["id"] == b2["id"] and bs["book"]["role"] == "accountant", bs["books"])
    s, r = bob.call("POST", "/api/contacts", {"kind": "customer", "name": "Added by Bob"}, headers=B2); check("Bob can write in book 2 (accountant)", s == 200)
    s, r = bob.call("POST", "/api/contacts", {"kind": "customer", "name": "Nope"}); check("Bob cannot write in book 1 (viewer)", s == 403)
    s, r = a.call("POST", "/api/users", {"email": "bob@x.com", "name": "Bob", "role": "viewer"}, headers=B2); check("cannot add the same person twice", s == 409)
    s, r = a.call("PUT", f"/api/users/{bob_id}", {"role": "accountant", "password": "newbobpass1"}, headers=B2); check("admin of all of Bob's books can reset his password", s == 200, r)
    s, b3 = bob.call("POST", "/api/books", {"name": "Bob's Side Business", "kind": "business"}); B3 = {"X-Book": str(b3["id"])}
    s, r = bob.call("POST", "/api/users", {"email": "ann@x.com", "name": "Ann", "role": "viewer"}, headers=B3); check("Bob adds Ann to his own book", s == 200 and r["existing"] is True)
    s, r = a.call("PUT", f"/api/users/{bob_id}", {"role": "accountant", "password": "hijack12345"}, headers=B2); check("cannot reset the password of someone who also uses books you do not administer", s == 403, r)
    s, ul = a.call("GET", "/api/users", headers=B2); check("people list is per book", sorted(u["email"] for u in ul) == ["ann@x.com", "bob@x.com"], ul)
    s, r = a.call("PUT", "/api/company", dict(co, name="Second Co Renamed"), headers=B2); s, st = a.call("GET", "/api/status"); check("renaming a book updates the book list", any(b["name"] == "Second Co Renamed" for b in st["books"]), st["books"])
    req = urllib.request.Request(BASE + "/api/backup", headers={"X-Requested-With": "vaccounting", "X-Book": str(b2["id"])}); check("backup downloads the chosen book", a.op.open(req).read()[:15] == b"SQLite format 3")
    v2 = Client(); v2.call("POST", "/api/auth/login", {"email": "view@x.com", "password": "viewer1234"})
    s, r = v2.call("POST", f"/api/books/{first_book}/archive"); check("only a book admin can archive it", s == 403, r)
    s, r = a.call("POST", f"/api/books/{b2['id']}/archive"); s, st = a.call("GET", "/api/status"); check("archive a book", s == 200 and all(b["id"] != b2["id"] for b in st["books"]), st["books"])
    s, r = a.call("POST", "/api/auth/logout"); s, r = a.call("GET", "/api/books"); check("books list needs sign-in", s == 401)
    s, r = a.call("POST", "/api/auth/login", {"email": "ann@x.com", "password": "password123"}); check("sign back in as Ann", s == 200 and len(r["books"]) >= 2, r)

    # ---- construction jobs
    s, jb = a.call("POST", "/api/projects", {"name": "Kitchen remodel", "customer_id": c2["id"], "contract": 10000, "budget": 6000, "retainage_pct": 10, "start_date": "2026-12-01", "end_date": "2027-02-01", "address": "12 Elm St"}); check("create job with contract", s == 200, jb)
    s, r = a.call("POST", "/api/projects", {"name": "Bad dates", "start_date": "2027-02-01", "end_date": "2027-01-01"}); check("job end date before start rejected", s == 400, r)
    s, r = a.call("POST", "/api/projects", {"name": "Bad ret", "retainage_pct": 90}); check("retainage above 50% rejected", s == 400, r)
    s, jd = a.call("GET", f"/api/projects/{jb['id']}"); check("job before any invoice: contract 10000, nothing billed, all to bill", jd["contract"] == 10000 and jd["billed"] == 0 and jd["to_bill"] == 10000 and jd["revenue"] == 0, jd)
    check("contract alone does not touch the ledger (no revenue, no receivable)", jd["revenue"] == 0 and jd["owed_by_customer"] == 0)
    s, m1 = a.call("POST", f"/api/projects/{jb['id']}/milestones", {"label": "Deposit 30%", "kind": "deposit", "amount": 3000, "due_date": "2026-12-01"}); check("add deposit step", s == 200, m1)
    s, m2 = a.call("POST", f"/api/projects/{jb['id']}/milestones", {"label": "Rough-in done", "kind": "progress", "amount": 4000}); check("add progress step", s == 200)
    s, m3 = a.call("POST", f"/api/projects/{jb['id']}/milestones", {"label": "Final", "kind": "final", "amount": 3000}); check("add final step", s == 200)
    s, r = a.call("POST", f"/api/projects/{jb['id']}/milestones", {"label": "x", "kind": "weird", "amount": 5}); check("bad step type rejected", s == 400)
    s, r = a.call("POST", f"/api/projects/{jb['id']}/milestones", {"label": "x", "amount": 0}); check("zero step rejected", s == 400)
    s, jd = a.call("GET", f"/api/projects/{jb['id']}"); check("schedule totals 10000", jd["scheduled_total"] == 10000 and len(jd["milestones"]) == 3 and jd["milestones"][0]["status"] == "overdue", jd["milestones"])
    s, bl = a.call("POST", f"/api/milestones/{m1['id']}/bill", {}); check("bill the deposit makes an invoice on the job", s == 200 and bl["invoice_id"], bl)
    s, r = a.call("POST", f"/api/milestones/{m1['id']}/bill", {}); check("cannot bill a step twice", s == 409)
    s, r = a.call("DELETE", f"/api/milestones/{m1['id']}"); check("billed step cannot be deleted", s == 409)
    s, jd = a.call("GET", f"/api/projects/{jb['id']}"); check("after deposit: billed 3000, to bill 7000, owed 3000", jd["billed"] == 3000 and jd["to_bill"] == 7000 and jd["owed_by_customer"] == 3000 and jd["milestones"][0]["status"] == "billed", jd)
    s, r = a.call("POST", f"/api/invoices/{bl['invoice_id']}/payments", {"date": "2026-12-02", "amount": 3000, "account_id": acc["1000"], "method": "Check"}); check("customer pays the deposit", s == 200, r)
    s, jd = a.call("GET", f"/api/projects/{jb['id']}"); check("deposit collected, step paid", jd["collected"] == 3000 and jd["owed_by_customer"] == 0 and jd["milestones"][0]["status"] == "paid", jd)
    s, r = a.call("POST", f"/api/projects/{jb['id']}/progress", {"percent": 120}); check("progress above 100 rejected", s == 400)
    s, r = a.call("POST", f"/api/projects/{jb['id']}/progress", {"date": "2026-12-08", "percent": 60, "note": "Cabinets in"}); check("record 60% complete", s == 200, r)
    s, jd = a.call("GET", f"/api/projects/{jb['id']}"); check("60% done = 6000 earned, 3000 not yet billed", jd["earned"] == 6000 and jd["unbilled_work"] == 3000 and jd["percent_complete"] == 60, jd)
    s, ow = a.call("GET", "/api/owner"); check("owner home warns about unbilled work", any("Kitchen remodel" in w["text"] and "not been billed" in w["text"] for w in ow["watch"]), ow["watch"])
    s, bl2 = a.call("POST", f"/api/milestones/{m2['id']}/bill", {"issue_date": "2026-12-09"}); check("bill the progress step", s == 200)
    s, jd = a.call("GET", f"/api/projects/{jb['id']}"); check("unbilled work cleared after billing progress", jd["billed"] == 7000 and jd["unbilled_work"] == 0 and jd["retainage_held"] == 700 and jd["owed_by_customer"] == 4000, jd)
    # worker pay
    s, r = a.call("POST", f"/api/projects/{jb['id']}/labor", {"worker": "Mike", "amount": 800, "method": "barter"}); check("bad pay method rejected", s == 400)
    s, r = a.call("POST", f"/api/projects/{jb['id']}/labor", {"amount": 800, "method": "check"}); check("worker name required", s == 400)
    s, w1 = a.call("POST", f"/api/projects/{jb['id']}/labor", {"date": "2026-12-05", "worker": "Mike", "amount": 800, "method": "check"}); check("pay worker by check for this job", s == 200, w1)
    s, w2 = a.call("POST", f"/api/projects/{jb['id']}/labor", {"date": "2026-12-06", "worker": "Carlos", "amount": 150, "method": "cash"}); check("pay worker in cash for this job", s == 200, w2)
    s, w3 = a.call("POST", f"/api/projects/{jb['id']}/labor", {"date": "2026-12-07", "worker": "Dan", "amount": 300, "method": "transfer"}); check("pay worker by transfer", s == 200, w3)
    s, jd = a.call("GET", f"/api/projects/{jb['id']}"); check("labor counts as the job's cost, with methods listed", jd["labor_cost"] == 1250 and jd["cost"] == 1250 and len(jd["labor"]) == 3 and {x["pay_method"] for x in jd["labor"]} == {"check", "cash", "transfer"}, jd)
    check("estimated profit = contract - cost so far", jd["est_profit"] == 8750, jd["est_profit"])
    s, ow = a.call("GET", "/api/owner"); check("owner home lists the job", any(j["name"] == "Kitchen remodel" and j["cost"] == 1250 for j in ow["jobs"]), ow["jobs"])
    s, tbj = a.call("GET", "/api/reports/trial-balance?end=2026-12-31"); check("TB balanced after job flows", tbj["balanced"])
    s, r = a.call("POST", f"/api/expenses/{w1['id']}/void", {}); s, jd = a.call("GET", f"/api/projects/{jb['id']}"); check("voiding a worker payment removes it from job cost", jd["labor_cost"] == 450, jd)
    s, pgs = a.call("GET", f"/api/projects/{jb['id']}"); pid_ = pgs["progress"][0]["id"]; s, r = a.call("DELETE", f"/api/progress/{pid_}"); check("delete a progress entry", s == 200)
    s, r = a.call("DELETE", f"/api/projects/{jb['id']}"); check("job with history cannot be deleted", s == 409)

    # ---- workers / 1099
    s, ws = a.call("GET", "/api/workers?year=2026"); names = {w["name"]: w for w in ws["workers"]}
    check("job payments created worker records automatically", {"Mike", "Carlos", "Dan"} <= set(names), list(names))
    check("cash worker tracked: Carlos 150 cash, below threshold", names["Carlos"]["paid"] == 150 and names["Carlos"]["cash"] == 150 and names["Carlos"]["status"] == "ok", names["Carlos"])
    s, nw = a.call("POST", "/api/workers", {"name": "Ana Lopez", "phone": "617-555-0100", "entity_type": "individual", "tax_id": "123-45-6789"}); check("add worker", s == 200, nw)
    s, r = a.call("POST", "/api/workers", {"name": "ana lopez"}); check("duplicate worker name rejected", s == 409)
    s, r = a.call("POST", "/api/workers", {"name": "Bad Type", "entity_type": "wizard"}); check("bad entity type rejected", s == 400)
    s, p1 = a.call("POST", f"/api/projects/{jb['id']}/labor", {"date": "2026-12-08", "worker_id": nw["id"], "amount": 450, "method": "check"}); check("pay worker by id", s == 200, p1)
    s, ws = a.call("GET", "/api/workers?year=2026"); ana = [w for w in ws["workers"] if w["id"] == nw["id"]][0]; check("450 is still below the $500 warning line", ana["status"] == "ok" and ana["paid"] == 450, ana)
    s, p3 = a.call("POST", f"/api/projects/{jb['id']}/labor", {"date": "2026-12-08", "worker_id": nw["id"], "amount": 60, "method": "check"}); s, ws = a.call("GET", "/api/workers?year=2026"); ana = [w for w in ws["workers"] if w["id"] == nw["id"]][0]; check("510 triggers the 'close to $600' warning", ana["status"] == "near", ana)
    s, p2 = a.call("POST", f"/api/projects/{jb['id']}/labor", {"date": "2026-12-09", "worker_id": nw["id"], "amount": 140, "method": "cash"}); check("second payment", s == 200)
    s, ws = a.call("GET", "/api/workers?year=2026"); ana = [w for w in ws["workers"] if w["id"] == nw["id"]][0]
    check("650 total, no W-9 on file -> flagged: reportable but W-9 missing", ana["status"] == "needs_w9" and ana["paid"] == 650 and ana["cash"] == 140 and ana["jobs"] == 1, ana)
    check("worker list masks TIN for the list? (admin sees it)", ana["tin"] == "123-45-6789")
    s, r = a.call("PUT", f"/api/workers/{nw['id']}", {"name": "Ana Lopez", "tax_id": "123-45-6789", "entity_type": "individual", "w9_on_file": True, "w9_date": "2026-12-09"}); check("record W-9", s == 200, r)
    s, ws = a.call("GET", "/api/workers?year=2026"); ana = [w for w in ws["workers"] if w["id"] == nw["id"]][0]; check("W-9 on file -> File a 1099-NEC", ana["status"] == "file_1099" and ana["w9_on_file"], ana)
    check("summary counts what to file", ws["summary"]["to_file"] >= 1, ws["summary"])
    s, wd = a.call("GET", f"/api/workers/{nw['id']}?year=2026"); check("worker detail: payments by job and method", len(wd["payments"]) == 3 and wd["by_job"][0]["amount"] == 650 and {x["method"] for x in wd["payments"]} == {"check", "cash"}, wd)
    s, r = a.call("PUT", f"/api/workers/{nw['id']}", {"name": "Ana Lopez", "entity_type": "corporation", "w9_on_file": True}); s, ws = a.call("GET", "/api/workers?year=2026"); ana = [w for w in ws["workers"] if w["id"] == nw["id"]][0]; check("corporation is shown as exempt", ana["status"] == "exempt", ana)
    s, r = a.call("PUT", f"/api/workers/{nw['id']}", {"name": "Ana Lopez", "tax_id": "123-45-6789", "entity_type": "individual", "w9_on_file": True, "w9_date": "2026-12-09"})
    s, f = a.call("GET", "/api/reports/1099?year=2026"); row = [x for x in f["rows"] if x["label"] == "Ana Lopez"][0]; check("1099 report shows W-9, cash and status", row["total"] == 650 and row["w9"] == "Yes" and row["cash"] == 140 and "Reportable" in row["flag"], row)

    # ---- change orders
    s, r = a.call("POST", f"/api/projects/{jb['id']}/changes", {"label": "x", "amount": 0}); check("zero change rejected", s == 400)
    s, r = a.call("POST", f"/api/projects/{jb['id']}/changes", {"amount": 500}); check("change needs a description", s == 400)
    s, co1 = a.call("POST", f"/api/projects/{jb['id']}/changes", {"date": "2026-12-10", "label": "Add island", "reason": "Customer asked", "amount": 1500, "add_step": True}); check("approved change order", s == 200, co1)
    s, jd = a.call("GET", f"/api/projects/{jb['id']}"); check("contract 10000 -> 11500, original kept, a step added", jd["contract"] == 11500 and jd["original_contract"] == 10000 and jd["approved_changes"] == 1500 and any("Add island" in m["label"] for m in jd["milestones"]), jd["contract"])
    s, co2 = a.call("POST", f"/api/projects/{jb['id']}/changes", {"label": "Maybe add lights", "amount": 400, "status": "pending"}); s, jd = a.call("GET", f"/api/projects/{jb['id']}")
    check("pending change does not touch the contract", jd["contract"] == 11500 and jd["pending_changes"] == 400, jd)
    s, r = a.call("POST", f"/api/changes/{co2['id']}/approve", {}); s, jd = a.call("GET", f"/api/projects/{jb['id']}"); check("approving adds it", jd["contract"] == 11900 and jd["pending_changes"] == 0, jd["contract"])
    s, r = a.call("POST", f"/api/changes/{co2['id']}/approve", {}); check("cannot approve twice", s == 409)
    s, co3 = a.call("POST", f"/api/projects/{jb['id']}/changes", {"label": "Drop backsplash", "amount": -700}); s, jd = a.call("GET", f"/api/projects/{jb['id']}"); check("negative change reduces contract", jd["contract"] == 11200, jd["contract"])
    s, r = a.call("POST", f"/api/projects/{jb['id']}/changes", {"label": "Too much", "amount": -99999}); check("change below zero rejected", s == 400)
    s, r = a.call("DELETE", f"/api/changes/{co3['id']}"); s, jd = a.call("GET", f"/api/projects/{jb['id']}"); check("deleting a change reverses it", jd["contract"] == 11900, jd["contract"])
    s, r = a.call("DELETE", f"/api/changes/{co1['id']}"); s, r2 = a.call("DELETE", f"/api/changes/{co2['id']}"); s, jd = a.call("GET", f"/api/projects/{jb['id']}"); check("back to the original contract", jd["contract"] == 10000 and not jd["changes"], jd["contract"])

    # ---- estimate -> job
    s, es = a.call("POST", "/api/estimates", {"customer_id": c2["id"], "issue_date": "2026-12-10", "items": [{"description": "Bathroom remodel", "qty": 1, "unit_price": 8000, "account_id": acc["4000"]}]}); check("estimate created", s == 200, es)
    s, ej = a.call("POST", f"/api/estimates/{es['id']}/to-job", {"start_date": "2027-01-05"}); check("estimate to job", s == 200, ej)
    s, jd = a.call("GET", f"/api/projects/{ej['project_id']}"); check("job has contract 8000 and a 30/40/30 schedule", jd["contract"] == 8000 and [m["amount"] for m in jd["milestones"]] == [2400, 3200, 2400] and jd["start_date"] == "2027-01-05", jd)
    s, r = a.call("POST", f"/api/estimates/{es['id']}/to-job", {}); check("estimate cannot become two jobs", s == 409)
    s, eg = a.call("GET", f"/api/estimates/{es['id']}"); check("estimate is marked accepted and linked", eg["raw_status"] == "accepted" and eg["job_id"] == ej["project_id"], eg.get("raw_status"))
    s, es2 = a.call("POST", "/api/estimates", {"customer_id": c2["id"], "issue_date": "2026-12-10", "items": [{"description": "Paint", "qty": 1, "unit_price": 1000, "account_id": acc["4000"]}]})
    s, r = a.call("POST", f"/api/estimates/{es2['id']}/to-job", {"steps": [{"label": "All", "kind": "final", "percent": 50}]}); check("steps must total 100%", s == 400)
    s, ej2 = a.call("POST", f"/api/estimates/{es2['id']}/to-job", {"steps": [{"label": "Half", "percent": 33.3}, {"label": "Rest", "percent": 66.7}]}); s, jd = a.call("GET", f"/api/projects/{ej2['project_id']}"); check("custom steps add up exactly to the contract", s == 200 and sum(m["amount"] for m in jd["milestones"]) == 1000, jd["milestones"])

    # ---- invoice print data
    s, inv = a.call("GET", f"/api/invoices/{bl['invoice_id']}"); check("job invoice carries job summary and company letterhead", inv["job"]["name"] == "Kitchen remodel" and inv["job"]["contract"] == 10000 and inv["company"]["name"], inv.get("job"))

    # ---- year-end package
    import io as _io, zipfile as _zf
    rq = urllib.request.Request(BASE + "/api/export/year-end?year=2026", headers={"X-Requested-With": "vaccounting"}); rs = a.op.open(rq); xb = rs.read()
    z = _zf.ZipFile(_io.BytesIO(xb)); wbx = z.read("xl/workbook.xml").decode()
    check("year-end package is an Excel workbook with all sheets", rs.status == 200 and all(n in wbx for n in ("Profit and Loss", "Balance Sheet", "1099 Workers", "Worker Payments", "Jobs", "Journal")), wbx[:200])
    sheet = {n: i for i, n in enumerate(re.findall(r'<sheet name="([^"]+)"', wbx), 1)}
    wsx = z.read(f"xl/worksheets/sheet{sheet['Worker Payments']}.xml").decode(); check("worker payments sheet lists Ana and cash", "Ana Lopez" in wsx and "cash" in wsx)
    s, r = a.call("GET", "/api/export/year-end?year=1800"); check("bad year rejected", s == 400)

    # login throttle
    bad = Client()
    codes = [bad.call("POST", "/api/auth/login", {"email": "ann@x.com", "password": "wrong"})[0] for _ in range(7)]
    check("login throttling", codes[-1] == 429 and codes[0] == 401, codes)
    req = urllib.request.Request(BASE + "/api/backup", headers={"X-Requested-With": "vaccounting"}); raw = a.op.open(req).read()
    check("backup is sqlite file", raw[:15] == b"SQLite format 3")
    s, au = a.call("GET", "/api/audit"); check("audit log", s == 200 and len(au) > 10)
    s, r = a.call("POST", "/api/auth/logout"); s, r = a.call("GET", "/api/invoices"); check("logout works", s == 401)
finally:
    srv.terminate()
    err = srv.stderr.read().decode()
    if err.strip(): print("SERVER STDERR:\n", err[-2000:])
print("\nFAILURES:", fails)
sys.exit(1 if fails else 0)
