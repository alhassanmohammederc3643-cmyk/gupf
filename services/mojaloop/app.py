"""Mojaloop adapter: GUPF transfers out over the FSPIOP corridor.

Flow per transfer: party lookup on the hub, quote, hub transfer commit,
then two-leg settlement in the ledger (debtor pays amount + corridor fee
into the hub's source-currency float; the float pays the creditor out of
the target-currency float). ML_HUB_URL empty means the in-process
simulated hub; point it at a real Mojaloop connector to go live.
Fulfilments land on /callbacks either way.
"""
from __future__ import annotations

import json, os, sqlite3, sys, threading, time

_LIBS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "libs"))
if _LIBS not in sys.path:
    sys.path.insert(0, _LIBS)

from typing import Optional
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from gupf_common import db as dbmod
from gupf_common import fraud as fraud_mod
from gupf_common import mojaloop as ml
from gupf_common.models import Party, new_id, now_iso

import httpx
from contextlib import contextmanager

LEDGER_URL = os.environ.get("LEDGER_URL", "http://localhost:8000")
ML_HUB_URL = os.environ.get("ML_HUB_URL", "")   # empty -> in-process simulated hub
ML_DB = os.environ.get("ML_DB", "mojaloop.db")

app = FastAPI(title="GUPF Mojaloop Adapter", version="0.1.0")

SCHEMA = """
CREATE TABLE IF NOT EXISTS transfers(
  id TEXT PRIMARY KEY, idem_key TEXT UNIQUE, debtor TEXT, payee_type TEXT, payee_identifier TEXT,
  payee_dfsp TEXT, payee_account TEXT, amount_minor BIGINT, source_currency TEXT, target_currency TEXT,
  purpose TEXT, quote_id TEXT, hub_transfer_id TEXT, status TEXT, reason TEXT,
  ledger_entry_id TEXT, created_at TEXT, initiated_by TEXT, agent_id TEXT);
CREATE TABLE IF NOT EXISTS callbacks(
  id TEXT PRIMARY KEY, kind TEXT, ref_id TEXT, payload_json TEXT, received_at TEXT);
"""

_INITED: set = set()
_INIT_LOCK = threading.Lock()

@contextmanager
def db():
    c = dbmod.connect(ML_DB)
    c.row_factory = sqlite3.Row
    path = ML_DB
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
    return {"ok": True, "hub": ML_HUB_URL or "in-process simulated hub"}

# ---- clients ----------------------------------------------------------------

_LEDGER_CLIENTS: dict = {}
_HUB_CLIENTS: dict = {}

def _ledger(method: str, path: str, json=None):
    url = LEDGER_URL
    if url not in _LEDGER_CLIENTS:
        if url == "asgi:ledger":
            from fastapi.testclient import TestClient
            from services.ledger.app import app as ledger_app
            _LEDGER_CLIENTS[url] = TestClient(ledger_app, base_url="http://ledger")
        else:
            _LEDGER_CLIENTS[url] = httpx.Client(base_url=url)
    r = _LEDGER_CLIENTS[url].request(method, path, json=json, timeout=10)
    if r.status_code >= 400:
        raise HTTPException(r.status_code, f"ledger: {r.text[:200]}")
    return r.json()

def _hub(method: str, path: str, json=None):
    url = ML_HUB_URL or "asgi:hub"
    if url not in _HUB_CLIENTS:
        if url == "asgi:hub":
            from fastapi.testclient import TestClient
            from services.mojaloop.hub import app as hub_app
            _HUB_CLIENTS[url] = TestClient(hub_app, base_url="http://hub")
        else:
            _HUB_CLIENTS[url] = httpx.Client(base_url=url)
    r = _HUB_CLIENTS[url].request(method, path, json=json, timeout=10)
    if r.status_code >= 400:
        raise HTTPException(r.status_code, f"hub: {r.text[:200]}")
    return r.json()

def _ensure_ledger_account(acct: str, owner: str, currency: str):
    try:
        _ledger("GET", f"/accounts/{acct}")
    except HTTPException:
        _ledger("POST", "/accounts", json={"id": acct, "owner": owner,
                                           "kind": "settlement", "currency": currency})

def _fraud_score(tr: dict) -> dict:
    known = False
    with db() as c:
        known = c.execute("SELECT COUNT(*) n FROM transfers WHERE debtor=? AND payee_identifier=?",
                          (tr["debtor"], tr["payee_identifier"])).fetchone()["n"] > 0
        recent = c.execute("SELECT COUNT(*) n FROM transfers WHERE debtor=? AND created_at>?",
                           (tr["debtor"], time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600)))).fetchone()["n"]
    return fraud_mod.score(tr["amount_minor"], tr["debtor"], tr["payee_identifier"],
                           known, recent)

