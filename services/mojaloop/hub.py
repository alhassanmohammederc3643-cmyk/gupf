"""Simulated Mojaloop hub: parties, quotes, transfers in FSPIOP style.

Small on purpose: it holds the DFSP directory, prices FX off the shared
PAPSS demo table, and commits transfers against quotes. A real deployment
replaces this app with a Mojaloop switch; the adapter's contract is the
same either way.
"""
from __future__ import annotations

import os, sqlite3, sys, threading, uuid

_LIBS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "libs"))
if _LIBS not in sys.path:
    sys.path.insert(0, _LIBS)

from typing import Optional
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from gupf_common import db as dbmod
from gupf_common import mojaloop as ml
from gupf_common.models import now_iso

HUB_DB = os.environ.get("HUB_DB", "hub.db")

app = FastAPI(title="GUPF Mojaloop Hub (simulated)", version="0.1.0")

SCHEMA = """
CREATE TABLE IF NOT EXISTS quotes(
  quote_id TEXT PRIMARY KEY, payee_identifier TEXT, payee_dfsp TEXT, payer_identifier TEXT,
  amount_minor BIGINT, source_currency TEXT, target_currency TEXT,
  converted_minor BIGINT, fee_minor BIGINT, ilp_packet TEXT, condition TEXT,
  purpose TEXT, status TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS transfers(
  transfer_id TEXT PRIMARY KEY, quote_id TEXT UNIQUE, payee_dfsp TEXT,
  amount_minor BIGINT, currency TEXT, state TEXT, error_code TEXT,
  created_at TEXT, completed_at TEXT);
"""

_INITED: set = set()
_INIT_LOCK = threading.Lock()


from contextlib import contextmanager

@contextmanager
def db():
    path = os.environ.get("HUB_DB", HUB_DB)
    c = dbmod.connect(path)
    c.row_factory = sqlite3.Row
    if dbmod.is_postgres(path):
        c.execute("SET statement_timeout = 10000")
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

@app.get("/health")
def health():
    return {"ok": True, "hub": ml.HUB_NAME}

@app.get("/dfsp")
def list_dfsp():
    return [{"dfsp": k, **{f: v[f] for f in ("name", "type", "currency", "country")}}
            for k, v in ml.DFSPS.items()]

@app.get("/parties/{ptype}/{identifier}")
def party(ptype: str, identifier: str):
    if ptype != "MSISDN":
        raise HTTPException(404, "party sub type unsupported in the simulated hub")
    try:
        return ml.lookup_dfsp(identifier)
    except ml.UnknownParty:
        raise HTTPException(404, f"party {identifier} not found")

class QuoteIn(BaseModel):
    amount_minor: int
    source_currency: str = "GHS"
    target_currency: Optional[str] = None   # defaults to the payee DFSP's currency
    payee_id_type: str = "MSISDN"
    payee_identifier: str
    payer_identifier: str = "233100000000"  # GUPF fabric payer on the hub
    purpose: str = "P2P"

@app.post("/quotes", status_code=201)
def create_quote(q: QuoteIn):
    try:
        payee = ml.lookup_dfsp(q.payee_identifier)
    except ml.UnknownParty:
        raise HTTPException(404, f"party {q.payee_identifier} not found")
    target = q.target_currency or payee["currency"]
    try:
        fx = ml.hub_quote(q.amount_minor, q.source_currency, target)
    except papss.UnknownCorridor as e:
        raise HTTPException(400, f"unknown corridor {e}")
    packet, condition = ml.build_ilp_packet(fx["converted_minor"], target, payee["dfsp"], payee["account"], q.purpose)
    quote_id = f"qt_{uuid.uuid4().hex[:12]}"
    with db() as c:
        c.execute("INSERT INTO quotes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (quote_id, q.payee_identifier, payee["dfsp"], q.payer_identifier,
                   q.amount_minor, q.source_currency, target, fx["converted_minor"],
                   fx["fee_minor"], packet, condition, q.purpose, "RESERVED", now_iso()))
    return {"quoteId": quote_id, "amountType": "SEND",
            "transferAmount": ml.money(fx["converted_minor"], target),
            "sourceAmount": ml.money(q.amount_minor, q.source_currency),
            "feeAmount": ml.money(fx["fee_minor"], q.source_currency),
            "conversion": {"rate": fx["rate"],
                           "sourceCurrency": q.source_currency, "targetCurrency": target},
            "ilpPacket": packet, "condition": condition,
            "payeeFsp": payee["dfsp"], "payeeAccount": payee["account"],
            "state": "RESERVED"}

class TransferIn(BaseModel):
    quote_id: str
    amount_minor: int

@app.post("/transfers", status_code=201)
def create_transfer(t: TransferIn):
    with db() as c:
        row = c.execute("SELECT * FROM quotes WHERE quote_id=?", (t.quote_id,)).fetchone()
        if row is None:
            raise HTTPException(404, f"quote {t.quote_id} not found")
        if row["status"] != "RESERVED":
            raise HTTPException(409, f"quote {t.quote_id} is {row['status']}")
        if t.amount_minor != row["amount_minor"]:
            raise HTTPException(400, "transfer amount does not match the quote")
        transfer_id = f"tr_{uuid.uuid4().hex[:12]}"
        c.execute("UPDATE quotes SET status='SETTLED' WHERE quote_id=?", (t.quote_id,))
        c.execute("INSERT INTO transfers VALUES (?,?,?,?,?,?,?,?,?)",
                  (transfer_id, t.quote_id, row["payee_dfsp"], row["converted_minor"],
                   row["target_currency"], "COMMITTED", "", now_iso(), now_iso()))
    return {"transferId": transfer_id, "quoteId": t.quote_id,
            "payeeFsp": row["payee_dfsp"], "state": "COMMITTED",
            "fulfilment": "demo", "completedTimestamp": now_iso()}

@app.get("/transfers/{transfer_id}")
def get_transfer(transfer_id: str):
    with db() as c:
        row = c.execute("SELECT * FROM transfers WHERE transfer_id=?", (transfer_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "transfer not found")
    return dict(row)
