#!/usr/bin/env python3
"""
VAccounting — small-business financial management system (US).

Zero third-party dependencies: Python 3.9+ standard library only.
  * REST API + static file server (http.server)
  * SQLite storage (WAL), integer-cent money, double-entry ledger
  * Cookie sessions, PBKDF2 password hashing, role-based access

Run:   python3 server.py            (http://127.0.0.1:8000)
Demo:  python3 server.py --demo     (loads sample data into an empty database)
"""
import argparse
import base64
import calendar
import csv
import hashlib
import hmac
import io
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import traceback
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse, quote

BASE = Path(__file__).resolve().parent
_legacy = BASE / "data" / "tally.db"  # keep existing data from the old project name
DB_PATH = os.environ.get("VACCOUNTING_DB") or str(_legacy if _legacy.exists() and not (BASE / "data" / "vaccounting.db").exists() else BASE / "data" / "vaccounting.db")
STATIC = BASE / "static"
SESSION_TTL = 7 * 24 * 3600
COOKIE = "vaccounting_session"
SECURE_COOKIE = os.environ.get("VACCOUNTING_SECURE_COOKIE") == "1"  # set when served over HTTPS
TRUST_PROXY = os.environ.get("VACCOUNTING_TRUST_PROXY") == "1"      # set only when a reverse proxy (Caddy/nginx) is in front