# ---- corridor endpoints ------------------------------------------------------

@app.get("/participants")
def participants():
    r = _hub("GET", "/dfsp")
    return r

@app.post("/mojaloop/lookup")
def lookup(p: dict):
    ptype = p.get("type", "MSISDN")
    identifier = p.get("id", "")
    try:
        return _hub("GET", f"/parties/{ptype}/{identifier}")
    except HTTPException as e:
        if e.status_code == 404:
            raise HTTPException(404, f"party {identifier} not found on the hub")
        raise

class QuoteIn(BaseModel):
    payee_type: str = "MSISDN"
    payee_id: str
    amount_minor: int
    source_currency: str = "GHS"

@app.post("/mojaloop/quote")
def quote(q: QuoteIn):
    party = _resolve_payee(q.payee_type, q.payee_id)
    rq = ml.build_quote_request(q.amount_minor, q.source_currency, party["currency"],
                                party, "233100000000")
    res = _hub("POST", "/quotes", json={
        "amount_minor": q.amount_minor, "source_currency": q.source_currency,
        "target_currency": party["currency"], "payee_id_type": q.payee_type,
        "payee_identifier": q.payee_id, "purpose": "P2P"})
    return {"quote_id": res["quoteId"], "payee_dfsp": res["payeeFsp"],
            "target_currency": res["conversion"]["targetCurrency"],
            "converted_minor": _minor(res["transferAmount"]),
            "fee_minor": _minor(res["feeAmount"]),
            "rate": res["conversion"]["rate"], "ilp_packet": res["ilpPacket"],
            "condition": res["condition"]}

def _resolve_payee(ptype: str, identifier: str) -> dict:
    try:
        return _hub("GET", f"/parties/{ptype}/{identifier}")
    except HTTPException as e:
        if e.status_code == 404:
            raise HTTPException(400, f"unknown payee {identifier} on the hub")
        raise

def _minor(m: dict) -> int:
    return round(float(m["amount"]) * 100)

class TransferIn(BaseModel):
    debtor: Party
    payee_type: str = "MSISDN"
    payee_id: str
    amount_minor: int
    source_currency: str = "GHS"
    purpose: str = "P2P"
    idem_key: Optional[str] = None
    initiated_by: str = "human"
    agent_id: Optional[str] = None

