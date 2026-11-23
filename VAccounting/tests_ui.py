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
        pg.wait_for_selector(".cash .big"); check("dashboard renders after login", True)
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
        # mobile
        m = b.new_page(viewport={"width": 390, "height": 800}); m.on("pageerror", lambda e: errors.append(str(e)))
        m.goto(URL); m.fill("input[name=email]", "demo@vaccounting.local"); m.fill("input[name=password]", "demo12345"); m.click("form[data-form=login] button")
        m.wait_for_selector(".cash .big"); m.screenshot(path="shots/mobile-dashboard.png"); check("mobile dashboard", True)
        m.click("[data-act=toggle-menu]"); m.wait_for_timeout(300); m.screenshot(path="shots/mobile-menu.png")
        b.close()
finally:
    srv.terminate(); e = srv.stderr.read().decode()
    if e.strip(): print("SERVER STDERR:", e[-1500:])
real = [e for e in errors if "favicon" not in e and "401" not in e]
print("JS ERRORS:", real)
print("FAILURES:", fails + len(real))
sys.exit(1 if fails or real else 0)
