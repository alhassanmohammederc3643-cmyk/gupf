"""Double-entry ledger service. SQLite or PostgreSQL, idempotent entries, atomic balanced posts."""
from __future__ import annotations
import os, sqlite3, sys, time, threading

# Allow `uvicorn services.ledger.app:app` from the repo root without setting
# PYTHONPATH: the shared core lives under libs/.
_LIBS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "libs"))
if _LIBS not in sys.path:
    sys.path.insert(0, _LIBS)
from typing import Optional
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from contextlib import contextmanager

from gupf_common import db as dbmod

app = FastAPI(title="GUPF Ledger", version="0.1.0")

CAPITAL_ACCOUNT = "ledger:capital"

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL,
  currency TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entries(
  id TEXT PRIMARY KEY, idem_key TEXT UNIQUE, created_at TEXT NOT NULL, meta TEXT);
CREATE TABLE IF NOT EXISTS entry_lines(
  entry_id TEXT NOT NULL REFERENCES entries(id),
  account_id TEXT NOT NULL REFERENCES accounts(id),
  direction TEXT NOT NULL CHECK(direction IN ('debit','credit')),
  amount_minor BIGINT NOT NULL CHECK(amount_minor > 0));
"""

_INITED: set = set()
_INIT_LOCK = threading.Lock()

@contextmanager
def db():
    c = dbmod.connect(os.environ.get("LEDGER_DB", "ledger.db"))
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA busy_timeout=10000")
    path = c.execute("PRAGMA database_list").fetchall()[0][2]
    if path not in _INITED:
        with _INIT_LOCK:
            if path not in _INITED:
                c.executescript(SCHEMA)
                c.commit()
                _INITED.add(path)
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()

class AccountIn(BaseModel):
    id: str
    owner: str
    kind: str = "bank"          # bank | wallet | ecedi | expense | income
    currency: str = "GHS"
    opening_balance_minor: int = 0

class LineIn(BaseModel):
    account_id: str
    direction: str              # debit | credit
    amount_minor: int = Field(gt=0)

class EntryIn(BaseModel):
    lines: list[LineIn]
    idem_key: Optional[str] = None
    meta: str = ""

@app.get("/health")
def health():
    return {"ok": True}

@app.post("/accounts", status_code=201)
def create_account(a: AccountIn):
    with db() as c:
        try:
            c.execute("INSERT INTO accounts VALUES (?,?,?,?,?)",
                      (a.id, a.owner, a.kind, a.currency, _now()))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "account exists")
        if a.opening_balance_minor:
            # Opening balances are capital injections: post them as balanced
            # double entries against the ledger capital account, so the books
            # never carry a one-sided line.
            c.execute("INSERT INTO accounts VALUES (?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                      (CAPITAL_ACCOUNT, "Ledger capital", "income", a.currency, _now()))
            c.execute("INSERT INTO entries VALUES (?,?,?,?)", ("open_" + a.id, None, _now(), "opening"))
            _add_line(c, "open_" + a.id, a.id, "credit", a.opening_balance_minor)
            _add_line(c, "open_" + a.id, CAPITAL_ACCOUNT, "debit", a.opening_balance_minor)
    return {"id": a.id, "balance_minor": balance(a.id)}

@app.post("/entries", status_code=201)
def post_entry(e: EntryIn):
    if not e.lines or len(e.lines) < 2:
        raise HTTPException(422, "an entry needs at least two lines")
    debits = sum(l.amount_minor for l in e.lines if l.direction == "debit")
    credits = sum(l.amount_minor for l in e.lines if l.direction == "credit")
    if debits != credits:
        raise HTTPException(422, f"unbalanced entry: debits {debits} != credits {credits}")
    entry_id = "e_" + str(int(time.time() * 1e6))
    try:
        with db() as c:
            c.execute("INSERT INTO entries VALUES (?,?,?,?)", (entry_id, e.idem_key, _now(), e.meta))
            for l in e.lines:
                _add_line(c, entry_id, l.account_id, l.direction, l.amount_minor)
    except sqlite3.IntegrityError:
        with db() as c:
            row = c.execute("SELECT id FROM entries WHERE idem_key=?", (e.idem_key,)).fetchone()
        if row:
            return {"entry_id": row["id"], "duplicate": True, "balance_minor": balance(e.lines[0].account_id)}
        raise HTTPException(409, "unknown integrity error")
    return {"entry_id": entry_id, "duplicate": False}

def _add_line(c, entry_id, account_id, direction, amount):
    if not c.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone():
        raise HTTPException(404, f"unknown account {account_id}")
    c.execute("INSERT INTO entry_lines VALUES (?,?,?,?)", (entry_id, account_id, direction, amount))

def balance(account_id: str) -> int:
    with db() as c:
        if not c.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone():
            raise HTTPException(404, "unknown account")
        d = c.execute("SELECT COALESCE(SUM(amount_minor),0) s FROM entry_lines WHERE account_id=? AND direction='debit'", (account_id,)).fetchone()["s"]
        cr = c.execute("SELECT COALESCE(SUM(amount_minor),0) s FROM entry_lines WHERE account_id=? AND direction='credit'", (account_id,)).fetchone()["s"]
    return cr - d

@app.get("/accounts/{account_id}")
def get_account(account_id: str):
    with db() as c:
        row = c.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
    if not row:
        raise HTTPException(404, "unknown account")
    return {**dict(row), "balance_minor": balance(account_id)}

@app.get("/accounts/{account_id}/history")
def history(account_id: str, limit: int = 50):
    with db() as c:
        rows = c.execute("""SELECT e.id entry_id, e.created_at, e.meta, l.direction, l.amount_minor
                            FROM entry_lines l JOIN entries e ON e.id=l.entry_id
                            WHERE l.account_id=? ORDER BY e.created_at DESC, e.id DESC LIMIT ?""",
                         (account_id, limit)).fetchall()
    return [dict(r) for r in rows]

def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

@app.get("/reconciliation")
def reconciliation():
    """Ops view: the books must always balance. Sums every debit and credit
    line posted so far and reports whether they agree."""
    with db() as c:
        accounts = c.execute("SELECT COUNT(*) n FROM accounts").fetchone()["n"]
        entries = c.execute("SELECT COUNT(*) n FROM entries").fetchone()["n"]
        d = c.execute("SELECT COALESCE(SUM(amount_minor),0) s FROM entry_lines WHERE direction='debit'").fetchone()["s"]
        cr = c.execute("SELECT COALESCE(SUM(amount_minor),0) s FROM entry_lines WHERE direction='credit'").fetchone()["s"]
    return {"balanced": d == cr, "debit_minor_total": d, "credit_minor_total": cr,
            "accounts": accounts, "entries": entries}