def client_ip(h):
    if TRUST_PROXY:
        f = (h.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        if f:
            return f[:64]
    return h.client_address[0]
VERBOSE = False

# --------------------------------------------------------------------------- schema

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL, pw_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('admin','accountant','viewer')),
  active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS company(
  id INTEGER PRIMARY KEY CHECK(id=1), name TEXT NOT NULL, legal_name TEXT, ein TEXT, address TEXT, city TEXT,
  state TEXT, zip TEXT, phone TEXT, email TEXT, website TEXT,
  fiscal_year_start INTEGER NOT NULL DEFAULT 1, default_tax_rate REAL NOT NULL DEFAULT 0,
  default_terms INTEGER NOT NULL DEFAULT 30,
  invoice_prefix TEXT NOT NULL DEFAULT 'INV-', bill_prefix TEXT NOT NULL DEFAULT 'BILL-',
  next_invoice INTEGER NOT NULL DEFAULT 1001, next_bill INTEGER NOT NULL DEFAULT 1,
  lock_date TEXT, invoice_footer TEXT);
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  type TEXT NOT NULL CHECK(type IN ('asset','liability','equity','revenue','expense')),
  subtype TEXT, is_system INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS contacts(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('customer','vendor')), name TEXT NOT NULL,
  email TEXT, phone TEXT, address TEXT, city TEXT, state TEXT, zip TEXT, tax_id TEXT,
  terms_days INTEGER NOT NULL DEFAULT 30, tax_exempt INTEGER NOT NULL DEFAULT 0,
  is_1099 INTEGER NOT NULL DEFAULT 0, notes TEXT, active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS invoices(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL, customer_id INTEGER NOT NULL REFERENCES contacts(id),
  issue_date TEXT NOT NULL, due_date TEXT NOT NULL, subtotal INTEGER NOT NULL, taxable INTEGER NOT NULL,
  tax_rate REAL NOT NULL, tax INTEGER NOT NULL, total INTEGER NOT NULL, paid INTEGER NOT NULL DEFAULT 0,
  notes TEXT, voided INTEGER NOT NULL DEFAULT 0, journal_id INTEGER, created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS invoice_items(
  id INTEGER PRIMARY KEY, invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
  description TEXT NOT NULL, qty REAL NOT NULL, unit_price REAL NOT NULL, amount INTEGER NOT NULL,
  taxable INTEGER NOT NULL DEFAULT 1, account_id INTEGER NOT NULL REFERENCES accounts(id));
CREATE TABLE IF NOT EXISTS bills(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL, vendor_ref TEXT, vendor_id INTEGER NOT NULL REFERENCES contacts(id),
  bill_date TEXT NOT NULL, due_date TEXT NOT NULL, total INTEGER NOT NULL, paid INTEGER NOT NULL DEFAULT 0,
  notes TEXT, voided INTEGER NOT NULL DEFAULT 0, journal_id INTEGER, created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS bill_items(
  id INTEGER PRIMARY KEY, bill_id INTEGER NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
  description TEXT NOT NULL, amount INTEGER NOT NULL, account_id INTEGER NOT NULL REFERENCES accounts(id));
CREATE TABLE IF NOT EXISTS payments(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('invoice','bill')), doc_id INTEGER NOT NULL,
  date TEXT NOT NULL, amount INTEGER NOT NULL, account_id INTEGER NOT NULL REFERENCES accounts(id),
  method TEXT, reference TEXT, memo TEXT, voided INTEGER NOT NULL DEFAULT 0, journal_id INTEGER,
  created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS expenses(
  id INTEGER PRIMARY KEY, date TEXT NOT NULL, vendor_id INTEGER REFERENCES contacts(id), payee TEXT,
  account_id INTEGER NOT NULL REFERENCES accounts(id), pay_account_id INTEGER NOT NULL REFERENCES accounts(id),
  amount INTEGER NOT NULL, reference TEXT, memo TEXT, voided INTEGER NOT NULL DEFAULT 0, journal_id INTEGER,
  created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS journal_entries(
  id INTEGER PRIMARY KEY, date TEXT NOT NULL, memo TEXT, source TEXT NOT NULL, source_id INTEGER,
  reversed_by INTEGER, created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS journal_lines(
  id INTEGER PRIMARY KEY, entry_id INTEGER NOT NULL REFERENCES journal_entries(id) ON DELETE CASCADE,
  account_id INTEGER NOT NULL REFERENCES accounts(id), debit INTEGER NOT NULL DEFAULT 0,
  credit INTEGER NOT NULL DEFAULT 0, memo TEXT, cleared INTEGER NOT NULL DEFAULT 0, recon_id INTEGER);
CREATE TABLE IF NOT EXISTS bank_lines(
  id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id), date TEXT NOT NULL, description TEXT,
  reference TEXT, amount INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'unmatched' CHECK(status IN ('unmatched','matched','ignored')),
  matched_line_id INTEGER, match_type TEXT, source TEXT NOT NULL DEFAULT 'csv', fingerprint TEXT, batch TEXT,
  created_by INTEGER, created_at TEXT NOT NULL, UNIQUE(account_id, fingerprint));
CREATE TABLE IF NOT EXISTS reconciliations(
  id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id), statement_date TEXT NOT NULL,
  statement_balance INTEGER NOT NULL, begin_balance INTEGER NOT NULL, created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, user_id INTEGER, user_name TEXT, action TEXT NOT NULL,
  entity TEXT, entity_id INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, sku TEXT, kind TEXT NOT NULL CHECK(kind IN ('service','inventory','nonstock')),
  description TEXT, sale_price REAL NOT NULL DEFAULT 0, cost REAL NOT NULL DEFAULT 0, taxable INTEGER NOT NULL DEFAULT 1,
  income_account_id INTEGER, cogs_account_id INTEGER, asset_account_id INTEGER,
  qty REAL NOT NULL DEFAULT 0, value INTEGER NOT NULL DEFAULT 0, reorder_point REAL,
  active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stock_moves(
  id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id), date TEXT NOT NULL, qty REAL NOT NULL, value INTEGER NOT NULL,
  source TEXT NOT NULL, source_id INTEGER, memo TEXT, reversed INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS projects(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, customer_id INTEGER REFERENCES contacts(id), status TEXT NOT NULL DEFAULT 'active',
  budget INTEGER NOT NULL DEFAULT 0, notes TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS job_milestones(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), label TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'progress',
  amount INTEGER NOT NULL, due_date TEXT, invoice_id INTEGER, sort INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS job_progress(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), date TEXT NOT NULL, percent REAL NOT NULL, note TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS job_changes(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), date TEXT NOT NULL, label TEXT NOT NULL, reason TEXT,
  amount INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'approved', created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recurring(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('invoice','bill')), name TEXT, frequency TEXT NOT NULL,
  start_date TEXT NOT NULL, next_date TEXT NOT NULL, end_date TEXT, runs INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1,
  payload TEXT NOT NULL, last_error TEXT, last_run TEXT, created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS estimates(
  id INTEGER PRIMARY KEY, number TEXT, customer_id INTEGER NOT NULL REFERENCES contacts(id), issue_date TEXT NOT NULL, expiry_date TEXT,
  status TEXT NOT NULL DEFAULT 'draft', subtotal INTEGER NOT NULL, tax INTEGER NOT NULL, total INTEGER NOT NULL, payload TEXT NOT NULL,
  notes TEXT, invoice_id INTEGER, created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS attachments(
  id INTEGER PRIMARY KEY, entity TEXT NOT NULL, entity_id INTEGER NOT NULL, filename TEXT NOT NULL, mime TEXT, size INTEGER NOT NULL,
  data BLOB NOT NULL, created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tax_rates(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, rate REAL NOT NULL, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS budgets(
  account_id INTEGER NOT NULL REFERENCES accounts(id), fiscal_year INTEGER NOT NULL, amount INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(account_id, fiscal_year));
CREATE TABLE IF NOT EXISTS daily_sales(
  id INTEGER PRIMARY KEY, date TEXT NOT NULL, amount INTEGER NOT NULL, tax_rate REAL NOT NULL DEFAULT 0, tax INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL,
  method TEXT NOT NULL, account_id INTEGER NOT NULL REFERENCES accounts(id), memo TEXT, voided INTEGER NOT NULL DEFAULT 0, journal_id INTEGER, created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS deposits(
  id INTEGER PRIMARY KEY, date TEXT NOT NULL, source TEXT NOT NULL, amount INTEGER NOT NULL, fee INTEGER NOT NULL DEFAULT 0,
  bank_account_id INTEGER NOT NULL REFERENCES accounts(id), memo TEXT, voided INTEGER NOT NULL DEFAULT 0, journal_id INTEGER, created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS drawer_counts(
  id INTEGER PRIMARY KEY, date TEXT NOT NULL, expected INTEGER NOT NULL, counted INTEGER NOT NULL, difference INTEGER NOT NULL, adjusted INTEGER NOT NULL DEFAULT 0,
  note TEXT, journal_id INTEGER, created_by INTEGER, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_att_entity ON attachments(entity, entity_id);
CREATE INDEX IF NOT EXISTS ix_jl_account ON journal_lines(account_id);
CREATE INDEX IF NOT EXISTS ix_jl_entry ON journal_lines(entry_id);
CREATE INDEX IF NOT EXISTS ix_je_date ON journal_entries(date);
CREATE INDEX IF NOT EXISTS ix_inv_cust ON invoices(customer_id);
CREATE INDEX IF NOT EXISTS ix_bill_vendor ON bills(vendor_id);
CREATE INDEX IF NOT EXISTS ix_pay_doc ON payments(kind, doc_id);
"""

# code, name, type, subtype, system
DEFAULT_ACCOUNTS = [
    ("1000", "Checking", "asset", "bank", 0),
    ("1010", "Savings", "asset", "bank", 0),
    ("1050", "Cash on Hand", "asset", "cash", 0),
    ("1060", "Undeposited Funds", "asset", "undeposited", 0),
    ("1100", "Accounts Receivable", "asset", "ar", 1),
    ("1300", "Prepaid Expenses", "asset", "other", 0),
    ("1500", "Equipment", "asset", "fixed", 0),
    ("1590", "Accumulated Depreciation", "asset", "fixed", 0),
    ("2000", "Accounts Payable", "liability", "ap", 1),
    ("2100", "Business Credit Card", "liability", "creditcard", 0),
    ("2200", "Sales Tax Payable", "liability", "salestax", 1),
    ("2300", "Payroll Liabilities", "liability", "other", 0),
    ("2500", "Loans Payable", "liability", "other", 0),
    ("3000", "Owner's Equity", "equity", "equity", 0),
    ("3100", "Owner's Draws", "equity", "draw", 0),
    ("3900", "Retained Earnings", "equity", "retained", 1),
    ("4000", "Product Sales", "revenue", "sales", 0),
    ("4100", "Service Revenue", "revenue", "sales", 0),
    ("4900", "Other Income", "revenue", "other", 0),
    ("1200", "Inventory", "asset", "inventory", 0),
    ("5000", "Cost of Goods Sold", "expense", "cogs", 0),
    ("5100", "Inventory Adjustments", "expense", "cogs", 0),
    ("6000", "Advertising & Marketing", "expense", "opex", 0),
    ("6010", "Bank & Merchant Fees", "expense", "opex", 0),
    ("6020", "Insurance", "expense", "opex", 0),
    ("6030", "Meals & Entertainment", "expense", "opex", 0),
    ("6040", "Office Supplies", "expense", "opex", 0),
    ("6050", "Salaries & Wages", "expense", "opex", 0),
    ("6060", "Payroll Taxes", "expense", "opex", 0),
    ("6070", "Professional Fees", "expense", "opex", 0),
    ("6080", "Rent", "expense", "opex", 0),
    ("6090", "Software & Subscriptions", "expense", "opex", 0),
    ("6100", "Telephone & Internet", "expense", "opex", 0),
    ("6110", "Travel", "expense", "opex", 0),
    ("6120", "Utilities", "expense", "opex", 0),
    ("6130", "Depreciation", "expense", "opex", 0),
    ("6140", "Repairs & Maintenance", "expense", "opex", 0),
    ("6150", "Taxes & Licenses", "expense", "opex", 0),
    ("6160", "Cash Over/Short", "expense", "opex", 0),
    ("6900", "Other Expenses", "expense", "opex", 0),
]

HOUSEHOLD_ACCOUNTS = [
    ("1000", "Checking", "asset", "bank", 0),
    ("1010", "Savings", "asset", "bank", 0),
    ("1050", "Cash Wallet", "asset", "cash", 0),
    ("1500", "Home & Property", "asset", "fixed", 0),
    ("1510", "Vehicles", "asset", "fixed", 0),
    ("1600", "Retirement & Investments", "asset", "other", 0),
    ("2100", "Credit Card", "liability", "creditcard", 0),
    ("2500", "Mortgage", "liability", "other", 0),
    ("2510", "Car Loan", "liability", "other", 0),
    ("2520", "Student Loans", "liability", "other", 0),
    ("3000", "Opening Balance Equity", "equity", "equity", 0),
    ("3900", "Retained Earnings", "equity", "retained", 1),
    ("4000", "Salary & Wages", "revenue", "sales", 0),
    ("4100", "Side Income", "revenue", "sales", 0),
    ("4200", "Interest & Dividends", "revenue", "other", 0),
    ("4900", "Other Income", "revenue", "other", 0),
    ("6000", "Housing (rent or mortgage)", "expense", "opex", 0),
    ("6010", "Utilities & Internet", "expense", "opex", 0),
    ("6020", "Groceries", "expense", "opex", 0),
    ("6030", "Dining Out", "expense", "opex", 0),
    ("6040", "Transportation & Gas", "expense", "opex", 0),
    ("6050", "Health & Medical", "expense", "opex", 0),
    ("6060", "Insurance", "expense", "opex", 0),
    ("6070", "Childcare & Education", "expense", "opex", 0),
    ("6080", "Entertainment", "expense", "opex", 0),
    ("6090", "Shopping", "expense", "opex", 0),
    ("6100", "Personal Care", "expense", "opex", 0),
    ("6110", "Travel", "expense", "opex", 0),
    ("6120", "Gifts & Donations", "expense", "opex", 0),
    ("6130", "Subscriptions", "expense", "opex", 0),
    ("6140", "Pets", "expense", "opex", 0),
    ("6150", "Taxes & Fees", "expense", "opex", 0),
    ("6900", "Other Spending", "expense", "opex", 0),
]

# --------------------------------------------------------------------------- helpers


class ApiError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status, self.msg = status, msg


class Raw:
    def __init__(self, data, ctype, filename=None):
        self.data, self.ctype, self.filename = data, ctype, filename


def connect(path=None):
    p = Path(path or DB_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(p), timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    return db


def migrate(db):
    cols = {r[1] for r in db.execute("PRAGMA table_info(journal_lines)")}
    if "cleared" not in cols:
        db.execute("ALTER TABLE journal_lines ADD COLUMN cleared INTEGER NOT NULL DEFAULT 0")
    if "recon_id" not in cols:
        db.execute("ALTER TABLE journal_lines ADD COLUMN recon_id INTEGER")
    for tbl, col, ddl in [("invoice_items", "item_id", "INTEGER"), ("bill_items", "item_id", "INTEGER"), ("bill_items", "qty", "REAL"),
                          ("invoices", "project_id", "INTEGER"), ("bills", "project_id", "INTEGER"), ("expenses", "project_id", "INTEGER"),
                          ("contacts", "tax_rate_id", "INTEGER"),
                          ("projects", "contract", "INTEGER NOT NULL DEFAULT 0"), ("projects", "start_date", "TEXT"), ("projects", "end_date", "TEXT"),
                          ("projects", "retainage_pct", "REAL NOT NULL DEFAULT 0"), ("projects", "address", "TEXT"), ("expenses", "pay_method", "TEXT"), ("contacts", "w9_on_file", "INTEGER NOT NULL DEFAULT 0"), ("contacts", "w9_date", "TEXT"), ("contacts", "entity_type", "TEXT NOT NULL DEFAULT 'individual'"), ("estimates", "project_id", "INTEGER"), ("company", "kind", "TEXT NOT NULL DEFAULT 'business'")]:
        if col not in {r[1] for r in db.execute(f"PRAGMA table_info({tbl})")}:
            db.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {ddl}")
    co = db.execute("SELECT kind FROM company").fetchone()
    if co and co["kind"] == "business":  # existing business: add the cash accounts introduced later
        ensure_account(db, "1050", "Cash on Hand", "asset", "cash")
        ensure_account(db, "1060", "Undeposited Funds", "asset", "undeposited")
        code_account(db, "6160", "Cash Over/Short", "expense", "opex")
    db.execute("CREATE INDEX IF NOT EXISTS ix_jl_recon ON journal_lines(account_id, recon_id)")
    db.execute("CREATE INDEX IF NOT EXISTS ix_bl_acc ON bank_lines(account_id, status)")


def init_book_db(path):
    db = connect(path)
    db.executescript(SCHEMA)
    migrate(db)
    db.commit()
    db.close()


def init_db():
    init_book_db(DB_PATH)


# ---- registry: people, books (separate ledgers), and who may open which

DATA_DIR = Path(DB_PATH).parent
REG_PATH = Path(os.environ.get("VACCOUNTING_REGISTRY") or DATA_DIR / "registry.db")
REG_SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL, pw_hash TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS books(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('business','household')), path TEXT NOT NULL,
  archived INTEGER NOT NULL DEFAULT 0, created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS memberships(
  user_id INTEGER NOT NULL REFERENCES users(id), book_id INTEGER NOT NULL REFERENCES books(id),
  role TEXT NOT NULL CHECK(role IN ('admin','accountant','viewer')), active INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(user_id, book_id));
"""
_READY = set()
_READY_LOCK = threading.Lock()


def reg_connect():
    REG_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(REG_PATH), timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    return db


def rel_path(p):
    try:
        return str(Path(p).resolve().relative_to(DATA_DIR.resolve()))
    except ValueError:
        return str(Path(p).resolve())


def book_path(row):
    p = Path(row["path"])
    return p if p.is_absolute() else DATA_DIR / p


def book_ready(path):
    with _READY_LOCK:
        if str(path) not in _READY:
            init_book_db(path)
            _READY.add(str(path))


def book_connect(row):
    p = book_path(row)
    book_ready(p)
    return connect(p)


def init_registry():
    db = reg_connect()
    db.executescript(REG_SCHEMA)
    if not db.execute("SELECT COUNT(*) FROM users").fetchone()[0] and Path(DB_PATH).exists():
        init_book_db(DB_PATH)  # an existing single-company database becomes the first book
        old = connect(DB_PATH)
        users = old.execute("SELECT * FROM users").fetchall()
        if users:
            for u in users:
                db.execute("INSERT INTO users(id,email,name,pw_hash,active,created_at) VALUES(?,?,?,?,?,?)", (u["id"], u["email"], u["name"], u["pw_hash"], u["active"], u["created_at"]))
            co = old.execute("SELECT name, kind FROM company").fetchone()
            bid = db.execute("INSERT INTO books(name,kind,path,created_by,created_at) VALUES(?,?,?,?,?)", (co["name"] if co else "My company", co["kind"] if co else "business", rel_path(DB_PATH), users[0]["id"], now())).lastrowid
            for u in users:
                db.execute("INSERT INTO memberships(user_id,book_id,role,active) VALUES(?,?,?,?)", (u["id"], bid, u["role"], u["active"]))
        old.close()
    db.commit()
    db.close()


def user_books(reg, uid):
    return rows(reg.execute("SELECT b.id, b.name, b.kind, b.path, m.role FROM memberships m JOIN books b ON b.id=m.book_id WHERE m.user_id=? AND m.active=1 AND b.archived=0 ORDER BY b.id", (uid,)))


def resolve_book(reg, user, wanted):
    books = user_books(reg, user["id"])
    try:
        w = int(wanted) if wanted not in (None, "") else None
    except ValueError:
        w = None
    return next((b for b in books if b["id"] == w), books[0] if books else None)


def ensure_book_user(db, user, role):
    """Keep a copy of the signed-in person inside the book, so names on entries and the audit log resolve."""
    r = db.execute("SELECT email, name, role, active FROM users WHERE id=?", (user["id"],)).fetchone()
    if not r:
        db.execute("INSERT INTO users(id,email,name,pw_hash,role,active,created_at) VALUES(?,?,?,?,?,1,?)", (user["id"], user["email"], user["name"], "-", role, now()))
    elif (r["email"], r["name"], r["role"], r["active"]) != (user["email"], user["name"], role, 1):
        db.execute("UPDATE users SET email=?, name=?, role=?, active=1 WHERE id=?", (user["email"], user["name"], role, user["id"]))
    else:
        return
    db.commit()


def create_book(reg, name, kind, uid):
    n = reg.execute("SELECT COUNT(*) FROM books").fetchone()[0]
    bid = reg.execute("INSERT INTO books(name,kind,path,created_by,created_at) VALUES(?,?,?,?,?)", (name, kind, "", uid, now())).lastrowid
    path = rel_path(DB_PATH) if n == 0 else rel_path(DATA_DIR / "books" / f"book-{bid}.db")
    reg.execute("UPDATE books SET path=? WHERE id=?", (path, bid))
    reg.execute("INSERT INTO memberships(user_id,book_id,role) VALUES(?,?,'admin')", (uid, bid))
    return reg.execute("SELECT * FROM books WHERE id=?", (bid,)).fetchone()


def seed_book(db, name, kind, state=None, tax_rate=0.0):
    db.execute("INSERT INTO company(id,name,state,default_tax_rate,kind) VALUES(1,?,?,?,?)", (name, state, tax_rate, kind))
    db.executemany("INSERT INTO accounts(code,name,type,subtype,is_system) VALUES(?,?,?,?,?)", DEFAULT_ACCOUNTS if kind == "business" else HOUSEHOLD_ACCOUNTS)


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_s():
    return date.today().isoformat()


def need(body, key, label=None):
    v = body.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        raise ApiError(400, f"{label or key} is required")
    return v.strip() if isinstance(v, str) else v


def text(body, key, maxlen=500):
    v = body.get(key)
    if v is None:
        return None
    v = str(v).strip()
    if len(v) > maxlen:
        raise ApiError(400, f"{key} is too long")
    return v or None


def pdate(v, label="date"):
    try:
        return datetime.strptime(str(v)[:10], "%Y-%m-%d").date().isoformat()
    except Exception:
        raise ApiError(400, f"{label} must be a valid date (YYYY-MM-DD)")


def dec(v, label="value"):
    try:
        d = Decimal(str(v))
        if not d.is_finite():
            raise InvalidOperation
        return d
    except (InvalidOperation, ValueError, TypeError):
        raise ApiError(400, f"{label} must be a number")


def to_cents(v, label="amount", allow_neg=False):
    c = int((dec(v, label) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    if c < 0 and not allow_neg:
        raise ApiError(400, f"{label} cannot be negative")
    if abs(c) > 10 ** 12:
        raise ApiError(400, f"{label} is too large")
    return c


def D(c):  # cents -> dollars for JSON
    return round((c or 0) / 100, 2)


def rows(cur):
    return [dict(r) for r in cur.fetchall()]


def audit(db, user, action, entity=None, entity_id=None, detail=None):
    db.execute(
        "INSERT INTO audit_log(ts,user_id,user_name,action,entity,entity_id,detail) VALUES(?,?,?,?,?,?,?)",
        (now(), user["id"] if user else None, user["name"] if user else "system", action, entity, entity_id, detail),
    )


def hash_pw(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000)
    return f"pbkdf2${200_000}${salt.hex()}${h.hex()}"


def check_pw(pw, stored):
    try:
        _, it, salt, h = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False


EMAIL_RX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def valid_email(e):
    return bool(EMAIL_RX.match(e or ""))


# --------------------------------------------------------------------------- ledger core


def get_account(db, acc_id, types=None, label="Account"):
    try:
        acc_id = int(acc_id)
    except (TypeError, ValueError):
        raise ApiError(400, f"{label} is required")
    r = db.execute("SELECT * FROM accounts WHERE id=? AND active=1", (acc_id,)).fetchone()
    if not r:
        raise ApiError(400, f"{label} not found or inactive")
    if types and r["type"] not in types and r["subtype"] not in types:
        raise ApiError(400, f"{label} must be one of: {', '.join(types)}")
    return r


def sys_account(db, subtype):
    r = db.execute("SELECT id FROM accounts WHERE subtype=? ORDER BY is_system DESC, code LIMIT 1", (subtype,)).fetchone()
    if not r:
        raise ApiError(500, f"System account '{subtype}' is missing")
    return r["id"]


def check_lock(db, d):
    lock = db.execute("SELECT lock_date FROM company WHERE id=1").fetchone()["lock_date"]
    if lock and d <= lock:
        raise ApiError(409, f"Books are locked through {lock}. Choose a later date or ask an admin to change the lock date.")


def post_entry(db, d, memo, lines, source, source_id, uid):
    """lines: [(account_id, debit_cents, credit_cents)] — must balance."""
    check_lock(db, d)
    lines = [(a, dr, cr) for a, dr, cr in lines if dr or cr]
    if len(lines) < 2:
        raise ApiError(400, "A journal entry needs at least two lines")
    if sum(l[1] for l in lines) != sum(l[2] for l in lines):
        raise ApiError(400, "Entry does not balance (debits must equal credits)")
    cur = db.execute(
        "INSERT INTO journal_entries(date,memo,source,source_id,created_by,created_at) VALUES(?,?,?,?,?,?)",
        (d, memo, source, source_id, uid, now()),
    )
    eid = cur.lastrowid
    db.executemany(
        "INSERT INTO journal_lines(entry_id,account_id,debit,credit) VALUES(?,?,?,?)",
        [(eid, a, dr, cr) for a, dr, cr in lines],
    )
    return eid


def reverse_entry(db, eid, memo, source, source_id, uid):
    e = db.execute("SELECT * FROM journal_entries WHERE id=?", (eid,)).fetchone()
    if not e:
        raise ApiError(404, "Journal entry not found")
    if e["reversed_by"]:
        raise ApiError(409, "Entry was already reversed")
    for ln in db.execute("SELECT id, recon_id FROM journal_lines WHERE entry_id=?", (eid,)).fetchall():
        if ln["recon_id"]:
            raise ApiError(409, "This transaction has been bank-reconciled. Undo that reconciliation first, then try again.")
        db.execute("UPDATE bank_lines SET status='unmatched', matched_line_id=NULL, match_type=NULL WHERE matched_line_id=?", (ln["id"],))
    ls = db.execute("SELECT account_id,debit,credit FROM journal_lines WHERE entry_id=?", (eid,)).fetchall()
    rid = post_entry(db, e["date"], memo, [(l["account_id"], l["credit"], l["debit"]) for l in ls], source, source_id, uid)
    db.execute("UPDATE journal_entries SET reversed_by=? WHERE id=?", (rid, eid))
    return rid


def account_balances(db, start=None, end=None, skip_close=False):
    sql = """SELECT a.id, a.code, a.name, a.type, a.subtype, a.active,
                    COALESCE(SUM(x.debit),0) AS debit, COALESCE(SUM(x.credit),0) AS credit
             FROM accounts a LEFT JOIN (
                SELECT l.account_id, l.debit, l.credit FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id
                WHERE (? IS NULL OR e.date>=?) AND (? IS NULL OR e.date<=?) AND (?=0 OR e.source<>'close')) x ON x.account_id=a.id
             GROUP BY a.id ORDER BY a.code"""
    out = []
    for r in db.execute(sql, (start, start, end, end, 1 if skip_close else 0)).fetchall():
        d = dict(r)
        d["balance"] = (d["debit"] - d["credit"]) if d["type"] in ("asset", "expense") else (d["credit"] - d["debit"])
        out.append(d)
    return out


def balance_of(db, subtype, end=None):
    ids = [r["id"] for r in db.execute("SELECT id FROM accounts WHERE subtype=?", (subtype,)).fetchall()]
    tot = 0
    for b in account_balances(db, None, end):
        if b["id"] in ids:
            tot += b["balance"]
    return tot


# --------------------------------------------------------------------------- documents


def doc_out(r, today):
    d = dict(r)
    for k in ("subtotal", "taxable", "tax", "total", "paid"):
        if k in d:
            d[k] = D(d[k])
    bal = r["total"] - r["paid"]
    d["balance"] = D(bal)
    if r["voided"]:
        st = "void"
    elif bal <= 0:
        st = "paid"
    elif r["due_date"] < today:
        st = "overdue"
    elif r["paid"] > 0:
        st = "partial"
    else:
        st = "open"
    d["status"] = st
    d["days_overdue"] = (date.fromisoformat(today) - date.fromisoformat(r["due_date"])).days if st == "overdue" else 0
    return d


def refresh_paid(db, kind, doc_id):
    paid = db.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE kind=? AND doc_id=? AND voided=0", (kind, doc_id)).fetchone()[0]
    db.execute(f"UPDATE {'invoices' if kind == 'invoice' else 'bills'} SET paid=? WHERE id=?", (paid, doc_id))


def pay_out(db, kind, doc_id):
    ps = rows(db.execute(
        "SELECT p.*, a.name AS account_name FROM payments p JOIN accounts a ON a.id=p.account_id "
        "WHERE kind=? AND doc_id=? ORDER BY date, id", (kind, doc_id)))
    for p in ps:
        p["amount"] = D(p["amount"])
    return ps


def default_revenue_account(db):
    r = db.execute("SELECT id FROM accounts WHERE code='4100' AND active=1").fetchone() or \
        db.execute("SELECT id FROM accounts WHERE type='revenue' AND active=1 ORDER BY code LIMIT 1").fetchone()
    if not r:
        raise ApiError(400, "Create a revenue account first")
    return r["id"]


def fmtq(q):
    return f"{q:g}"


def check_project(db, pid):
    if pid in (None, "", 0, "0"):
        return None
    if not db.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
        raise ApiError(400, "Project not found")
    return int(pid)


def ensure_account(db, code, name, typ, subtype):
    r = db.execute("SELECT id FROM accounts WHERE subtype=? AND type=? ORDER BY code LIMIT 1", (subtype, typ)).fetchone()
    if r:
        return r["id"]
    n = int(code)
    while db.execute("SELECT 1 FROM accounts WHERE code=?", (str(n),)).fetchone():
        n += 10
    return db.execute("INSERT INTO accounts(code,name,type,subtype) VALUES(?,?,?,?)", (str(n), name, typ, subtype)).lastrowid


# ---- inventory (moving-average cost)

def stock_out(db, lines, d, source, sid):
    """lines: [(item_id, qty)] -> [(item_row, value_cents)]. Raises if stock is insufficient."""
    agg = {}
    for iid, q in lines:
        agg[iid] = agg.get(iid, 0) + q
    out = []
    for iid, q in agg.items():
        it = db.execute("SELECT * FROM items WHERE id=?", (iid,)).fetchone()
        if it["qty"] + 1e-9 < q:
            raise ApiError(409, f"Not enough stock of {it['name']}: {fmtq(it['qty'])} on hand, {fmtq(q)} needed")
        v = it["value"] if abs(it["qty"] - q) < 1e-9 else int(round(it["value"] * q / it["qty"]))
        db.execute("UPDATE items SET qty=?, value=? WHERE id=?", (round(it["qty"] - q, 6), it["value"] - v, iid))
        db.execute("INSERT INTO stock_moves(item_id,date,qty,value,source,source_id,created_at) VALUES(?,?,?,?,?,?,?)", (iid, d, -q, -v, source, sid, now()))
        out.append((it, v))
    return out


def stock_in(db, iid, q, value, d, source, sid, memo=None):
    db.execute("UPDATE items SET qty=ROUND(qty+?,6), value=value+? WHERE id=?", (q, value, iid))
    db.execute("INSERT INTO stock_moves(item_id,date,qty,value,source,source_id,memo,created_at) VALUES(?,?,?,?,?,?,?,?)", (iid, d, q, value, source, sid, memo, now()))


def stock_reverse(db, source, sid):
    for m in db.execute("SELECT * FROM stock_moves WHERE source=? AND source_id=? AND reversed=0", (source, sid)).fetchall():
        it = db.execute("SELECT * FROM items WHERE id=?", (m["item_id"],)).fetchone()
        if m["qty"] > 0 and it["qty"] + 1e-9 < m["qty"]:
            raise ApiError(409, f"Cannot undo this purchase: {fmtq(m['qty'] - it['qty'])} unit(s) of {it['name']} from it have already been sold.")
        db.execute("UPDATE items SET qty=ROUND(qty-?,6), value=value-? WHERE id=?", (m["qty"], m["value"], m["item_id"]))
        db.execute("UPDATE stock_moves SET reversed=1 WHERE id=?", (m["id"],))


def get_item(db, item_id, label="Item"):
    if item_id in (None, "", 0, "0"):
        return None
    it = db.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    if not it:
        raise ApiError(400, f"{label} not found")
    return it


def build_invoice(db, body):
    cust = db.execute("SELECT * FROM contacts WHERE id=? AND kind='customer'", (body.get("customer_id"),)).fetchone()
    if not cust:
        raise ApiError(400, "Select a customer")
    issue = pdate(need(body, "issue_date", "Issue date"), "Issue date")
    due = pdate(body.get("due_date") or (date.fromisoformat(issue) + timedelta(days=cust["terms_days"])).isoformat(), "Due date")
    if due < issue:
        raise ApiError(400, "Due date cannot be before the issue date")
    raw = body.get("items") or []
    if not raw:
        raise ApiError(400, "Add at least one line item")
    items, stock, subtotal, taxable = [], [], 0, 0
    for i, it in enumerate(raw, 1):
        item = get_item(db, it.get("item_id"), f"Line {i} product")
        desc = str(it.get("description") or (item["name"] if item else "")).strip()
        if not desc:
            raise ApiError(400, f"Line {i}: description is required")
        qty, price = dec(it.get("qty", 1), f"Line {i} quantity"), dec(it.get("unit_price", 0), f"Line {i} price")
        if qty <= 0 or price < 0:
            raise ApiError(400, f"Line {i}: quantity must be positive and price cannot be negative")
        amt = int((qty * price * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        acc = get_account(db, it.get("account_id") or (item and item["income_account_id"]) or default_revenue_account(db), ("revenue",), f"Line {i} account")
        tx = 1 if (it.get("taxable", True) and not cust["tax_exempt"]) else 0
        subtotal += amt
        taxable += amt if tx else 0
        items.append((desc[:300], float(qty), float(price), amt, tx, acc["id"], item["id"] if item else None))
        if item and item["kind"] == "inventory":
            stock.append((item["id"], float(qty)))
    rate = dec(body.get("tax_rate", 0), "Tax rate")
    if rate < 0 or rate > 30:
        raise ApiError(400, "Tax rate must be between 0 and 30 percent")
    tax = int((Decimal(taxable) * rate / 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return dict(cust=cust, issue=issue, due=due, items=items, stock=stock, subtotal=subtotal, taxable=taxable, project_id=check_project(db, body.get("project_id")),
                rate=float(rate), tax=tax, total=subtotal + tax, notes=text(body, "notes", 2000))


INV_ITEM_SQL = "INSERT INTO invoice_items(invoice_id,description,qty,unit_price,amount,taxable,account_id,item_id) VALUES(?,?,?,?,?,?,?,?)"


def post_invoice_entry(db, inv_id, number, b, uid):
    lines = [(sys_account(db, "ar"), b["total"], 0)]
    by_acc = {}
    for _, _, _, amt, _, acc, _ in b["items"]:
        by_acc[acc] = by_acc.get(acc, 0) + amt
    lines += [(a, 0, amt) for a, amt in by_acc.items()]
    if b["tax"]:
        lines.append((sys_account(db, "salestax"), 0, b["tax"]))
    for it, v in stock_out(db, b["stock"], b["issue"], "invoice", inv_id):  # cost of goods sold at average cost
        cogs = it["cogs_account_id"] or ensure_account(db, "5000", "Cost of Goods Sold", "expense", "cogs")
        asset = it["asset_account_id"] or ensure_account(db, "1200", "Inventory", "asset", "inventory")
        lines += [(cogs, v, 0), (asset, 0, v)]
    return post_entry(db, b["issue"], f"Invoice {number} — {b['cust']['name']}", lines, "invoice", inv_id, uid)


def create_invoice(db, body, uid):
    b = build_invoice(db, body)
    co = db.execute("SELECT invoice_prefix, next_invoice FROM company WHERE id=1").fetchone()
    number = f"{co['invoice_prefix']}{co['next_invoice']}"
    db.execute("UPDATE company SET next_invoice=next_invoice+1 WHERE id=1")
    cur = db.execute(
        "INSERT INTO invoices(number,customer_id,issue_date,due_date,subtotal,taxable,tax_rate,tax,total,notes,project_id,created_by,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (number, b["cust"]["id"], b["issue"], b["due"], b["subtotal"], b["taxable"], b["rate"], b["tax"], b["total"], b["notes"], b["project_id"], uid, now()))
    iid = cur.lastrowid
    db.executemany(INV_ITEM_SQL, [(iid,) + it for it in b["items"]])
    jid = post_invoice_entry(db, iid, number, b, uid)
    db.execute("UPDATE invoices SET journal_id=? WHERE id=?", (jid, iid))
    return iid


def build_bill(db, body):
    v = db.execute("SELECT * FROM contacts WHERE id=? AND kind='vendor'", (body.get("vendor_id"),)).fetchone()
    if not v:
        raise ApiError(400, "Select a vendor")
    bd = pdate(need(body, "bill_date", "Bill date"), "Bill date")
    due = pdate(body.get("due_date") or (date.fromisoformat(bd) + timedelta(days=v["terms_days"])).isoformat(), "Due date")
    raw = body.get("items") or []
    if not raw:
        raise ApiError(400, "Add at least one line item")
    items, stock, total = [], [], 0
    for i, it in enumerate(raw, 1):
        item = get_item(db, it.get("item_id"), f"Line {i} product")
        desc = str(it.get("description") or (item["name"] if item else "")).strip()
        if not desc:
            raise ApiError(400, f"Line {i}: description is required")
        amt = to_cents(it.get("amount", 0), f"Line {i} amount")
        if amt <= 0:
            raise ApiError(400, f"Line {i}: amount must be greater than zero")
        qty = None
        if item and item["kind"] == "inventory":
            qty = float(dec(it.get("qty") or 0, f"Line {i} quantity"))
            if qty <= 0:
                raise ApiError(400, f"Line {i}: enter the quantity received for {item['name']}")
            acc_id = item["asset_account_id"] or ensure_account(db, "1200", "Inventory", "asset", "inventory")
            stock.append((item["id"], qty, amt))
        else:
            acc_id = it.get("account_id")
        acc = get_account(db, acc_id, ("expense", "asset"), f"Line {i} category")
        total += amt
        items.append((desc[:300], amt, acc["id"], item["id"] if item else None, qty))
    return dict(v=v, bd=bd, due=due, items=items, stock=stock, total=total, project_id=check_project(db, body.get("project_id")),
                ref=text(body, "vendor_ref", 80), notes=text(body, "notes", 2000))


BILL_ITEM_SQL = "INSERT INTO bill_items(bill_id,description,amount,account_id,item_id,qty) VALUES(?,?,?,?,?,?)"


def post_bill_entry(db, bid, number, b, uid):
    by_acc = {}
    for _, amt, acc, _, _ in b["items"]:
        by_acc[acc] = by_acc.get(acc, 0) + amt
    lines = [(a, amt, 0) for a, amt in by_acc.items()] + [(sys_account(db, "ap"), 0, b["total"])]
    for iid, q, amt in b["stock"]:
        stock_in(db, iid, q, amt, b["bd"], "bill", bid)
    return post_entry(db, b["bd"], f"Bill {number} — {b['v']['name']}", lines, "bill", bid, uid)


def create_bill(db, body, uid):
    b = build_bill(db, body)
    co = db.execute("SELECT bill_prefix, next_bill FROM company WHERE id=1").fetchone()
    number = f"{co['bill_prefix']}{co['next_bill']:04d}"
    db.execute("UPDATE company SET next_bill=next_bill+1 WHERE id=1")
    cur = db.execute(
        "INSERT INTO bills(number,vendor_ref,vendor_id,bill_date,due_date,total,notes,project_id,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (number, b["ref"], b["v"]["id"], b["bd"], b["due"], b["total"], b["notes"], b["project_id"], uid, now()))
    bid = cur.lastrowid
    db.executemany(BILL_ITEM_SQL, [(bid,) + it for it in b["items"]])
    jid = post_bill_entry(db, bid, number, b, uid)
    db.execute("UPDATE bills SET journal_id=? WHERE id=?", (jid, bid))
    return bid


def record_payment(db, kind, doc_id, body, uid):
    tbl = "invoices" if kind == "invoice" else "bills"
    doc = db.execute(f"SELECT * FROM {tbl} WHERE id=?", (doc_id,)).fetchone()
    if not doc:
        raise ApiError(404, "Document not found")
    if doc["voided"]:
        raise ApiError(409, "This document is void")
    d = pdate(need(body, "date", "Payment date"), "Payment date")
    amt = to_cents(need(body, "amount", "Amount"))
    if amt <= 0:
        raise ApiError(400, "Amount must be greater than zero")
    bal = doc["total"] - doc["paid"]
    if amt > bal:
        raise ApiError(400, f"Amount exceeds the balance due (${D(bal):,.2f})")
    acc = get_account(db, body.get("account_id"), ("bank", "cash", "undeposited") if kind == "invoice" else ("bank", "creditcard", "cash"),
                      "Deposit account" if kind == "invoice" else "Paid from account")
    method = text(body, "method", 30)
    if kind == "invoice":
        who = db.execute("SELECT name FROM contacts WHERE id=?", (doc["customer_id"],)).fetchone()["name"]
        lines, memo, src = [(acc["id"], amt, 0), (sys_account(db, "ar"), 0, amt)], f"Payment on {doc['number']} — {who}", "invoice_payment"
    else:
        who = db.execute("SELECT name FROM contacts WHERE id=?", (doc["vendor_id"],)).fetchone()["name"]
        lines, memo, src = [(sys_account(db, "ap"), amt, 0), (acc["id"], 0, amt)], f"Payment of {doc['number']} — {who}", "bill_payment"
    cur = db.execute("INSERT INTO payments(kind,doc_id,date,amount,account_id,method,reference,memo,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (kind, doc_id, d, amt, acc["id"], method, text(body, "reference", 80), text(body, "memo", 300), uid, now()))
    pid = cur.lastrowid
    jid = post_entry(db, d, memo, lines, src, pid, uid)
    db.execute("UPDATE payments SET journal_id=? WHERE id=?", (jid, pid))
    refresh_paid(db, kind, doc_id)
    return pid


def create_expense(db, body, uid):
    d = pdate(need(body, "date", "Date"))
    amt = to_cents(need(body, "amount", "Amount"))
    if amt <= 0:
        raise ApiError(400, "Amount must be greater than zero")
    cat = get_account(db, body.get("account_id"), ("expense", "asset"), "Category")
    pay = get_account(db, body.get("pay_account_id"), ("bank", "creditcard", "cash"), "Paid from")
    vid = body.get("vendor_id") or None
    if vid and not db.execute("SELECT 1 FROM contacts WHERE id=? AND kind='vendor'", (vid,)).fetchone():
        raise ApiError(400, "Vendor not found")
    payee = text(body, "payee", 120)
    cur = db.execute("INSERT INTO expenses(date,vendor_id,payee,account_id,pay_account_id,amount,reference,memo,project_id,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     (d, vid, payee, cat["id"], pay["id"], amt, text(body, "reference", 80), text(body, "memo", 300), check_project(db, body.get("project_id")), uid, now()))
    eid = cur.lastrowid
    who = payee or (db.execute("SELECT name FROM contacts WHERE id=?", (vid,)).fetchone()["name"] if vid else "Expense")
    jid = post_entry(db, d, f"{who} — {cat['name']}", [(cat["id"], amt, 0), (pay["id"], 0, amt)], "expense", eid, uid)
    db.execute("UPDATE expenses SET journal_id=? WHERE id=?", (jid, eid))
    return eid


# --------------------------------------------------------------------------- routing

ROUTES = []


def route(method, pattern, role="auth"):
    rx = re.compile("^" + re.sub(r":(\w+)", r"(?P<\1>[^/]+)", pattern) + "$")

    def deco(fn):
        ROUTES.append((method, rx, fn, role))
        return fn
    return deco


class Ctx:
    def __init__(self, db, user, body, q, p, ip, reg=None, book=None):
        self.db, self.user, self.body, self.q, self.p, self.ip = db, user, body, q, p, ip
        self.reg, self.book = reg, book
        self.set_cookie = None
        self.clear_cookie = False

    def qs(self, k, default=None):
        v = self.q.get(k)
        return v[0] if v else default

    @property
    def uid(self):
        return self.user["id"] if self.user else None


_FAILS = {}


def new_session(reg, uid):
    tok = secrets.token_urlsafe(32)
    reg.execute("INSERT INTO sessions(token_hash,user_id,expires) VALUES(?,?,?)",
                (hashlib.sha256(tok.encode()).hexdigest(), uid, time.time() + SESSION_TTL))
    reg.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))
    return tok


def user_out(u):
    keys = u.keys()
    return {"id": u["id"], "email": u["email"], "name": u["name"], "role": u["role"] if "role" in keys else None, "active": bool(u["active"]) if "active" in keys else True}


def books_out(reg, uid):
    return [{"id": b["id"], "name": b["name"], "kind": b["kind"], "role": b["role"]} for b in user_books(reg, uid)]


def company_out(db):
    r = db.execute("SELECT * FROM company WHERE id=1").fetchone()
    return dict(r) if r else None


# ---- auth

@route("GET", "/api/status", "public")
def r_status(c):
    n = c.reg.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    out = {"setup_required": n == 0, "user": None, "company": None, "books": [], "book": None}
    if c.user:
        out["user"] = user_out(c.user)
        out["books"] = books_out(c.reg, c.user["id"])
        if c.book and c.db is not None:
            out["book"] = {"id": c.book["id"], "name": c.book["name"], "kind": c.book["kind"], "role": c.book["role"]}
            out["company"] = company_out(c.db)
    return out


@route("POST", "/api/auth/setup", "public")
def r_setup(c):
    if c.reg.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        raise ApiError(403, "Setup has already been completed")
    b = c.body
    name, email, pw, co = need(b, "name", "Your name"), need(b, "email", "Email").lower(), need(b, "password", "Password"), need(b, "company_name", "Name")
    kind = b.get("kind") or "business"
    if kind not in ("business", "household"):
        raise ApiError(400, "Choose business or family books")
    if not valid_email(email):
        raise ApiError(400, "Enter a valid email address")
    if len(str(pw)) < 8:
        raise ApiError(400, "Password must be at least 8 characters")
    uid = c.reg.execute("INSERT INTO users(email,name,pw_hash,created_at) VALUES(?,?,?,?)", (email, name, hash_pw(pw), now())).lastrowid
    book = create_book(c.reg, co, kind, uid)
    c.reg.commit()
    db = book_connect(book)
    try:
        seed_book(db, co, kind, text(b, "state", 2), float(b.get("default_tax_rate") or 0))
        user = {"id": uid, "email": email, "name": name, "role": "admin", "active": 1}
        ensure_book_user(db, user, "admin")
        audit(db, user, "setup", "company", 1, co)
        db.commit()
        company = company_out(db)
    finally:
        db.close()
    c.set_cookie = new_session(c.reg, uid)
    return {"user": user_out(user), "company": company, "books": books_out(c.reg, uid)}


@route("POST", "/api/auth/login", "public")
def r_login(c):
    email = str(c.body.get("email") or "").strip().lower()
    key = (c.ip, email)
    cnt, first = _FAILS.get(key, (0, time.time()))
    if cnt >= 5 and time.time() - first < 300:
        raise ApiError(429, "Too many failed attempts. Try again in a few minutes.")
    u = c.reg.execute("SELECT * FROM users WHERE email=? AND active=1", (email,)).fetchone()
    ok = check_pw(str(c.body.get("password") or ""), u["pw_hash"]) if u else (check_pw("x", hash_pw("y")) and False)
    if not ok:
        _FAILS[key] = (cnt + 1, first if cnt else time.time())
        raise ApiError(401, "Incorrect email or password")
    _FAILS.pop(key, None)
    c.set_cookie = new_session(c.reg, u["id"])
    return {"user": user_out(u), "books": books_out(c.reg, u["id"])}


@route("POST", "/api/auth/logout", "public")
def r_logout(c):
    c.clear_cookie = True
    return {"ok": True}


@route("POST", "/api/auth/password", "session")
def r_password(c):
    cur, new = str(c.body.get("current_password") or ""), str(c.body.get("new_password") or "")
    u = c.reg.execute("SELECT * FROM users WHERE id=?", (c.uid,)).fetchone()
    if not check_pw(cur, u["pw_hash"]):
        raise ApiError(400, "Current password is incorrect")
    if len(new) < 8:
        raise ApiError(400, "New password must be at least 8 characters")
    c.reg.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_pw(new), c.uid))
    return {"ok": True}


# ---- books: several separate ledgers (companies, family) under one login

@route("GET", "/api/books", "session")
def r_books(c):
    return books_out(c.reg, c.uid)


@route("POST", "/api/books", "session")
def r_book_new(c):
    name = need(c.body, "name", "Name")
    if len(name) > 80:
        raise ApiError(400, "Name is too long")
    kind = c.body.get("kind") or "business"
    if kind not in ("business", "household"):
        raise ApiError(400, "Choose business or family books")
    book = create_book(c.reg, name, kind, c.uid)
    c.reg.commit()
    db = book_connect(book)
    try:
        seed_book(db, name, kind, text(c.body, "state", 2), float(c.body.get("default_tax_rate") or 0))
        user = {"id": c.uid, "email": c.user["email"], "name": c.user["name"]}
        ensure_book_user(db, user, "admin")
        audit(db, dict(user, role="admin"), "book_create", "company", 1, f"{name} ({kind})")
        db.commit()
    finally:
        db.close()
    return {"id": book["id"], "name": name, "kind": kind, "role": "admin"}


@route("POST", "/api/books/:id/archive", "session")
def r_book_archive(c):
    bid = int(c.p["id"])
    mine = {b["id"]: b for b in user_books(c.reg, c.uid)}
    if bid not in mine or mine[bid]["role"] != "admin":
        raise ApiError(403, "Only an admin of that book can archive it")
    if len(mine) < 2:
        raise ApiError(409, "This is your only book. Create another one first.")
    c.reg.execute("UPDATE books SET archived=1 WHERE id=?", (bid,))
    return {"ok": True}


# ---- people in the current book (a person can belong to several books, with a different role in each)

def book_people(c):
    return rows(c.reg.execute("SELECT u.id, u.email, u.name, m.role, (m.active AND u.active) AS active FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.book_id=? ORDER BY u.name COLLATE NOCASE", (c.book["id"],)))


@route("GET", "/api/users", "admin")
def r_users(c):
    return [dict(p, active=bool(p["active"])) for p in book_people(c)]


@route("POST", "/api/users", "admin")
def r_user_new(c):
    b = c.body
    email, name = need(b, "email", "Email").lower(), need(b, "name", "Name")
    role = b.get("role", "viewer")
    if role not in ("admin", "accountant", "viewer"):
        raise ApiError(400, "Invalid role")
    if not valid_email(email):
        raise ApiError(400, "Enter a valid email address")
    u = c.reg.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if u:  # already has a login (maybe from another book): just give access to this one
        if c.reg.execute("SELECT 1 FROM memberships WHERE user_id=? AND book_id=?", (u["id"], c.book["id"])).fetchone():
            raise ApiError(409, "That person is already in this book")
        uid = u["id"]
    else:
        pw = str(need(b, "password", "Password"))
        if len(pw) < 8:
            raise ApiError(400, "Password must be at least 8 characters")
        uid = c.reg.execute("INSERT INTO users(email,name,pw_hash,created_at) VALUES(?,?,?,?)", (email, name, hash_pw(pw), now())).lastrowid
    c.reg.execute("INSERT INTO memberships(user_id,book_id,role) VALUES(?,?,?)", (uid, c.book["id"], role))
    audit(c.db, c.user, "user_create", "user", uid, f"{email} ({role})" + (" — existing login added to this book" if u else ""))
    return {"id": uid, "existing": bool(u)}


@route("PUT", "/api/users/:id", "admin")
def r_user_upd(c):
    uid = int(c.p["id"])
    m = c.reg.execute("SELECT m.*, u.email FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.user_id=? AND m.book_id=?", (uid, c.book["id"])).fetchone()
    if not m:
        raise ApiError(404, "That person is not in this book")
    role = c.body.get("role", m["role"])
    active = 1 if c.body.get("active", bool(m["active"])) else 0
    if role not in ("admin", "accountant", "viewer"):
        raise ApiError(400, "Invalid role")
    if uid == c.uid and (role != "admin" or not active):
        raise ApiError(400, "You cannot remove your own admin access")
    c.reg.execute("UPDATE memberships SET role=?, active=? WHERE user_id=? AND book_id=?", (role, active, uid, c.book["id"]))
    if c.body.get("password"):
        if len(str(c.body["password"])) < 8:
            raise ApiError(400, "Password must be at least 8 characters")
        mine = {b["id"] for b in user_books(c.reg, c.uid) if b["role"] == "admin"}
        theirs = {r[0] for r in c.reg.execute("SELECT book_id FROM memberships WHERE user_id=? AND active=1", (uid,)).fetchall()}
        if not theirs <= mine:
            raise ApiError(403, "This person also uses books you do not administer, so only they can change their password.")
        c.reg.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_pw(str(c.body["password"])), uid))
    audit(c.db, c.user, "user_update", "user", uid, f"{m['email']} role={role} active={active}")
    return {"ok": True}


@route("GET", "/api/company")
def r_company(c):
    return company_out(c.db)


@route("PUT", "/api/company", "admin")
def r_company_upd(c):
    b = c.body
    name = need(b, "name", "Name")
    fy = int(b.get("fiscal_year_start") or 1)
    if not 1 <= fy <= 12:
        raise ApiError(400, "Fiscal year start must be 1-12")
    rate = float(dec(b.get("default_tax_rate") or 0, "Tax rate"))
    lock = pdate(b["lock_date"], "Lock date") if b.get("lock_date") else None
    c.db.execute(
        "UPDATE company SET name=?,legal_name=?,ein=?,address=?,city=?,state=?,zip=?,phone=?,email=?,website=?,fiscal_year_start=?,"
        "default_tax_rate=?,default_terms=?,invoice_prefix=?,bill_prefix=?,lock_date=?,invoice_footer=? WHERE id=1",
        (name, text(b, "legal_name", 150), text(b, "ein", 20), text(b, "address", 200), text(b, "city", 80), text(b, "state", 2),
         text(b, "zip", 10), text(b, "phone", 30), text(b, "email", 120), text(b, "website", 120), fy, rate,
         int(b.get("default_terms") or 30), text(b, "invoice_prefix", 10) or "INV-", text(b, "bill_prefix", 10) or "BILL-", lock,
         text(b, "invoice_footer", 500)))
    c.reg.execute("UPDATE books SET name=? WHERE id=?", (name, c.book["id"]))
    audit(c.db, c.user, "company_update", "company", 1)
    return company_out(c.db)


# ---- accounts

@route("GET", "/api/accounts")
def r_accounts(c):
    out = []
    for a in account_balances(c.db):
        out.append({"id": a["id"], "code": a["code"], "name": a["name"], "type": a["type"], "subtype": a["subtype"],
                    "active": bool(a["active"]), "balance": D(a["balance"]),
                    "is_system": bool(c.db.execute("SELECT is_system FROM accounts WHERE id=?", (a["id"],)).fetchone()[0])})
    return out


@route("POST", "/api/accounts", "write")
def r_account_new(c):
    b = c.body
    code, name, typ = str(need(b, "code", "Account number")), need(b, "name", "Name"), b.get("type")
    if typ not in ("asset", "liability", "equity", "revenue", "expense"):
        raise ApiError(400, "Choose an account type")
    if not re.fullmatch(r"[0-9A-Za-z.\-]{2,10}", code):
        raise ApiError(400, "Account number must be 2-10 letters, digits, dots or dashes")
    if c.db.execute("SELECT 1 FROM accounts WHERE code=?", (code,)).fetchone():
        raise ApiError(409, "That account number is already in use")
    sub = b.get("subtype") or {"expense": "opex", "revenue": "sales"}.get(typ, "other")
    cur = c.db.execute("INSERT INTO accounts(code,name,type,subtype) VALUES(?,?,?,?)", (code, name, typ, sub))
    audit(c.db, c.user, "account_create", "account", cur.lastrowid, f"{code} {name}")
    return {"id": cur.lastrowid}


@route("PUT", "/api/accounts/:id", "write")
def r_account_upd(c):
    aid = int(c.p["id"])
    a = c.db.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
    if not a:
        raise ApiError(404, "Account not found")
    name = need(c.body, "name", "Name")
    active = 1 if c.body.get("active", True) else 0
    if a["is_system"] and not active:
        raise ApiError(400, "System accounts cannot be deactivated")
    code = str(c.body.get("code") or a["code"])
    if code != a["code"]:
        if a["is_system"]:
            raise ApiError(400, "System account numbers cannot be changed")
        if c.db.execute("SELECT 1 FROM accounts WHERE code=? AND id<>?", (code, aid)).fetchone():
            raise ApiError(409, "That account number is already in use")
    c.db.execute("UPDATE accounts SET code=?, name=?, active=? WHERE id=?", (code, name, active, aid))
    audit(c.db, c.user, "account_update", "account", aid, f"{code} {name}")
    return {"ok": True}


# ---- contacts

CONTACT_FIELDS = ("name", "email", "phone", "address", "city", "state", "zip", "tax_id", "notes")


def contact_out(db, r, today):
    d = dict(r)
    if r["kind"] == "customer":
        t = db.execute("SELECT COALESCE(SUM(total-paid),0), COALESCE(SUM(CASE WHEN due_date<? THEN total-paid ELSE 0 END),0) FROM invoices WHERE customer_id=? AND voided=0", (today, r["id"])).fetchone()
    else:
        t = db.execute("SELECT COALESCE(SUM(total-paid),0), COALESCE(SUM(CASE WHEN due_date<? THEN total-paid ELSE 0 END),0) FROM bills WHERE vendor_id=? AND voided=0", (today, r["id"])).fetchone()
    d["balance"], d["overdue"] = D(t[0]), D(t[1])
    d["tax_exempt"], d["is_1099"], d["active"] = bool(d["tax_exempt"]), bool(d["is_1099"]), bool(d["active"])
    return d


@route("GET", "/api/contacts")
def r_contacts(c):
    kind, q = c.qs("kind"), (c.qs("q") or "").lower()
    sql, args = "SELECT * FROM contacts WHERE 1=1", []
    if kind in ("customer", "vendor"):
        sql += " AND kind=?"
        args.append(kind)
    if c.qs("active") == "1":
        sql += " AND active=1"
    out = [contact_out(c.db, r, today_s()) for r in c.db.execute(sql + " ORDER BY name COLLATE NOCASE", args).fetchall()]
    if q:
        out = [x for x in out if q in (x["name"] or "").lower() or q in (x["email"] or "").lower()]
    return out


def contact_values(b, existing=None):
    name = need(b, "name", "Name")
    email = text(b, "email", 120)
    if email and not valid_email(email):
        raise ApiError(400, "Enter a valid email address")
    vals = [name] + [text(b, f, 300) for f in CONTACT_FIELDS[1:]]
    vals[1] = email
    return vals, int(b.get("terms_days") if b.get("terms_days") not in (None, "") else 30), 1 if b.get("tax_exempt") else 0, 1 if b.get("is_1099") else 0


@route("POST", "/api/contacts", "write")
def r_contact_new(c):
    kind = c.body.get("kind")
    if kind not in ("customer", "vendor"):
        raise ApiError(400, "Contact type must be customer or vendor")
    vals, terms, exempt, is1099 = contact_values(c.body)
    cur = c.db.execute(
        f"INSERT INTO contacts(kind,{','.join(CONTACT_FIELDS)},terms_days,tax_exempt,is_1099,created_at) VALUES(?,{','.join('?' * len(CONTACT_FIELDS))},?,?,?,?)",
        [kind] + vals + [terms, exempt, is1099, now()])
    c.db.execute("UPDATE contacts SET tax_rate_id=? WHERE id=?", (c.body.get("tax_rate_id") or None, cur.lastrowid))
    audit(c.db, c.user, "contact_create", "contact", cur.lastrowid, vals[0])
    return {"id": cur.lastrowid}


@route("GET", "/api/contacts/:id")
def r_contact_get(c):
    r = c.db.execute("SELECT * FROM contacts WHERE id=?", (c.p["id"],)).fetchone()
    if not r:
        raise ApiError(404, "Contact not found")
    d = contact_out(c.db, r, today_s())
    if r["kind"] == "customer":
        d["documents"] = [doc_out(x, today_s()) for x in c.db.execute("SELECT * FROM invoices WHERE customer_id=? ORDER BY issue_date DESC, id DESC", (r["id"],)).fetchall()]
    else:
        d["documents"] = [doc_out(x, today_s()) for x in c.db.execute("SELECT * FROM bills WHERE vendor_id=? ORDER BY bill_date DESC, id DESC", (r["id"],)).fetchall()]
    return d


@route("PUT", "/api/contacts/:id", "write")
def r_contact_upd(c):
    r = c.db.execute("SELECT * FROM contacts WHERE id=?", (c.p["id"],)).fetchone()
    if not r:
        raise ApiError(404, "Contact not found")
    vals, terms, exempt, is1099 = contact_values(c.body)
    active = 1 if c.body.get("active", True) else 0
    c.db.execute(f"UPDATE contacts SET {','.join(f + '=?' for f in CONTACT_FIELDS)},terms_days=?,tax_exempt=?,is_1099=?,active=? WHERE id=?",
                 vals + [terms, exempt, is1099, active, r["id"]])
    c.db.execute("UPDATE contacts SET tax_rate_id=? WHERE id=?", (c.body.get("tax_rate_id") or None, r["id"]))
    audit(c.db, c.user, "contact_update", "contact", r["id"], vals[0])
    return {"ok": True}


@route("DELETE", "/api/contacts/:id", "write")
def r_contact_del(c):
    r = c.db.execute("SELECT * FROM contacts WHERE id=?", (c.p["id"],)).fetchone()
    if not r:
        raise ApiError(404, "Contact not found")
    used = c.db.execute("SELECT (SELECT COUNT(*) FROM invoices WHERE customer_id=?)+(SELECT COUNT(*) FROM bills WHERE vendor_id=?)+(SELECT COUNT(*) FROM expenses WHERE vendor_id=?)",
                        (r["id"], r["id"], r["id"])).fetchone()[0]
    if used:
        c.db.execute("UPDATE contacts SET active=0 WHERE id=?", (r["id"],))
        audit(c.db, c.user, "contact_deactivate", "contact", r["id"], r["name"])
        return {"ok": True, "deactivated": True}
    c.db.execute("DELETE FROM contacts WHERE id=?", (r["id"],))
    audit(c.db, c.user, "contact_delete", "contact", r["id"], r["name"])
    return {"ok": True}


# ---- invoices

@route("GET", "/api/invoices")
def r_invoices(c):
    sql = "SELECT i.*, c.name AS customer_name FROM invoices i JOIN contacts c ON c.id=i.customer_id WHERE 1=1"
    args = []
    if c.qs("customer_id"):
        sql += " AND i.customer_id=?"
        args.append(c.qs("customer_id"))
    out = [doc_out(r, today_s()) for r in c.db.execute(sql + " ORDER BY i.issue_date DESC, i.id DESC LIMIT 1000", args).fetchall()]
    st, q = c.qs("status"), (c.qs("q") or "").lower()
    if st:
        out = [x for x in out if x["status"] == st or (st == "unpaid" and x["status"] in ("open", "partial", "overdue"))]
    if q:
        out = [x for x in out if q in x["number"].lower() or q in x["customer_name"].lower()]
    return out


def invoice_detail(db, iid):
    r = db.execute("SELECT i.*, c.name AS customer_name, c.email AS customer_email, c.address AS customer_address, c.city AS customer_city, "
                   "c.state AS customer_state, c.zip AS customer_zip FROM invoices i JOIN contacts c ON c.id=i.customer_id WHERE i.id=?", (iid,)).fetchone()
    if not r:
        raise ApiError(404, "Invoice not found")
    d = doc_out(r, today_s())
    d["items"] = [dict(x, amount=D(x["amount"]), taxable=bool(x["taxable"])) for x in db.execute("SELECT * FROM invoice_items WHERE invoice_id=? ORDER BY id", (iid,)).fetchall()]
    d["payments"] = pay_out(db, "invoice", iid)
    return d


@route("GET", "/api/invoices/:id")
def r_invoice_get(c):
    d = invoice_detail(c.db, c.p["id"])
    if d.get("project_id"):
        d["job"] = job_summary(c.db, d["project_id"])
    d["company"] = company_out(c.db)
    return d


def job_summary(db, pid):
    r = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not r:
        return None
    st = project_stats(db, pid)
    chg = db.execute("SELECT COALESCE(SUM(amount),0) FROM job_changes WHERE project_id=? AND status='approved'", (pid,)).fetchone()[0]
    return {"id": r["id"], "name": r["name"], "address": r["address"], "contract": st["contract"], "original_contract": D(r["contract"] - chg), "changes": D(chg), "billed": st["billed"], "collected": st["collected"],
            "owed": st["owed_by_customer"], "to_bill": st["to_bill"], "percent": st["percent_complete"], "retainage_held": st["retainage_held"], "retainage_pct": r["retainage_pct"]}


@route("POST", "/api/invoices", "write")
def r_invoice_new(c):
    iid = create_invoice(c.db, c.body, c.uid)
    n = c.db.execute("SELECT number,total FROM invoices WHERE id=?", (iid,)).fetchone()
    audit(c.db, c.user, "invoice_create", "invoice", iid, f"{n['number']} ${D(n['total']):,.2f}")
    return {"id": iid}


@route("PUT", "/api/invoices/:id", "write")
def r_invoice_upd(c):
    iid = int(c.p["id"])
    inv = c.db.execute("SELECT * FROM invoices WHERE id=?", (iid,)).fetchone()
    if not inv:
        raise ApiError(404, "Invoice not found")
    if inv["voided"]:
        raise ApiError(409, "Void invoices cannot be edited")
    if c.db.execute("SELECT COUNT(*) FROM payments WHERE kind='invoice' AND doc_id=? AND voided=0", (iid,)).fetchone()[0]:
        raise ApiError(409, "This invoice has payments. Void the payments first, then edit.")
    b = build_invoice(c.db, c.body)
    reverse_entry(c.db, inv["journal_id"], f"Edit of {inv['number']} (reversal)", "void", iid, c.uid)
    stock_reverse(c.db, "invoice", iid)
    c.db.execute("DELETE FROM invoice_items WHERE invoice_id=?", (iid,))
    c.db.executemany(INV_ITEM_SQL, [(iid,) + it for it in b["items"]])
    jid = post_invoice_entry(c.db, iid, inv["number"], b, c.uid)
    c.db.execute("UPDATE invoices SET customer_id=?,issue_date=?,due_date=?,subtotal=?,taxable=?,tax_rate=?,tax=?,total=?,notes=?,project_id=?,journal_id=? WHERE id=?",
                 (b["cust"]["id"], b["issue"], b["due"], b["subtotal"], b["taxable"], b["rate"], b["tax"], b["total"], b["notes"], b["project_id"], jid, iid))
    audit(c.db, c.user, "invoice_update", "invoice", iid, inv["number"])
    return {"id": iid}


@route("POST", "/api/invoices/:id/void", "write")
def r_invoice_void(c):
    iid = int(c.p["id"])
    inv = c.db.execute("SELECT * FROM invoices WHERE id=?", (iid,)).fetchone()
    if not inv:
        raise ApiError(404, "Invoice not found")
    if inv["voided"]:
        raise ApiError(409, "Invoice is already void")
    if c.db.execute("SELECT COUNT(*) FROM payments WHERE kind='invoice' AND doc_id=? AND voided=0", (iid,)).fetchone()[0]:
        raise ApiError(409, "This invoice has payments. Void the payments first.")
    reverse_entry(c.db, inv["journal_id"], f"Void {inv['number']}", "void", iid, c.uid)
    stock_reverse(c.db, "invoice", iid)
    c.db.execute("UPDATE invoices SET voided=1 WHERE id=?", (iid,))
    audit(c.db, c.user, "invoice_void", "invoice", iid, inv["number"])
    return {"ok": True}


@route("POST", "/api/invoices/:id/payments", "write")
def r_invoice_pay(c):
    pid = record_payment(c.db, "invoice", int(c.p["id"]), c.body, c.uid)
    audit(c.db, c.user, "payment_create", "payment", pid, f"invoice {c.p['id']} ${c.body.get('amount')}")
    return {"id": pid}


# ---- bills

@route("GET", "/api/bills")
def r_bills(c):
    sql = "SELECT b.*, c.name AS vendor_name FROM bills b JOIN contacts c ON c.id=b.vendor_id WHERE 1=1"
    args = []
    if c.qs("vendor_id"):
        sql += " AND b.vendor_id=?"
        args.append(c.qs("vendor_id"))
    out = [doc_out(r, today_s()) for r in c.db.execute(sql + " ORDER BY b.bill_date DESC, b.id DESC LIMIT 1000", args).fetchall()]
    st, q = c.qs("status"), (c.qs("q") or "").lower()
    if st:
        out = [x for x in out if x["status"] == st or (st == "unpaid" and x["status"] in ("open", "partial", "overdue"))]
    if q:
        out = [x for x in out if q in x["number"].lower() or q in x["vendor_name"].lower() or q in (x["vendor_ref"] or "").lower()]
    return out


def bill_detail(db, bid):
    r = db.execute("SELECT b.*, c.name AS vendor_name FROM bills b JOIN contacts c ON c.id=b.vendor_id WHERE b.id=?", (bid,)).fetchone()
    if not r:
        raise ApiError(404, "Bill not found")
    d = doc_out(r, today_s())
    d["items"] = [dict(x, amount=D(x["amount"])) for x in db.execute(
        "SELECT bi.*, a.name AS account_name FROM bill_items bi JOIN accounts a ON a.id=bi.account_id WHERE bill_id=? ORDER BY bi.id", (bid,)).fetchall()]
    d["payments"] = pay_out(db, "bill", bid)
    return d


@route("GET", "/api/bills/:id")
def r_bill_get(c):
    return bill_detail(c.db, c.p["id"])


@route("POST", "/api/bills", "write")
def r_bill_new(c):
    bid = create_bill(c.db, c.body, c.uid)
    n = c.db.execute("SELECT number,total FROM bills WHERE id=?", (bid,)).fetchone()
    audit(c.db, c.user, "bill_create", "bill", bid, f"{n['number']} ${D(n['total']):,.2f}")
    return {"id": bid}


@route("PUT", "/api/bills/:id", "write")
def r_bill_upd(c):
    bid = int(c.p["id"])
    bill = c.db.execute("SELECT * FROM bills WHERE id=?", (bid,)).fetchone()
    if not bill:
        raise ApiError(404, "Bill not found")
    if bill["voided"]:
        raise ApiError(409, "Void bills cannot be edited")
    if c.db.execute("SELECT COUNT(*) FROM payments WHERE kind='bill' AND doc_id=? AND voided=0", (bid,)).fetchone()[0]:
        raise ApiError(409, "This bill has payments. Void the payments first, then edit.")
    b = build_bill(c.db, c.body)
    reverse_entry(c.db, bill["journal_id"], f"Edit of {bill['number']} (reversal)", "void", bid, c.uid)
    stock_reverse(c.db, "bill", bid)
    c.db.execute("DELETE FROM bill_items WHERE bill_id=?", (bid,))
    c.db.executemany(BILL_ITEM_SQL, [(bid,) + it for it in b["items"]])
    jid = post_bill_entry(c.db, bid, bill["number"], b, c.uid)
    c.db.execute("UPDATE bills SET vendor_id=?,vendor_ref=?,bill_date=?,due_date=?,total=?,notes=?,project_id=?,journal_id=? WHERE id=?",
                 (b["v"]["id"], b["ref"], b["bd"], b["due"], b["total"], b["notes"], b["project_id"], jid, bid))
    audit(c.db, c.user, "bill_update", "bill", bid, bill["number"])
    return {"id": bid}


@route("POST", "/api/bills/:id/void", "write")
def r_bill_void(c):
    bid = int(c.p["id"])
    bill = c.db.execute("SELECT * FROM bills WHERE id=?", (bid,)).fetchone()
    if not bill:
        raise ApiError(404, "Bill not found")
    if bill["voided"]:
        raise ApiError(409, "Bill is already void")
    if c.db.execute("SELECT COUNT(*) FROM payments WHERE kind='bill' AND doc_id=? AND voided=0", (bid,)).fetchone()[0]:
        raise ApiError(409, "This bill has payments. Void the payments first.")
    reverse_entry(c.db, bill["journal_id"], f"Void {bill['number']}", "void", bid, c.uid)
    stock_reverse(c.db, "bill", bid)
    c.db.execute("UPDATE bills SET voided=1 WHERE id=?", (bid,))
    audit(c.db, c.user, "bill_void", "bill", bid, bill["number"])
    return {"ok": True}


@route("POST", "/api/bills/:id/payments", "write")
def r_bill_pay(c):
    pid = record_payment(c.db, "bill", int(c.p["id"]), c.body, c.uid)
    audit(c.db, c.user, "payment_create", "payment", pid, f"bill {c.p['id']} ${c.body.get('amount')}")
    return {"id": pid}


@route("POST", "/api/payments/:id/void", "write")
def r_payment_void(c):
    p = c.db.execute("SELECT * FROM payments WHERE id=?", (c.p["id"],)).fetchone()
    if not p:
        raise ApiError(404, "Payment not found")
    if p["voided"]:
        raise ApiError(409, "Payment is already void")
    reverse_entry(c.db, p["journal_id"], "Void payment", "void", p["id"], c.uid)
    c.db.execute("UPDATE payments SET voided=1 WHERE id=?", (p["id"],))
    refresh_paid(c.db, p["kind"], p["doc_id"])
    audit(c.db, c.user, "payment_void", "payment", p["id"], f"{p['kind']} {p['doc_id']}")
    return {"ok": True}


# ---- expenses

@route("GET", "/api/expenses")
def r_expenses(c):
    sql = ("SELECT e.*, a.name AS category, p.name AS paid_from, COALESCE(v.name, e.payee, '') AS payee_name FROM expenses e "
           "JOIN accounts a ON a.id=e.account_id JOIN accounts p ON p.id=e.pay_account_id LEFT JOIN contacts v ON v.id=e.vendor_id WHERE 1=1")
    args = []
    if c.qs("start"):
        sql += " AND e.date>=?"
        args.append(c.qs("start"))
    if c.qs("end"):
        sql += " AND e.date<=?"
        args.append(c.qs("end"))
    out = rows(c.db.execute(sql + " ORDER BY e.date DESC, e.id DESC LIMIT 2000", args))
    q = (c.qs("q") or "").lower()
    for e in out:
        e["amount"] = D(e["amount"])
    if q:
        out = [e for e in out if q in (e["payee_name"] or "").lower() or q in (e["category"] or "").lower() or q in (e["memo"] or "").lower()]
    return out


@route("POST", "/api/expenses", "write")
def r_expense_new(c):
    eid = create_expense(c.db, c.body, c.uid)
    audit(c.db, c.user, "expense_create", "expense", eid, f"${c.body.get('amount')}")
    return {"id": eid}


@route("POST", "/api/expenses/:id/void", "write")
def r_expense_void(c):
    e = c.db.execute("SELECT * FROM expenses WHERE id=?", (c.p["id"],)).fetchone()
    if not e:
        raise ApiError(404, "Expense not found")
    if e["voided"]:
        raise ApiError(409, "Expense is already void")
    reverse_entry(c.db, e["journal_id"], "Void expense", "void", e["id"], c.uid)
    c.db.execute("UPDATE expenses SET voided=1 WHERE id=?", (e["id"],))
    audit(c.db, c.user, "expense_void", "expense", e["id"])
    return {"ok": True}


# ---- journal

@route("GET", "/api/journal")
def r_journal(c):
    sql, args = "SELECT * FROM journal_entries WHERE 1=1", []
    for k, col, op in (("start", "date", ">="), ("end", "date", "<="), ("source", "source", "=")):
        if c.qs(k):
            sql += f" AND {col}{op}?"
            args.append(c.qs(k))
    ents = rows(c.db.execute(sql + " ORDER BY date DESC, id DESC LIMIT 300", args))
    q = (c.qs("q") or "").lower()
    out = []
    for e in ents:
        e["lines"] = rows(c.db.execute("SELECT l.account_id, a.code, a.name, l.debit, l.credit FROM journal_lines l JOIN accounts a ON a.id=l.account_id WHERE entry_id=? ORDER BY l.id", (e["id"],)))
        for l in e["lines"]:
            l["debit"], l["credit"] = D(l["debit"]), D(l["credit"])
        e["total"] = round(sum(l["debit"] for l in e["lines"]), 2)
        if not q or q in (e["memo"] or "").lower() or any(q in l["name"].lower() for l in e["lines"]):
            out.append(e)
    return out


@route("POST", "/api/journal", "write")
def r_journal_new(c):
    d = pdate(need(c.body, "date", "Date"))
    memo = need(c.body, "memo", "Memo")
    lines = []
    for i, l in enumerate(c.body.get("lines") or [], 1):
        dr, cr = to_cents(l.get("debit") or 0, f"Line {i} debit"), to_cents(l.get("credit") or 0, f"Line {i} credit")
        if dr and cr:
            raise ApiError(400, f"Line {i}: use either a debit or a credit, not both")
        if not (dr or cr):
            continue
        lines.append((get_account(c.db, l.get("account_id"), None, f"Line {i} account")["id"], dr, cr))
    diff = sum(l[1] for l in lines) - sum(l[2] for l in lines)
    if diff:
        raise ApiError(400, f"Entry is out of balance by ${abs(D(diff)):,.2f}")
    eid = post_entry(c.db, d, memo, lines, "manual", None, c.uid)
    audit(c.db, c.user, "journal_create", "journal", eid, memo)
    return {"id": eid}


@route("POST", "/api/journal/:id/reverse", "write")
def r_journal_rev(c):
    e = c.db.execute("SELECT * FROM journal_entries WHERE id=?", (c.p["id"],)).fetchone()
    if not e:
        raise ApiError(404, "Entry not found")
    if e["source"] not in ("manual", "tax_payment", "close", "income", "transfer"):
        raise ApiError(409, "Only manual entries can be reversed here. Void the invoice, bill, payment or expense instead.")
    rid = reverse_entry(c.db, e["id"], f"Reversal of #{e['id']}: {e['memo']}", "void", e["id"], c.uid)
    audit(c.db, c.user, "journal_reverse", "journal", e["id"])
    return {"id": rid}


# ---- reports

def period(c):
    t = date.today()
    co = c.db.execute("SELECT fiscal_year_start FROM company WHERE id=1").fetchone()
    m = co["fiscal_year_start"]
    fy = date(t.year if t.month >= m else t.year - 1, m, 1)
    start = pdate(c.qs("start") or fy.isoformat(), "Start date")
    end = pdate(c.qs("end") or t.isoformat(), "End date")
    if start > end:
        raise ApiError(400, "Start date must be before end date")
    return start, end


def money_row(label, amount, kind="item", **kw):
    r = {"label": label, "amount": D(amount), "_k": kind}
    r.update(kw)
    return r


@route("GET", "/api/reports/pnl")
def rep_pnl(c):
    start, end = period(c)
    bal = account_balances(c.db, start, end, True)
    out, tot = [], {}

    def section(title, pick, key):
        items = [b for b in bal if pick(b) and b["balance"] != 0]
        if key == "cogs" and not items:
            tot[key] = 0
            return
        out.append({"label": title, "_k": "header"})
        for b in items:
            out.append(money_row(f"{b['code']} · {b['name']}", b["balance"], "item", account_id=b["id"]))
        tot[key] = sum(b["balance"] for b in items)
        out.append(money_row(f"Total {title}", tot[key], "total"))
    section("Revenue", lambda b: b["type"] == "revenue", "rev")
    section("Cost of Goods Sold", lambda b: b["subtype"] == "cogs", "cogs")
    out.append(money_row("Gross Profit", tot["rev"] - tot["cogs"], "total"))
    section("Operating Expenses", lambda b: b["type"] == "expense" and b["subtype"] != "cogs", "opex")
    out.append(money_row("Net Income", tot["rev"] - tot["cogs"] - tot["opex"], "grand"))
    return {"title": "Profit & Loss", "subtitle": f"{start} to {end}", "columns": [{"key": "label", "label": "Account"}, {"key": "amount", "label": "Amount", "type": "money"}], "rows": out}


@route("GET", "/api/reports/balance-sheet")
def rep_bs(c):
    asof = pdate(c.qs("end") or today_s(), "As-of date")
    bal = account_balances(c.db, None, asof)
    out = []

    def section(title, typ):
        out.append({"label": title, "_k": "header"})
        items = [b for b in bal if b["type"] == typ and b["balance"] != 0]
        for b in items:
            out.append(money_row(f"{b['code']} · {b['name']}", b["balance"], "item", account_id=b["id"]))
        return items
    assets = section("Assets", "asset")
    ta = sum(b["balance"] for b in assets)
    out.append(money_row("Total Assets", ta, "total"))
    liab = section("Liabilities", "liability")
    tl = sum(b["balance"] for b in liab)
    out.append(money_row("Total Liabilities", tl, "total"))
    eq = section("Equity", "equity")
    ni = sum(b["balance"] for b in bal if b["type"] == "revenue") - sum(b["balance"] for b in bal if b["type"] == "expense")
    out.append(money_row("Net income (cumulative, not yet closed)", ni, "item"))
    te = sum(b["balance"] for b in eq) + ni
    out.append(money_row("Total Equity", te, "total"))
    out.append(money_row("Total Liabilities & Equity", tl + te, "grand"))
    return {"title": "Balance Sheet", "subtitle": f"As of {asof}", "balanced": ta == tl + te,
            "columns": [{"key": "label", "label": "Account"}, {"key": "amount", "label": "Amount", "type": "money"}], "rows": out}


@route("GET", "/api/reports/trial-balance")
def rep_tb(c):
    asof = pdate(c.qs("end") or today_s(), "As-of date")
    out, td, tc = [], 0, 0
    for b in account_balances(c.db, None, asof):
        net = b["debit"] - b["credit"]
        if net == 0 and b["debit"] == 0:
            continue
        dr, cr = (net, 0) if net > 0 else (0, -net)
        td += dr
        tc += cr
        out.append({"label": f"{b['code']} · {b['name']}", "debit": D(dr), "credit": D(cr), "_k": "item", "account_id": b["id"]})
    out.append({"label": "Totals", "debit": D(td), "credit": D(tc), "_k": "grand"})
    return {"title": "Trial Balance", "subtitle": f"As of {asof}", "balanced": td == tc,
            "columns": [{"key": "label", "label": "Account"}, {"key": "debit", "label": "Debit", "type": "money"}, {"key": "credit", "label": "Credit", "type": "money"}], "rows": out}


def aging(c, kind):
    asof = pdate(c.qs("end") or today_s(), "As-of date")
    tbl, party, dcol = ("invoices", "customer_id", "issue_date") if kind == "invoice" else ("bills", "vendor_id", "bill_date")
    docs = c.db.execute(f"SELECT d.*, c.name AS party FROM {tbl} d JOIN contacts c ON c.id=d.{party} WHERE d.voided=0 AND d.{dcol}<=?", (asof,)).fetchall()
    by = {}
    for d in docs:
        paid = c.db.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE kind=? AND doc_id=? AND voided=0 AND date<=?", (kind, d["id"], asof)).fetchone()[0]
        bal = d["total"] - paid
        if bal <= 0:
            continue
        late = (date.fromisoformat(asof) - date.fromisoformat(d["due_date"])).days
        k = 0 if late <= 0 else 1 if late <= 30 else 2 if late <= 60 else 3 if late <= 90 else 4
        row = by.setdefault(d["party"], [0, 0, 0, 0, 0])
        row[k] += bal
    out, tot = [], [0] * 5
    for name in sorted(by, key=str.lower):
        r = by[name]
        out.append({"label": name, "b0": D(r[0]), "b1": D(r[1]), "b2": D(r[2]), "b3": D(r[3]), "b4": D(r[4]), "total": D(sum(r)), "_k": "item"})
        tot = [a + b for a, b in zip(tot, r)]
    out.append({"label": "Total", "b0": D(tot[0]), "b1": D(tot[1]), "b2": D(tot[2]), "b3": D(tot[3]), "b4": D(tot[4]), "total": D(sum(tot)), "_k": "grand"})
    cols = [{"key": "label", "label": "Customer" if kind == "invoice" else "Vendor"}] + [
        {"key": f"b{i}", "label": l, "type": "money"} for i, l in enumerate(["Current", "1–30", "31–60", "61–90", "90+"])] + [{"key": "total", "label": "Total", "type": "money"}]
    return {"title": "Accounts Receivable Aging" if kind == "invoice" else "Accounts Payable Aging", "subtitle": f"As of {asof} (days past due)", "columns": cols, "rows": out}


@route("GET", "/api/reports/ar-aging")
def rep_ar(c):
    return aging(c, "invoice")


@route("GET", "/api/reports/ap-aging")
def rep_ap(c):
    return aging(c, "bill")


@route("GET", "/api/reports/sales-tax")
def rep_stax(c):
    start, end = period(c)
    rs = c.db.execute("SELECT substr(issue_date,1,7) m, COUNT(*) n, SUM(subtotal) s, SUM(taxable) t, SUM(tax) x FROM invoices WHERE voided=0 AND issue_date BETWEEN ? AND ? GROUP BY m ORDER BY m", (start, end)).fetchall()
    out = [{"label": r["m"], "n": r["n"], "subtotal": D(r["s"]), "taxable": D(r["t"]), "nontax": D(r["s"] - r["t"]), "tax": D(r["x"]), "_k": "item"} for r in rs]
    out.append({"label": "Total", "n": sum(r["n"] for r in rs), "subtotal": D(sum(r["s"] for r in rs)), "taxable": D(sum(r["t"] for r in rs)),
                "nontax": D(sum(r["s"] - r["t"] for r in rs)), "tax": D(sum(r["x"] for r in rs)), "_k": "grand"})
    return {"title": "Sales Tax Summary", "subtitle": f"{start} to {end} · Sales Tax Payable balance now: ${D(balance_of(c.db, 'salestax')):,.2f}",
            "columns": [{"key": "label", "label": "Month"}, {"key": "n", "label": "Invoices", "type": "int"}, {"key": "subtotal", "label": "Gross sales", "type": "money"},
                        {"key": "nontax", "label": "Non-taxable", "type": "money"}, {"key": "taxable", "label": "Taxable sales", "type": "money"}, {"key": "tax", "label": "Tax collected", "type": "money"}], "rows": out}


@route("GET", "/api/reports/cash-flow")
def rep_cf(c):
    start, end = period(c)
    bank_ids = [r["id"] for r in c.db.execute("SELECT id FROM accounts WHERE subtype='bank'").fetchall()]
    ph = ",".join("?" * len(bank_ids)) or "NULL"
    opening = c.db.execute(f"SELECT COALESCE(SUM(l.debit-l.credit),0) FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id WHERE l.account_id IN ({ph}) AND e.date<?", bank_ids + [start]).fetchone()[0]
    rs = c.db.execute(f"SELECT e.source, SUM(l.debit) i, SUM(l.credit) o FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id WHERE l.account_id IN ({ph}) AND e.date BETWEEN ? AND ? GROUP BY e.source", bank_ids + [start, end]).fetchall()
    names = {"invoice_payment": "Customer payments", "bill_payment": "Vendor bill payments", "expense": "Direct expenses", "manual": "Journal entries / transfers", "void": "Voids & reversals", "tax_payment": "Sales tax paid", "adjust": "Stock adjustments"}
    out = [money_row("Opening cash balance", opening, "total"), {"label": "Cash received", "_k": "header"}]
    ti = to = 0
    for r in rs:
        if r["i"]:
            out.append(money_row(names.get(r["source"], r["source"]), r["i"], "item"))
            ti += r["i"]
    out.append(money_row("Total cash received", ti, "total"))
    out.append({"label": "Cash paid out", "_k": "header"})
    for r in rs:
        if r["o"]:
            out.append(money_row(names.get(r["source"], r["source"]), -r["o"], "item"))
            to += r["o"]
    out.append(money_row("Total cash paid out", -to, "total"))
    out.append(money_row("Net change in cash", ti - to, "total"))
    out.append(money_row("Closing cash balance", opening + ti - to, "grand"))
    return {"title": "Cash Flow", "subtitle": f"{start} to {end} · bank accounts only", "columns": [{"key": "label", "label": "Item"}, {"key": "amount", "label": "Amount", "type": "money"}], "rows": out}


@route("GET", "/api/reports/ledger")
def rep_ledger(c):
    start, end = period(c)
    a = get_account(c.db, c.qs("account_id"), None, "Account")
    sign = 1 if a["type"] in ("asset", "expense") else -1
    opening = c.db.execute("SELECT COALESCE(SUM(l.debit-l.credit),0) FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id WHERE l.account_id=? AND e.date<?", (a["id"], start)).fetchone()[0] * sign
    out = [{"label": "Opening balance", "balance": D(opening), "_k": "total"}]
    run = opening
    for r in c.db.execute("SELECT e.date, e.memo, e.source, e.id, l.debit, l.credit FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id WHERE l.account_id=? AND e.date BETWEEN ? AND ? ORDER BY e.date, e.id, l.id", (a["id"], start, end)).fetchall():
        run += (r["debit"] - r["credit"]) * sign
        out.append({"date": r["date"], "label": r["memo"], "ref": f"JE-{r['id']}", "debit": D(r["debit"]), "credit": D(r["credit"]), "balance": D(run), "_k": "item"})
    out.append({"label": "Closing balance", "balance": D(run), "_k": "grand"})
    return {"title": f"General Ledger — {a['code']} {a['name']}", "subtitle": f"{start} to {end}",
            "columns": [{"key": "date", "label": "Date", "type": "date"}, {"key": "label", "label": "Description"}, {"key": "ref", "label": "Ref"},
                        {"key": "debit", "label": "Debit", "type": "money"}, {"key": "credit", "label": "Credit", "type": "money"}, {"key": "balance", "label": "Balance", "type": "money"}], "rows": out}


def vendor_paid(db, vid, s, e):
    """(total paid, paid in cash) to a vendor/worker in the period; credit-card payments are excluded (the card company reports those on 1099-K)."""
    bp = db.execute("SELECT COALESCE(SUM(p.amount),0), COALESCE(SUM(CASE WHEN a.subtype='cash' THEN p.amount ELSE 0 END),0) FROM payments p JOIN bills b ON b.id=p.doc_id JOIN accounts a ON a.id=p.account_id "
                    "WHERE p.kind='bill' AND p.voided=0 AND b.vendor_id=? AND p.date BETWEEN ? AND ? AND a.subtype<>'creditcard'", (vid, s, e)).fetchone()
    ex = db.execute("SELECT COALESCE(SUM(x.amount),0), COALESCE(SUM(CASE WHEN a.subtype='cash' THEN x.amount ELSE 0 END),0) FROM expenses x JOIN accounts a ON a.id=x.pay_account_id "
                    "WHERE x.voided=0 AND x.vendor_id=? AND x.date BETWEEN ? AND ? AND a.subtype<>'creditcard'", (vid, s, e)).fetchone()
    return bp[0] + ex[0], bp[1] + ex[1]


ENTITY_TYPES = ("individual", "llc", "partnership", "corporation")


def worker_status(v, total):
    """Plain-language 1099 status for one worker."""
    if v["entity_type"] == "corporation":
        return "exempt"
    if total >= 60000:
        return "needs_w9" if (not v["w9_on_file"] or not (v["tax_id"] or "").strip()) else "file_1099"
    if total >= 50000:
        return "near"
    return "ok"


STATUS_TEXT = {"exempt": "Corporation: usually no 1099 needed", "file_1099": "File a 1099-NEC", "needs_w9": "Reportable, but W-9 / TIN is missing", "near": "Close to $600", "ok": "Below $600"}


@route("GET", "/api/reports/1099")
def rep_1099(c):
    yr = int(c.qs("year") or date.today().year)
    s, e = f"{yr}-01-01", f"{yr}-12-31"
    vs = c.db.execute("SELECT * FROM contacts WHERE kind='vendor' AND is_1099=1 ORDER BY name COLLATE NOCASE").fetchall()
    out = []
    for v in vs:
        tot, cash = vendor_paid(c.db, v["id"], s, e)
        st = worker_status(v, tot)
        out.append({"label": v["name"], "tax_id": v["tax_id"] or "Missing", "w9": "Yes" if v["w9_on_file"] else "No", "entity": v["entity_type"], "address": v["address"] or "", "city": v["city"] or "", "state": v["state"] or "", "zip": v["zip"] or "",
                    "total": D(tot), "cash": D(cash), "flag": "Reportable (≥ $600)" if tot >= 60000 and st != "exempt" else ("Exempt (corporation)" if st == "exempt" and tot >= 60000 else "Below threshold"), "status": st, "_k": "item"})
    return {"title": f"1099 Vendor Payments — {yr}", "subtitle": "Vendors and workers flagged as 1099 contractors. Payments by credit card are excluded (reported by the card processor on 1099-K).",
            "columns": [{"key": "label", "label": "Vendor"}, {"key": "tax_id", "label": "TIN"}, {"key": "w9", "label": "W-9 on file"}, {"key": "entity", "label": "Type"}, {"key": "address", "label": "Address"}, {"key": "city", "label": "City"}, {"key": "state", "label": "State"},
                        {"key": "zip", "label": "ZIP"}, {"key": "total", "label": "Paid in year", "type": "money"}, {"key": "cash", "label": "Of which cash", "type": "money"}, {"key": "flag", "label": "Status"}], "rows": out}


# ---- workers (independent contractors): profile, W-9 tracking, yearly totals, 1099 list

def mask_tin(t):
    t = (t or "").strip()
    return ("•••-••-" + t[-4:]) if len(t) >= 4 else ("" if not t else "••••")


def can_see_tin(c):
    return (c.user or {}).get("role") != "viewer"


def worker_fields(b, partial=False):
    name = need(b, "name", "Worker name")
    et = b.get("entity_type") or "individual"
    if et not in ENTITY_TYPES:
        raise ApiError(400, "Type must be individual, LLC, partnership or corporation")
    w9d = pdate(b["w9_date"], "W-9 date") if b.get("w9_date") else None
    email = text(b, "email", 120)
    if email and not valid_email(email):
        raise ApiError(400, "Enter a valid email address")
    return {"name": name, "email": email, "phone": text(b, "phone", 40), "address": text(b, "address", 200), "city": text(b, "city", 80), "state": text(b, "state", 20), "zip": text(b, "zip", 20),
            "tax_id": text(b, "tax_id", 20), "notes": text(b, "notes", 300), "entity_type": et, "w9_on_file": 1 if b.get("w9_on_file") else 0, "w9_date": w9d}


@route("GET", "/api/workers")
def r_workers(c):
    yr = int(c.qs("year") or date.today().year)
    s, e = f"{yr}-01-01", f"{yr}-12-31"
    show = can_see_tin(c)
    out = []
    for v in c.db.execute("SELECT * FROM contacts WHERE kind='vendor' AND is_1099=1 AND active=1 ORDER BY name COLLATE NOCASE").fetchall():
        tot, cash = vendor_paid(c.db, v["id"], s, e)
        st = worker_status(v, tot)
        jobs = c.db.execute("SELECT COUNT(DISTINCT project_id) FROM expenses WHERE vendor_id=? AND voided=0 AND project_id IS NOT NULL AND date BETWEEN ? AND ?", (v["id"], s, e)).fetchone()[0]
        last = c.db.execute("SELECT MAX(date) FROM expenses WHERE vendor_id=? AND voided=0", (v["id"],)).fetchone()[0]
        out.append({"id": v["id"], "name": v["name"], "phone": v["phone"], "tin": (v["tax_id"] or "") if show else mask_tin(v["tax_id"]), "has_tin": bool((v["tax_id"] or "").strip()), "w9_on_file": bool(v["w9_on_file"]), "w9_date": v["w9_date"],
                    "entity_type": v["entity_type"], "paid": D(tot), "cash": D(cash), "jobs": jobs, "last_paid": last, "status": st, "status_text": STATUS_TEXT[st]})
    n_file = sum(1 for w in out if w["status"] == "file_1099")
    n_missing = sum(1 for w in out if w["status"] == "needs_w9" or (not w["w9_on_file"] and w["paid"] > 0 and w["entity_type"] != "corporation"))
    return {"year": yr, "workers": out, "summary": {"count": len(out), "to_file": n_file + sum(1 for w in out if w["status"] == "needs_w9"), "missing_w9": n_missing, "total_paid": round(sum(w["paid"] for w in out), 2)}}


@route("POST", "/api/workers", "write")
def r_worker_new(c):
    f = worker_fields(c.body)
    if c.db.execute("SELECT 1 FROM contacts WHERE kind='vendor' AND name=? COLLATE NOCASE", (f["name"],)).fetchone():
        raise ApiError(409, "A vendor or worker with that name already exists")
    cur = c.db.execute("INSERT INTO contacts(kind,name,email,phone,address,city,state,zip,tax_id,notes,terms_days,is_1099,entity_type,w9_on_file,w9_date,created_at) VALUES('vendor',?,?,?,?,?,?,?,?,?,0,1,?,?,?,?)",
                       (f["name"], f["email"], f["phone"], f["address"], f["city"], f["state"], f["zip"], f["tax_id"], f["notes"], f["entity_type"], f["w9_on_file"], f["w9_date"], now()))
    audit(c.db, c.user, "worker_create", "contact", cur.lastrowid, f["name"])
    return {"id": cur.lastrowid}


@route("PUT", "/api/workers/:id", "write")
def r_worker_upd(c):
    r = c.db.execute("SELECT * FROM contacts WHERE id=? AND kind='vendor'", (c.p["id"],)).fetchone()
    if not r:
        raise ApiError(404, "Worker not found")
    f = worker_fields(c.body)
    if f["name"].lower() != r["name"].lower() and c.db.execute("SELECT 1 FROM contacts WHERE kind='vendor' AND name=? COLLATE NOCASE AND id<>?", (f["name"], r["id"])).fetchone():
        raise ApiError(409, "A vendor or worker with that name already exists")
    c.db.execute("UPDATE contacts SET name=?,email=?,phone=?,address=?,city=?,state=?,zip=?,tax_id=?,notes=?,entity_type=?,w9_on_file=?,w9_date=?,is_1099=1 WHERE id=?",
                 (f["name"], f["email"], f["phone"], f["address"], f["city"], f["state"], f["zip"], f["tax_id"], f["notes"], f["entity_type"], f["w9_on_file"], f["w9_date"], r["id"]))
    audit(c.db, c.user, "worker_update", "contact", r["id"], f["name"])
    return {"ok": True}


@route("GET", "/api/workers/:id")
def r_worker_get(c):
    v = c.db.execute("SELECT * FROM contacts WHERE id=? AND kind='vendor'", (c.p["id"],)).fetchone()
    if not v:
        raise ApiError(404, "Worker not found")
    yr = int(c.qs("year") or date.today().year)
    s, e = f"{yr}-01-01", f"{yr}-12-31"
    tot, cash = vendor_paid(c.db, v["id"], s, e)
    st = worker_status(v, tot)
    pays = rows(c.db.execute("SELECT x.id, x.date, x.amount, x.pay_method, x.memo, x.voided, x.project_id, p.name AS project_name, a.subtype AS pay_type FROM expenses x LEFT JOIN projects p ON p.id=x.project_id JOIN accounts a ON a.id=x.pay_account_id "
                             "WHERE x.vendor_id=? AND x.date BETWEEN ? AND ? ORDER BY x.date DESC, x.id DESC", (v["id"], s, e)))
    for x in pays:
        x["amount"] = D(x["amount"])
        x["method"] = x["pay_method"] or ("credit card" if x["pay_type"] == "creditcard" else x["pay_type"])
    by_job = {}
    for x in pays:
        if not x["voided"]:
            k = x["project_name"] or "(not tied to a job)"
            by_job[k] = round(by_job.get(k, 0) + x["amount"], 2)
    d = {k: v[k] for k in ("id", "name", "email", "phone", "address", "city", "state", "zip", "notes", "entity_type", "w9_date")}
    d.update(w9_on_file=bool(v["w9_on_file"]), tin=(v["tax_id"] or "") if can_see_tin(c) else mask_tin(v["tax_id"]), year=yr, paid=D(tot), cash=D(cash), status=st, status_text=STATUS_TEXT[st],
             payments=pays, by_job=[{"job": k, "amount": a} for k, a in sorted(by_job.items(), key=lambda kv: -kv[1])])
    return d


def find_or_make_worker(db, name):
    r = db.execute("SELECT id, is_1099 FROM contacts WHERE kind='vendor' AND name=? COLLATE NOCASE", (name,)).fetchone()
    if r:
        if not r["is_1099"]:
            db.execute("UPDATE contacts SET is_1099=1 WHERE id=?", (r["id"],))
        return r["id"]
    return db.execute("INSERT INTO contacts(kind,name,terms_days,is_1099,entity_type,created_at) VALUES('vendor',?,0,1,'individual',?)", (name, now())).lastrowid


# ---- banking: statement import, matching, reconciliation

def bank_account(db, aid):
    return get_account(db, aid, ("bank", "creditcard"), "Bank or card account")


def acct_sign(a):
    """+1 for bank (asset) accounts, -1 for credit cards (liability): converts debit-credit into the account's natural balance."""
    return 1 if a["subtype"] == "bank" else -1


def ledger_lines(db, aid, through=None):
    """Unreconciled, non-reversed ledger postings on an account, in bank perspective (deposit +, withdrawal -)."""
    sql = ("SELECT l.id, l.entry_id, e.date, e.memo, e.source, l.debit-l.credit AS amt, l.cleared, "
           "(SELECT b.id FROM bank_lines b WHERE b.matched_line_id=l.id) AS bank_line_id "
           "FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id "
           "WHERE l.account_id=? AND e.reversed_by IS NULL AND e.source<>'void' AND l.recon_id IS NULL")
    args = [aid]
    if through:
        sql += " AND e.date<=?"
        args.append(through)
    return rows(db.execute(sql + " ORDER BY e.date, l.id", args))


def get_bank_line(db, bid):
    r = db.execute("SELECT * FROM bank_lines WHERE id=?", (bid,)).fetchone()
    if not r:
        raise ApiError(404, "Bank transaction not found")
    return r


def mark_matched(db, bl_id, ledger_line_id, how):
    db.execute("UPDATE bank_lines SET status='matched', matched_line_id=?, match_type=? WHERE id=?", (ledger_line_id, how, bl_id))
    db.execute("UPDATE journal_lines SET cleared=1 WHERE id=?", (ledger_line_id,))


def auto_match(db, aid, days=5):
    unm = db.execute("SELECT * FROM bank_lines WHERE account_id=? AND status='unmatched' ORDER BY date, id", (aid,)).fetchall()
    free = [l for l in ledger_lines(db, aid) if l["bank_line_id"] is None]
    used, n = set(), 0
    for b in unm:
        bd = date.fromisoformat(b["date"])
        best = None
        for l in free:
            if l["id"] in used or l["amt"] != b["amount"]:
                continue
            gap = abs((date.fromisoformat(l["date"]) - bd).days)
            if gap <= days and (best is None or (gap, l["date"], l["id"]) < best[0]):
                best = ((gap, l["date"], l["id"]), l)
        if best:
            used.add(best[1]["id"])
            mark_matched(db, b["id"], best[1]["id"], "auto")
            n += 1
    return n


@route("GET", "/api/bank/accounts")
def r_bank_accounts(c):
    bals = {b["id"]: b for b in account_balances(c.db)}
    out = []
    for a in c.db.execute("SELECT * FROM accounts WHERE subtype IN ('bank','creditcard') AND active=1 ORDER BY code").fetchall():
        last = c.db.execute("SELECT * FROM reconciliations WHERE account_id=? ORDER BY id DESC LIMIT 1", (a["id"],)).fetchone()
        un = c.db.execute("SELECT COUNT(*) FROM bank_lines WHERE account_id=? AND status='unmatched'", (a["id"],)).fetchone()[0]
        out.append({"id": a["id"], "code": a["code"], "name": a["name"], "subtype": a["subtype"], "balance": D(bals[a["id"]]["balance"]),
                    "last_date": last["statement_date"] if last else None, "last_balance": D(last["statement_balance"]) if last else None, "unmatched": un})
    return out


@route("GET", "/api/bank/:aid/lines")
def r_bank_lines(c):
    a = bank_account(c.db, c.p["aid"])
    sql = ("SELECT b.*, e.memo AS ledger_memo, e.date AS ledger_date FROM bank_lines b LEFT JOIN journal_lines l ON l.id=b.matched_line_id "
           "LEFT JOIN journal_entries e ON e.id=l.entry_id WHERE b.account_id=?")
    args = [a["id"]]
    if c.qs("status") in ("unmatched", "matched", "ignored"):
        sql += " AND b.status=?"
        args.append(c.qs("status"))
    out = rows(c.db.execute(sql + " ORDER BY b.date DESC, b.id DESC LIMIT 2000", args))
    for r in out:
        r["amount"] = D(r["amount"])
        r.pop("fingerprint", None)
    return out


@route("POST", "/api/bank/:aid/lines", "write")
def r_bank_manual(c):
    a = bank_account(c.db, c.p["aid"])
    d = pdate(need(c.body, "date", "Date"))
    amt = to_cents(need(c.body, "amount", "Amount"), "Amount", allow_neg=True)
    if c.body.get("type") == "withdrawal":
        amt = -abs(amt)
    elif c.body.get("type") == "deposit":
        amt = abs(amt)
    if amt == 0:
        raise ApiError(400, "Amount cannot be zero")
    cur = c.db.execute("INSERT INTO bank_lines(account_id,date,description,reference,amount,source,created_by,created_at) VALUES(?,?,?,?,?,'manual',?,?)",
                       (a["id"], d, text(c.body, "description", 200), text(c.body, "reference", 60), amt, c.uid, now()))
    audit(c.db, c.user, "bank_line_add", "bank_line", cur.lastrowid, f"{a['name']} {D(amt)}")
    return {"id": cur.lastrowid}


# CSV parsing -----------------------------------------------------------------
DATE_FORMATS = ["%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y", "%Y/%m/%d", "%d-%b-%Y", "%b %d, %Y", "%d %b %Y"]


def parse_date_any(s, fmt=None):
    s = (s or "").strip()
    for f in ([fmt] if fmt and fmt != "auto" else DATE_FORMATS):
        try:
            return datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    return None


def parse_amount(s):
    s = (s or "").strip()
    if not s:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    s = s.replace("$", "").replace(",", "").replace(" ", "")
    if s.endswith("-"):
        neg, s = True, s[:-1]
    if s.startswith("-"):
        neg, s = True, s[1:]
    elif s.startswith("+"):
        s = s[1:]
    try:
        d = Decimal(s)
        if not d.is_finite():
            return None
    except InvalidOperation:
        return None
    c = int((d * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return -c if neg else c


def parse_csv_rows(txt):
    txt = txt.lstrip("\ufeff")
    if not txt.strip():
        raise ApiError(400, "The CSV is empty")
    sample = txt[:4096]
    delim = max([",", ";", "\t", "|"], key=sample.count)
    allrows = [r for r in csv.reader(io.StringIO(txt), delimiter=delim) if any(x.strip() for x in r)]
    hdr = next((i for i, r in enumerate(allrows[:15]) if sum(1 for x in r if x.strip()) >= 2 and any("date" in x.lower() for x in r)), 0)
    headers = [h.strip() for h in allrows[hdr]]
    data = allrows[hdr + 1:]
    if not data:
        raise ApiError(400, "No transaction rows found below the header row")
    if len(data) > 5000:
        raise ApiError(400, "Too many rows (limit 5,000 per import). Split the file by month.")
    return headers, data


def detect_mapping(headers):
    low = [h.lower() for h in headers]

    def find(names, exclude=()):
        for n in names:
            for i, h in enumerate(low):
                if h == n and i not in exclude:
                    return i
        for n in names:
            for i, h in enumerate(low):
                if n in h and i not in exclude:
                    return i
        return None
    date_i = find(["posting date", "transaction date", "trans date", "post date", "posted date", "date"])
    amount = find(["amount", "amt"], (date_i,))
    debit = find(["debit", "withdrawal", "money out", "paid out"], (date_i, amount))
    credit = find(["credit", "deposit", "money in", "paid in"], (date_i, amount, debit))
    desc = find(["description", "memo", "payee", "details", "narrative", "name"], (date_i, amount, debit, credit))
    ref = find(["reference", "check", "ref", "number", "transaction id"], (date_i, amount, debit, credit, desc))
    return {"date": date_i, "desc": desc, "amount": amount, "debit": debit, "credit": credit, "ref": ref, "date_format": "auto", "invert": False}


def clean_mapping(mp, ncols):
    def idx(v):
        if v in (None, ""):
            return None
        v = int(v)
        if not 0 <= v < ncols:
            raise ApiError(400, "Invalid column selection")
        return v
    try:
        return {"date": idx(mp.get("date")), "desc": idx(mp.get("desc")), "amount": idx(mp.get("amount")), "debit": idx(mp.get("debit")),
                "credit": idx(mp.get("credit")), "ref": idx(mp.get("ref")), "date_format": mp.get("date_format") or "auto", "invert": bool(mp.get("invert"))}
    except (TypeError, ValueError):
        raise ApiError(400, "Invalid column selection")


def map_rows(data, mp):
    def cell(r, i):
        return r[i].strip() if i is not None and i < len(r) else ""
    out = []
    for r in data:
        d = parse_date_any(cell(r, mp["date"]), mp["date_format"])
        if mp["amount"] is not None:
            amt = parse_amount(cell(r, mp["amount"]))
        else:
            dr, cr = parse_amount(cell(r, mp["debit"])), parse_amount(cell(r, mp["credit"]))
            amt = None if dr is None and cr is None else abs(cr or 0) - abs(dr or 0)
        err = "Unreadable date" if d is None else "Unreadable amount" if amt is None else "Zero amount" if amt == 0 else None
        if amt is not None and mp["invert"]:
            amt = -amt
        out.append({"date": d, "description": cell(r, mp["desc"])[:200], "reference": cell(r, mp["ref"])[:60], "amount": amt, "error": err})
    return out


def fingerprints(a_id, rws):
    seen, out = {}, []
    for r in rws:
        key = (r["date"], r["amount"], (r["description"] or "").lower())
        seen[key] = seen.get(key, 0) + 1
        out.append(hashlib.sha1(f"{a_id}|{key[0]}|{key[1]}|{key[2]}|{seen[key]}".encode()).hexdigest())
    return out


@route("POST", "/api/bank/:aid/import", "write")
def r_bank_import(c):
    a = bank_account(c.db, c.p["aid"])
    commit = bool(c.body.get("commit"))
    headers, data = parse_csv_rows(str(c.body.get("csv") or ""))
    mp = clean_mapping(c.body["mapping"], len(headers)) if c.body.get("mapping") else detect_mapping(headers)
    ok_map = mp["date"] is not None and (mp["amount"] is not None or mp["debit"] is not None or mp["credit"] is not None)
    if not ok_map:
        if commit:
            raise ApiError(400, "Choose which columns hold the date and the amount")
        return {"headers": headers, "mapping": mp, "preview": [], "total": len(data), "good": 0, "duplicates": 0, "skipped": 0,
                "problem": "Could not detect the date and amount columns. Choose them below."}
    rws = map_rows(data, mp)
    good = [r for r in rws if not r["error"]]
    fps = fingerprints(a["id"], good)
    existing = {r[0] for r in c.db.execute("SELECT fingerprint FROM bank_lines WHERE account_id=? AND fingerprint IS NOT NULL", (a["id"],)).fetchall()}
    dups = sum(1 for f in fps if f in existing)
    if not commit:
        gi, preview = 0, []
        for r in rws[:12]:
            item = dict(r, amount=D(r["amount"]) if r["amount"] is not None else None, dup=False)
            if not r["error"]:
                item["dup"] = fps[gi] in existing
                gi += 1
            preview.append(item)
        return {"headers": headers, "mapping": mp, "preview": preview, "total": len(rws), "good": len(good), "duplicates": dups, "skipped": len(rws) - len(good), "problem": None}
    batch, imported = secrets.token_hex(4), 0
    for r, f in zip(good, fps):
        if f in existing:
            continue
        c.db.execute("INSERT INTO bank_lines(account_id,date,description,reference,amount,source,fingerprint,batch,created_by,created_at) VALUES(?,?,?,?,?,'csv',?,?,?,?)",
                     (a["id"], r["date"], r["description"], r["reference"], r["amount"], f, batch, c.uid, now()))
        imported += 1
    matched = auto_match(c.db, a["id"]) if c.body.get("auto_match", True) else 0
    audit(c.db, c.user, "bank_import", "account", a["id"], f"{a['name']}: {imported} imported, {dups} duplicates, {matched} auto-matched")
    return {"imported": imported, "duplicates": dups, "skipped": len(rws) - len(good), "matched": matched}


@route("GET", "/api/bank/:aid/sample-csv")
def r_bank_sample(c):
    a = bank_account(c.db, c.p["aid"])
    since = (date.today() - timedelta(days=90)).isoformat()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Date", "Description", "Amount"])
    for l in ledger_lines(c.db, a["id"]):
        if l["date"] >= since and l["amt"] and l["bank_line_id"] is None:
            d = date.fromisoformat(l["date"]) + timedelta(days=l["id"] % 3)
            w.writerow([d.strftime("%m/%d/%Y"), (l["memo"] or "")[:60], f"{D(l['amt']):.2f}"])
    t = date.today() - timedelta(days=4)
    w.writerow([t.strftime("%m/%d/%Y"), "MONTHLY SERVICE FEE", "-12.00"])
    w.writerow([t.strftime("%m/%d/%Y"), "INTEREST PAID", "1.85"])
    return Raw(out.getvalue().encode(), "text/csv", f"sample-statement-{a['code']}.csv")


@route("POST", "/api/bank/:aid/auto-match", "write")
def r_bank_automatch(c):
    a = bank_account(c.db, c.p["aid"])
    n = auto_match(c.db, a["id"], int(c.body.get("days") or 5))
    audit(c.db, c.user, "bank_auto_match", "account", a["id"], f"{n} matched")
    return {"matched": n}


@route("GET", "/api/bank/lines/:id/candidates")
def r_bank_candidates(c):
    b = get_bank_line(c.db, c.p["id"])
    bd = date.fromisoformat(b["date"])
    out = []
    for l in ledger_lines(c.db, b["account_id"]):
        if l["amt"] == b["amount"] and l["bank_line_id"] is None:
            out.append({"id": l["id"], "date": l["date"], "memo": l["memo"], "source": l["source"], "amount": D(l["amt"]), "gap": abs((date.fromisoformat(l["date"]) - bd).days)})
    return sorted(out, key=lambda x: (x["gap"], x["date"]))


@route("POST", "/api/bank/lines/:id/match", "write")
def r_bank_match(c):
    b = get_bank_line(c.db, c.p["id"])
    if b["status"] != "unmatched":
        raise ApiError(409, "This transaction is already " + b["status"])
    lid = c.body.get("journal_line_id")
    cand = next((l for l in ledger_lines(c.db, b["account_id"]) if str(l["id"]) == str(lid)), None)
    if not cand or cand["bank_line_id"] is not None:
        raise ApiError(400, "That ledger transaction is not available to match")
    if cand["amt"] != b["amount"]:
        raise ApiError(400, "Amounts differ. Matching needs identical amounts.")
    mark_matched(c.db, b["id"], cand["id"], "manual")
    audit(c.db, c.user, "bank_match", "bank_line", b["id"], cand["memo"])
    return {"ok": True}


@route("POST", "/api/bank/lines/:id/unmatch", "write")
def r_bank_unmatch(c):
    b = get_bank_line(c.db, c.p["id"])
    if b["status"] != "matched":
        raise ApiError(409, "Transaction is not matched")
    ll = c.db.execute("SELECT recon_id FROM journal_lines WHERE id=?", (b["matched_line_id"],)).fetchone()
    if ll and ll["recon_id"]:
        raise ApiError(409, "This match belongs to a completed reconciliation. Undo that reconciliation first.")
    c.db.execute("UPDATE bank_lines SET status='unmatched', matched_line_id=NULL, match_type=NULL WHERE id=?", (b["id"],))
    c.db.execute("UPDATE journal_lines SET cleared=0 WHERE id=?", (b["matched_line_id"],))
    audit(c.db, c.user, "bank_unmatch", "bank_line", b["id"])
    return {"ok": True}


@route("POST", "/api/bank/lines/:id/ignore", "write")
def r_bank_ignore(c):
    b = get_bank_line(c.db, c.p["id"])
    ignore = c.body.get("ignored", True)
    if ignore and b["status"] != "unmatched":
        raise ApiError(409, "Only unmatched transactions can be ignored")
    if not ignore and b["status"] != "ignored":
        raise ApiError(409, "Transaction is not ignored")
    c.db.execute("UPDATE bank_lines SET status=? WHERE id=?", ("ignored" if ignore else "unmatched", b["id"]))
    return {"ok": True}


@route("DELETE", "/api/bank/lines/:id", "write")
def r_bank_delete(c):
    b = get_bank_line(c.db, c.p["id"])
    if b["status"] == "matched":
        raise ApiError(409, "Unmatch this transaction before deleting it")
    c.db.execute("DELETE FROM bank_lines WHERE id=?", (b["id"],))
    audit(c.db, c.user, "bank_line_delete", "bank_line", b["id"], b["description"])
    return {"ok": True}


@route("POST", "/api/bank/lines/:id/create", "write")
def r_bank_create(c):
    b = get_bank_line(c.db, c.p["id"])
    if b["status"] != "unmatched":
        raise ApiError(409, "This transaction is already " + b["status"])
    a = bank_account(c.db, b["account_id"])
    other = get_account(c.db, c.body.get("account_id"), None, "Category / account")
    if other["id"] == a["id"]:
        raise ApiError(400, "Choose a different account")
    amt = b["amount"]
    payee = text(c.body, "payee", 120) or b["description"]
    memo = text(c.body, "memo", 300)
    if amt < 0 and (other["type"] == "expense" or (other["type"] == "asset" and other["subtype"] in ("fixed", "other"))):
        eid = create_expense(c.db, {"date": b["date"], "payee": payee, "account_id": other["id"], "pay_account_id": a["id"], "amount": D(-amt), "memo": memo}, c.uid)
        jid = c.db.execute("SELECT journal_id FROM expenses WHERE id=?", (eid,)).fetchone()[0]
    else:
        lines = [(other["id"], -amt, 0), (a["id"], 0, -amt)] if amt < 0 else [(a["id"], amt, 0), (other["id"], 0, amt)]
        jid = post_entry(c.db, b["date"], memo or payee or "Bank transaction", lines, "manual", None, c.uid)
    ll = c.db.execute("SELECT id FROM journal_lines WHERE entry_id=? AND account_id=?", (jid, a["id"])).fetchone()["id"]
    mark_matched(c.db, b["id"], ll, "created")
    audit(c.db, c.user, "bank_create_entry", "bank_line", b["id"], f"{other['name']} {D(amt)}")
    return {"ok": True}


# Reconciliation --------------------------------------------------------------

@route("GET", "/api/bank/:aid/ledger")
def r_bank_ledger(c):
    a = bank_account(c.db, c.p["aid"])
    out = ledger_lines(c.db, a["id"], c.qs("through") or None)
    for l in out:
        l["amount"] = D(l.pop("amt"))
        l["cleared"] = bool(l["cleared"])
    return out


def recon_summary(db, a, through, stmt_cents):
    sign = acct_sign(a)
    last = db.execute("SELECT * FROM reconciliations WHERE account_id=? ORDER BY id DESC LIMIT 1", (a["id"],)).fetchone()
    begin = last["statement_balance"] if last else 0
    cleared = [l for l in ledger_lines(db, a["id"], through) if l["cleared"]]
    plus = [sign * l["amt"] for l in cleared if sign * l["amt"] > 0]
    minus = [sign * l["amt"] for l in cleared if sign * l["amt"] < 0]
    bal = begin + sum(plus) + sum(minus)
    return {"begin": begin, "plus": sum(plus), "plus_n": len(plus), "minus": -sum(minus), "minus_n": len(minus), "cleared_balance": bal,
            "difference": None if stmt_cents is None else stmt_cents - bal, "cleared_ids": [l["id"] for l in cleared],
            "last_date": last["statement_date"] if last else None}


def recon_out(s, stmt_cents):
    return {"begin": D(s["begin"]), "plus": D(s["plus"]), "plus_n": s["plus_n"], "minus": D(s["minus"]), "minus_n": s["minus_n"], "cleared_balance": D(s["cleared_balance"]),
            "statement_balance": None if stmt_cents is None else D(stmt_cents), "difference": None if s["difference"] is None else D(s["difference"]),
            "cleared_count": s["plus_n"] + s["minus_n"], "last_date": s["last_date"]}


@route("GET", "/api/bank/:aid/reconcile")
def r_bank_recon(c):
    a = bank_account(c.db, c.p["aid"])
    through = pdate(c.qs("statement_date") or today_s(), "Statement date")
    stmt = to_cents(c.qs("statement_balance"), "Statement balance", allow_neg=True) if c.qs("statement_balance") not in (None, "") else None
    return recon_out(recon_summary(c.db, a, through, stmt), stmt)


@route("POST", "/api/bank/ledger/clear", "write")
def r_bank_clear(c):
    ids = [int(x) for x in (c.body.get("ids") or [])][:5000]
    want = 1 if c.body.get("cleared") else 0
    changed = skipped = 0
    for lid in ids:
        l = c.db.execute("SELECT l.id, l.account_id, l.recon_id, l.cleared, (SELECT id FROM bank_lines b WHERE b.matched_line_id=l.id) AS bl, e.reversed_by, e.source "
                         "FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id WHERE l.id=?", (lid,)).fetchone()
        if not l or l["recon_id"] or l["reversed_by"] or l["source"] == "void":
            skipped += 1
            continue
        bank_account(c.db, l["account_id"])
        if not want and l["bl"]:
            skipped += 1
            continue
        c.db.execute("UPDATE journal_lines SET cleared=? WHERE id=?", (want, lid))
        changed += 1
    return {"changed": changed, "skipped": skipped}


@route("POST", "/api/bank/:aid/reconcile/finish", "write")
def r_bank_finish(c):
    a = bank_account(c.db, c.p["aid"])
    through = pdate(need(c.body, "statement_date", "Statement date"), "Statement date")
    stmt = to_cents(need(c.body, "statement_balance", "Statement ending balance"), "Statement balance", allow_neg=True)
    s = recon_summary(c.db, a, through, stmt)
    if s["last_date"] and through < s["last_date"]:
        raise ApiError(400, f"Statement date must be on or after the last reconciliation ({s['last_date']})")
    if not s["cleared_ids"]:
        raise ApiError(400, "Check off the transactions that appear on the statement first")
    if s["difference"] != 0:
        raise ApiError(409, f"Difference is ${D(abs(s['difference'])):,.2f}. It must be $0.00 to finish.")
    cur = c.db.execute("INSERT INTO reconciliations(account_id,statement_date,statement_balance,begin_balance,created_by,created_at) VALUES(?,?,?,?,?,?)",
                       (a["id"], through, stmt, s["begin"], c.uid, now()))
    c.db.executemany("UPDATE journal_lines SET recon_id=? WHERE id=?", [(cur.lastrowid, i) for i in s["cleared_ids"]])
    audit(c.db, c.user, "reconcile", "account", a["id"], f"{a['name']} through {through}, balance ${D(stmt):,.2f}")
    return {"id": cur.lastrowid}


@route("GET", "/api/bank/:aid/history")
def r_bank_history(c):
    a = bank_account(c.db, c.p["aid"])
    rs = rows(c.db.execute("SELECT r.*, (SELECT COUNT(*) FROM journal_lines l WHERE l.recon_id=r.id) AS n, u.name AS user_name FROM reconciliations r LEFT JOIN users u ON u.id=r.created_by WHERE r.account_id=? ORDER BY r.id DESC", (a["id"],)))
    for i, r in enumerate(rs):
        r["statement_balance"], r["begin_balance"], r["latest"] = D(r["statement_balance"]), D(r["begin_balance"]), i == 0
    return rs


@route("POST", "/api/bank/reconciliations/:id/undo", "write")
def r_bank_undo(c):
    r = c.db.execute("SELECT * FROM reconciliations WHERE id=?", (c.p["id"],)).fetchone()
    if not r:
        raise ApiError(404, "Reconciliation not found")
    last = c.db.execute("SELECT id FROM reconciliations WHERE account_id=? ORDER BY id DESC LIMIT 1", (r["account_id"],)).fetchone()
    if last["id"] != r["id"]:
        raise ApiError(409, "Only the most recent reconciliation can be undone")
    c.db.execute("UPDATE journal_lines SET recon_id=NULL WHERE recon_id=?", (r["id"],))
    c.db.execute("DELETE FROM reconciliations WHERE id=?", (r["id"],))
    audit(c.db, c.user, "reconcile_undo", "account", r["account_id"], f"through {r['statement_date']}")
    return {"ok": True}


# ---- products & inventory

def item_out(r):
    d = dict(r)
    d["taxable"], d["active"] = bool(d["taxable"]), bool(d["active"])
    d["value"] = D(r["value"])
    d["avg_cost"] = round(r["value"] / 100 / r["qty"], 4) if r["qty"] > 0 else d["cost"]
    d["low"] = bool(r["kind"] == "inventory" and r["reorder_point"] is not None and r["qty"] <= r["reorder_point"])
    return d


def code_account(db, code, name, typ, subtype):
    r = db.execute("SELECT id FROM accounts WHERE code=?", (code,)).fetchone()
    return r["id"] if r else db.execute("INSERT INTO accounts(code,name,type,subtype) VALUES(?,?,?,?)", (code, name, typ, subtype)).lastrowid


@route("GET", "/api/items")
def r_items(c):
    q = (c.qs("q") or "").lower()
    out = [item_out(r) for r in c.db.execute("SELECT * FROM items ORDER BY name COLLATE NOCASE").fetchall()]
    if c.qs("active") == "1":
        out = [x for x in out if x["active"]]
    if c.qs("kind"):
        out = [x for x in out if x["kind"] == c.qs("kind")]
    return [x for x in out if not q or q in x["name"].lower() or q in (x["sku"] or "").lower()]


def item_fields(db, b, existing=None):
    name = need(b, "name", "Name")
    kind = b.get("kind") or (existing["kind"] if existing else "service")
    if kind not in ("service", "inventory", "nonstock"):
        raise ApiError(400, "Choose a product type")
    if existing and kind != existing["kind"] and (existing["qty"] or db.execute("SELECT 1 FROM stock_moves WHERE item_id=?", (existing["id"],)).fetchone()):
        raise ApiError(409, "This product has stock history, so its type cannot be changed.")
    price = float(dec(b.get("sale_price") or 0, "Price"))
    cost = float(dec(b.get("cost") or 0, "Cost"))
    if price < 0 or cost < 0:
        raise ApiError(400, "Price and cost cannot be negative")
    inc = get_account(db, b.get("income_account_id") or default_revenue_account(db), ("revenue",), "Income account")["id"]
    cogs = asset = None
    if kind == "inventory":
        cogs = get_account(db, b.get("cogs_account_id") or ensure_account(db, "5000", "Cost of Goods Sold", "expense", "cogs"), ("expense",), "Cost of goods sold account")["id"]
        asset = get_account(db, b.get("asset_account_id") or ensure_account(db, "1200", "Inventory", "asset", "inventory"), ("asset",), "Inventory asset account")["id"]
    rp = b.get("reorder_point")
    return (name, text(b, "sku", 40), kind, text(b, "description", 300), price, cost, 1 if b.get("taxable", True) else 0, inc, cogs, asset,
            float(dec(rp, "Reorder point")) if rp not in (None, "") else None)


@route("POST", "/api/items", "write")
def r_item_new(c):
    f = item_fields(c.db, c.body)
    cur = c.db.execute("INSERT INTO items(name,sku,kind,description,sale_price,cost,taxable,income_account_id,cogs_account_id,asset_account_id,reorder_point,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", f + (now(),))
    audit(c.db, c.user, "item_create", "item", cur.lastrowid, f[0])
    return {"id": cur.lastrowid}


@route("PUT", "/api/items/:id", "write")
def r_item_upd(c):
    it = get_item(c.db, c.p["id"])
    if not it:
        raise ApiError(404, "Product not found")
    f = item_fields(c.db, c.body, it)
    c.db.execute("UPDATE items SET name=?,sku=?,kind=?,description=?,sale_price=?,cost=?,taxable=?,income_account_id=?,cogs_account_id=?,asset_account_id=?,reorder_point=?,active=? WHERE id=?",
                 f + (1 if c.body.get("active", True) else 0, it["id"]))
    audit(c.db, c.user, "item_update", "item", it["id"], f[0])
    return {"ok": True}


@route("DELETE", "/api/items/:id", "write")
def r_item_del(c):
    it = get_item(c.db, c.p["id"])
    if not it:
        raise ApiError(404, "Product not found")
    used = c.db.execute("SELECT (SELECT COUNT(*) FROM invoice_items WHERE item_id=?)+(SELECT COUNT(*) FROM bill_items WHERE item_id=?)+(SELECT COUNT(*) FROM stock_moves WHERE item_id=?)",
                        (it["id"], it["id"], it["id"])).fetchone()[0]
    if used:
        c.db.execute("UPDATE items SET active=0 WHERE id=?", (it["id"],))
        return {"ok": True, "deactivated": True}
    c.db.execute("DELETE FROM items WHERE id=?", (it["id"],))
    audit(c.db, c.user, "item_delete", "item", it["id"], it["name"])
    return {"ok": True}


@route("POST", "/api/items/:id/adjust", "write")
def r_item_adjust(c):
    it = get_item(c.db, c.p["id"])
    if not it or it["kind"] != "inventory":
        raise ApiError(400, "Only inventory products have stock to adjust")
    d = pdate(need(c.body, "date", "Date"))
    q = float(dec(need(c.body, "qty_change", "Quantity change"), "Quantity change"))
    if q == 0:
        raise ApiError(400, "Quantity change cannot be zero")
    reason = c.body.get("reason") or "count"
    if c.body.get("account_id"):
        off = get_account(c.db, c.body["account_id"], None, "Offset account")["id"]
    elif reason == "opening":
        off = (c.db.execute("SELECT id FROM accounts WHERE code='3000' AND active=1").fetchone() or c.db.execute("SELECT id FROM accounts WHERE type='equity' AND active=1 ORDER BY code").fetchone())["id"]
    else:
        off = code_account(c.db, "5100", "Inventory Adjustments", "expense", "cogs")
    asset = it["asset_account_id"] or ensure_account(c.db, "1200", "Inventory", "asset", "inventory")
    if off == asset:
        raise ApiError(400, "Choose a different offset account")
    memo = f"Stock adjustment — {it['name']} ({'+' if q > 0 else ''}{fmtq(q)})"
    if q > 0:
        unit = dec(c.body["unit_cost"], "Unit cost") if c.body.get("unit_cost") not in (None, "") else Decimal(str(it["value"] / 100 / it["qty"] if it["qty"] > 0 else it["cost"]))
        if unit < 0:
            raise ApiError(400, "Unit cost cannot be negative")
        v = int((Decimal(str(q)) * unit * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        stock_in(c.db, it["id"], q, v, d, "adjust", None, text(c.body, "memo", 200))
        lines = [(asset, v, 0), (off, 0, v)]
    else:
        (_, v), = stock_out(c.db, [(it["id"], -q)], d, "adjust", None)
        lines = [(off, v, 0), (asset, 0, v)]
    post_entry(c.db, d, memo, lines, "adjust", it["id"], c.uid)
    audit(c.db, c.user, "stock_adjust", "item", it["id"], memo)
    return {"ok": True}


@route("GET", "/api/items/:id/moves")
def r_item_moves(c):
    out = rows(c.db.execute(
        "SELECT m.*, i.number AS invoice_no, b.number AS bill_no FROM stock_moves m LEFT JOIN invoices i ON m.source='invoice' AND i.id=m.source_id "
        "LEFT JOIN bills b ON m.source='bill' AND b.id=m.source_id WHERE m.item_id=? ORDER BY m.date DESC, m.id DESC LIMIT 200", (c.p["id"],)))
    for m in out:
        m["value"] = D(m["value"])
        m["ref"] = m["invoice_no"] or m["bill_no"] or ("Adjustment" if m["source"] == "adjust" else "")
    return out


# ---- projects (job costing)

def project_stats(db, pid):
    pr = db.execute("SELECT contract, retainage_pct, status FROM projects WHERE id=?", (pid,)).fetchone()
    rev = db.execute("SELECT COALESCE(SUM(subtotal),0) FROM invoices WHERE project_id=? AND voided=0", (pid,)).fetchone()[0]
    paid = db.execute("SELECT COALESCE(SUM(paid),0) FROM invoices WHERE project_id=? AND voided=0", (pid,)).fetchone()[0]
    due = db.execute("SELECT COALESCE(SUM(total-paid),0) FROM invoices WHERE project_id=? AND voided=0", (pid,)).fetchone()[0]
    cogs = db.execute("SELECT COALESCE(SUM(-m.value),0) FROM stock_moves m JOIN invoices i ON m.source='invoice' AND i.id=m.source_id WHERE i.project_id=? AND m.reversed=0", (pid,)).fetchone()[0]
    bills = db.execute("SELECT COALESCE(SUM(bi.amount),0) FROM bill_items bi JOIN bills b ON b.id=bi.bill_id JOIN accounts a ON a.id=bi.account_id WHERE b.project_id=? AND b.voided=0 AND a.type='expense'", (pid,)).fetchone()[0]
    exp = db.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE project_id=? AND voided=0", (pid,)).fetchone()[0]
    labor = db.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE project_id=? AND voided=0 AND pay_method IS NOT NULL", (pid,)).fetchone()[0]
    cost = cogs + bills + exp
    contract = pr["contract"] if pr else 0
    pg = db.execute("SELECT percent FROM job_progress WHERE project_id=? ORDER BY date DESC, id DESC LIMIT 1", (pid,)).fetchone()
    pct = pg["percent"] if pg else 0.0
    earned = round(contract * pct / 100)
    held = round(rev * (pr["retainage_pct"] if pr else 0) / 100) if pr and pr["status"] != "completed" else 0
    return {"revenue": D(rev), "cogs": D(cogs), "bills_cost": D(bills), "expenses_cost": D(exp), "labor_cost": D(labor), "cost": D(cost), "profit": D(rev - cost),
            "margin": round((rev - cost) * 100 / rev, 1) if rev else None,
            "contract": D(contract), "billed": D(rev), "collected": D(paid), "owed_by_customer": D(due), "to_bill": D(max(0, contract - rev)),
            "percent_complete": pct, "earned": D(earned), "unbilled_work": D(max(0, earned - rev)), "retainage_held": D(min(held, due if due > 0 else held)),
            "est_profit": D(contract - cost) if contract else None}


def project_out(db, r):
    d = dict(r)
    d["budget"] = D(r["budget"])
    d["contract"] = D(r["contract"])
    d.update(project_stats(db, r["id"]))
    d["customer_name"] = (db.execute("SELECT name FROM contacts WHERE id=?", (r["customer_id"],)).fetchone() or {"name": None})["name"] if r["customer_id"] else None
    return d


@route("GET", "/api/projects")
def r_projects(c):
    return [project_out(c.db, r) for r in c.db.execute("SELECT * FROM projects ORDER BY status, name COLLATE NOCASE").fetchall()]


def project_fields(db, b):
    name = need(b, "name", "Project name")
    cid = b.get("customer_id") or None
    if cid and not db.execute("SELECT 1 FROM contacts WHERE id=? AND kind='customer'", (cid,)).fetchone():
        raise ApiError(400, "Customer not found")
    st = b.get("status") or "active"
    if st not in ("active", "completed"):
        raise ApiError(400, "Invalid status")
    sd = pdate(b["start_date"], "Start date") if b.get("start_date") else None
    ed = pdate(b["end_date"], "End date") if b.get("end_date") else None
    if sd and ed and ed < sd:
        raise ApiError(400, "End date is before the start date")
    try:
        ret = float(b.get("retainage_pct") or 0)
    except (TypeError, ValueError):
        raise ApiError(400, "Retainage must be a number")
    if not 0 <= ret <= 50:
        raise ApiError(400, "Retainage must be between 0 and 50 percent")
    return (name, cid, st, to_cents(b.get("budget") or 0, "Budget"), text(b, "notes", 1000),
            to_cents(b.get("contract") or 0, "Contract amount"), sd, ed, ret, text(b, "address", 200))


@route("POST", "/api/projects", "write")
def r_project_new(c):
    f = project_fields(c.db, c.body)
    cur = c.db.execute("INSERT INTO projects(name,customer_id,status,budget,notes,contract,start_date,end_date,retainage_pct,address,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)", f + (now(),))
    audit(c.db, c.user, "project_create", "project", cur.lastrowid, f[0])
    return {"id": cur.lastrowid}


@route("PUT", "/api/projects/:id", "write")
def r_project_upd(c):
    if not c.db.execute("SELECT 1 FROM projects WHERE id=?", (c.p["id"],)).fetchone():
        raise ApiError(404, "Project not found")
    f = project_fields(c.db, c.body)
    c.db.execute("UPDATE projects SET name=?,customer_id=?,status=?,budget=?,notes=?,contract=?,start_date=?,end_date=?,retainage_pct=?,address=? WHERE id=?", f + (c.p["id"],))
    return {"ok": True}


@route("DELETE", "/api/projects/:id", "write")
def r_project_del(c):
    pid = int(c.p["id"])
    if c.db.execute("SELECT (SELECT COUNT(*) FROM invoices WHERE project_id=?)+(SELECT COUNT(*) FROM bills WHERE project_id=?)+(SELECT COUNT(*) FROM expenses WHERE project_id=?)+(SELECT COUNT(*) FROM job_milestones WHERE project_id=?)+(SELECT COUNT(*) FROM job_progress WHERE project_id=?)", (pid,) * 5).fetchone()[0]:
        raise ApiError(409, "This project has transactions. Mark it completed instead of deleting it.")
    c.db.execute("DELETE FROM projects WHERE id=?", (pid,))
    return {"ok": True}


@route("GET", "/api/projects/:id")
def r_project_get(c):
    r = c.db.execute("SELECT * FROM projects WHERE id=?", (c.p["id"],)).fetchone()
    if not r:
        raise ApiError(404, "Project not found")
    d = project_out(c.db, r)
    t = today_s()
    d["invoices"] = [doc_out(x, t) for x in c.db.execute("SELECT i.*, c.name AS customer_name FROM invoices i JOIN contacts c ON c.id=i.customer_id WHERE i.project_id=? ORDER BY i.issue_date DESC", (r["id"],)).fetchall()]
    d["bills"] = [doc_out(x, t) for x in c.db.execute("SELECT b.*, c.name AS vendor_name FROM bills b JOIN contacts c ON c.id=b.vendor_id WHERE b.project_id=? ORDER BY b.bill_date DESC", (r["id"],)).fetchall()]
    ex = rows(c.db.execute("SELECT e.*, a.name AS category, COALESCE(v.name, e.payee, '') AS payee_name FROM expenses e JOIN accounts a ON a.id=e.account_id LEFT JOIN contacts v ON v.id=e.vendor_id WHERE e.project_id=? ORDER BY e.date DESC", (r["id"],)))
    for e in ex:
        e["amount"] = D(e["amount"])
    d["expenses"] = ex
    d["labor"] = [e for e in ex if e["pay_method"]]
    ms = rows(c.db.execute("SELECT m.*, i.number AS invoice_no, i.total AS inv_total, i.paid AS inv_paid, i.voided AS inv_void FROM job_milestones m LEFT JOIN invoices i ON i.id=m.invoice_id WHERE m.project_id=? ORDER BY m.sort, m.id", (r["id"],)))
    for m in ms:
        m["amount"] = D(m["amount"])
        voided = m.pop("inv_void")
        if m["invoice_id"] and voided:
            m["invoice_id"] = m["invoice_no"] = None
        m["billed"] = bool(m["invoice_id"])
        m["paid"] = D(m.pop("inv_paid") or 0) if m["billed"] else 0
        m["inv_total"] = D(m["inv_total"] or 0) if m["billed"] else 0
        m["status"] = "paid" if m["billed"] and m["paid"] >= m["inv_total"] > 0 else ("billed" if m["billed"] else ("overdue" if m["due_date"] and m["due_date"] < t else "planned"))
    d["milestones"] = ms
    d["scheduled_total"] = round(sum(m["amount"] for m in ms), 2)
    d["progress"] = rows(c.db.execute("SELECT * FROM job_progress WHERE project_id=? ORDER BY date DESC, id DESC", (r["id"],)))
    ch = rows(c.db.execute("SELECT * FROM job_changes WHERE project_id=? ORDER BY date DESC, id DESC", (r["id"],)))
    for x in ch:
        x["amount"] = D(x["amount"])
    d["changes"] = ch
    d["approved_changes"] = round(sum(x["amount"] for x in ch if x["status"] == "approved"), 2)
    d["pending_changes"] = round(sum(x["amount"] for x in ch if x["status"] == "pending"), 2)
    d["original_contract"] = round(d["contract"] - d["approved_changes"], 2)
    return d


# ---- jobs: payment schedule (deposit / progress / final), work-done tracking, per-job worker pay

MS_KINDS = ("deposit", "progress", "final", "retainage")


def job_row(db, pid):
    r = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not r:
        raise ApiError(404, "Job not found")
    return r


@route("POST", "/api/projects/:id/milestones", "write")
def r_ms_new(c):
    job_row(c.db, c.p["id"])
    kind = c.body.get("kind") or "progress"
    if kind not in MS_KINDS:
        raise ApiError(400, "Invalid payment type")
    amt = to_cents(need(c.body, "amount", "Amount"))
    if amt <= 0:
        raise ApiError(400, "Amount must be greater than zero")
    due = pdate(c.body["due_date"], "Due date") if c.body.get("due_date") else None
    label = (text(c.body, "label", 120) or kind.title())
    n = c.db.execute("SELECT COALESCE(MAX(sort),0)+1 FROM job_milestones WHERE project_id=?", (c.p["id"],)).fetchone()[0]
    cur = c.db.execute("INSERT INTO job_milestones(project_id,label,kind,amount,due_date,sort,created_at) VALUES(?,?,?,?,?,?,?)", (c.p["id"], label, kind, amt, due, n, now()))
    audit(c.db, c.user, "milestone_create", "project", int(c.p["id"]), label)
    return {"id": cur.lastrowid}


@route("DELETE", "/api/milestones/:id", "write")
def r_ms_del(c):
    m = c.db.execute("SELECT m.*, i.voided AS iv FROM job_milestones m LEFT JOIN invoices i ON i.id=m.invoice_id WHERE m.id=?", (c.p["id"],)).fetchone()
    if not m:
        raise ApiError(404, "Payment step not found")
    if m["invoice_id"] and not m["iv"]:
        raise ApiError(409, "This step is already billed. Void the invoice first.")
    c.db.execute("DELETE FROM job_milestones WHERE id=?", (m["id"],))
    return {"ok": True}


@route("POST", "/api/milestones/:id/bill", "write")
def r_ms_bill(c):
    m = c.db.execute("SELECT m.*, i.voided AS iv FROM job_milestones m LEFT JOIN invoices i ON i.id=m.invoice_id WHERE m.id=?", (c.p["id"],)).fetchone()
    if not m:
        raise ApiError(404, "Payment step not found")
    if m["invoice_id"] and not m["iv"]:
        raise ApiError(409, "This step is already billed")
    job = job_row(c.db, m["project_id"])
    if not job["customer_id"]:
        raise ApiError(400, "Pick a customer on the job first")
    acc = c.db.execute("SELECT id FROM accounts WHERE type='revenue' AND active=1 ORDER BY (code='4100') DESC, code LIMIT 1").fetchone()
    body = {"customer_id": job["customer_id"], "issue_date": c.body.get("issue_date") or today_s(), "tax_rate": c.body.get("tax_rate") or 0, "project_id": job["id"],
            "notes": f"{job['name']} — {m['label']}", "items": [{"description": f"{job['name']} — {m['label']}", "qty": 1, "unit_price": D(m["amount"]), "account_id": acc["id"]}]}
    iid = create_invoice(c.db, body, c.user["id"])
    c.db.execute("UPDATE job_milestones SET invoice_id=? WHERE id=?", (iid, m["id"]))
    audit(c.db, c.user, "milestone_bill", "invoice", iid, m["label"])
    return {"invoice_id": iid}


@route("POST", "/api/projects/:id/progress", "write")
def r_progress(c):
    job_row(c.db, c.p["id"])
    try:
        pc = float(need(c.body, "percent", "Percent complete"))
    except (TypeError, ValueError):
        raise ApiError(400, "Percent must be a number")
    if not 0 <= pc <= 100:
        raise ApiError(400, "Percent must be between 0 and 100")
    d = pdate(c.body.get("date") or today_s())
    cur = c.db.execute("INSERT INTO job_progress(project_id,date,percent,note,created_at) VALUES(?,?,?,?,?)", (c.p["id"], d, pc, text(c.body, "note", 300), now()))
    return {"id": cur.lastrowid}


@route("DELETE", "/api/progress/:id", "write")
def r_progress_del(c):
    c.db.execute("DELETE FROM job_progress WHERE id=?", (c.p["id"],))
    return {"ok": True}


@route("POST", "/api/projects/:id/changes", "write")
def r_change_new(c):
    """Change order: the customer adds or removes work. Approved changes adjust the contract total and stay on record."""
    job = job_row(c.db, c.p["id"])
    amt = to_cents(need(c.body, "amount", "Amount"), allow_neg=True)
    if amt == 0:
        raise ApiError(400, "Amount cannot be zero (use a negative amount for removed work)")
    status = "pending" if c.body.get("status") == "pending" else "approved"
    label = need(c.body, "label", "What changed")
    d = pdate(c.body.get("date") or today_s())
    if status == "approved" and job["contract"] + amt < 0:
        raise ApiError(400, "That change would make the contract negative")
    cur = c.db.execute("INSERT INTO job_changes(project_id,date,label,reason,amount,status,created_by,created_at) VALUES(?,?,?,?,?,?,?,?)",
                       (job["id"], d, label, text(c.body, "reason", 400), amt, status, c.uid, now()))
    if status == "approved":
        c.db.execute("UPDATE projects SET contract=contract+? WHERE id=?", (amt, job["id"]))
        if c.body.get("add_step") and amt > 0:
            n = c.db.execute("SELECT COALESCE(MAX(sort),0)+1 FROM job_milestones WHERE project_id=?", (job["id"],)).fetchone()[0]
            c.db.execute("INSERT INTO job_milestones(project_id,label,kind,amount,sort,created_at) VALUES(?,?,?,?,?,?)", (job["id"], f"Change order: {label}"[:120], "progress", amt, n, now()))
    audit(c.db, c.user, "change_order", "project", job["id"], f"{label} {D(amt):+,.2f} ({status})")
    return {"id": cur.lastrowid}


@route("POST", "/api/changes/:id/approve", "write")
def r_change_approve(c):
    ch = c.db.execute("SELECT * FROM job_changes WHERE id=?", (c.p["id"],)).fetchone()
    if not ch:
        raise ApiError(404, "Change order not found")
    if ch["status"] == "approved":
        raise ApiError(409, "Already approved")
    job = job_row(c.db, ch["project_id"])
    if job["contract"] + ch["amount"] < 0:
        raise ApiError(400, "That change would make the contract negative")
    c.db.execute("UPDATE job_changes SET status='approved' WHERE id=?", (ch["id"],))
    c.db.execute("UPDATE projects SET contract=contract+? WHERE id=?", (ch["amount"], job["id"]))
    audit(c.db, c.user, "change_approve", "project", job["id"], ch["label"])
    return {"ok": True}


@route("DELETE", "/api/changes/:id", "write")
def r_change_del(c):
    ch = c.db.execute("SELECT * FROM job_changes WHERE id=?", (c.p["id"],)).fetchone()
    if not ch:
        raise ApiError(404, "Change order not found")
    if ch["status"] == "approved":
        job = job_row(c.db, ch["project_id"])
        billed = c.db.execute("SELECT COALESCE(SUM(subtotal),0) FROM invoices WHERE project_id=? AND voided=0", (job["id"],)).fetchone()[0]
        if job["contract"] - ch["amount"] < billed:
            raise ApiError(409, "Removing this change would put the contract below what is already billed")
        c.db.execute("UPDATE projects SET contract=contract-? WHERE id=?", (ch["amount"], job["id"]))
    c.db.execute("DELETE FROM job_changes WHERE id=?", (ch["id"],))
    audit(c.db, c.user, "change_delete", "project", ch["project_id"], ch["label"])
    return {"ok": True}


@route("POST", "/api/estimates/:id/to-job", "write")
def r_estimate_to_job(c):
    """Customer said yes: turn the estimate into a job with the contract amount and a payment schedule."""
    r = c.db.execute("SELECT e.*, c.name AS cname FROM estimates e JOIN contacts c ON c.id=e.customer_id WHERE e.id=?", (c.p["id"],)).fetchone()
    if not r:
        raise ApiError(404, "Estimate not found")
    if r["project_id"]:
        raise ApiError(409, "This estimate already has a job")
    if r["status"] in ("converted", "declined"):
        raise ApiError(409, f"A {r['status']} estimate cannot become a job")
    steps = c.body.get("steps")
    if steps is None:
        steps = [{"label": "Deposit", "kind": "deposit", "percent": 30}, {"label": "Progress payment", "kind": "progress", "percent": 40}, {"label": "Final payment", "kind": "final", "percent": 30}]
    if steps and (not isinstance(steps, list) or abs(sum(float(x.get("percent") or 0) for x in steps) - 100) > 0.01):
        raise ApiError(400, "Payment step percentages must add up to 100")
    contract = r["subtotal"]
    name = text(c.body, "name", 120) or f"{r['cname']} — {r['number']}"
    sd = pdate(c.body["start_date"], "Start date") if c.body.get("start_date") else None
    pid = c.db.execute("INSERT INTO projects(name,customer_id,status,budget,notes,contract,start_date,created_at) VALUES(?,?,?,?,?,?,?,?)",
                       (name, r["customer_id"], "active", 0, f"From estimate {r['number']}", contract, sd, now())).lastrowid
    left = contract
    for i, x in enumerate(steps or []):
        kind = x.get("kind") if x.get("kind") in MS_KINDS else "progress"
        amt = left if i == len(steps) - 1 else round(contract * float(x["percent"]) / 100)
        left -= amt
        c.db.execute("INSERT INTO job_milestones(project_id,label,kind,amount,sort,created_at) VALUES(?,?,?,?,?,?)", (pid, text(x, "label", 120) or kind.title(), kind, amt, i + 1, now()))
    c.db.execute("UPDATE estimates SET project_id=?, status='accepted' WHERE id=?", (pid, r["id"]))
    audit(c.db, c.user, "estimate_to_job", "project", pid, r["number"])
    return {"project_id": pid}


PAY_METHODS = ("check", "transfer", "cash")


@route("POST", "/api/projects/:id/labor", "write")
def r_labor(c):
    """Pay a worker for this job (check, transfer, cash). Booked as the job's wage cost."""
    job_row(c.db, c.p["id"])
    method = c.body.get("method") or "check"
    if method not in PAY_METHODS:
        raise ApiError(400, "Pay by check, transfer or cash")
    wid = c.body.get("worker_id") or None
    if wid:
        w = c.db.execute("SELECT id, name FROM contacts WHERE id=? AND kind='vendor'", (wid,)).fetchone()
        if not w:
            raise ApiError(400, "Worker not found")
        worker = w["name"]
    else:
        worker = need(c.body, "worker", "Worker name")
        wid = find_or_make_worker(c.db, worker)
    wages = code_account(c.db, "6055", "Job Labor Wages", "expense", "opex")
    pay_id = c.body.get("pay_account_id")
    if method == "cash":
        r = c.db.execute("SELECT id FROM accounts WHERE subtype='cash' AND active=1 ORDER BY code LIMIT 1").fetchone()
        if not r:
            raise ApiError(400, "No cash-on-hand account")
        pay_id = r["id"]
    elif not pay_id:
        r = c.db.execute("SELECT id FROM accounts WHERE subtype='bank' AND active=1 ORDER BY code LIMIT 1").fetchone()
        if not r:
            raise ApiError(400, "No bank account")
        pay_id = r["id"]
    body = {"date": c.body.get("date") or today_s(), "amount": need(c.body, "amount", "Amount"), "payee": worker, "vendor_id": wid, "account_id": wages, "pay_account_id": pay_id,
            "reference": method.title(), "memo": text(c.body, "memo", 300) or "Paid for this job", "project_id": job_row(c.db, c.p["id"])["id"]}
    eid = create_expense(c.db, body, c.user["id"])
    c.db.execute("UPDATE expenses SET pay_method=? WHERE id=?", (method, eid))
    audit(c.db, c.user, "job_pay", "expense", eid, worker)
    return {"id": eid}


# ---- cost reports

@route("GET", "/api/reports/inventory")
def rep_inventory(c):
    its = c.db.execute("SELECT * FROM items WHERE kind='inventory' AND (active=1 OR qty<>0) ORDER BY name COLLATE NOCASE").fetchall()
    out, tv = [], 0
    for r in its:
        avg = r["value"] / 100 / r["qty"] if r["qty"] > 0 else 0
        out.append({"label": r["name"], "sku": r["sku"] or "", "qty": r["qty"], "avg": round(avg, 2), "value": D(r["value"]), "price": r["sale_price"], "_k": "item"})
        tv += r["value"]
    ids = [x["id"] for x in c.db.execute("SELECT id FROM accounts WHERE subtype='inventory'").fetchall()]
    led = sum(b["balance"] for b in account_balances(c.db) if b["id"] in ids)
    out.append({"label": "Total inventory value", "value": D(tv), "_k": "grand"})
    out.append({"label": "Inventory in the general ledger", "value": D(led), "_k": "item"})
    out.append({"label": "Difference (should be zero)", "value": D(led - tv), "_k": "total"})
    return {"title": "Inventory Valuation", "subtitle": "Moving-average cost, as of now",
            "columns": [{"key": "label", "label": "Product"}, {"key": "sku", "label": "SKU"}, {"key": "qty", "label": "On hand", "type": "int"}, {"key": "avg", "label": "Avg cost", "type": "money"},
                        {"key": "value", "label": "Value", "type": "money"}, {"key": "price", "label": "Sale price", "type": "money"}], "rows": out}


@route("GET", "/api/reports/product-profit")
def rep_product_profit(c):
    start, end = period(c)
    rev = {r["item_id"]: r for r in c.db.execute("SELECT ii.item_id, SUM(ii.amount) rev, SUM(ii.qty) q FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id WHERE i.voided=0 AND i.issue_date BETWEEN ? AND ? GROUP BY ii.item_id", (start, end)).fetchall()}
    cg = {r["item_id"]: r["v"] for r in c.db.execute("SELECT item_id, SUM(-value) v FROM stock_moves WHERE source='invoice' AND reversed=0 AND date BETWEEN ? AND ? GROUP BY item_id", (start, end)).fetchall()}
    names = {r["id"]: r["name"] for r in c.db.execute("SELECT id, name FROM items").fetchall()}
    out, tr, tc = [], 0, 0
    for iid in sorted(rev, key=lambda k: -(rev[k]["rev"] or 0)):
        r, cost = rev[iid]["rev"] or 0, cg.get(iid, 0)
        out.append({"label": names.get(iid, "Lines without a product"), "qty": rev[iid]["q"], "revenue": D(r), "cogs": D(cost), "profit": D(r - cost), "margin": f"{(r - cost) * 100 / r:.1f}%" if r else "—", "_k": "item"})
        tr += r
        tc += cost
    out.append({"label": "Total", "revenue": D(tr), "cogs": D(tc), "profit": D(tr - tc), "margin": f"{(tr - tc) * 100 / tr:.1f}%" if tr else "—", "_k": "grand"})
    return {"title": "Product Profitability", "subtitle": f"{start} to {end} · cost of goods sold at average cost; services have no product cost",
            "columns": [{"key": "label", "label": "Product"}, {"key": "qty", "label": "Qty sold", "type": "int"}, {"key": "revenue", "label": "Revenue", "type": "money"},
                        {"key": "cogs", "label": "Cost of goods", "type": "money"}, {"key": "profit", "label": "Gross profit", "type": "money"}, {"key": "margin", "label": "Margin"}], "rows": out}


@route("GET", "/api/reports/project-profit")
def rep_project_profit(c):
    out, t = [], {"revenue": 0, "cost": 0, "profit": 0}
    for r in c.db.execute("SELECT * FROM projects ORDER BY name COLLATE NOCASE").fetchall():
        st = project_stats(c.db, r["id"])
        out.append({"label": r["name"], "status": r["status"], "revenue": st["revenue"], "cost": st["cost"], "profit": st["profit"], "margin": f"{st['margin']}%" if st["margin"] is not None else "—", "budget": D(r["budget"]), "_k": "item"})
        for k in t:
            t[k] += st[k]
    out.append({"label": "Total", "revenue": round(t["revenue"], 2), "cost": round(t["cost"], 2), "profit": round(t["profit"], 2), "margin": f"{t['profit'] * 100 / t['revenue']:.1f}%" if t["revenue"] else "—", "_k": "grand"})
    return {"title": "Project Profitability", "subtitle": "All-time. Cost = product cost + project bills + project expenses.",
            "columns": [{"key": "label", "label": "Project"}, {"key": "status", "label": "Status"}, {"key": "revenue", "label": "Revenue", "type": "money"}, {"key": "cost", "label": "Cost", "type": "money"},
                        {"key": "profit", "label": "Profit", "type": "money"}, {"key": "margin", "label": "Margin"}, {"key": "budget", "label": "Budget", "type": "money"}], "rows": out}


# ---- sales tax payments & credit memos

@route("POST", "/api/sales-tax/payments", "write")
def r_tax_pay(c):
    d = pdate(need(c.body, "date", "Payment date"))
    amt = to_cents(need(c.body, "amount", "Amount"))
    if amt <= 0:
        raise ApiError(400, "Amount must be greater than zero")
    acc = get_account(c.db, c.body.get("account_id"), ("bank",), "Paid from")
    jid = post_entry(c.db, d, text(c.body, "memo", 200) or "Sales tax payment", [(sys_account(c.db, "salestax"), amt, 0), (acc["id"], 0, amt)], "tax_payment", None, c.uid)
    audit(c.db, c.user, "sales_tax_payment", "journal", jid, f"${D(amt):,.2f}")
    return {"id": jid, "balance": D(balance_of(c.db, "salestax"))}


@route("GET", "/api/sales-tax/payments")
def r_tax_payments(c):
    tax = sys_account(c.db, "salestax")
    out = rows(c.db.execute("SELECT e.id, e.date, e.memo, e.reversed_by, COALESCE(SUM(l.debit),0) AS amount FROM journal_entries e JOIN journal_lines l ON l.entry_id=e.id AND l.account_id=? "
                            "WHERE e.source='tax_payment' GROUP BY e.id ORDER BY e.date DESC, e.id DESC LIMIT 100", (tax,)))
    for r in out:
        r["amount"] = D(r["amount"])
    return {"payments": out, "balance": D(balance_of(c.db, "salestax"))}


@route("POST", "/api/invoices/:id/credit", "write")
def r_invoice_credit(c):
    iid = int(c.p["id"])
    inv = c.db.execute("SELECT * FROM invoices WHERE id=?", (iid,)).fetchone()
    if not inv:
        raise ApiError(404, "Invoice not found")
    if inv["voided"]:
        raise ApiError(409, "This invoice is void")
    d = pdate(need(c.body, "date", "Date"))
    amt = to_cents(need(c.body, "amount", "Credit amount"))
    bal = inv["total"] - inv["paid"]
    if amt <= 0 or amt > bal:
        raise ApiError(400, f"Credit must be between $0.01 and the balance due (${D(bal):,.2f})")
    tax_part = int(round(amt * inv["tax"] / inv["total"])) if inv["total"] and inv["tax"] else 0
    rev_part = amt - tax_part
    by_acc = {}
    for r in c.db.execute("SELECT account_id, SUM(amount) a FROM invoice_items WHERE invoice_id=? GROUP BY account_id ORDER BY account_id", (iid,)).fetchall():
        by_acc[r["account_id"]] = r["a"]
    base = sum(by_acc.values()) or 1
    alloc, left = {}, rev_part
    keys = list(by_acc)
    for i, k in enumerate(keys):
        alloc[k] = left if i == len(keys) - 1 else int(round(rev_part * by_acc[k] / base))
        left -= alloc[k]
    lines = [(k, v, 0) for k, v in alloc.items()]
    if tax_part:
        lines.append((sys_account(c.db, "salestax"), tax_part, 0))
    ar = sys_account(c.db, "ar")
    lines.append((ar, 0, amt))
    reason = text(c.body, "reason", 200) or "Credit / discount"
    cur = c.db.execute("INSERT INTO payments(kind,doc_id,date,amount,account_id,method,reference,memo,created_by,created_at) VALUES('invoice',?,?,?,?,'Credit memo',?,?,?,?)",
                       (iid, d, amt, ar, reason, reason, c.uid, now()))
    jid = post_entry(c.db, d, f"Credit memo on {inv['number']} — {reason}", lines, "credit_memo", cur.lastrowid, c.uid)
    c.db.execute("UPDATE payments SET journal_id=? WHERE id=?", (jid, cur.lastrowid))
    refresh_paid(c.db, "invoice", iid)
    audit(c.db, c.user, "credit_memo", "invoice", iid, f"{inv['number']} ${D(amt):,.2f} {reason}")
    return {"id": cur.lastrowid}


# ---- CSV import: customers, vendors, chart of accounts, opening balances

IMPORT_ALIASES = {
    "name": ["name", "customer", "customer name", "vendor", "vendor name", "company", "company name", "display name"], "email": ["email", "e-mail", "email address"],
    "phone": ["phone", "phone number", "telephone"], "address": ["address", "street", "street address", "address 1"], "city": ["city"], "state": ["state", "st"],
    "zip": ["zip", "zip code", "postal code", "postcode"], "tax_id": ["tax id", "ein", "tin", "ssn", "tax id (ein/ssn)"], "terms_days": ["terms", "terms days", "payment terms", "net days"],
    "tax_exempt": ["tax exempt", "tax-exempt", "exempt"], "is_1099": ["1099", "is 1099", "1099 vendor", "track 1099"], "notes": ["notes", "note"],
    "code": ["code", "account number", "number", "acct", "account no", "account #", "no."], "type": ["type", "account type"], "subtype": ["subtype"],
    "date": ["date"], "account": ["account", "account code", "account number", "account name", "code"], "debit": ["debit", "debits"], "credit": ["credit", "credits"],
}
IMPORT_TEMPLATES = {
    "customers": "name,email,phone,address,city,state,zip,terms_days,tax_exempt,notes\nAcme Corp,ap@acme.example,617-555-0100,1 Main St,Boston,MA,02108,30,no,\n",
    "vendors": "name,email,phone,address,city,state,zip,terms_days,is_1099,tax_id,notes\nJane Doe Design,jane@example.com,,,,MA,,30,yes,12-3456789,\n",
    "accounts": "code,name,type,subtype\n6200,Equipment Rental,expense,opex\n",
    "opening": "date,account,debit,credit\n2026-01-01,1000,25000.00,\n2026-01-01,3000,,25000.00\n",
}


def import_cols(headers):
    low = [h.strip().lower().replace("*", "") for h in headers]
    cols = {}
    for field, names in IMPORT_ALIASES.items():
        for n in names:
            if n in low:
                cols[field] = low.index(n)
                break
    return cols


def truthy(v):
    return str(v or "").strip().lower() in ("1", "y", "yes", "true", "x")


@route("GET", "/api/import/:kind/template")
def r_import_template(c):
    if c.p["kind"] not in IMPORT_TEMPLATES:
        raise ApiError(404, "Unknown import type")
    return Raw(IMPORT_TEMPLATES[c.p["kind"]].encode(), "text/csv", f"{c.p['kind']}-template.csv")


@route("POST", "/api/import/:kind", "write")
def r_import(c):
    kind = c.p["kind"]
    if kind not in IMPORT_TEMPLATES:
        raise ApiError(404, "Unknown import type")
    commit = bool(c.body.get("commit"))
    headers, data = parse_csv_rows(str(c.body.get("csv") or ""))
    cols = import_cols(headers)
    need_cols = {"customers": ["name"], "vendors": ["name"], "accounts": ["code", "name", "type"], "opening": ["account"]}[kind]
    missing = [n for n in need_cols if n not in cols]
    if missing or (kind == "opening" and "debit" not in cols and "credit" not in cols):
        raise ApiError(400, "Missing column(s): " + ", ".join(missing or ["debit / credit"]) + ". Download the template to see the expected headers.")

    def cell(r, f):
        i = cols.get(f)
        return r[i].strip() if i is not None and i < len(r) else ""
    parsed, errors, skipped = [], [], 0
    if kind in ("customers", "vendors"):
        ck = kind[:-1]
        existing = {r["name"].lower() for r in c.db.execute("SELECT name FROM contacts WHERE kind=?", (ck,)).fetchall()}
        co_terms = c.db.execute("SELECT default_terms FROM company WHERE id=1").fetchone()[0]
        seen = set()
        for n, r in enumerate(data, 2):
            name = cell(r, "name")
            if not name:
                errors.append(f"Row {n}: name is missing")
                continue
            if name.lower() in existing or name.lower() in seen:
                skipped += 1
                continue
            seen.add(name.lower())
            email = cell(r, "email")
            if email and not valid_email(email):
                errors.append(f"Row {n}: invalid email “{email}”")
                continue
            try:
                terms = int(cell(r, "terms_days").lower().replace("net", "").strip() or co_terms)
            except ValueError:
                errors.append(f"Row {n}: payment terms must be a number of days")
                continue
            parsed.append({"name": name, "email": email or None, "phone": cell(r, "phone") or None, "address": cell(r, "address") or None, "city": cell(r, "city") or None,
                           "state": cell(r, "state")[:2] or None, "zip": cell(r, "zip") or None, "tax_id": cell(r, "tax_id") or None, "notes": cell(r, "notes") or None,
                           "terms_days": terms, "tax_exempt": 1 if truthy(cell(r, "tax_exempt")) and ck == "customer" else 0, "is_1099": 1 if truthy(cell(r, "is_1099")) and ck == "vendor" else 0})
        preview = [{"a": p["name"], "b": p["email"] or "", "c": f"Net {p['terms_days']}"} for p in parsed[:10]]
    elif kind == "accounts":
        existing = {r["code"] for r in c.db.execute("SELECT code FROM accounts").fetchall()}
        seen = set()
        for n, r in enumerate(data, 2):
            code, name, typ = cell(r, "code"), cell(r, "name"), cell(r, "type").lower()
            if not code or not name:
                errors.append(f"Row {n}: account number and name are required")
                continue
            if typ not in ("asset", "liability", "equity", "revenue", "expense"):
                errors.append(f"Row {n}: type must be asset, liability, equity, revenue or expense")
                continue
            if not re.fullmatch(r"[0-9A-Za-z.\-]{2,10}", code):
                errors.append(f"Row {n}: invalid account number “{code}”")
                continue
            if code in existing or code in seen:
                skipped += 1
                continue
            seen.add(code)
            parsed.append({"code": code, "name": name, "type": typ, "subtype": cell(r, "subtype") or {"expense": "opex", "revenue": "sales"}.get(typ, "other")})
        preview = [{"a": p["code"], "b": p["name"], "c": p["type"]} for p in parsed[:10]]
    else:  # opening balances
        accts = c.db.execute("SELECT id, code, name FROM accounts WHERE active=1").fetchall()
        by_code = {a["code"].lower(): a["id"] for a in accts}
        by_name = {a["name"].lower(): a["id"] for a in accts}
        dflt = c.body.get("date")
        td = tc = 0
        for n, r in enumerate(data, 2):
            key = cell(r, "account").lower()
            aid = by_code.get(key) or by_name.get(key)
            if not key:
                continue
            if not aid:
                errors.append(f"Row {n}: unknown account “{cell(r, 'account')}”")
                continue
            dr, cr = parse_amount(cell(r, "debit")) if "debit" in cols else None, parse_amount(cell(r, "credit")) if "credit" in cols else None
            dr, cr = abs(dr or 0), abs(cr or 0)
            d = parse_date_any(cell(r, "date")) if "date" in cols and cell(r, "date") else (pdate(dflt) if dflt else None)
            if not d:
                errors.append(f"Row {n}: date is missing")
                continue
            if not dr and not cr:
                continue
            td += dr
            tc += cr
            parsed.append({"date": d, "account_id": aid, "debit": dr, "credit": cr, "label": cell(r, "account")})
        if not errors and parsed and td != tc and not c.body.get("plug"):
            errors.append(f"Debits ${D(td):,.2f} and credits ${D(tc):,.2f} differ by ${abs(D(td - tc)):,.2f}. Fix the file, or tick “post the difference to Owner's Equity”.")
        preview = [{"a": p["label"], "b": f"${D(p['debit']):,.2f}" if p["debit"] else "", "c": f"${D(p['credit']):,.2f}" if p["credit"] else ""} for p in parsed[:10]]
    if not commit:
        return {"ok": len(parsed), "skipped": skipped, "errors": errors[:10], "error_count": len(errors), "preview": preview}
    if errors:
        raise ApiError(400, f"{len(errors)} row(s) need fixing first. {errors[0]}")
    if not parsed:
        raise ApiError(400, "Nothing new to import")
    if kind in ("customers", "vendors"):
        for p in parsed:
            c.db.execute(f"INSERT INTO contacts(kind,{','.join(CONTACT_FIELDS)},terms_days,tax_exempt,is_1099,created_at) VALUES(?,{','.join('?' * len(CONTACT_FIELDS))},?,?,?,?)",
                         [kind[:-1]] + [p[f] for f in CONTACT_FIELDS] + [p["terms_days"], p["tax_exempt"], p["is_1099"], now()])
    elif kind == "accounts":
        c.db.executemany("INSERT INTO accounts(code,name,type,subtype) VALUES(?,?,?,?)", [(p["code"], p["name"], p["type"], p["subtype"]) for p in parsed])
    else:
        lines = [(p["account_id"], p["debit"], p["credit"]) for p in parsed]
        diff = sum(l[1] for l in lines) - sum(l[2] for l in lines)
        if diff:
            eq = (c.db.execute("SELECT id FROM accounts WHERE code='3000'").fetchone() or c.db.execute("SELECT id FROM accounts WHERE type='equity' ORDER BY code").fetchone())["id"]
            lines.append((eq, 0, diff) if diff > 0 else (eq, -diff, 0))
        post_entry(c.db, parsed[0]["date"], "Opening balances (imported)", lines, "manual", None, c.uid)
    audit(c.db, c.user, "import", kind, None, f"{len(parsed)} rows")
    return {"imported": len(parsed), "skipped": skipped}


# ---- recurring invoices & bills

FREQS = {"weekly": 7, "biweekly": 14, "monthly": 1, "quarterly": 3, "yearly": 12}


def add_months(d, n):
    y, m = d.year + (d.month - 1 + n) // 12, (d.month - 1 + n) % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def nth_date(start, freq, n):
    if freq in ("weekly", "biweekly"):
        return start + timedelta(days=FREQS[freq] * n)
    return add_months(start, FREQS[freq] * n)


def run_recurring(db, uid=None):
    made, t = 0, today_s()
    for r in db.execute("SELECT id FROM recurring WHERE active=1 AND next_date<=?", (t,)).fetchall():
        for _ in range(12):  # catch up on missed periods, but never loop forever
            row = db.execute("SELECT * FROM recurring WHERE id=?", (r["id"],)).fetchone()
            nd = row["next_date"]
            if nd > t:
                break
            if row["end_date"] and nd > row["end_date"]:
                db.execute("UPDATE recurring SET active=0 WHERE id=?", (row["id"],))
                break
            payload = json.loads(row["payload"])
            db.execute("SAVEPOINT rec")
            try:
                if row["kind"] == "invoice":
                    create_invoice(db, dict(payload, issue_date=nd, due_date=None), uid)
                else:
                    create_bill(db, dict(payload, bill_date=nd, due_date=None), uid)
                db.execute("RELEASE rec")
            except ApiError as e:
                db.execute("ROLLBACK TO rec")
                db.execute("RELEASE rec")
                db.execute("UPDATE recurring SET last_error=? WHERE id=?", (f"{nd}: {e.msg}", row["id"]))
                break
            runs = row["runs"] + 1
            db.execute("UPDATE recurring SET runs=?, next_date=?, last_error=NULL, last_run=? WHERE id=?",
                       (runs, nth_date(date.fromisoformat(row["start_date"]), row["frequency"], runs).isoformat(), nd, row["id"]))
            made += 1
    if made:
        audit(db, None, "recurring_run", "recurring", None, f"{made} document(s) created")
    return made


def recurring_out(db, r):
    d = dict(r)
    p = json.loads(r["payload"])
    d.pop("payload")
    d["active"] = bool(r["active"])
    try:
        if r["kind"] == "invoice":
            b = build_invoice(db, dict(p, issue_date=r["next_date"], due_date=None))
            d.update(party=b["cust"]["name"], total=D(b["total"]))
        else:
            b = build_bill(db, dict(p, bill_date=r["next_date"], due_date=None))
            d.update(party=b["v"]["name"], total=D(b["total"]))
    except ApiError:
        d.update(party="(contact missing)", total=None)
    return d


@route("GET", "/api/recurring")
def r_recurring(c):
    return [recurring_out(c.db, r) for r in c.db.execute("SELECT * FROM recurring ORDER BY active DESC, next_date").fetchall()]


@route("POST", "/api/recurring", "write")
def r_recurring_new(c):
    b = c.body
    kind, freq = b.get("kind"), b.get("frequency")
    if kind not in ("invoice", "bill") or freq not in FREQS:
        raise ApiError(400, "Choose invoice or bill, and how often it repeats")
    start = pdate(need(b, "start_date", "First run date"), "First run date")
    end = pdate(b["end_date"], "End date") if b.get("end_date") else None
    payload = {k: v for k, v in (b.get("payload") or {}).items() if k not in ("issue_date", "bill_date", "due_date")}
    probe = dict(payload, issue_date=start, due_date=None) if kind == "invoice" else dict(payload, bill_date=start, due_date=None)
    (build_invoice if kind == "invoice" else build_bill)(c.db, probe)  # validates the template
    cur = c.db.execute("INSERT INTO recurring(kind,name,frequency,start_date,next_date,end_date,payload,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                       (kind, text(b, "name", 100), freq, start, start, end, json.dumps(payload), c.uid, now()))
    audit(c.db, c.user, "recurring_create", "recurring", cur.lastrowid, f"{kind} {freq}")
    return {"id": cur.lastrowid}


@route("PUT", "/api/recurring/:id", "write")
def r_recurring_upd(c):
    r = c.db.execute("SELECT * FROM recurring WHERE id=?", (c.p["id"],)).fetchone()
    if not r:
        raise ApiError(404, "Schedule not found")
    end = pdate(c.body["end_date"], "End date") if c.body.get("end_date") else None
    c.db.execute("UPDATE recurring SET active=?, end_date=? WHERE id=?", (1 if c.body.get("active", True) else 0, end, r["id"]))
    return {"ok": True}


@route("DELETE", "/api/recurring/:id", "write")
def r_recurring_del(c):
    c.db.execute("DELETE FROM recurring WHERE id=?", (c.p["id"],))
    return {"ok": True}


@route("POST", "/api/recurring/run", "write")
def r_recurring_run(c):
    return {"created": run_recurring(c.db, c.uid)}


# ---- estimates (quotes)

def est_status(r, t):
    return "expired" if r["status"] == "sent" and r["expiry_date"] and r["expiry_date"] < t else r["status"]


def est_payload(body):
    keep = ("customer_id", "items", "tax_rate", "notes", "project_id")
    return {k: body.get(k) for k in keep if k in body}


def est_build(db, body):
    issue = pdate(need(body, "issue_date", "Issue date"), "Issue date")
    expiry = pdate(body["expiry_date"], "Expiry date") if body.get("expiry_date") else (date.fromisoformat(issue) + timedelta(days=30)).isoformat()
    if expiry < issue:
        raise ApiError(400, "Expiry date cannot be before the issue date")
    payload = est_payload(body)
    b = build_invoice(db, dict(payload, issue_date=issue, due_date=expiry))
    return issue, expiry, payload, b


@route("GET", "/api/estimates")
def r_estimates(c):
    t = today_s()
    out = []
    for r in c.db.execute("SELECT e.*, c.name AS customer_name FROM estimates e JOIN contacts c ON c.id=e.customer_id ORDER BY e.issue_date DESC, e.id DESC LIMIT 500").fetchall():
        d = {k: r[k] for k in ("id", "number", "customer_id", "customer_name", "issue_date", "expiry_date", "invoice_id")}
        d.update(status=est_status(r, t), subtotal=D(r["subtotal"]), tax=D(r["tax"]), total=D(r["total"]))
        out.append(d)
    q, st = (c.qs("q") or "").lower(), c.qs("status")
    return [x for x in out if (not st or x["status"] == st) and (not q or q in x["number"].lower() or q in x["customer_name"].lower())]


@route("GET", "/api/estimates/:id")
def r_estimate_get(c):
    r = c.db.execute("SELECT e.*, c.name AS customer_name, c.email AS customer_email, c.address AS customer_address, c.city AS customer_city, c.state AS customer_state, c.zip AS customer_zip "
                     "FROM estimates e JOIN contacts c ON c.id=e.customer_id WHERE e.id=?", (c.p["id"],)).fetchone()
    if not r:
        raise ApiError(404, "Estimate not found")
    p = json.loads(r["payload"])
    b = build_invoice(c.db, dict(p, issue_date=r["issue_date"], due_date=r["expiry_date"]))
    d = {k: r[k] for k in r.keys() if k not in ("payload", "subtotal", "tax", "total", "status")}
    d.update(status=est_status(r, today_s()), raw_status=r["status"], subtotal=D(r["subtotal"]), tax=D(r["tax"]), total=D(r["total"]), tax_rate=b["rate"], project_id=p.get("project_id"), job_id=r["project_id"],
             items=[{"description": i[0], "qty": i[1], "unit_price": i[2], "amount": D(i[3]), "taxable": bool(i[4]), "account_id": i[5], "item_id": i[6]} for i in b["items"]])
    return d


@route("POST", "/api/estimates", "write")
def r_estimate_new(c):
    issue, expiry, payload, b = est_build(c.db, c.body)
    cur = c.db.execute("INSERT INTO estimates(customer_id,issue_date,expiry_date,subtotal,tax,total,payload,notes,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (b["cust"]["id"], issue, expiry, b["subtotal"], b["tax"], b["total"], json.dumps(payload), b["notes"], c.uid, now()))
    c.db.execute("UPDATE estimates SET number=? WHERE id=?", (f"EST-{1000 + cur.lastrowid}", cur.lastrowid))
    audit(c.db, c.user, "estimate_create", "estimate", cur.lastrowid, f"${D(b['total']):,.2f}")
    return {"id": cur.lastrowid}


@route("PUT", "/api/estimates/:id", "write")
def r_estimate_upd(c):
    r = c.db.execute("SELECT * FROM estimates WHERE id=?", (c.p["id"],)).fetchone()
    if not r:
        raise ApiError(404, "Estimate not found")
    if r["status"] in ("converted", "accepted"):
        raise ApiError(409, f"A {r['status']} estimate cannot be edited")
    issue, expiry, payload, b = est_build(c.db, c.body)
    c.db.execute("UPDATE estimates SET customer_id=?,issue_date=?,expiry_date=?,subtotal=?,tax=?,total=?,payload=?,notes=? WHERE id=?",
                 (b["cust"]["id"], issue, expiry, b["subtotal"], b["tax"], b["total"], json.dumps(payload), b["notes"], r["id"]))
    return {"id": r["id"]}


@route("POST", "/api/estimates/:id/status", "write")
def r_estimate_status(c):
    r = c.db.execute("SELECT * FROM estimates WHERE id=?", (c.p["id"],)).fetchone()
    st = c.body.get("status")
    if not r:
        raise ApiError(404, "Estimate not found")
    if st not in ("draft", "sent", "accepted", "declined") or r["status"] == "converted":
        raise ApiError(409, "That status change is not allowed")
    c.db.execute("UPDATE estimates SET status=? WHERE id=?", (st, r["id"]))
    return {"ok": True}


@route("POST", "/api/estimates/:id/convert", "write")
def r_estimate_convert(c):
    r = c.db.execute("SELECT * FROM estimates WHERE id=?", (c.p["id"],)).fetchone()
    if not r:
        raise ApiError(404, "Estimate not found")
    if r["status"] == "converted":
        raise ApiError(409, "This estimate was already converted")
    p = json.loads(r["payload"])
    iid = create_invoice(c.db, dict(p, issue_date=pdate(c.body.get("issue_date") or today_s()), due_date=None), c.uid)
    c.db.execute("UPDATE estimates SET status='converted', invoice_id=? WHERE id=?", (iid, r["id"]))
    audit(c.db, c.user, "estimate_convert", "estimate", r["id"], r["number"])
    return {"invoice_id": iid}


@route("DELETE", "/api/estimates/:id", "write")
def r_estimate_del(c):
    r = c.db.execute("SELECT * FROM estimates WHERE id=?", (c.p["id"],)).fetchone()
    if not r:
        raise ApiError(404, "Estimate not found")
    if r["status"] == "converted":
        raise ApiError(409, "A converted estimate is kept for the record")
    c.db.execute("DELETE FROM estimates WHERE id=?", (r["id"],))
    return {"ok": True}


# ---- attachments (receipts, contracts)

ATT_EXT = {"pdf", "png", "jpg", "jpeg", "gif", "webp", "csv", "txt", "doc", "docx", "xls", "xlsx", "heic"}
ATT_ENTITIES = {"journal": "journal_entries", "invoice": "invoices", "bill": "bills", "expense": "expenses", "estimate": "estimates", "project": "projects"}


@route("GET", "/api/attachments")
def r_attachments(c):
    ent, eid = c.qs("entity"), c.qs("id")
    if ent not in ATT_ENTITIES:
        raise ApiError(400, "Unknown attachment target")
    return rows(c.db.execute("SELECT id, filename, mime, size, created_at FROM attachments WHERE entity=? AND entity_id=? ORDER BY id DESC", (ent, eid)))


@route("POST", "/api/attachments", "write")
def r_attachment_new(c):
    ent = c.body.get("entity")
    if ent not in ATT_ENTITIES:
        raise ApiError(400, "Unknown attachment target")
    eid = int(c.body.get("entity_id") or 0)
    if not c.db.execute(f"SELECT 1 FROM {ATT_ENTITIES[ent]} WHERE id=?", (eid,)).fetchone():
        raise ApiError(404, "Record not found")
    name = os.path.basename(str(c.body.get("filename") or "").strip())[:150]
    if not name or name.rsplit(".", 1)[-1].lower() not in ATT_EXT:
        raise ApiError(400, "Allowed file types: " + ", ".join(sorted(ATT_EXT)))
    try:
        raw = base64.b64decode(str(c.body.get("data") or ""), validate=True)
    except Exception:
        raise ApiError(400, "The file could not be read")
    if not raw:
        raise ApiError(400, "The file is empty")
    if len(raw) > 5 * 1024 * 1024:
        raise ApiError(413, "Files are limited to 5 MB")
    cur = c.db.execute("INSERT INTO attachments(entity,entity_id,filename,mime,size,data,created_by,created_at) VALUES(?,?,?,?,?,?,?,?)",
                       (ent, eid, name, text(c.body, "mime", 100), len(raw), raw, c.uid, now()))
    audit(c.db, c.user, "attachment_add", ent, eid, name)
    return {"id": cur.lastrowid}


@route("GET", "/api/attachments/:id/download")
def r_attachment_dl(c):
    r = c.db.execute("SELECT * FROM attachments WHERE id=?", (c.p["id"],)).fetchone()
    if not r:
        raise ApiError(404, "File not found")
    return Raw(bytes(r["data"]), r["mime"] or "application/octet-stream", r["filename"])


@route("DELETE", "/api/attachments/:id", "write")
def r_attachment_del(c):
    r = c.db.execute("SELECT entity, entity_id, filename FROM attachments WHERE id=?", (c.p["id"],)).fetchone()
    if not r:
        raise ApiError(404, "File not found")
    c.db.execute("DELETE FROM attachments WHERE id=?", (c.p["id"],))
    audit(c.db, c.user, "attachment_delete", r["entity"], r["entity_id"], r["filename"])
    return {"ok": True}


# ---- unified daily bookkeeping (the existing journal remains authoritative)

def bookkeeping_records(c):
    sql = 'SELECT j.*, e.memo AS expense_note, e.payee, e.reference, e.project_id, e.id AS expense_id FROM journal_entries j LEFT JOIN expenses e ON j.source=\'expense\' AND e.id=j.source_id WHERE 1=1'
    args = []
    start, end = c.qs('start'), c.qs('end')
    if start: start = pdate(start); sql += ' AND j.date>=?'; args.append(start)
    if end: end = pdate(end); sql += ' AND j.date<=?'; args.append(end)
    if start and end and start > end: raise ApiError(400, 'Start must not be after end')
    out = []
    for r in rows(c.db.execute(sql+' ORDER BY j.date DESC,j.id DESC',args)):
        lines = rows(c.db.execute('SELECT a.name,a.type,a.code,l.debit,l.credit FROM journal_lines l JOIN accounts a ON a.id=l.account_id WHERE l.entry_id=? ORDER BY l.id',(r['id'],)))
        targets = [('journal',r['id'])]
        if r['source'] in ('expense','invoice','bill') and r['source_id']: targets.append((r['source'],r['source_id']))
        files=[]
        for ent,eid in targets:
            files.extend(rows(c.db.execute('SELECT id,filename,size FROM attachments WHERE entity=? AND entity_id=? ORDER BY id',(ent,eid))))
        revenue=sum(l['credit']-l['debit'] for l in lines if l['type']=='revenue')
        cost=sum(l['debit']-l['credit'] for l in lines if l['type']=='expense')
        # Reversals are actual ledger entries; totals use net postings, not gross movements.
        r.update(lines=[dict(l,debit=D(l['debit']),credit=D(l['credit'])) for l in lines],amount=D(sum(l['debit'] for l in lines)),revenue=D(revenue),cost=D(cost),files=files,notes=r['expense_note'] or '',category=', '.join(l['name'] for l in lines if l['type'] in ('revenue','expense')),accounts=', '.join(l['name'] for l in lines))
        out.append(r)
    source=c.qs('source'); query=(c.qs('q') or '').casefold()
    return [r for r in out if (not source or r['source']==source) and (not query or query in ' '.join(str(r.get(k) or '') for k in ('memo','notes','payee','reference','accounts')).casefold())]

@route('GET','/api/bookkeeping')
def r_bookkeeping(c):
    return bookkeeping_records(c)

@route('GET','/api/bookkeeping/export')
def r_bookkeeping_export(c):
    import zipfile
    from bookkeeping import xlsx
    records=bookkeeping_records(c)
    transactions=[['Journal ID','Date','Source','Description','Notes','Payee','Reference','Project ID','Accounts','Debit total','Net revenue','Net expense','Reversed by','Attachments']]
    lines=[['Journal ID','Date','Account code','Account','Debit','Credit']]
    files=[['Journal ID','Attachment ID','Filename','Archive path']]
    payloads={}
    for r in records:
        transactions.append([r['id'],r['date'],r['source'],r['memo'],r['notes'],r['payee'],r['reference'],r['project_id'],r['accounts'],r['amount'],r['revenue'],r['cost'],r['reversed_by'],', '.join(f['filename'] for f in r['files'])])
        for l in r['lines']: lines.append([r['id'],r['date'],l['code'],l['name'],l['debit'],l['credit']])
        for f in r['files']:
            name=re.sub(r'[^\w. -]','_',f['filename'])[:150] or 'file'
            path=f"receipts/{f['id']}_{name}"
            files.append([r['id'],f['id'],f['filename'],path])
            payloads[f['id']]=path
    rev=round(sum(r['revenue'] for r in records),2); cost=round(sum(r['cost'] for r in records),2)
    summary=[['Metric','Value'],['Book',c.book['name']],['Start',c.qs('start') or 'All'],['End',c.qs('end') or 'All'],['Entries',len(records)],['Net posted revenue',rev],['Net posted expense',cost],['Net income',round(rev-cost,2)],['Basis','Ledger postings; includes reversals and closing entries; not cash flow']]
    data=xlsx([('Summary',summary),('Transactions',transactions),('Journal lines',lines),('Attachments',files)])
    if c.qs('format')=='zip':
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
            z.writestr('bookkeeping.xlsx',data)
            for fid,path in payloads.items():
                f=c.db.execute('SELECT data FROM attachments WHERE id=?',(fid,)).fetchone()
                if f: z.writestr(path,bytes(f['data']))
        return Raw(buf.getvalue(),'application/zip','bookkeeping.zip')
    return Raw(data,'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet','bookkeeping.xlsx')


# ---- tax rates

@route("GET", "/api/tax-rates")
def r_tax_rates(c):
    return [dict(r, active=bool(r["active"])) for r in c.db.execute("SELECT * FROM tax_rates ORDER BY name COLLATE NOCASE").fetchall()]


@route("POST", "/api/tax-rates", "write")
def r_tax_rate_new(c):
    rate = float(dec(need(c.body, "rate", "Rate"), "Rate"))
    if not 0 <= rate <= 30:
        raise ApiError(400, "Rate must be between 0 and 30 percent")
    cur = c.db.execute("INSERT INTO tax_rates(name,rate) VALUES(?,?)", (need(c.body, "name", "Name"), rate))
    return {"id": cur.lastrowid}


@route("PUT", "/api/tax-rates/:id", "write")
def r_tax_rate_upd(c):
    rate = float(dec(need(c.body, "rate", "Rate"), "Rate"))
    if not 0 <= rate <= 30:
        raise ApiError(400, "Rate must be between 0 and 30 percent")
    c.db.execute("UPDATE tax_rates SET name=?, rate=?, active=? WHERE id=?", (need(c.body, "name", "Name"), rate, 1 if c.body.get("active", True) else 0, c.p["id"]))
    return {"ok": True}


@route("DELETE", "/api/tax-rates/:id", "write")
def r_tax_rate_del(c):
    c.db.execute("UPDATE contacts SET tax_rate_id=NULL WHERE tax_rate_id=?", (c.p["id"],))
    c.db.execute("DELETE FROM tax_rates WHERE id=?", (c.p["id"],))
    return {"ok": True}


# ---- budgets

def fy_bounds(db, year):
    m = db.execute("SELECT fiscal_year_start FROM company WHERE id=1").fetchone()[0]
    start = date(year, m, 1)
    return start, add_months(start, 12) - timedelta(days=1)


def current_fy(db):
    t, m = date.today(), db.execute("SELECT fiscal_year_start FROM company WHERE id=1").fetchone()[0]
    return t.year if t.month >= m else t.year - 1


@route("GET", "/api/budgets")
def r_budgets(c):
    yr = int(c.qs("year") or current_fy(c.db))
    amts = {r["account_id"]: r["amount"] for r in c.db.execute("SELECT account_id, amount FROM budgets WHERE fiscal_year=?", (yr,)).fetchall()}
    return {"year": yr, "accounts": [{"id": a["id"], "code": a["code"], "name": a["name"], "type": a["type"], "amount": D(amts.get(a["id"], 0))}
                                     for a in c.db.execute("SELECT * FROM accounts WHERE type IN ('revenue','expense') AND active=1 ORDER BY type DESC, code").fetchall()]}


@route("PUT", "/api/budgets", "write")
def r_budgets_save(c):
    yr = int(need(c.body, "year", "Year"))
    for it in c.body.get("items") or []:
        amt = to_cents(it.get("amount") or 0, "Budget")
        get_account(c.db, it.get("account_id"), None, "Account")
        if amt:
            c.db.execute("INSERT INTO budgets(account_id,fiscal_year,amount) VALUES(?,?,?) ON CONFLICT(account_id,fiscal_year) DO UPDATE SET amount=excluded.amount", (it["account_id"], yr, amt))
        else:
            c.db.execute("DELETE FROM budgets WHERE account_id=? AND fiscal_year=?", (it["account_id"], yr))
    audit(c.db, c.user, "budget_save", "budget", yr)
    return {"ok": True}


@route("GET", "/api/reports/budget")
def rep_budget(c):
    yr = int(c.qs("year") or current_fy(c.db))
    start, end = fy_bounds(c.db, yr)
    upto = min(date.today(), end)
    frac = 1.0 if date.today() >= end else max(0.0, ((upto - start).days + 1) / ((end - start).days + 1))
    bud = {r["account_id"]: r["amount"] for r in c.db.execute("SELECT account_id, amount FROM budgets WHERE fiscal_year=?", (yr,)).fetchall()}
    bal = {b["id"]: b for b in account_balances(c.db, start.isoformat(), upto.isoformat(), True)}
    out, tot = [], {"revenue": [0, 0, 0], "expense": [0, 0, 0]}
    for typ, title in (("revenue", "Revenue"), ("expense", "Expenses")):
        out.append({"label": title, "_k": "header"})
        for a in bal.values():
            if a["type"] != typ or not (a["balance"] or bud.get(a["id"])):
                continue
            actual, annual = a["balance"], bud.get(a["id"], 0)
            plan = int(round(annual * frac))
            var = (actual - plan) if typ == "revenue" else (plan - actual)
            out.append({"label": f"{a['code']} · {a['name']}", "actual": D(actual), "budget": D(plan), "variance": D(var), "pct": f"{actual * 100 / plan:.0f}%" if plan else "—", "annual": D(annual), "account_id": a["id"], "_k": "item"})
            for i, v in enumerate((actual, plan, annual)):
                tot[typ][i] += v
        t = tot[typ]
        out.append({"label": f"Total {title}", "actual": D(t[0]), "budget": D(t[1]), "variance": D((t[0] - t[1]) if typ == "revenue" else (t[1] - t[0])), "annual": D(t[2]), "_k": "total"})
    r, e = tot["revenue"], tot["expense"]
    out.append({"label": "Net income", "actual": D(r[0] - e[0]), "budget": D(r[1] - e[1]), "variance": D((r[0] - e[0]) - (r[1] - e[1])), "annual": D(r[2] - e[2]), "_k": "grand"})
    return {"title": "Budget vs Actual", "subtitle": f"Fiscal year {start} to {end} · budget prorated to {upto} ({frac * 100:.0f}% of the year) · positive variance is favorable",
            "columns": [{"key": "label", "label": "Account"}, {"key": "actual", "label": "Actual YTD", "type": "money"}, {"key": "budget", "label": "Budget YTD", "type": "money"},
                        {"key": "variance", "label": "Variance", "type": "money"}, {"key": "pct", "label": "% of budget"}, {"key": "annual", "label": "Annual budget", "type": "money"}], "rows": out}


# ---- year-end close

def close_lines(db, d):
    lines, net = [], 0
    for b in account_balances(db, None, d):
        if b["type"] == "revenue" and b["balance"]:
            lines.append((b["id"], b["balance"], 0) if b["balance"] > 0 else (b["id"], 0, -b["balance"]))
            net += b["balance"]
        elif b["type"] == "expense" and b["balance"]:
            lines.append((b["id"], 0, b["balance"]) if b["balance"] > 0 else (b["id"], -b["balance"], 0))
            net -= b["balance"]
    return lines, net


@route("GET", "/api/year-end")
def r_year_end(c):
    yr = int(c.qs("year") or current_fy(c.db) - 1)
    start, end = fy_bounds(c.db, yr)
    lines, net = close_lines(c.db, end.isoformat())
    closes = rows(c.db.execute("SELECT id, date, memo, reversed_by FROM journal_entries WHERE source='close' ORDER BY date DESC"))
    return {"year": yr, "start": start.isoformat(), "end": end.isoformat(), "net_income": D(net), "will_close": len(lines) > 0, "closes": closes}


@route("POST", "/api/year-end/close", "write")
def r_year_close(c):
    d = pdate(need(c.body, "date", "Fiscal year end date"))
    if c.db.execute("SELECT 1 FROM journal_entries WHERE source='close' AND reversed_by IS NULL AND date>=?", (d,)).fetchone():
        raise ApiError(409, "That year (or a later one) is already closed. Reopen it first.")
    lines, net = close_lines(c.db, d)
    if not lines:
        raise ApiError(400, "There is no revenue or expense activity to close.")
    re_acc = ensure_account(c.db, "3900", "Retained Earnings", "equity", "retained")
    lines.append((re_acc, 0, net) if net > 0 else (re_acc, -net, 0))
    jid = post_entry(c.db, d, f"Year-end close through {d}", lines, "close", None, c.uid)
    if c.body.get("lock"):
        c.db.execute("UPDATE company SET lock_date=? WHERE id=1", (d,))
    audit(c.db, c.user, "year_end_close", "journal", jid, f"through {d}, net income ${D(net):,.2f}")
    return {"id": jid, "net_income": D(net)}


# ---- cash sales, cash drawer, deposits, drawer counts

SALE_METHODS = ("cash", "card", "check", "other")


def cash_account(db):
    return ensure_account(db, "1050", "Cash on Hand", "asset", "cash")


def undeposited_account(db):
    return ensure_account(db, "1060", "Undeposited Funds", "asset", "undeposited")


def natural_balance(db, acc_id, through=None):
    r = db.execute("SELECT COALESCE(SUM(l.debit-l.credit),0) FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id WHERE l.account_id=? AND (? IS NULL OR e.date<=?)", (acc_id, through, through)).fetchone()
    return r[0]


def method_bucket(m):
    m = (m or "").strip().lower()
    return "cash" if m == "cash" else "card" if m == "card" else "check" if m == "check" else "transfer" if m in ("ach", "wire", "bank transfer", "zelle") else "other"


def create_cash_sale(db, body, uid):
    d = pdate(need(body, "date", "Date"))
    net = to_cents(need(body, "amount", "Sales amount"), "Sales amount")
    if net <= 0:
        raise ApiError(400, "Amount must be greater than zero")
    method = body.get("method") or "cash"
    if method not in SALE_METHODS:
        raise ApiError(400, "Choose how the customer paid")
    rate = dec(body.get("tax_rate") or 0, "Tax rate")
    if rate < 0 or rate > 30:
        raise ApiError(400, "Tax rate must be between 0 and 30 percent")
    tax = int((Decimal(net) * rate / 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    inc = get_account(db, body.get("account_id") or default_revenue_account(db), ("revenue",), "Income account")
    memo = text(body, "memo", 200)
    cur = db.execute("INSERT INTO daily_sales(date,amount,tax_rate,tax,total,method,account_id,memo,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (d, net, float(rate), tax, net + tax, method, inc["id"], memo, uid, now()))
    sid = cur.lastrowid
    asset = cash_account(db) if method == "cash" else undeposited_account(db)
    lines = [(asset, net + tax, 0), (inc["id"], 0, net)]
    if tax:
        lines.append((sys_account(db, "salestax"), 0, tax))
    jid = post_entry(db, d, f"{method.title()} sale — {memo or 'daily sales'}", lines, "cash_sale", sid, uid)
    db.execute("UPDATE daily_sales SET journal_id=? WHERE id=?", (jid, sid))
    return sid


@route("GET", "/api/cash/sales")
def r_cash_sales(c):
    t = date.today()
    start, end = pdate(c.qs("start") or t.replace(day=1).isoformat(), "Start date"), pdate(c.qs("end") or t.isoformat(), "End date")
    sql = ("SELECT s.*, a.name AS account_name, u.name AS entered_by FROM daily_sales s JOIN accounts a ON a.id=s.account_id LEFT JOIN users u ON u.id=s.created_by "
           "WHERE s.date BETWEEN ? AND ?")
    args = [start, end]
    if c.qs("method") in SALE_METHODS:
        sql += " AND s.method=?"
        args.append(c.qs("method"))
    out = rows(c.db.execute(sql + " ORDER BY s.date DESC, s.id DESC LIMIT 1000", args))
    tot = {m: 0 for m in SALE_METHODS}
    taxsum = 0
    for s in out:
        if not s["voided"]:
            tot[s["method"]] += s["total"]
            taxsum += s["tax"]
        for k in ("amount", "tax", "total"):
            s[k] = D(s[k])
    return {"sales": out, "totals": {k: D(v) for k, v in tot.items()}, "total": D(sum(tot.values())), "tax": D(taxsum), "start": start, "end": end}


@route("POST", "/api/cash/sales", "write")
def r_cash_sale_new(c):
    sid = create_cash_sale(c.db, c.body, c.uid)
    audit(c.db, c.user, "cash_sale", "daily_sale", sid, f"{c.body.get('method') or 'cash'} ${c.body.get('amount')}")
    return {"id": sid}


@route("POST", "/api/cash/sales/:id/void", "write")
def r_cash_sale_void(c):
    s = c.db.execute("SELECT * FROM daily_sales WHERE id=?", (c.p["id"],)).fetchone()
    if not s:
        raise ApiError(404, "Sale not found")
    if s["voided"]:
        raise ApiError(409, "Sale is already void")
    reverse_entry(c.db, s["journal_id"], "Void sale", "void", s["id"], c.uid)
    c.db.execute("UPDATE daily_sales SET voided=1 WHERE id=?", (s["id"],))
    audit(c.db, c.user, "cash_sale_void", "daily_sale", s["id"], f"${D(s['total']):,.2f} {s['method']} on {s['date']}")
    return {"ok": True}


@route("POST", "/api/cash/deposits", "write")
def r_cash_deposit(c):
    d = pdate(need(c.body, "date", "Deposit date"))
    amt = to_cents(need(c.body, "amount", "Amount"))
    fee = to_cents(c.body.get("fee") or 0, "Fee")
    src = c.body.get("source")
    if src not in ("cash", "undeposited") or amt <= 0 or fee >= amt:
        raise ApiError(400, "Choose where the money comes from and enter an amount larger than the fee")
    bank = get_account(c.db, c.body.get("account_id"), ("bank",), "Deposit to")
    sa = cash_account(c.db) if src == "cash" else undeposited_account(c.db)
    have = natural_balance(c.db, sa)
    if amt > have:
        raise ApiError(409, f"Only ${D(max(have, 0)):,.2f} is recorded in {'the cash drawer' if src == 'cash' else 'undeposited funds'}. Record the missing sales or payments first, then deposit.")
    fee_acc = code_account(c.db, "6010", "Bank & Merchant Fees", "expense", "opex")
    lines = [(bank["id"], amt - fee, 0), (sa, 0, amt)] + ([(fee_acc, fee, 0)] if fee else [])
    cur = c.db.execute("INSERT INTO deposits(date,source,amount,fee,bank_account_id,memo,created_by,created_at) VALUES(?,?,?,?,?,?,?,?)", (d, src, amt, fee, bank["id"], text(c.body, "memo", 200), c.uid, now()))
    jid = post_entry(c.db, d, f"Deposit of {'cash' if src == 'cash' else 'card/check receipts'} to {bank['name']}" + (f" — {text(c.body, 'memo', 60)}" if c.body.get("memo") else ""), lines, "deposit", cur.lastrowid, c.uid)
    c.db.execute("UPDATE deposits SET journal_id=? WHERE id=?", (jid, cur.lastrowid))
    audit(c.db, c.user, "cash_deposit", "deposit", cur.lastrowid, f"${D(amt):,.2f} from {src}")
    return {"id": cur.lastrowid}


@route("POST", "/api/cash/deposits/:id/void", "write")
def r_cash_deposit_void(c):
    d = c.db.execute("SELECT * FROM deposits WHERE id=?", (c.p["id"],)).fetchone()
    if not d:
        raise ApiError(404, "Deposit not found")
    if d["voided"]:
        raise ApiError(409, "Deposit is already void")
    reverse_entry(c.db, d["journal_id"], "Void deposit", "void", d["id"], c.uid)
    c.db.execute("UPDATE deposits SET voided=1 WHERE id=?", (d["id"],))
    audit(c.db, c.user, "cash_deposit_void", "deposit", d["id"], f"${D(d['amount']):,.2f} on {d['date']}")
    return {"ok": True}


@route("POST", "/api/cash/counts", "write")
def r_cash_count(c):
    d = pdate(need(c.body, "date", "Count date"))
    counted = to_cents(need(c.body, "counted", "Counted amount"), "Counted amount")
    cash = cash_account(c.db)
    expected = natural_balance(c.db, cash, d)
    diff = counted - expected
    jid = None
    if c.body.get("adjust") and diff:
        over = code_account(c.db, "6160", "Cash Over/Short", "expense", "opex")
        lines = [(over, -diff, 0), (cash, 0, -diff)] if diff < 0 else [(cash, diff, 0), (over, 0, diff)]
        jid = post_entry(c.db, d, f"Cash count adjustment ({'short' if diff < 0 else 'over'} ${D(abs(diff)):,.2f})", lines, "cash_count", None, c.uid)
    cur = c.db.execute("INSERT INTO drawer_counts(date,expected,counted,difference,adjusted,note,journal_id,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                       (d, expected, counted, diff, 1 if jid else 0, text(c.body, "note", 200), jid, c.uid, now()))
    audit(c.db, c.user, "cash_count", "drawer_count", cur.lastrowid, f"expected ${D(expected):,.2f}, counted ${D(counted):,.2f}")
    return {"id": cur.lastrowid, "expected": D(expected), "difference": D(diff), "adjusted": bool(jid)}


@route("GET", "/api/cash/summary")
def r_cash_summary(c):
    db, t = c.db, date.today()
    cash = db.execute("SELECT id FROM accounts WHERE subtype='cash' ORDER BY code LIMIT 1").fetchone()
    und = db.execute("SELECT id FROM accounts WHERE subtype='undeposited' ORDER BY code LIMIT 1").fetchone()
    drawer = natural_balance(db, cash["id"]) if cash else 0
    undep = natural_balance(db, und["id"]) if und else 0
    deps, alerts = [], []
    for r in db.execute("SELECT d.*, a.name AS bank_name, u.name AS entered_by FROM deposits d JOIN accounts a ON a.id=d.bank_account_id LEFT JOIN users u ON u.id=d.created_by ORDER BY d.date DESC, d.id DESC LIMIT 60").fetchall():
        age = (t - date.fromisoformat(r["date"])).days
        if r["voided"]:
            st = "voided"
        else:
            ln = db.execute("SELECT l.id FROM journal_lines l WHERE l.entry_id=? AND l.account_id=?", (r["journal_id"], r["bank_account_id"])).fetchone()
            seen = bool(ln and db.execute("SELECT 1 FROM bank_lines WHERE matched_line_id=?", (ln["id"],)).fetchone())
            st = "confirmed" if seen else ("missing" if age > 5 else "waiting")
        deps.append({"id": r["id"], "date": r["date"], "source": r["source"], "amount": D(r["amount"]), "fee": D(r["fee"]), "bank_name": r["bank_name"], "memo": r["memo"], "entered_by": r["entered_by"], "status": st, "age": age})
    counts = rows(db.execute("SELECT k.*, u.name AS counted_by FROM drawer_counts k LEFT JOIN users u ON u.id=k.created_by ORDER BY k.date DESC, k.id DESC LIMIT 30"))
    for k in counts:
        for f in ("expected", "counted", "difference"):
            k[f] = D(k[f])
    since = (t - timedelta(days=30)).isoformat()
    v = db.execute("SELECT COUNT(*), COALESCE(SUM(total),0) FROM daily_sales WHERE voided=1 AND date>=?", (since,)).fetchone()
    if v[0]:
        alerts.append(f"{v[0]} cash/card sale(s) worth ${D(v[1]):,.2f} were voided in the last 30 days. Check that each had a reason.")
    miss = [d for d in deps if d["status"] == "missing"]
    if miss:
        alerts.append(f"{len(miss)} deposit(s) totaling ${sum(d['amount'] for d in miss):,.2f} are older than 5 days and not matched to a bank statement line. Import your bank statement (Banking) or check the deposit slips.")
    short = [k for k in counts if k["difference"] < 0 and k["date"] >= (t - timedelta(days=60)).isoformat()]
    if short:
        alerts.append(f"The drawer was short in {len(short)} count(s) in the last 60 days (total ${abs(sum(k['difference'] for k in short)):,.2f}).")
    old = db.execute("SELECT MIN(e.date) FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id WHERE l.account_id=? AND l.debit>0 AND e.reversed_by IS NULL AND e.source<>'void'", (cash["id"],)).fetchone()[0] if cash else None
    if drawer > 0 and counts and (t - date.fromisoformat(counts[0]["date"])).days > 14:
        alerts.append("The drawer has not been counted in over 2 weeks.")
    elif drawer > 0 and not counts and old:
        alerts.append("The drawer has never been counted. Count it to confirm the recorded balance matches the cash on hand.")
    return {"drawer": D(drawer), "undeposited": D(undep), "deposits": deps, "counts": counts, "alerts": alerts,
            "last_count": counts[0] if counts else None, "has_accounts": bool(cash)}


@route("GET", "/api/reports/receipts")
def rep_receipts(c):
    start, end = period(c)
    buckets = ("cash", "card", "check", "transfer", "other")
    months = {}

    def add(mo, m, amt):
        row = months.setdefault(mo, {b: 0 for b in buckets})
        row[method_bucket(m)] += amt
    for r in c.db.execute("SELECT substr(date,1,7) mo, method, SUM(amount) a FROM payments WHERE kind='invoice' AND voided=0 AND COALESCE(method,'')<>'Credit memo' AND date BETWEEN ? AND ? GROUP BY mo, method", (start, end)).fetchall():
        add(r["mo"], r["method"], r["a"])
    for r in c.db.execute("SELECT substr(date,1,7) mo, method, SUM(total) a FROM daily_sales WHERE voided=0 AND date BETWEEN ? AND ? GROUP BY mo, method", (start, end)).fetchall():
        add(r["mo"], r["method"], r["a"])
    out, tot = [], {b: 0 for b in buckets}
    for mo in sorted(months):
        r = months[mo]
        out.append(dict({"label": mo}, **{b: D(r[b]) for b in buckets}, total=D(sum(r.values())), _k="item"))
        for b in buckets:
            tot[b] += r[b]
    out.append(dict({"label": "Total"}, **{b: D(tot[b]) for b in buckets}, total=D(sum(tot.values())), _k="grand"))
    if sum(tot.values()):
        out.append(dict({"label": "Share of money received"}, **{b: f"{tot[b] * 100 / sum(tot.values()):.0f}%" for b in buckets}, total="100%", _k="item"))
    cols = [{"key": "label", "label": "Month"}] + [{"key": b, "label": l, "type": "money"} for b, l in zip(buckets, ["Cash", "Card", "Check", "Bank transfer", "Other"])] + [{"key": "total", "label": "Total", "type": "money"}]
    for cc in cols:
        if cc["key"] in buckets or cc["key"] == "total":
            pass
    return {"title": "Money Received by Method", "subtitle": f"{start} to {end} · customer payments and daily sales, including sales tax collected", "columns": cols, "rows": out}


@route("GET", "/api/reports/cash-control")
def rep_cash_control(c):
    start, end = period(c)
    cash = c.db.execute("SELECT id FROM accounts WHERE subtype='cash' ORDER BY code LIMIT 1").fetchone()
    if not cash:
        return {"title": "Cash Drawer Control", "subtitle": "No cash account yet", "columns": [{"key": "label", "label": "Month"}], "rows": []}
    opening = natural_balance(c.db, cash["id"], (date.fromisoformat(start) - timedelta(days=1)).isoformat())
    months = {}
    keymap = {"cash_sale": "sales", "invoice_payment": "payments", "expense": "paid", "bill_payment": "paid", "deposit": "deposits", "cash_count": "short"}
    for r in c.db.execute("SELECT substr(e.date,1,7) mo, e.source, SUM(l.debit-l.credit) n FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id WHERE l.account_id=? AND e.date BETWEEN ? AND ? GROUP BY mo, e.source", (cash["id"], start, end)).fetchall():
        row = months.setdefault(r["mo"], {k: 0 for k in ("sales", "payments", "paid", "deposits", "short", "other")})
        row[keymap.get(r["source"], "other")] += r["n"]
    out, tot = [], {k: 0 for k in ("sales", "payments", "paid", "deposits", "short", "other")}
    for mo in sorted(months):
        r = months[mo]
        out.append(dict({"label": mo}, **{k: D(v) for k, v in r.items()}, net=D(sum(r.values())), _k="item"))
        for k, v in r.items():
            tot[k] += v
    out.append(dict({"label": "Total for period"}, **{k: D(v) for k, v in tot.items()}, net=D(sum(tot.values())), _k="total"))
    out.insert(0, {"label": "Opening drawer balance", "net": D(opening), "_k": "total"})
    out.append({"label": "Closing drawer balance (expected cash on hand)", "net": D(opening + sum(tot.values())), "_k": "grand"})
    cols = [{"key": "label", "label": "Month"}] + [{"key": k, "label": l, "type": "money"} for k, l in [("sales", "Cash sales"), ("payments", "Invoice payments in cash"), ("paid", "Paid out"), ("deposits", "Deposited to bank"), ("short", "Over / short"), ("other", "Voids & other"), ("net", "Net change")]]
    return {"title": "Cash Drawer Control", "subtitle": f"{start} to {end} · every dollar in and out of the cash drawer; deposits are negative because they leave the drawer", "columns": cols, "rows": out}


# ---- owner view: one-screen picture for the business owner

LABOR_WORDS = ("salar", "wage", "payroll")


def money_received(db, start, end):
    """Customer money in, by how it was paid (cents): invoice payments plus daily cash/card sales."""
    out = {"cash": 0, "card": 0, "check": 0, "transfer": 0, "other": 0}
    for r in db.execute("SELECT method, SUM(amount) a FROM payments WHERE kind='invoice' AND voided=0 AND COALESCE(method,'')<>'Credit memo' AND date BETWEEN ? AND ? GROUP BY method", (start, end)).fetchall():
        out[method_bucket(r["method"])] += r["a"]
    for r in db.execute("SELECT method, SUM(total) a FROM daily_sales WHERE voided=0 AND date BETWEEN ? AND ? GROUP BY method", (start, end)).fetchall():
        out[method_bucket(r["method"])] += r["a"]
    return out


def owner_stats(db, start, end):
    bal = account_balances(db, start.isoformat(), end.isoformat(), True)
    rev = sum(b["balance"] for b in bal if b["type"] == "revenue")
    exp = sum(b["balance"] for b in bal if b["type"] == "expense")
    labor = sum(b["balance"] for b in bal if b["type"] == "expense" and any(w in b["name"].lower() for w in LABOR_WORDS))
    rec = money_received(db, start.isoformat(), end.isoformat())
    return {"revenue": rev, "spending": exp, "labor": labor, "profit": rev - exp, "received": sum(rec.values()), "methods": rec}


def clamp_day(y, m, day):
    return date(y, m, min(day, calendar.monthrange(y, m)[1]))


@route("GET", "/api/owner")
def r_owner(c):
    db, t = c.db, date.today()
    ym = c.qs("month") or t.strftime("%Y-%m")
    try:
        y, m = int(ym[:4]), int(ym[5:7])
        first = date(y, m, 1)
    except (ValueError, IndexError):
        raise ApiError(400, "Month must look like 2026-11")
    last = date(y, m, calendar.monthrange(y, m)[1])
    partial = first <= t <= last
    cut = t.day if partial else last.day
    end = min(last, t) if partial else last
    py, pm = (y, m - 1) if m > 1 else (y - 1, 12)
    cur, prev, ly = owner_stats(db, first, end), owner_stats(db, date(py, pm, 1), clamp_day(py, pm, cut)), owner_stats(db, date(y - 1, m, 1), clamp_day(y - 1, m, cut))
    d_ = lambda x: D(x)  # noqa: E731
    metrics = []
    for key, label, good_up in (("received", "Money received", True), ("revenue", "Sales (income earned)", True), ("spending", "Spending", False), ("labor", "Wages and payroll", False), ("profit", "Profit", True)):
        metrics.append({"key": key, "label": label, "good_up": good_up, "cur": d_(cur[key]), "prev": d_(prev[key]), "ly": d_(ly[key])})
    # cash position
    bals = account_balances(db)
    bank = sum(b["balance"] for b in bals if b["subtype"] == "bank" and b["active"])
    drawer = sum(b["balance"] for b in bals if b["subtype"] == "cash")
    undep = sum(b["balance"] for b in bals if b["subtype"] == "undeposited")
    # who owes whom
    today_str = t.isoformat()
    owed = rows(db.execute("SELECT c.id, c.name, SUM(i.total-i.paid) bal, SUM(CASE WHEN i.due_date<? THEN i.total-i.paid ELSE 0 END) od, MIN(CASE WHEN i.due_date<? THEN i.due_date END) oldest "
                           "FROM invoices i JOIN contacts c ON c.id=i.customer_id WHERE i.voided=0 AND i.total>i.paid GROUP BY c.id ORDER BY od DESC, bal DESC LIMIT 6", (today_str, today_str)))
    for r in owed:
        r["bal"], r["od"] = D(r["bal"]), D(r["od"])
        r["days"] = (t - date.fromisoformat(r["oldest"])).days if r["oldest"] else 0
    owe = rows(db.execute("SELECT c.id, c.name, SUM(b.total-b.paid) bal, SUM(CASE WHEN b.due_date<? THEN b.total-b.paid ELSE 0 END) od, MIN(b.due_date) next_due "
                          "FROM bills b JOIN contacts c ON c.id=b.vendor_id WHERE b.voided=0 AND b.total>b.paid GROUP BY c.id ORDER BY od DESC, next_due LIMIT 6", (today_str,)))
    for r in owe:
        r["bal"], r["od"] = D(r["bal"]), D(r["od"])
    ar = db.execute("SELECT COALESCE(SUM(total-paid),0), COALESCE(SUM(CASE WHEN due_date<? THEN total-paid ELSE 0 END),0), COUNT(CASE WHEN due_date<? AND total>paid THEN 1 END) FROM invoices WHERE voided=0", (today_str, today_str)).fetchone()
    ap = db.execute("SELECT COALESCE(SUM(total-paid),0), COALESCE(SUM(CASE WHEN due_date<? THEN total-paid ELSE 0 END),0) FROM bills WHERE voided=0", (today_str,)).fetchone()
    # things to watch
    watch = []

    def add(level, text, link=None):
        watch.append({"level": level, "text": text, "link": link})
    if ar[1]:
        oldest = max((x["days"] for x in owed), default=0)
        add("warn", f"{ar[2]} overdue invoice(s) totaling ${D(ar[1]):,.2f}; the oldest is {oldest} days late.", "#/invoices?status=overdue")
    if bank < 0:
        add("warn", f"The bank balance in the books is negative (${D(bank):,.2f}). Check for missing deposits or payments entered twice.", "#/banking")
    since = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
    vo = db.execute("SELECT COALESCE(user_name,'system') who, COUNT(*) n FROM audit_log WHERE ts>=? AND (action LIKE '%void%' OR action IN ('journal_reverse','reconcile_undo')) GROUP BY who ORDER BY n DESC", (since,)).fetchall()
    if vo:
        add("warn", f"{sum(v['n'] for v in vo)} void(s) or reversal(s) in the last 30 days ({', '.join(f'{v[chr(119)+chr(104)+chr(111)]} {v[chr(110)]}' for v in vo[:4])}).", "#/settings?tab=audit")
    ed = db.execute("SELECT COUNT(*) FROM audit_log WHERE ts>=? AND action IN ('invoice_update','bill_update')", (since,)).fetchone()[0]
    if ed:
        add("info", f"{ed} invoice/bill edit(s) in the last 30 days.", "#/settings?tab=audit")
    avg = db.execute("SELECT COALESCE(AVG(amount),0) FROM expenses WHERE voided=0 AND date>=?", ((t - timedelta(days=90)).isoformat(),)).fetchone()[0]
    thr = max(50000, int(avg * 4))
    big = db.execute("SELECT e.date, e.amount, COALESCE(v.name, e.payee, '') who, a.name cat FROM expenses e JOIN accounts a ON a.id=e.account_id LEFT JOIN contacts v ON v.id=e.vendor_id WHERE e.voided=0 AND e.date BETWEEN ? AND ? AND e.amount>=? ORDER BY e.amount DESC LIMIT 3",
                     (first.isoformat(), end.isoformat(), thr)).fetchall()
    for b in big:
        add("warn", f"Large expense: ${D(b['amount']):,.2f} to {b['who'] or 'unknown'} ({b['cat']}) on {b['date']}.", "#/expenses")
    cs = r_cash_summary(c)
    for a in cs["alerts"]:
        add("warn", a, "#/cash?tab=drawer")
    un = db.execute("SELECT COUNT(*) FROM bank_lines WHERE status='unmatched'").fetchone()[0]
    if un:
        add("info", f"{un} bank transaction(s) have not been matched to your books yet.", "#/banking")
    low = db.execute("SELECT name, qty FROM items WHERE kind='inventory' AND active=1 AND reorder_point IS NOT NULL AND qty<=reorder_point ORDER BY qty LIMIT 4").fetchall()
    if low:
        add("info", "Low stock: " + ", ".join(f"{r['name']} ({fmtq(r['qty'])} left)" for r in low) + ".", "#/products")
    soon = db.execute("SELECT COUNT(*), COALESCE(SUM(total-paid),0) FROM bills WHERE voided=0 AND total>paid AND due_date BETWEEN ? AND ?", (today_str, (t + timedelta(days=7)).isoformat())).fetchone()
    if soon[0]:
        add("info", f"{soon[0]} bill(s) totaling ${D(soon[1]):,.2f} are due in the next 7 days.", "#/bills?status=unpaid")
    miss = db.execute("SELECT COUNT(*) FROM contacts WHERE kind='vendor' AND is_1099=1 AND active=1 AND COALESCE(tax_id,'')=''").fetchone()[0]
    if miss:
        add("info", f"{miss} 1099 vendor(s) have no tax ID on file.", "#/vendors")
    tax_owed = balance_of(db, "salestax")
    if tax_owed > 0:
        add("info", f"You are holding ${D(tax_owed):,.2f} of sales tax that belongs to the state.", "#/reports/sales-tax")
    jobs = []
    for r in db.execute("SELECT * FROM projects WHERE status='active' AND (contract>0 OR budget>0 OR id IN (SELECT project_id FROM invoices WHERE project_id IS NOT NULL)) ORDER BY name COLLATE NOCASE LIMIT 12").fetchall():
        st = project_stats(db, r["id"])
        jobs.append({"id": r["id"], "name": r["name"], "contract": st["contract"], "billed": st["billed"], "collected": st["collected"], "owed": st["owed_by_customer"],
                     "cost": st["cost"], "budget": D(r["budget"]), "unbilled": st["unbilled_work"], "percent": st["percent_complete"], "est_profit": st["est_profit"]})
        if r["budget"] and st["cost"] * 100 > r["budget"] * 100 * 1.0 and D(r["budget"]) < st["cost"]:
            add("warn", f"Job \"{r['name']}\": costs ${st['cost']:,.2f} are over the ${D(r['budget']):,.2f} budget.", f"#/projects/{r['id']}")
        if st["unbilled_work"] > 0:
            add("info", f"Job \"{r['name']}\": about ${st['unbilled_work']:,.2f} of finished work has not been billed yet.", f"#/projects/{r['id']}")
    ovd = db.execute("SELECT p.name, p.id, m.label FROM job_milestones m JOIN projects p ON p.id=m.project_id WHERE m.invoice_id IS NULL AND m.due_date IS NOT NULL AND m.due_date<? AND p.status='active' LIMIT 5", (today_str,)).fetchall()
    for r in ovd:
        add("info", f"Job \"{r['name']}\": \"{r['label']}\" was due to be billed and has not been.", f"#/projects/{r['id']}")
    # six-month trend
    series = []
    for i in range(5, -1, -1):
        yy, mm = y, m - i
        while mm < 1:
            yy, mm = yy - 1, mm + 12
        ms, me = date(yy, mm, 1), date(yy, mm, calendar.monthrange(yy, mm)[1])
        st = owner_stats(db, ms, min(me, t) if ms <= t else ms)
        series.append({"month": ms.strftime("%Y-%m"), "revenue": D(st["revenue"]), "expense": D(st["spending"])})
    activity = rows(db.execute("SELECT ts, user_name, action, entity, detail FROM audit_log WHERE action NOT IN ('login','backup') ORDER BY id DESC LIMIT 12"))
    return {
        "month": ym, "label": first.strftime("%B %Y"), "partial": partial, "through": end.isoformat(), "cut": cut,
        "tiles": {k: D(cur[k]) for k in ("received", "revenue", "spending", "labor", "profit")}, "methods": {k: D(v) for k, v in cur["methods"].items()},
        "metrics": metrics, "cash": {"bank": D(bank), "drawer": D(drawer), "undeposited": D(undep), "total": D(bank + drawer)},
        "owed": owed, "owe": owe, "ar_total": D(ar[0]), "ar_overdue": D(ar[1]), "ap_total": D(ap[0]), "ap_overdue": D(ap[1]),
        "watch": watch, "series": series, "activity": activity, "jobs": jobs,
    }


# ---- dashboard

@route("GET", "/api/dashboard")
def r_dashboard(c):
    db, t = c.db, date.today()
    today = t.isoformat()
    m = db.execute("SELECT fiscal_year_start FROM company WHERE id=1").fetchone()["fiscal_year_start"]
    ytd = date(t.year if t.month >= m else t.year - 1, m, 1).isoformat()
    mstart = t.replace(day=1).isoformat()

    def pl(start):
        b = account_balances(db, start, today, True)
        rev = sum(x["balance"] for x in b if x["type"] == "revenue")
        exp = sum(x["balance"] for x in b if x["type"] == "expense")
        return rev, exp, b
    mrev, mexp, _ = pl(mstart)
    yrev, yexp, yb = pl(ytd)
    cash_accts = [x for x in account_balances(db) if x["subtype"] == "bank" and x["active"]]
    inv = db.execute("SELECT COALESCE(SUM(total-paid),0), COALESCE(SUM(CASE WHEN due_date<? THEN total-paid ELSE 0 END),0), COUNT(CASE WHEN total>paid THEN 1 END) FROM invoices WHERE voided=0", (today,)).fetchone()
    bil = db.execute("SELECT COALESCE(SUM(total-paid),0), COALESCE(SUM(CASE WHEN due_date<? THEN total-paid ELSE 0 END),0), COUNT(CASE WHEN total>paid THEN 1 END) FROM bills WHERE voided=0", (today,)).fetchone()
    # 12-month series
    first = date(t.year - 1, t.month, 1) if t.month < 12 else date(t.year, 1, 1)
    first = (t.replace(day=1) - timedelta(days=335)).replace(day=1)
    months, d0 = [], first
    while d0 <= t:
        months.append(d0.strftime("%Y-%m"))
        d0 = (d0.replace(day=28) + timedelta(days=4)).replace(day=1)
    months = months[-12:]
    series = {k: {"revenue": 0, "expense": 0} for k in months}
    for r in db.execute("SELECT substr(e.date,1,7) mo, a.type, SUM(l.debit) d, SUM(l.credit) c FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id JOIN accounts a ON a.id=l.account_id "
                        "WHERE a.type IN ('revenue','expense') AND e.source<>'close' AND e.date>=? GROUP BY mo, a.type", (months[0] + "-01",)).fetchall():
        if r["mo"] in series:
            series[r["mo"]][r["type"]] = (r["c"] - r["d"]) if r["type"] == "revenue" else (r["d"] - r["c"])
    top = sorted([x for x in yb if x["type"] == "expense" and x["balance"] > 0], key=lambda x: -x["balance"])[:6]
    soon = (t + timedelta(days=14)).isoformat()
    due_inv = [dict(doc_out(r, today)) for r in db.execute("SELECT i.*, c.name AS customer_name FROM invoices i JOIN contacts c ON c.id=i.customer_id WHERE i.voided=0 AND i.total>i.paid AND i.due_date<=? ORDER BY i.due_date LIMIT 6", (soon,)).fetchall()]
    due_bil = [dict(doc_out(r, today)) for r in db.execute("SELECT b.*, c.name AS vendor_name FROM bills b JOIN contacts c ON c.id=b.vendor_id WHERE b.voided=0 AND b.total>b.paid AND b.due_date<=? ORDER BY b.due_date LIMIT 6", (soon,)).fetchall()]
    return {
        "drawer": D(sum(x["balance"] for x in account_balances(db) if x["subtype"] == "cash")), "undeposited": D(sum(x["balance"] for x in account_balances(db) if x["subtype"] == "undeposited")),
        "cash": D(sum(x["balance"] for x in cash_accts)), "cash_accounts": [{"name": x["name"], "balance": D(x["balance"])} for x in cash_accts],
        "ar": D(inv[0]), "ar_overdue": D(inv[1]), "ar_count": inv[2], "ap": D(bil[0]), "ap_overdue": D(bil[1]), "ap_count": bil[2],
        "month": {"revenue": D(mrev), "expense": D(mexp), "net": D(mrev - mexp)}, "ytd": {"revenue": D(yrev), "expense": D(yexp), "net": D(yrev - yexp), "since": ytd},
        "series": [{"month": k, "revenue": D(v["revenue"]), "expense": D(v["expense"])} for k, v in series.items()],
        "top_expenses": [{"name": x["name"], "amount": D(x["balance"])} for x in top],
        "invoices_due": due_inv, "bills_due": due_bil, "sales_tax_payable": D(balance_of(db, "salestax")),
        "low_stock": [{"id": r["id"], "name": r["name"], "qty": r["qty"], "reorder_point": r["reorder_point"]} for r in db.execute("SELECT * FROM items WHERE kind='inventory' AND active=1 AND reorder_point IS NOT NULL AND qty<=reorder_point ORDER BY qty LIMIT 6").fetchall()],
    }


# ---- family / household books: income, transfers, monthly picture, budget

def create_income(db, body, uid):
    d = pdate(need(body, "date", "Date"))
    amt = to_cents(need(body, "amount", "Amount"))
    if amt <= 0:
        raise ApiError(400, "Amount must be greater than zero")
    inc = get_account(db, body.get("account_id"), ("revenue",), "Income type")
    dep = get_account(db, body.get("deposit_account_id"), ("bank", "cash"), "Deposited to")
    payer, memo = text(body, "payer", 120), text(body, "memo", 200)
    return post_entry(db, d, (payer or inc["name"]) + (f" — {memo}" if memo else ""), [(dep["id"], amt, 0), (inc["id"], 0, amt)], "income", None, uid)


def create_transfer(db, body, uid):
    d = pdate(need(body, "date", "Date"))
    amt = to_cents(need(body, "amount", "Amount"))
    if amt <= 0:
        raise ApiError(400, "Amount must be greater than zero")
    src = get_account(db, body.get("from_account_id"), ("asset", "liability"), "From")
    dst = get_account(db, body.get("to_account_id"), ("asset", "liability"), "To")
    if src["id"] == dst["id"]:
        raise ApiError(400, "Choose two different accounts")
    memo = text(body, "memo", 200)
    return post_entry(db, d, f"Transfer: {src['name']} → {dst['name']}" + (f" — {memo}" if memo else ""), [(dst["id"], amt, 0), (src["id"], 0, amt)], "transfer", None, uid)


def money_moves(db, source, start, end):
    out = rows(db.execute(
        "SELECT e.id, e.date, e.memo, e.reversed_by, u.name AS entered_by, (SELECT COALESCE(SUM(debit),0) FROM journal_lines WHERE entry_id=e.id) AS amount, "
        "(SELECT a.name FROM journal_lines l JOIN accounts a ON a.id=l.account_id WHERE l.entry_id=e.id AND l.credit>0 LIMIT 1) AS credit_name, "
        "(SELECT a.name FROM journal_lines l JOIN accounts a ON a.id=l.account_id WHERE l.entry_id=e.id AND l.debit>0 LIMIT 1) AS debit_name "
        "FROM journal_entries e LEFT JOIN users u ON u.id=e.created_by WHERE e.source=? AND e.date BETWEEN ? AND ? ORDER BY e.date DESC, e.id DESC LIMIT 1000", (source, start, end)))
    for r in out:
        r["amount"] = D(r["amount"])
    return out


def range_args(c):
    t = date.today()
    return pdate(c.qs("start") or t.replace(day=1).isoformat(), "Start date"), pdate(c.qs("end") or t.isoformat(), "End date")


@route("POST", "/api/income", "write")
def r_income_new(c):
    jid = create_income(c.db, c.body, c.uid)
    audit(c.db, c.user, "income_create", "journal", jid, f"${c.body.get('amount')}")
    return {"id": jid}


@route("GET", "/api/income")
def r_income(c):
    start, end = range_args(c)
    out = money_moves(c.db, "income", start, end)
    for r in out:
        r["source_name"], r["deposit_name"] = r.pop("credit_name"), r.pop("debit_name")
    return {"entries": out, "total": round(sum(r["amount"] for r in out if not r["reversed_by"]), 2), "start": start, "end": end}


@route("POST", "/api/transfers", "write")
def r_transfer_new(c):
    jid = create_transfer(c.db, c.body, c.uid)
    audit(c.db, c.user, "transfer_create", "journal", jid, f"${c.body.get('amount')}")
    return {"id": jid}


@route("GET", "/api/transfers")
def r_transfers(c):
    start, end = range_args(c)
    out = money_moves(c.db, "transfer", start, end)
    for r in out:
        r["from_name"], r["to_name"] = r.pop("credit_name"), r.pop("debit_name")
    return {"entries": out, "start": start, "end": end}


def month_bounds(c):
    t = date.today()
    ym = c.qs("month") or t.strftime("%Y-%m")
    try:
        y, m = int(ym[:4]), int(ym[5:7])
        first = date(y, m, 1)
    except (ValueError, IndexError):
        raise ApiError(400, "Month must look like 2026-11")
    last = date(y, m, calendar.monthrange(y, m)[1])
    partial = first <= t <= last
    return ym, y, m, first, last, partial, (min(last, t) if partial else last), (t.day if partial else last.day)


def month_spend(db, s, e):
    bal = account_balances(db, s.isoformat(), e.isoformat(), True)
    inc = sum(b["balance"] for b in bal if b["type"] == "revenue")
    exp = sum(b["balance"] for b in bal if b["type"] == "expense")
    return inc, exp, bal


def fy_year_of(db, y, m):
    return y if m >= db.execute("SELECT fiscal_year_start FROM company WHERE id=1").fetchone()[0] else y - 1


def budget_rows(db, y, m, bal):
    amts = {r["account_id"]: r["amount"] for r in db.execute("SELECT account_id, amount FROM budgets WHERE fiscal_year=?", (fy_year_of(db, y, m),)).fetchall()}
    out = []
    for b in bal:
        if b["type"] != "expense":
            continue
        monthly, spent = int(round(amts.get(b["id"], 0) / 12)), b["balance"]
        if monthly or spent > 0:
            out.append({"id": b["id"], "code": b["code"], "name": b["name"], "budget": D(monthly), "spent": D(spent), "remaining": D(monthly - spent), "pct": round(spent * 100 / monthly) if monthly else None})
    return sorted(out, key=lambda r: -r["spent"])


@route("GET", "/api/household/budget")
def r_household_budget(c):
    ym, y, m, first, last, partial, end, cut = month_bounds(c)
    _, _, bal = month_spend(c.db, first, end)
    cats = budget_rows(c.db, y, m, bal)
    return {"month": ym, "label": first.strftime("%B %Y"), "partial": partial, "categories": cats,
            "total_budget": round(sum(r["budget"] for r in cats), 2), "total_spent": round(sum(r["spent"] for r in cats), 2)}


@route("GET", "/api/household/home")
def r_household_home(c):
    db, t = c.db, date.today()
    ym, y, m, first, last, partial, end, cut = month_bounds(c)
    py, pm = (y, m - 1) if m > 1 else (y - 1, 12)
    pstart, pend = date(py, pm, 1), date(py, pm, min(cut, calendar.monthrange(py, pm)[1]))
    inc, exp, bal = month_spend(db, first, end)
    pinc, pexp, _ = month_spend(db, pstart, pend)
    cats = sorted([{"id": b["id"], "name": b["name"], "amount": D(b["balance"])} for b in bal if b["type"] == "expense" and b["balance"] > 0], key=lambda r: -r["amount"])
    budgets = [r for r in budget_rows(db, y, m, bal) if r["budget"]]
    allbal = account_balances(db)
    act = [b for b in allbal if b["active"]]
    pick = lambda f: [{"id": b["id"], "name": b["name"], "balance": D(b["balance"])} for b in act if f(b)]  # noqa: E731
    money = pick(lambda b: b["type"] == "asset" and b["subtype"] in ("bank", "cash"))
    cards = pick(lambda b: b["subtype"] == "creditcard")
    loans = pick(lambda b: b["type"] == "liability" and b["subtype"] not in ("creditcard",) and b["balance"] != 0)
    things = pick(lambda b: b["type"] == "asset" and b["subtype"] not in ("bank", "cash") and b["balance"] != 0)
    assets = sum(b["balance"] for b in act if b["type"] == "asset")
    owe = sum(b["balance"] for b in act if b["type"] == "liability")
    recent = rows(db.execute("SELECT e.id, e.date, e.memo, e.source, (SELECT COALESCE(SUM(debit),0) FROM journal_lines WHERE entry_id=e.id) AS amount FROM journal_entries e "
                             "WHERE e.source IN ('expense','income','transfer') AND e.reversed_by IS NULL ORDER BY e.date DESC, e.id DESC LIMIT 12"))
    for r in recent:
        r["amount"] = D(r["amount"])
    watch = []

    def add(level, text_, link=None):
        watch.append({"level": level, "text": text_, "link": link})
    for r in budgets:
        if r["pct"] is not None and r["spent"] > r["budget"]:
            add("warn", f"{r['name']} is over budget: spent ${r['spent']:,.2f} of ${r['budget']:,.2f}.", "#/budget")
        elif r["pct"] is not None and r["pct"] >= 100:
            add("info", f"{r['name']} has used all of its ${r['budget']:,.2f} budget this month.", "#/budget")
        elif r["pct"] is not None and r["pct"] >= 85 and partial:
            add("info", f"{r['name']} is at {r['pct']}% of its monthly budget.", "#/budget")
    for b in money:
        if b["balance"] < 0:
            add("warn", f"{b['name']} is below zero (${b['balance']:,.2f}) in your books. Check for a missing deposit or transfer.", "#/money")
    if partial and t.day >= 10 and not inc:
        add("info", "No income recorded yet this month.", "#/income")
    hist = sorted(r[0] for r in db.execute("SELECT amount FROM expenses WHERE voided=0 AND date>=? AND date<?", ((t - timedelta(days=180)).isoformat(), (t - timedelta(days=30)).isoformat())).fetchall())
    if len(hist) >= 5:
        for r in db.execute("SELECT e.amount, e.date, COALESCE(e.payee, v.name, 'an expense') who FROM expenses e LEFT JOIN contacts v ON v.id=e.vendor_id WHERE e.voided=0 AND e.date>=? AND e.amount>=? ORDER BY e.amount DESC LIMIT 3",
                            ((t - timedelta(days=30)).isoformat(), max(20000, hist[len(hist) // 2] * 3))).fetchall():
            if db.execute("SELECT COUNT(*) FROM expenses WHERE voided=0 AND date>=? AND COALESCE(payee, '')=?", ((t - timedelta(days=180)).isoformat(), r["who"])).fetchone()[0] >= 3:
                continue  # a payee that shows up regularly (rent, insurance) is not a surprise
            add("warn", f"Big purchase: ${D(r['amount']):,.2f} at {r['who']} on {r['date']}.", "#/expenses")
    un = db.execute("SELECT COUNT(*) FROM bank_lines WHERE status='unmatched'").fetchone()[0]
    if un:
        add("info", f"{un} bank transaction(s) not yet matched to your records.", "#/banking")
    series = []
    for i in range(5, -1, -1):
        yy, mm = y, m - i
        while mm < 1:
            yy, mm = yy - 1, mm + 12
        ms = date(yy, mm, 1)
        si, se, _ = month_spend(db, ms, min(date(yy, mm, calendar.monthrange(yy, mm)[1]), t) if ms <= t else ms)
        series.append({"month": ms.strftime("%Y-%m"), "revenue": D(si), "expense": D(se)})
    return {"month": ym, "label": first.strftime("%B %Y"), "partial": partial, "through": end.isoformat(),
            "income": D(inc), "spending": D(exp), "saved": D(inc - exp), "savings_rate": round((inc - exp) * 100 / inc) if inc else None,
            "prev": {"income": D(pinc), "spending": D(pexp), "saved": D(pinc - pexp)}, "categories": cats[:10], "budget": budgets[:10],
            "money": money, "cards": cards, "loans": loans, "things": things, "net_worth": D(assets - owe), "assets": D(assets), "owe": D(owe),
            "recent": recent, "watch": watch, "series": series}


@route("GET", "/api/reports/spending")
def rep_spending(c):
    start, end = period(c)
    bal = [b for b in account_balances(c.db, start, end, True) if b["type"] == "expense" and b["balance"] > 0]
    tot = sum(b["balance"] for b in bal)
    out = [{"label": f"{b['name']}", "amount": D(b["balance"]), "pct": f"{b['balance'] * 100 / tot:.0f}%", "account_id": b["id"], "_k": "item"} for b in sorted(bal, key=lambda b: -b["balance"])]
    out.append({"label": "Total spending", "amount": D(tot), "pct": "100%" if tot else "", "_k": "grand"})
    return {"title": "Spending by Category", "subtitle": f"{start} to {end}", "columns": [{"key": "label", "label": "Category"}, {"key": "amount", "label": "Spent", "type": "money"}, {"key": "pct", "label": "Share"}], "rows": out}


@route("GET", "/api/reports/income-expense")
def rep_income_expense(c):
    start, end = period(c)
    months = {}
    for r in c.db.execute("SELECT substr(e.date,1,7) mo, a.type, SUM(l.debit) d, SUM(l.credit) cr FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id JOIN accounts a ON a.id=l.account_id "
                          "WHERE a.type IN ('revenue','expense') AND e.source<>'close' AND e.date BETWEEN ? AND ? GROUP BY mo, a.type", (start, end)).fetchall():
        months.setdefault(r["mo"], {"revenue": 0, "expense": 0})[r["type"]] = (r["cr"] - r["d"]) if r["type"] == "revenue" else (r["d"] - r["cr"])
    out, ti, te = [], 0, 0
    for mo in sorted(months):
        i, e = months[mo]["revenue"], months[mo]["expense"]
        out.append({"label": mo, "income": D(i), "spending": D(e), "saved": D(i - e), "rate": f"{(i - e) * 100 / i:.0f}%" if i else "—", "_k": "item"})
        ti += i
        te += e
    out.append({"label": "Total", "income": D(ti), "spending": D(te), "saved": D(ti - te), "rate": f"{(ti - te) * 100 / ti:.0f}%" if ti else "—", "_k": "grand"})
    return {"title": "Income vs Spending", "subtitle": f"{start} to {end}", "columns": [{"key": "label", "label": "Month"}, {"key": "income", "label": "Income", "type": "money"}, {"key": "spending", "label": "Spending", "type": "money"},
                                                                                       {"key": "saved", "label": "Saved", "type": "money"}, {"key": "rate", "label": "Savings rate"}], "rows": out}


def seed_household_demo(db, uid):
    import random
    rnd = random.Random(7)
    t = date.today()
    acc = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM accounts")}
    start = (t.replace(day=1) - timedelta(days=95)).replace(day=1)
    opening = [(acc["1000"], 520000, 0), (acc["1010"], 1450000, 0), (acc["1050"], 18000, 0), (acc["1500"], 38000000, 0), (acc["1510"], 1850000, 0), (acc["1600"], 4600000, 0),
               (acc["2100"], 0, 214000), (acc["2500"], 0, 29000000), (acc["2510"], 0, 920000)]
    opening.append((acc["3000"], 0, sum(l[1] for l in opening) - sum(l[2] for l in opening)))
    post_entry(db, start.isoformat(), "Opening balances", opening, "manual", None, uid)
    d0, months = start, []
    while d0 <= t:
        months.append(d0)
        d0 = (d0.replace(day=28) + timedelta(days=4)).replace(day=1)

    def on(d):
        return min(d, t).isoformat()
    for ms in months:
        for day, amt in ((1, 3250.00), (15, 3250.00)):
            if ms.replace(day=day) <= t:
                create_income(db, {"date": on(ms.replace(day=day)), "amount": amt, "account_id": acc["4000"], "deposit_account_id": acc["1000"], "payer": "Employer payroll"}, uid)
        if ms.replace(day=20) <= t:
            create_income(db, {"date": on(ms.replace(day=20)), "amount": round(rnd.uniform(150, 600), 2), "account_id": acc["4100"], "deposit_account_id": acc["1000"], "payer": "Weekend tutoring"}, uid)
        fixed = [(2, "Landlord", "6000", 2150), (5, "Electric & gas", "6010", rnd.randint(90, 160)), (6, "Internet", "6010", 69.99), (8, "Auto insurance", "6060", 142), (10, "Streaming bundle", "6130", 34.97)]
        for day, who, code, amt in fixed:
            if ms.replace(day=day) <= t:
                create_expense(db, {"date": on(ms.replace(day=day)), "payee": who, "account_id": acc[code], "pay_account_id": acc["1000"], "amount": amt}, uid)
        for k in range(rnd.randint(7, 10)):
            d = ms + timedelta(days=rnd.randint(0, 27))
            if d > t:
                continue
            kind = rnd.choice([("Grocery store", "6020", 38, 190), ("Grocery store", "6020", 38, 190), ("Restaurant", "6030", 22, 95), ("Gas station", "6040", 32, 62), ("Pharmacy", "6050", 12, 70),
                               ("Online store", "6090", 20, 160), ("Cinema", "6080", 24, 60), ("Pet store", "6140", 18, 80), ("Salon", "6100", 30, 85)])
            create_expense(db, {"date": d.isoformat(), "payee": kind[0], "account_id": acc[kind[1]], "pay_account_id": acc["2100"] if rnd.random() < 0.6 else acc["1000"], "amount": round(rnd.uniform(kind[2], kind[3]), 2)}, uid)
        if ms.replace(day=3) <= t:
            create_transfer(db, {"date": on(ms.replace(day=3)), "from_account_id": acc["1000"], "to_account_id": acc["1010"], "amount": 600, "memo": "Monthly savings"}, uid)
        if ms.replace(day=21) <= t:
            owed = max(0, db.execute("SELECT COALESCE(SUM(credit-debit),0) FROM journal_lines WHERE account_id=?", (acc["2100"],)).fetchone()[0])
            if owed > 5000:
                create_transfer(db, {"date": on(ms.replace(day=21)), "from_account_id": acc["1000"], "to_account_id": acc["2100"], "amount": D(owed - 5000), "memo": "Credit card payment"}, uid)
    yr = fy_year_of(db, t.year, t.month)
    for code, monthly in (("6000", 2150), ("6010", 260), ("6020", 650), ("6030", 220), ("6040", 220), ("6050", 120), ("6060", 150), ("6080", 100), ("6090", 200), ("6100", 80), ("6130", 40), ("6140", 80)):
        db.execute("INSERT INTO budgets(account_id,fiscal_year,amount) VALUES(?,?,?)", (acc[code], yr, monthly * 12 * 100))


# ---- admin utilities

@route("GET", "/api/audit", "admin")
def r_audit(c):
    return rows(c.db.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT 300"))


@route("GET", "/api/backup", "admin")
def r_backup(c):
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        dst = sqlite3.connect(tmp)
        c.db.backup(dst)
        dst.close()
        data = Path(tmp).read_bytes()
    finally:
        os.unlink(tmp)
    audit(c.db, c.user, "backup")
    return Raw(data, "application/octet-stream", f"vaccounting-backup-{today_s()}.db")


@route("POST", "/api/demo", "admin")
def r_demo(c):
    if c.db.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0]:
        raise ApiError(409, "Sample data can only be loaded into a company with no transactions yet")
    (seed_household_demo if company_out(c.db)["kind"] == "household" else seed_demo)(c.db, c.uid)
    audit(c.db, c.user, "demo_data")
    return {"ok": True}


def seed_demo(db, uid):
    import random
    rnd = random.Random(42)
    t = date.today()
    db.execute("UPDATE company SET default_tax_rate=6.25, state='MA', invoice_footer='Thank you for your business. Payment due within terms.' WHERE id=1")
    acc = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM accounts")}
    # opening balance: owner investment
    post_entry(db, (t - timedelta(days=200)).isoformat(), "Opening balance — owner investment", [(acc["1000"], 5000000, 0), (acc["3000"], 0, 5000000)], "manual", None, uid)
    custs = [("Harborview Dental", "billing@harborviewdental.example", 30, 0), ("Beacon Hill Realty", "ap@beaconhillrealty.example", 30, 0),
             ("Fenway Design Co.", "hello@fenwaydesign.example", 15, 0), ("Commonwealth Credit Union", "ap@cwcu.example", 45, 1),
             ("Bayside Hardware", "orders@baysidehw.example", 30, 0), ("Malden Youth Soccer League", "treasurer@mysl.example", 30, 1)]
    cids = []
    for n, e, terms, ex in custs:
        cids.append(db.execute("INSERT INTO contacts(kind,name,email,terms_days,tax_exempt,created_at,state) VALUES('customer',?,?,?,?,?,'MA')", (n, e, terms, ex, now())).lastrowid)
    vends = [("Eastern Property Mgmt", 0, "6080", 320000), ("Gusto Payroll", 0, "6050", 900000), ("Comcast Business", 0, "6100", 18900), ("Liberty Mutual", 0, "6020", 42000),
             ("Staples", 0, "6040", 8700), ("Amy Chen Consulting", 1, "6070", 250000), ("Google Workspace", 0, "6090", 7200), ("Boston Ad Group", 0, "6000", 120000)]
    vids = []
    for n, is1099, _, _ in vends:
        vids.append(db.execute("INSERT INTO contacts(kind,name,terms_days,is_1099,tax_id,created_at,state) VALUES('vendor',?,30,?,?,?,'MA')", (n, is1099, "12-3456789" if is1099 else None, now())).lastrowid)
    services = [("Consulting services", 150), ("Website maintenance", 95), ("Brand strategy workshop", 1200), ("Monthly retainer", 2500), ("Implementation project", 4800)]
    for mo in range(6, -1, -1):
        base = (t.replace(day=1) - timedelta(days=30 * mo)).replace(day=1)
        for _ in range(rnd.randint(4, 6)):
            d = base + timedelta(days=rnd.randint(0, 24))
            if d > t:
                d = t - timedelta(days=2)
            ci = rnd.randrange(len(cids))
            items = []
            for _ in range(rnd.randint(1, 3)):
                s = rnd.choice(services)
                q = rnd.choice([1, 1, 2, 4, 8, 10]) if s[1] < 200 else 1
                items.append({"description": s[0], "qty": q, "unit_price": s[1], "account_id": acc["4100"], "taxable": s[0] != "Consulting services"})
            iid = create_invoice(db, {"customer_id": cids[ci], "issue_date": d.isoformat(), "tax_rate": 6.25, "items": items}, uid)
            inv = db.execute("SELECT * FROM invoices WHERE id=?", (iid,)).fetchone()
            roll = rnd.random()
            if mo >= 2 or roll < 0.45:
                pd = min(t, date.fromisoformat(inv["due_date"]) - timedelta(days=rnd.randint(0, 6)))
                if roll < 0.9 or mo >= 2:
                    record_payment(db, "invoice", iid, {"date": pd.isoformat(), "amount": D(inv["total"]), "account_id": acc["1000"], "method": rnd.choice(["ACH", "Check", "Card"])}, uid)
            elif roll < 0.6:
                record_payment(db, "invoice", iid, {"date": min(t, d + timedelta(days=10)).isoformat(), "amount": D(inv["total"] // 2), "account_id": acc["1000"], "method": "Check"}, uid)
        for (n, _, code, amt), vid in zip(vends, vids):
            if n in ("Boston Ad Group", "Amy Chen Consulting") and rnd.random() < 0.4:
                continue
            d = base + timedelta(days=rnd.randint(0, 5))
            if d > t:
                d = t
            a = int(amt * rnd.uniform(0.95, 1.05)) if n not in ("Eastern Property Mgmt", "Liberty Mutual", "Gusto Payroll") else amt
            bid = create_bill(db, {"vendor_id": vid, "bill_date": d.isoformat(), "vendor_ref": f"{rnd.randint(1000, 9999)}", "items": [{"description": n + " — monthly", "amount": a / 100, "account_id": acc[code]}]}, uid)
            if mo >= 1 or rnd.random() < 0.3:
                bl = db.execute("SELECT * FROM bills WHERE id=?", (bid,)).fetchone()
                record_payment(db, "bill", bid, {"date": min(t, date.fromisoformat(bl["due_date"]) - timedelta(days=3)).isoformat(), "amount": D(bl["total"]), "account_id": acc["1000"], "method": "ACH"}, uid)
        for _ in range(rnd.randint(3, 6)):
            d = base + timedelta(days=rnd.randint(0, 27))
            if d > t:
                continue
            code, payee, lo, hi = rnd.choice([("6090", "Adobe", 20, 60), ("6030", "Legal Sea Foods", 40, 180), ("6110", "Amtrak", 60, 240), ("6040", "Amazon", 15, 140), ("6010", "Stripe fees", 20, 90), ("6000", "Meta Ads", 100, 400)])
            create_expense(db, {"date": d.isoformat(), "payee": payee, "account_id": acc[code], "pay_account_id": acc["2100"] if rnd.random() < 0.5 else acc["1000"], "amount": rnd.randint(lo, hi)}, uid)
    # products with stock, a project, and an estimate, so the cost features have something to show
    def mk_item(name, sku, kind, price, cost, rp=None):
        f = item_fields(db, {"name": name, "sku": sku, "kind": kind, "sale_price": price, "cost": cost, "reorder_point": rp})
        return db.execute("INSERT INTO items(name,sku,kind,description,sale_price,cost,taxable,income_account_id,cogs_account_id,asset_account_id,reorder_point,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", f + (now(),)).lastrowid
    consult = mk_item("Consulting hour", "SVC-HR", "service", 150, 0)
    widget = mk_item("Smart sensor kit", "SK-100", "inventory", 89, 41, 10)
    cable = mk_item("Mounting bracket", "MB-20", "inventory", 24, 9, 15)
    sup = vids[4]
    t0 = t - timedelta(days=75)
    create_bill(db, {"vendor_id": sup, "bill_date": t0.isoformat(), "items": [{"item_id": widget, "qty": 60, "amount": 2400}, {"item_id": cable, "qty": 80, "amount": 700}]}, uid)
    create_bill(db, {"vendor_id": sup, "bill_date": (t - timedelta(days=30)).isoformat(), "items": [{"item_id": widget, "qty": 30, "amount": 1350}]}, uid)
    proj = db.execute("INSERT INTO projects(name,customer_id,status,budget,notes,created_at) VALUES('Beacon Hill office rollout',?,'active',?,?,?)", (cids[1], 600000, "Sensor installation across 3 floors", now())).lastrowid
    for k, (ci, wq, cq, days_ago) in enumerate([(1, 25, 25, 40), (4, 18, 20, 22), (0, 12, 0, 9), (1, 20, 15, 5)]):
        lines = [{"item_id": widget, "qty": wq, "unit_price": 89, "account_id": acc["4000"]}]
        if cq:
            lines.append({"item_id": cable, "qty": cq, "unit_price": 24, "account_id": acc["4000"]})
        lines.append({"item_id": consult, "qty": 6, "unit_price": 150, "account_id": acc["4100"], "taxable": False})
        iid = create_invoice(db, {"customer_id": cids[ci], "issue_date": (t - timedelta(days=days_ago)).isoformat(), "tax_rate": 6.25, "project_id": proj if ci == 1 else None, "items": lines}, uid)
        if days_ago > 20:
            inv = db.execute("SELECT * FROM invoices WHERE id=?", (iid,)).fetchone()
            record_payment(db, "invoice", iid, {"date": (t - timedelta(days=days_ago - 15)).isoformat(), "amount": D(inv["total"]), "account_id": acc["1000"], "method": "ACH"}, uid)
    create_bill(db, {"vendor_id": vids[5], "bill_date": (t - timedelta(days=20)).isoformat(), "project_id": proj, "items": [{"description": "Installation subcontractor", "amount": 2200, "account_id": acc["6070"]}]}, uid)
    est = {"customer_id": cids[3], "issue_date": t.isoformat(), "tax_rate": 0, "items": [{"item_id": widget, "qty": 40, "unit_price": 85, "account_id": acc["4000"]}, {"description": "Installation and training", "qty": 1, "unit_price": 1800, "account_id": acc["4100"]}]}
    _, ex, pl, eb = est_build(db, est)
    eid = db.execute("INSERT INTO estimates(customer_id,issue_date,expiry_date,status,subtotal,tax,total,payload,created_by,created_at) VALUES(?,?,?,'sent',?,?,?,?,?,?)", (eb["cust"]["id"], t.isoformat(), ex, eb["subtotal"], eb["tax"], eb["total"], json.dumps(pl), uid, now())).lastrowid
    db.execute("UPDATE estimates SET number=? WHERE id=?", (f"EST-{1000 + eid}", eid))
    db.execute("INSERT INTO tax_rates(name,rate) VALUES('Massachusetts 6.25%', 6.25)")
    # a month of counter sales, weekly deposits, and drawer counts, to show the cash controls
    def ctx(body):
        return Ctx(db, {"id": uid, "name": "Demo Admin"}, body, {}, {}, "")
    cash_run = card_run = 0.0
    for back in range(30, 0, -1):
        d = t - timedelta(days=back)
        if d.weekday() != 6:
            a1, a2 = round(rnd.uniform(180, 620), 2), round(rnd.uniform(250, 900), 2)
            create_cash_sale(db, {"date": d.isoformat(), "amount": a1, "tax_rate": 6.25, "method": "cash", "memo": "Counter sales", "account_id": acc["4000"]}, uid)
            create_cash_sale(db, {"date": d.isoformat(), "amount": a2, "tax_rate": 6.25, "method": "card", "memo": "Card terminal", "account_id": acc["4000"]}, uid)
            cash_run += round(a1 * 1.0625, 2)
            card_run += round(a2 * 1.0625, 2)
        if back in (23, 16, 9, 3):
            dep_date = (t - timedelta(days=back)).isoformat()
            r1 = r_cash_deposit(ctx({"date": dep_date, "amount": round(cash_run, 2), "source": "cash", "account_id": acc["1000"], "memo": f"Slip {1000 + back}"}))
            fee = round(card_run * 0.029, 2)
            r2 = r_cash_deposit(ctx({"date": dep_date, "amount": round(card_run, 2), "fee": fee, "source": "undeposited", "account_id": acc["1000"], "memo": "Card batch"}))
            cash_run = card_run = 0.0
            if back in (23, 9):  # these already appear on the imported bank statement
                for dep_id in (r1["id"], r2["id"]):
                    dp = db.execute("SELECT * FROM deposits WHERE id=?", (dep_id,)).fetchone()
                    ll = db.execute("SELECT id FROM journal_lines WHERE entry_id=? AND account_id=?", (dp["journal_id"], dp["bank_account_id"])).fetchone()
                    bid = db.execute("INSERT INTO bank_lines(account_id,date,description,amount,source,created_at) VALUES(?,?,?,?,'csv',?)",
                                     (dp["bank_account_id"], (date.fromisoformat(dp["date"]) + timedelta(days=1)).isoformat(), "DEPOSIT", dp["amount"] - dp["fee"], now())).lastrowid
                    mark_matched(db, bid, ll["id"], "auto")
        if back == 10:
            r_cash_count(ctx({"date": d.isoformat(), "counted": D(natural_balance(db, cash_account(db), d.isoformat())), "note": "Weekly count"}))
    r_cash_count(ctx({"date": (t - timedelta(days=1)).isoformat(), "counted": D(natural_balance(db, cash_account(db))) - 7.5, "note": "End of day count", "adjust": False}))


# --------------------------------------------------------------------------- HTTP

SEC_HEADERS = {
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "VAccounting/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if VERBOSE:
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    def _send(self, status, data, ctype, extra=None, cookies=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in SEC_HEADERS.items():
            self.send_header(k, v)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        for ck in cookies or []:
            self.send_header("Set-Cookie", ck)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, status, obj, cookies=None):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8", cookies=cookies)

    def do_GET(self):
        self.dispatch()

    do_POST = do_PUT = do_DELETE = do_HEAD = do_GET

    def dispatch(self):
        u = urlparse(self.path)
        if u.path.startswith("/api/"):
            return self.api(u)
        if self.command not in ("GET", "HEAD"):
            return self._json(405, {"error": "Method not allowed"})
        self.static(u.path)

    def static(self, path):
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        f = (STATIC / rel).resolve()
        if STATIC.resolve() not in f.parents or not f.is_file():
            return self._json(404, {"error": "Not found"})
        ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send(200, f.read_bytes(), ctype)

    def current_user(self, reg):
        ck = SimpleCookie(self.headers.get("Cookie") or "")
        if COOKIE not in ck:
            return None
        th = hashlib.sha256(ck[COOKIE].value.encode()).hexdigest()
        return reg.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires>? AND u.active=1", (th, time.time())).fetchone()

    def api(self, u):
        db = reg = None
        try:
            method = "GET" if self.command == "HEAD" else self.command
            body = {}
            n = int(self.headers.get("Content-Length") or 0)
            raw = b""
            if n > 8_000_000:
                self.close_connection = True
                raise ApiError(413, "Request too large")
            if n:
                raw = self.rfile.read(n)
            if method != "GET":
                if self.headers.get("X-Requested-With") != "vaccounting":
                    raise ApiError(403, "Missing request header")
                if raw:
                    try:
                        body = json.loads(raw)
                    except ValueError:
                        raise ApiError(400, "Invalid JSON")
                    if not isinstance(body, dict):
                        raise ApiError(400, "JSON object expected")
            match = None
            path_known = False
            for m, rx, fn, role in ROUTES:
                mt = rx.match(u.path)
                if mt:
                    path_known = True
                    if m == method:
                        match = (fn, role, mt.groupdict())
                        break
            if not match:
                raise ApiError(405 if path_known else 404, "Not found")
            fn, role, params = match
            reg = reg_connect()
            user = self.current_user(reg)
            if role != "public" and not user:
                raise ApiError(401, "Please sign in")
            book = None
            if user and role != "session":
                book = resolve_book(reg, user, self.headers.get("X-Book"))
                if book:
                    db = book_connect(book)
                    ensure_book_user(db, user, book["role"])
                    user = dict(user, role=book["role"])
                elif role != "public":
                    raise ApiError(403, "You do not have access to any book. Ask an admin to add you.")
            if role == "admin" and user["role"] != "admin":
                raise ApiError(403, "Admin access required")
            if role == "write" and user["role"] == "viewer":
                raise ApiError(403, "Your role is read-only")
            ctx = Ctx(db, user, body, parse_qs(u.query), params, client_ip(self), reg, book)
            try:
                if method != "GET" and db is not None:
                    db.execute("BEGIN IMMEDIATE")
                res = fn(ctx)
                if db is not None:
                    db.commit()
                reg.commit()
            except Exception:
                if db is not None:
                    db.rollback()
                reg.rollback()
                raise
            cookies = []
            flags = "; Path=/; HttpOnly; SameSite=Strict" + ("; Secure" if SECURE_COOKIE else "")
            if ctx.set_cookie:
                cookies.append(f"{COOKIE}={ctx.set_cookie}; Max-Age={SESSION_TTL}{flags}")
            if ctx.clear_cookie:
                ck = SimpleCookie(self.headers.get("Cookie") or "")
                if COOKIE in ck:
                    reg.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(ck[COOKIE].value.encode()).hexdigest(),))
                    reg.commit()
                cookies.append(f"{COOKIE}=; Max-Age=0{flags}")
            if isinstance(res, Raw):
                return self._send(200, res.data, res.ctype, {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(res.filename or "download", safe="")}, cookies)
            self._json(200, res, cookies)
        except ApiError as e:
            self._json(e.status, {"error": e.msg})
        except sqlite3.IntegrityError as e:
            self._json(409, {"error": f"Data conflict: {e}"})
        except Exception:
            traceback.print_exc()
            self._json(500, {"error": "Unexpected server error"})
        finally:
            for conn in (db, reg):
                if conn is not None:
                    conn.close()


# ---- year-end package for the accountant (one Excel workbook)

def sub_ctx(c, **q):
    return Ctx(c.db, c.user, {}, {k: [v] for k, v in q.items()}, {}, c.ip, c.reg, c.book)


def report_sheet(rep):
    cols = rep["columns"]
    out = [[rep["title"]], [rep.get("subtitle") or ""], [], [x["label"] for x in cols]]
    for r in rep["rows"]:
        out.append([r.get(x["key"], "") if r.get(x["key"]) is not None else "" for x in cols])
    return out


@route("GET", "/api/export/year-end", "write")
def r_year_end(c):
    from bookkeeping import xlsx
    yr = int(c.qs("year") or date.today().year)
    if not 2000 <= yr <= 2100:
        raise ApiError(400, "Pick a valid year")
    s, e = f"{yr}-01-01", f"{yr}-12-31"
    co = c.db.execute("SELECT * FROM company WHERE id=1").fetchone()
    sheets = []
    rep = lambda fn, **q: report_sheet(fn(sub_ctx(c, **q)))
    pnl = rep_pnl(sub_ctx(c, start=s, end=e))
    summary = [["Year-end package", yr], ["Company", co["name"] if co else c.book["name"]], ["Period", f"{s} to {e}"], ["Prepared", today_s()], [],
               ["Sheet", "What it is"], ["Profit and Loss", "Income and expenses for the year"], ["Balance Sheet", f"Position as of {e}"], ["Trial Balance", f"All accounts as of {e}"],
               ["AR Aging", "Who owes the company, as of year end"], ["AP Aging", "What the company owes, as of year end"], ["Sales Tax", "Sales tax collected and owed"], ["1099 Workers", "Payments to contractors and who needs a 1099-NEC"],
               ["Worker Payments", "Every payment to a worker, with job and method (check / transfer / cash)"], ["Jobs", "Each job: contract, billed, collected, cost, profit"], ["Journal", "Every journal line in the year"]]
    sheets.append(("Summary", summary))
    sheets.append(("Profit and Loss", report_sheet(pnl)))
    sheets.append(("Balance Sheet", rep(rep_bs, end=e)))
    sheets.append(("Trial Balance", rep(rep_tb, end=e)))
    sheets.append(("AR Aging", rep(rep_ar, end=e)))
    sheets.append(("AP Aging", rep(rep_ap, end=e)))
    sheets.append(("Sales Tax", rep(rep_stax, start=s, end=e)))
    sheets.append(("1099 Workers", rep(rep_1099, year=str(yr))))
    wp = [["Date", "Worker", "Job", "How paid", "Amount", "Status", "Note"]]
    for x in c.db.execute("SELECT x.date, COALESCE(v.name, x.payee, '') AS who, COALESCE(p.name,'') AS job, COALESCE(x.pay_method, a.subtype) AS how, x.amount, x.voided, COALESCE(x.memo,'') AS memo "
                          "FROM expenses x LEFT JOIN contacts v ON v.id=x.vendor_id LEFT JOIN projects p ON p.id=x.project_id JOIN accounts a ON a.id=x.pay_account_id "
                          "WHERE (x.pay_method IS NOT NULL OR v.is_1099=1) AND x.date BETWEEN ? AND ? ORDER BY who COLLATE NOCASE, x.date", (s, e)).fetchall():
        wp.append([x["date"], x["who"], x["job"], x["how"], D(x["amount"]), "voided" if x["voided"] else "", x["memo"]])
    sheets.append(("Worker Payments", wp))
    jb = [["Job", "Customer", "Status", "Contract", "Billed", "Collected", "Owed by customer", "Costs", "Paid to workers", "Profit so far"]]
    for r in c.db.execute("SELECT p.*, c.name AS cname FROM projects p LEFT JOIN contacts c ON c.id=p.customer_id ORDER BY p.name COLLATE NOCASE").fetchall():
        st = project_stats(c.db, r["id"])
        jb.append([r["name"], r["cname"] or "", r["status"], st["contract"], st["billed"], st["collected"], st["owed_by_customer"], st["cost"], st["labor_cost"], st["profit"]])
    sheets.append(("Jobs", jb))
    jr = [["Entry", "Date", "Source", "Description", "Account code", "Account", "Debit", "Credit"]]
    for r in bookkeeping_records(sub_ctx(c, start=s, end=e)):
        for l in r["lines"]:
            jr.append([r["id"], r["date"], r["source"], r["memo"], l["code"], l["name"], l["debit"], l["credit"]])
    sheets.append(("Journal", jr))
    audit(c.db, c.user, "export_year_end", "company", 1, str(yr))
    return Raw(xlsx(sheets), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", f"year-end-{yr}.xlsx")


def maintenance_loop():
    """Every 10 minutes: create due recurring invoices/bills in every book; once a day: back up every book and the people list."""
    while True:
        try:
            reg = reg_connect()
            books = reg.execute("SELECT * FROM books WHERE archived=0").fetchall()
            backups = os.environ.get("VACCOUNTING_AUTOBACKUP", "1") != "0" and reg.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            bdir = Path(os.environ.get("VACCOUNTING_BACKUP_DIR") or DATA_DIR / "backups")

            def backup(src, prefix):
                bdir.mkdir(parents=True, exist_ok=True)
                target = bdir / f"{prefix}-{today_s()}.db"
                if not target.exists():
                    dst = sqlite3.connect(str(target))
                    src.backup(dst)
                    dst.close()
                    for old in sorted(bdir.glob(f"{prefix}-*.db"))[:-14]:
                        old.unlink()
            for b in books:
                try:
                    db = book_connect(b)
                    n = run_recurring(db)
                    db.commit()
                    if n and VERBOSE:
                        print(f"Recurring: created {n} document(s) in {b['name']}")
                    if backups:
                        backup(db, f"book{b['id']}")
                    db.close()
                except Exception:
                    traceback.print_exc()
            if backups:
                backup(reg, "registry")
            reg.close()
        except Exception:
            traceback.print_exc()
        time.sleep(600)


def main():
    global VERBOSE
    ap = argparse.ArgumentParser(description="VAccounting financial management server")
    ap.add_argument("--host", default=os.environ.get("VACCOUNTING_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("VACCOUNTING_PORT", "8000")))
    ap.add_argument("--demo", action="store_true", help="create a demo company and a demo family book (login: demo@vaccounting.local / demo12345) if nothing exists yet")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    VERBOSE = a.verbose
    init_registry()
    if a.demo:
        reg = reg_connect()
        if not reg.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
            uid = reg.execute("INSERT INTO users(email,name,pw_hash,created_at) VALUES(?,?,?,?)", ("demo@vaccounting.local", "Demo Admin", hash_pw("demo12345"), now())).lastrowid
            user = {"id": uid, "email": "demo@vaccounting.local", "name": "Demo Admin", "role": "admin", "active": 1}
            for name, kind, seeder in (("Northwind Studio LLC", "business", seed_demo), ("Our Family", "household", seed_household_demo)):
                book = create_book(reg, name, kind, uid)
                reg.commit()
                db = book_connect(book)
                seed_book(db, name, kind)
                ensure_book_user(db, user, "admin")
                seeder(db, uid)
                db.commit()
                db.close()
            reg.commit()
            print("Demo created: a company book and a family book. Sign in with demo@vaccounting.local / demo12345")
        reg.close()
    threading.Thread(target=maintenance_loop, daemon=True).start()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    srv.daemon_threads = True
    print(f"VAccounting running at http://{a.host}:{a.port}  (data folder: {DATA_DIR})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