@app.post("/mojaloop/transfer")
def transfer(t: TransferIn):
    idem = t.idem_key or f"ml_{t.debtor.id}_{t.payee_id}_{t.amount_minor}_{t.source_currency}"
    with db() as c:
        row = c.execute("SELECT * FROM transfers WHERE idem_key=?", (idem,)).fetchone()
    if row is not None:
        return _public(row)
    party = _resolve_payee(t.payee_type, t.payee_id)
    tr_probe = {"debtor": t.debtor.id, "payee_identifier": t.payee_id,
                "amount_minor": t.amount_minor}
    fr = _fraud_score(tr_probe)
    tid = new_id("xml")
    if fr["band"] == "high":
        with db() as c:
            c.execute("INSERT INTO transfers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (tid, idem, t.debtor.id, t.payee_type, t.payee_id, party["dfsp"],
                       party["account"], t.amount_minor, t.source_currency, party["currency"],
                       t.purpose, "", "", "rejected", f"fraud_{fr['band']}", "",
                       now_iso(), t.initiated_by, t.agent_id or ""))
        return {"transfer_id": tid, "status": "rejected", "reason": f"fraud_{fr['band']}", "fraud": fr}
    q = quote(QuoteIn(payee_type=t.payee_type, payee_id=t.payee_id,
                      amount_minor=t.amount_minor, source_currency=t.source_currency))
    packet, condition = q["ilp_packet"], q["condition"]
    rq = ml.build_transfer_request(q["quote_id"], packet, condition,
                                   q["target_currency"], q["converted_minor"], q["payee_dfsp"])
    try:
        res = _hub("POST", "/transfers", json={"quote_id": q["quote_id"],
                                               "amount_minor": t.amount_minor})
    except HTTPException as e:
        with db() as c:
            c.execute("INSERT INTO transfers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (tid, idem, t.debtor.id, t.payee_type, t.payee_id, party["dfsp"],
                       party["account"], t.amount_minor, t.source_currency, party["currency"],
                       t.purpose, q["quote_id"], "", "failed", f"hub_{e.status_code}", "",
                       now_iso(), t.initiated_by, t.agent_id or ""))
        raise HTTPException(502, f"hub transfer failed: {e.detail}")
    if res.get("state") != "COMMITTED":
        raise HTTPException(502, f"hub did not commit: {res}")
    fx_src = f"ml:fx:{t.source_currency}"
    fx_tgt = f"ml:fx:{q['target_currency']}"
    _ensure_ledger_account(fx_src, f"Mojaloop hub float {t.source_currency}", t.source_currency)
    _ensure_ledger_account(fx_tgt, f"Mojaloop hub float {q['target_currency']}", q["target_currency"])
    _ensure_ledger_account(party["account"], f"{party['partyName']} (via Mojaloop)", q["target_currency"])
    leg1 = _ledger("POST", "/entries", json={
        "idem_key": f"ml_out_{tid}",
        "meta": f"mojaloop leg 1 {t.debtor.id} -> hub float {t.source_currency} ({q['quote_id']})",
        "lines": [{"account_id": t.debtor.id, "direction": "debit", "amount_minor": t.amount_minor + q["fee_minor"]},
                  {"account_id": fx_src, "direction": "credit", "amount_minor": t.amount_minor + q["fee_minor"]}]})
    leg2 = _ledger("POST", "/entries", json={
        "idem_key": f"ml_in_{tid}",
        "meta": f"mojaloop leg 2 hub float {q['target_currency']} -> {party['account']} ({res['transferId']})",
        "lines": [{"account_id": fx_tgt, "direction": "debit", "amount_minor": q["converted_minor"]},
                  {"account_id": party["account"], "direction": "credit", "amount_minor": q["converted_minor"]}]})
    with db() as c:
        c.execute("INSERT INTO transfers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (tid, idem, t.debtor.id, t.payee_type, t.payee_id, party["dfsp"],
                   party["account"], t.amount_minor, t.source_currency, q["target_currency"],
                   t.purpose, q["quote_id"], res["transferId"], "settled", "hub_committed",
                   leg1["entry_id"], now_iso(), t.initiated_by, t.agent_id or ""))
        row = c.execute("SELECT * FROM transfers WHERE id=?", (tid,)).fetchone()
    out = _public(row)
    out.update({"fraud": fr, "leg1_entry_id": leg1["entry_id"], "leg2_entry_id": leg2["entry_id"]})
    return out

def _public(row) -> dict:
    return {"transfer_id": row["id"], "status": row["status"], "reason": row["reason"],
            "payee_dfsp": row["payee_dfsp"], "payee_account": row["payee_account"],
            "amount_minor": row["amount_minor"], "source_currency": row["source_currency"],
            "target_currency": row["target_currency"], "quote_id": row["quote_id"],
            "hub_transfer_id": row["hub_transfer_id"], "ledger_entry_id": row["ledger_entry_id"]}

@app.get("/transfers/{transfer_id}")
def get_transfer(transfer_id: str):
    with db() as c:
        row = c.execute("SELECT * FROM transfers WHERE id=?", (transfer_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "transfer not found")
    out = _public(row)
    with db() as c:
        cbs = c.execute("SELECT id, kind, ref_id, received_at FROM callbacks WHERE ref_id=? ORDER BY received_at",
                        (row["hub_transfer_id"],)).fetchall()
    out["callbacks"] = [dict(x) for x in cbs]
    return out

# ---- hub callbacks (FSPIOP-style fulfilments) --------------------------------

@app.put("/callbacks/quotes/{quote_id}/fulfil")
def quote_fulfil(quote_id: str, payload: dict = None):
    return _record("quote", quote_id, payload or {})

@app.put("/callbacks/transfers/{transfer_id}/fulfil")
def transfer_fulfil(transfer_id: str, payload: dict = None):
    return _record("transfer", transfer_id, payload or {}, new_status="settled")

@app.put("/callbacks/transfers/{transfer_id}/abort")
def transfer_abort(transfer_id: str, payload: dict = None):
    return _record("transfer_abort", transfer_id, payload or {}, new_status="aborted")

def _record(kind: str, ref_id: str, payload: dict, new_status: Optional[str] = None):
    with db() as c:
        c.execute("INSERT INTO callbacks VALUES (?,?,?,?,?)",
                  (new_id("cb"), kind, ref_id, json.dumps(payload), now_iso()))
        if new_status:
            c.execute("UPDATE transfers SET status=? WHERE hub_transfer_id=? AND status IN ('pending','failed')",
                      (new_status, ref_id))
    return {"ok": True, "kind": kind, "ref_id": ref_id}
