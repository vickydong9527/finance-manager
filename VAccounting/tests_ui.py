"""Browser smoke test (Playwright). Run: python3 tests_ui.py"""
import os, subprocess, sys, tempfile, time
from playwright.sync_api import sync_playwright

PORT = 8771
tmp = tempfile.mkdtemp()
env = dict(os.environ, VACCOUNTING_DB=os.path.join(tmp, "ui.db"))
srv = subprocess.Popen([sys.executable, "server.py", "--demo", "--port", str(PORT)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
time.sleep(2.5)
URL = f"http://127.0.0.1:{PORT}"
errors, fails = [], 0
os.makedirs("shots", exist_ok=True)

def check(name, cond):
    global fails
    print(("PASS " if cond else "FAIL ") + name)
    fails += 0 if cond else 1

try:
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1360, "height": 900})
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(URL)
        pg.wait_for_selector("form[data-form=login]")
        pg.screenshot(path="shots/00-login.png")
        pg.fill("input[name=email]", "demo@vaccounting.local"); pg.fill("input[name=password]", "wrong-pass")
        pg.click("form[data-form=login] button"); pg.wait_for_selector(".toast.err"); check("bad login shows error toast", True)
        pg.fill("input[name=password]", "demo12345"); pg.click("form[data-form=login] button")
        pg.wait_for_selector(".owner-tiles"); check("dashboard renders after login", True)
        check("accountant menu is folded by default", pg.eval_on_selector("details.nav-group", "d => d.open") is False)
        pg.wait_for_timeout(300); pg.screenshot(path="shots/01-dashboard.png", full_page=True)
        for r, sel in [("invoices", "table"), ("customers", "table"), ("bills", "table"), ("expenses", "table"), ("vendors", "table"), ("accounts", ".panel table"),
                       ("journal", ".panel"), ("reports/pnl", "tr.k-grand"), ("reports/balance-sheet", "tr.k-grand"), ("reports/trial-balance", "tr.k-grand"),
                       ("reports/cash-flow", "tr.k-grand"), ("reports/ar-aging", "tr.k-grand"), ("reports/ap-aging", "tr.k-grand"), ("reports/sales-tax", "tr.k-grand"),
                       ("reports/1099", "table"), ("settings", "form[data-form=company]"), ("settings?tab=users", "table"), ("settings?tab=audit", "table"), ("settings?tab=data", ".panel")]:
            pg.goto(f"{URL}/#/{r}"); pg.wait_for_selector(sel, timeout=5000); check(f"page /{r}", True)
            if r in ("invoices", "reports/pnl", "accounts", "journal", "bills"): pg.screenshot(path=f"shots/{r.replace('/', '-')}.png", full_page=True)
        # invoice detail + payment modal
        pg.goto(f"{URL}/#/invoices?status=unpaid"); pg.wait_for_selector("table tbody tr"); pg.click("table tbody tr"); pg.wait_for_selector(".doc"); check("invoice detail", True)
        pg.screenshot(path="shots/invoice-detail.png", full_page=True)
        pg.click("[data-act=pay-doc]"); pg.wait_for_selector(".overlay form"); pg.screenshot(path="shots/pay-modal.png")
        pg.click(".overlay button[type=submit]"); pg.wait_for_selector(".toast"); pg.wait_for_timeout(600)
        check("payment recorded -> status paid", pg.locator(".badge.paid").count() > 0)
        # new invoice flow
        pg.goto(f"{URL}/#/invoices/new"); pg.wait_for_selector("#doc-form")
        pg.select_option("select[name=customer_id]", index=1)
        pg.fill("#lines input[name=description]", "UI test service"); pg.fill("#lines input[name=unit_price]", "100"); pg.fill("#lines input[name=qty]", "3")
        pg.wait_for_timeout(200); total = pg.inner_text("#t-total"); check(f"live total computed ({total})", total.startswith("$3"))
        pg.screenshot(path="shots/invoice-form.png", full_page=True)
        pg.click("#doc-form button.primary"); pg.wait_for_selector(".doc"); check("invoice created and shown", "UI test service" in pg.inner_text(".doc"))
        # new bill flow
        pg.goto(f"{URL}/#/bills/new"); pg.wait_for_selector("#doc-form"); pg.select_option("select[name=vendor_id]", index=1)
        pg.fill("#lines input[name=description]", "UI bill"); pg.select_option("#lines select[name=account_id]", index=3); pg.fill("#lines input[name=amount]", "42.50")
        pg.click("#doc-form button.primary"); pg.wait_for_selector(".doc"); check("bill created", "42.50" in pg.inner_text(".doc"))
        # expense modal via dashboard link
        pg.goto(f"{URL}/#/expenses?new=1"); pg.wait_for_selector(".overlay form")
        pg.fill(".overlay input[name=amount]", "19.99"); pg.fill(".overlay input[name=payee]", "UI Cafe"); pg.select_option(".overlay select[name=account_id]", index=2)
        pg.click(".overlay button[type=submit]"); pg.wait_for_selector("text=UI Cafe"); check("expense added", True)
        # journal entry modal
        pg.goto(f"{URL}/#/journal"); pg.click("[data-act=new-je]"); pg.wait_for_selector(".overlay form")
        sels = pg.locator(".overlay select[name=account_id]"); sels.nth(0).select_option(index=1); sels.nth(1).select_option(index=5)
        pg.locator(".overlay input[name=debit]").nth(0).fill("10"); pg.locator(".overlay input[name=credit]").nth(1).fill("10"); pg.fill(".overlay input[name=memo]", "UI journal")
        pg.wait_for_timeout(150); check("journal balanced indicator", "Balanced" in pg.inner_text("#je-diff"))
        pg.click(".overlay button[type=submit]"); pg.wait_for_selector("text=UI journal"); check("journal posted", True)
        # contact modal
        pg.goto(f"{URL}/#/customers"); pg.click("[data-act=new-contact]"); pg.fill(".overlay input[name=name]", "UI Customer LLC"); pg.click(".overlay button[type=submit]")
        pg.wait_for_selector("text=UI Customer LLC"); check("customer created", True)
        # reports ledger drilldown
        pg.goto(f"{URL}/#/reports/pnl"); pg.click("tr.k-item a >> nth=0"); pg.wait_for_selector("text=Closing balance"); check("P&L drilldown to ledger", True)
        # banking: sample CSV -> import -> auto-match -> create entry -> reconcile
        pg.goto(f"{URL}/#/banking"); pg.wait_for_selector("table tbody tr"); pg.click("table tbody tr"); pg.wait_for_selector("[data-act=bank-import]")
        base = pg.url.split("#")[1].split("?")[0]; check("banking workspace opens", "/banking/" in base)
        pg.click("[data-act=bank-import]"); pg.wait_for_selector("#imp-file")
        with pg.expect_download() as dl:
            pg.click("[data-act=sample-csv]")
        csv_text = open(dl.value.path()).read(); check("sample CSV downloads", "MONTHLY SERVICE FEE" in csv_text)
        pg.fill("#imp-text", csv_text); pg.wait_for_selector("#imp-preview table"); pg.wait_for_timeout(300)
        pg.screenshot(path="shots/bank-import.png"); check("import preview shows rows", "readable rows" in pg.inner_text("#imp-preview"))
        pg.click(".overlay button[type=submit]"); pg.wait_for_selector("text=auto-matched"); pg.wait_for_timeout(500)
        check("two unmatched lines remain (fee, interest)", pg.locator("[data-act=bank-create]").count() == 2)
        pg.screenshot(path="shots/bank-transactions.png", full_page=True)
        pg.click("[data-act=bank-create] >> nth=0"); pg.wait_for_selector(".overlay select[name=account_id]"); pg.select_option(".overlay select[name=account_id]", index=0)
        pg.click(".overlay button[type=submit]"); pg.wait_for_selector("text=Entry created"); pg.wait_for_timeout(500)
        pg.click("[data-act=bank-match] >> nth=0"); pg.wait_for_selector(".overlay"); check("match dialog opens", True); pg.keyboard.press("Escape")
        pg.goto(f"{URL}/#{base}?tab=reconcile"); pg.wait_for_selector("#recon-all"); pg.check("#recon-all"); pg.wait_for_timeout(700)
        bal = pg.inner_text("#recon-sum .ruled > div.net .num").replace("$", "").replace(",", "").replace("\u2212", "-")
        pg.fill("input[name=bal]", bal); pg.click("form[data-form=recon-ctl] button"); pg.wait_for_selector("text=balanced"); pg.wait_for_timeout(300)
        pg.screenshot(path="shots/bank-reconcile.png", full_page=True)
        pg.click("[data-act=recon-finish]"); pg.wait_for_selector("text=Reconciliation complete"); pg.wait_for_selector(".tabs a.on:has-text(\"History\")"); pg.wait_for_selector("table tbody tr")
        check("reconciliation finished and listed in history", pg.locator("table tbody tr").count() == 1)
        # cost, estimates, recurring, credits, attachments, import, tax payment, budget, year-end
        for r, sel in [("products", "table"), ("projects", "table"), ("estimates", "table"), ("recurring", ".panel"), ("reports/budget", "tr.k-grand"), ("reports/product-profit", "tr.k-grand"),
                       ("reports/project-profit", "tr.k-grand"), ("reports/inventory", "tr.k-grand"), ("settings?tab=taxrates", "table"), ("settings?tab=import", "#imp-kind"), ("settings?tab=yearend", "text=Close the fiscal year")]:
            pg.goto(f"{URL}/#/{r}"); pg.wait_for_selector(sel, timeout=5000); check(f"page /{r}", True)
        pg.screenshot(path="shots/zz-yearend.png")
        pg.goto(f"{URL}/#/products"); pg.wait_for_selector("table tbody tr"); pg.screenshot(path="shots/products.png", full_page=True)
        pg.click("[data-act=new-item]"); pg.fill(".overlay input[name=name]", "UI Gadget"); pg.fill(".overlay input[name=sale_price]", "50"); pg.fill(".overlay input[name=cost]", "20")
        pg.click(".overlay button[type=submit]"); pg.wait_for_selector("tr:has-text('UI Gadget')"); check("product created", True)
        pg.click("tr:has-text('UI Gadget') [data-act=adjust-item]"); pg.fill(".overlay input[name=qty_change]", "10"); pg.fill(".overlay input[name=unit_cost]", "20")
        pg.click(".overlay button[type=submit]"); pg.wait_for_selector("tr:has-text('UI Gadget'):has-text('$200.00')"); check("stock adjusted (10 @ $20 = $200)", True)
        pg.goto(f"{URL}/#/invoices/new"); pg.wait_for_selector("#doc-form"); pg.select_option("select[name=customer_id]", index=1)
        val = pg.locator("#lines select[name=item_id] option:has-text('UI Gadget')").first.get_attribute("value"); pg.select_option("#lines select[name=item_id]", val)
        pg.wait_for_timeout(150); check("product pick fills price", pg.input_value("#lines input[name=unit_price]") == "50")
        pg.fill("#lines input[name=qty]", "2"); pg.select_option("select[name=repeat]", "monthly")
        pg.click("#doc-form button.primary"); pg.wait_for_selector(".doc"); check("invoice with product created", "UI Gadget" in pg.inner_text(".doc"))
        pg.screenshot(path="shots/invoice-with-product.png", full_page=True)
        pg.goto(f"{URL}/#/products"); pg.wait_for_selector("tr:has-text('UI Gadget')"); check("stock reduced to 8 and cost moved (value $160)", "$160.00" in pg.inner_text("tr:has-text('UI Gadget')"))
        pg.goto(f"{URL}/#/recurring"); pg.wait_for_selector("text=Every month"); check("repeat schedule created", True)
        pg.goto(f"{URL}/#/estimates/new"); pg.wait_for_selector("#doc-form"); pg.select_option("select[name=customer_id]", index=1)
        pg.fill("#lines input[name=description]", "Estimate line"); pg.fill("#lines input[name=unit_price]", "100")
        pg.click("#doc-form button.primary"); pg.wait_for_selector("text=Estimated total"); check("estimate created", True)
        pg.screenshot(path="shots/estimate.png", full_page=True)
        pg.click("[data-act=est-convert]"); pg.click(".overlay button[type=submit]"); pg.wait_for_selector("text=Balance due"); check("estimate converted to invoice", "Estimate line" in pg.inner_text(".doc"))
        pg.click("[data-act=credit-invoice]"); pg.fill(".overlay input[name=amount]", "5"); pg.fill(".overlay input[name=reason]", "UI discount"); pg.click(".overlay button[type=submit]")
        pg.wait_for_selector("tr:has-text('Credit memo')"); check("credit applied", True)
        open("/tmp/ui-receipt.txt", "w").write("receipt"); pg.set_input_files("input[data-live=att-upload]", "/tmp/ui-receipt.txt"); pg.wait_for_selector("a:has-text('ui-receipt.txt')"); check("attachment uploaded", True)
        pg.goto(f"{URL}/#/settings?tab=import"); pg.fill("#imp2-text", "name,email\nUI Import Co,ui@import.co"); pg.wait_for_selector("#imp2-preview table"); pg.wait_for_function("!document.querySelector('#imp2-go').disabled")
        pg.click("#imp2-go"); pg.wait_for_selector("text=Imported 1"); check("CSV import of customers", True)
        pg.goto(f"{URL}/#/reports/sales-tax"); pg.click("[data-act=tax-pay]"); pg.fill(".overlay input[name=amount]", "25"); pg.click(".overlay button[type=submit]"); pg.wait_for_selector("text=Payment recorded"); check("sales tax payment recorded", True)
        pg.goto(f"{URL}/#/reports/budget"); pg.click("[data-act=edit-budget]"); pg.locator("[data-acc]").first.fill("1000"); pg.click(".overlay button[type=submit]"); pg.wait_for_selector("text=Budget saved"); check("budget saved", True)
        pg.goto(f"{URL}/#/projects"); pg.click("table tbody tr"); pg.wait_for_selector("text=Cost against budget"); pg.screenshot(path="shots/project.png", full_page=True); check("project detail with budget bar", True)
        # cash: daily sales, drawer, deposit, count, reports
        for r, sel in [("cash", "table"), ("cash?tab=drawer", "text=Cash that should be in the drawer"), ("reports/receipts", "tr.k-grand"), ("reports/cash-control", "tr.k-grand")]:
            pg.goto(f"{URL}/#/{r}"); pg.wait_for_selector(sel, timeout=5000); check(f"page /{r}", True)
        pg.goto(f"{URL}/#/cash?tab=drawer"); pg.wait_for_selector("text=Deposits to the bank"); pg.screenshot(path="shots/cash-drawer.png", full_page=True)
        pg.goto(f"{URL}/#/cash"); pg.wait_for_selector("[data-act=sale-new]"); pg.screenshot(path="shots/cash-sales.png", full_page=True)
        pg.click("[data-act=sale-new]"); pg.fill(".overlay input[name=amount]", "100"); pg.fill(".overlay input[name=memo]", "UI counter sale"); pg.wait_for_timeout(150)
        check("sale dialog shows live total with tax", "$106.25" in pg.inner_text("#sale-total"))
        pg.click(".overlay button[type=submit]"); pg.wait_for_selector("tr:has-text('UI counter sale')"); check("cash sale recorded", True)
        pg.goto(f"{URL}/#/cash?tab=drawer"); pg.wait_for_selector("[data-act=dep-new]"); pg.click("[data-act=dep-new]"); pg.fill(".overlay input[name=amount]", "50"); pg.fill(".overlay input[name=memo]", "UI slip")
        pg.click(".overlay button[type=submit]"); pg.wait_for_selector("tr:has-text('UI slip')"); check("deposit recorded", True)
        pg.click("[data-act=count-new]"); pg.fill(".overlay input[name=counted]", "1"); pg.wait_for_timeout(150); check("count dialog shows the difference", "Short by" in pg.inner_text("#count-diff"))
        pg.click(".overlay button[type=submit]"); pg.wait_for_selector("text=books adjusted"); check("drawer count saved and adjusted", True)
        pg.goto(f"{URL}/#/invoices?status=unpaid"); pg.wait_for_selector("table tbody tr"); pg.click("table tbody tr"); pg.wait_for_selector("[data-act=pay-doc]"); pg.click("[data-act=pay-doc]")
        pg.select_option(".overlay select[name=method]", "Cash"); pg.wait_for_timeout(100)
        check("choosing Cash selects the drawer account", "Cash on Hand" in pg.eval_on_selector(".overlay select[name=account_id]", "e => e.options[e.selectedIndex].text")); pg.keyboard.press("Escape")
        # owner home, plain-language reports index, collapsible accountant menu
        pg.goto(f"{URL}/#/dashboard"); pg.wait_for_selector(".owner-tiles"); pg.wait_for_timeout(300)
        check("home shows five metric tiles with comparisons", pg.locator(".owner-tiles .kpi").count() == 5 and pg.locator(".owner-tiles .cmp").count() == 5)
        check("home has attention list, money you have, owed lists", all(x in pg.inner_text("#main") for x in ("Needs your attention", "Money you have", "Who owes you", "Who you owe", "Latest changes")))
        pg.screenshot(path="shots/owner-home.png", full_page=True)
        from datetime import date as _d
        _t = _d.today(); _py, _pm = (_t.year, _t.month - 1) if _t.month > 1 else (_t.year - 1, 12); prev_label = _d(_py, _pm, 1).strftime("%B %Y")
        pg.click("a[aria-label='Previous month']"); pg.wait_for_selector(f"#main h2:has-text('{prev_label}')")
        check("can browse a previous month", "month=" in pg.url); pg.wait_for_selector(".owner-tiles")
        pg.goto(f"{URL}/#/accounts"); pg.wait_for_selector("table"); check("accountant menu opens when you are in it", pg.eval_on_selector("details.nav-group", "d => d.open") is True)
        pg.goto(f"{URL}/#/reports"); pg.wait_for_selector(".report-card"); check("reports index with plain descriptions", pg.locator(".report-card").count() >= 12 and "Did the business make money" in pg.inner_text("#main"))
        pg.screenshot(path="shots/reports-index.png", full_page=True)
        pg.click(".report-card:has-text('Profit & Loss')"); pg.wait_for_selector("tr.k-grand"); check("report card opens the report", True)
        # several books: switch to the family book, use its pages, create a new company book, switch back
        pg.goto(f"{URL}/#/dashboard"); pg.wait_for_selector(".owner-tiles")
        check("book switcher lists both demo books", pg.locator("#book-select option").count() >= 3 and "Our Family" in pg.inner_text("#book-select"))
        fam = pg.locator("#book-select option:has-text('Our Family')").get_attribute("value"); co_val = pg.locator("#book-select option:has-text('Northwind')").get_attribute("value")
        pg.select_option("#book-select", fam); pg.wait_for_selector("text=Kept (income"); pg.wait_for_timeout(300)
        check("family menu replaces business menu", pg.locator("nav a[data-nav=budget]").count() == 1 and pg.locator("nav a[data-nav=invoices]").count() == 0 and pg.locator("nav a[data-nav=income]").count() == 1)
        check("family home shows spending, budget, accounts, net worth", all(x in pg.inner_text("#main") for x in ("Where the money went", "Budget this month", "Your accounts", "Net worth", "Recent activity")))
        pg.screenshot(path="shots/family-home.png", full_page=True)
        pg.click("[data-act=new-expense]"); pg.fill(".overlay input[name=amount]", "42.50"); pg.fill(".overlay input[name=payee]", "UI Market"); pg.select_option(".overlay select[name=account_id]", index=3)
        pg.click(".overlay button[type=submit]"); pg.wait_for_selector("text=Spending saved"); check("family spending added", True)
        pg.goto(f"{URL}/#/expenses"); pg.wait_for_selector("tr:has-text('UI Market')"); check("spending page uses family wording", "Add spending" in pg.inner_text("#main") and "Vendor" not in pg.inner_text("#main"))
        pg.goto(f"{URL}/#/income"); pg.wait_for_selector("[data-act=new-income]"); pg.click("[data-act=new-income]"); pg.fill(".overlay input[name=amount]", "250"); pg.fill(".overlay input[name=payer]", "UI Bonus")
        pg.click(".overlay button[type=submit]"); pg.wait_for_selector("tr:has-text('UI Bonus')"); check("income added", True)
        pg.goto(f"{URL}/#/transfers?new=1"); pg.wait_for_selector(".overlay form"); pg.fill(".overlay input[name=amount]", "75"); pg.fill(".overlay input[name=memo]", "UI move"); pg.click(".overlay button[type=submit]")
        pg.wait_for_selector("tr:has-text('UI move')"); check("transfer added", True)
        pg.goto(f"{URL}/#/budget"); pg.wait_for_selector("[data-act=edit-month-budget]"); pg.screenshot(path="shots/family-budget.png", full_page=True)
        pg.click("[data-act=edit-month-budget]"); pg.locator("[data-acc]").first.fill("999"); pg.click(".overlay button[type=submit]"); pg.wait_for_selector("text=Budget saved"); check("budget saved", True)
        pg.goto(f"{URL}/#/money"); pg.wait_for_selector("[data-act=new-account-simple]"); pg.screenshot(path="shots/family-accounts.png", full_page=True)
        pg.click("[data-act=new-account-simple]"); pg.fill(".overlay input[name=name]", "UI Savings Jar"); pg.fill(".overlay input[name=opening]", "100"); pg.click(".overlay button[type=submit]")
        pg.wait_for_selector("tr:has-text('UI Savings Jar'):has-text('$100.00')"); check("account added with opening balance", True)
        pg.goto(f"{URL}/#/reports"); pg.wait_for_selector(".report-card"); check("family reports index", "Are we on track?" in pg.inner_text("#main") and "Invoice" not in pg.inner_text("#main"))
        pg.click(".report-card:has-text('Spending by category')"); pg.wait_for_selector("tr.k-grand"); check("spending by category report", True)
        pg.goto(f"{URL}/#/settings"); pg.wait_for_selector("form[data-form=company]"); check("family settings are simple", "EIN" not in pg.inner_text("#main") and "Sales tax" not in pg.inner_text("#main"))
        pg.select_option("#book-select", "__new__"); pg.wait_for_selector(".overlay form"); pg.fill(".overlay input[name=name]", "UI Second Co"); pg.click(".overlay button[type=submit]")
        pg.wait_for_selector("text=Your books are empty"); check("new company book created and opened (empty, business menu)", pg.locator("nav a[data-nav=invoices]").count() == 1 and "UI Second Co" in pg.eval_on_selector("#book-select", "e => e.options[e.selectedIndex].text"))
        pg.goto(f"{URL}/#/customers"); pg.wait_for_selector("text=No customers yet", timeout=5000); check("new book has none of the other book's customers", True)
        pg.select_option("#book-select", co_val); pg.wait_for_selector(".owner-tiles"); pg.goto(f"{URL}/#/customers"); pg.wait_for_selector("table tbody tr"); check("switching back shows the original company's customers", "Harborview" in pg.inner_text("#main"))
        # mobile
        m = b.new_page(viewport={"width": 390, "height": 800}); m.on("pageerror", lambda e: errors.append(str(e)))
        m.goto(URL); m.fill("input[name=email]", "demo@vaccounting.local"); m.fill("input[name=password]", "demo12345"); m.click("form[data-form=login] button")
        m.wait_for_selector(".owner-tiles"); m.wait_for_timeout(300); m.screenshot(path="shots/mobile-dashboard.png", full_page=True); check("mobile dashboard", True)
        check("mobile home has no sideways scrolling", m.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"))
        m.click("[data-act=toggle-menu]"); m.wait_for_timeout(300); m.screenshot(path="shots/mobile-menu.png")
        b.close()
finally:
    srv.terminate(); e = srv.stderr.read().decode()
    if e.strip(): print("SERVER STDERR:", e[-1500:])
real = [e for e in errors if "favicon" not in e and "401" not in e]
print("JS ERRORS:", real)
print("FAILURES:", fails + len(real))
sys.exit(1 if fails or real else 0)
