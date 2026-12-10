"""Mojaloop adapter: GUPF transfers out over the FSPIOP corridor.

Two hub modes, chosen by ML_HUB_URL:

- empty or "asgi:hub": the in-process simulated hub, synchronous flow.
  /mojaloop/transfer runs lookup, quote, hub transfer and settlement in one
  call and answers settled.
- an http(s) URL: a real Mojaloop connector. The flow is the real FSPIOP
  shape: FSPIOP-Source/Destination headers, interoperability content types,
  every request answered 202 Accepted, the actual result arriving as a PUT
  callback. /mojaloop/transfer then answers pending and drives itself
  through the callback chain: party lookup callback starts the quote, the
  quote fulfilment starts the hub transfer, the transfer fulfilment settles
  the two ledger legs.

Either way, every committed payment settles in two ledger legs through the
ml:fx:{currency} hub floats, with the same idempotency and fraud gates as
the PAPSS corridor.
"""
from __future__ import annotations

import json, os, sqlite3, sys, threading, time, uuid

_LIBS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "libs"))
if _LIBS not in sys.path:
    sys.path.insert(0, _LIBS)

from typing import Optional
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

from gupf_common import db as dbmod
from gupf_common import fraud as fraud_mod
from gupf_common import mojaloop as ml
from gupf_common import fspiop
from gupf_common.models import Party, now_iso

import httpx
from contextlib import contextmanager

LEDGER_URL = os.environ.get("LEDGER_URL", "http://localhost:8000")
ML_HUB_URL = os.environ.get("ML_HUB_URL", "")   # empty -> in-process simulated hub
ML_DB = os.environ.get("ML_DB", "mojaloop.db")
PAYER_MSISDN = os.environ.get("ML_PAYER_MSISDN", "233100000000")

app = FastAPI(title="GUPF Mojaloop Adapter", version="0.2.0")

def _real_hub() -> bool:
    # read per call: tests (and reconfigurations) set the env, not the global
    url = os.environ.get("ML_HUB_URL", "")
    return bool(url) and not url.startswith("asgi:")

SCHEMA = """
CREATE TABLE IF NOT EXISTS transfers(
  id TEXT PRIMARY KEY, idem_key TEXT UNIQUE, debtor TEXT, payee_type TEXT, payee_identifier TEXT,
  payee_dfsp TEXT, payee_account TEXT, amount_minor BIGINT, source_currency TEXT, target_currency TEXT,
  purpose TEXT, quote_id TEXT, hub_transfer_id TEXT, status TEXT, reason TEXT,
  ledger_entry_id TEXT, created_at TEXT, initiated_by TEXT, agent_id TEXT,
  state TEXT, payee_name TEXT, converted_minor BIGINT, fee_minor BIGINT,
  rate REAL, ilp_packet TEXT, condition TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS callbacks(
  id TEXT PRIMARY KEY, kind TEXT, ref_id TEXT, payload_json TEXT, received_at TEXT);
CREATE TABLE IF NOT EXISTS parties_cache(
  party_type TEXT, party_id TEXT, dfsp TEXT, name TEXT, currency TEXT, account TEXT,
  updated_at TEXT, PRIMARY KEY(party_type, party_id));
CREATE TABLE IF NOT EXISTS quotes_cache(
  quote_id TEXT PRIMARY KEY, payee_identifier TEXT, payee_dfsp TEXT, amount_minor BIGINT,
  source_currency TEXT, target_currency TEXT, converted_minor BIGINT, fee_minor BIGINT,
  rate REAL, ilp_packet TEXT, condition TEXT, status TEXT, created_at TEXT, updated_at TEXT);
"""

_INITED: set = set()
_INIT_LOCK = threading.Lock()

@contextmanager
def db():
    path = os.environ.get("ML_DB", ML_DB)
    c = dbmod.connect(path)
    c.row_factory = sqlite3.Row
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
    return {"ok": True, "hub": ML_HUB_URL or "in-process simulated hub",
            "mode": "fspiop" if _real_hub() else "local"}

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
    url = os.environ.get("ML_HUB_URL", ML_HUB_URL) or "asgi:hub"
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

def _hub_fspiop_client() -> httpx.Client:
    return httpx.Client(base_url=os.environ.get("ML_HUB_URL", ML_HUB_URL))

_FSPIOP_CLIENT: dict = {}

def _fspiop(service: str, method: str, path: str, body: Optional[dict] = None,
            destination: str = "") -> int:
    """One FSPIOP request to a real hub. Returns the HTTP status; a real
    hub answers 202 and the result comes back as a callback."""
    if "c" not in _FSPIOP_CLIENT:
        _FSPIOP_CLIENT["c"] = _hub_fspiop_client()
    r = _FSPIOP_CLIENT["c"].request(method, path, json=body,
                                    headers=fspiop.headers(service, ml.PAYER_DFSP, destination, method),
                                    timeout=10)
    return r.status_code

def _ensure_ledger_account(acct: str, owner: str, currency: str):
    try:
        _ledger("GET", f"/accounts/{acct}")
    except HTTPException:
        _ledger("POST", "/accounts", json={"id": acct, "owner": owner,
                                           "kind": "settlement", "currency": currency})

def _creditor_account(dfsp: str, name: str) -> str:
    """The GUPF ledger account a DFSP's payees are credited in. Known DFSPs
    map to their registry account; a real hub's own DFSPs get one minted."""
    if dfsp in ml.DFSPS:
        return ml.DFSPS[dfsp]["account"]
    return f"dfsp:{dfsp.lower()}:main"

def _fraud_score(tr: dict) -> dict:
    with db() as c:
        known = c.execute("SELECT COUNT(*) n FROM transfers WHERE debtor=? AND payee_identifier=?",
                          (tr["debtor"], tr["payee_identifier"])).fetchone()["n"] > 0
        recent = c.execute("SELECT COUNT(*) n FROM transfers WHERE debtor=? AND created_at>?",
                           (tr["debtor"], time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600)))).fetchone()["n"]
    return fraud_mod.score(tr["amount_minor"], tr["debtor"], tr["payee_identifier"],
                           known, recent)

def _fee_for(amount_minor: int, source_ccy: str, target_ccy: str) -> int:
    # Demo pricing: the shared PAPSS corridor spread. A real hub's quote
    # fulfilment carries the true conversion terms.
    return 0 if source_ccy == target_ccy else round(amount_minor * 50 / 10_000)

# ---- corridor endpoints ------------------------------------------------------

@app.get("/participants")
def participants():
    if _real_hub():
        raise HTTPException(501, "participant directory is hub-side on a real deployment")
    return _hub("GET", "/dfsp")

@app.post("/mojaloop/lookup")
def lookup(p: dict):
    ptype = p.get("type", "MSISDN")
    identifier = p.get("id", "")
    with db() as c:
        row = c.execute("SELECT * FROM parties_cache WHERE party_type=? AND party_id=?",
                        (ptype, identifier)).fetchone()
    if row is not None:
        return {"partyIdType": ptype, "partyIdentifier": identifier, "partyName": row["name"],
                "dfsp": row["dfsp"], "currency": row["currency"], "account": row["account"]}
    if _real_hub():
        status = _fspiop("parties", "GET", f"/parties/{ptype}/{identifier}")
        if status >= 400:
            raise HTTPException(502, f"hub party lookup answered {status}")
        return {"status": "pending", "note": "party arrives on the /callbacks/parties callback"}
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
    payee = _payee_for(q.payee_type, q.payee_id)
    if _real_hub():
        req = ml.build_quote_request(q.amount_minor, q.source_currency, payee["currency"],
                                     payee, PAYER_MSISDN)
        status = _fspiop("quotes", "POST", "/quotes", req, destination=payee["dfsp"])
        if status >= 400:
            raise HTTPException(502, f"hub quote request answered {status}")
        return {"quote_id": req["quoteId"], "status": "pending",
                "payee_dfsp": payee["dfsp"],
                "target_currency": payee["currency"],
                "note": "quote terms arrive on the /callbacks/quotes callback"}
    rq = ml.build_quote_request(q.amount_minor, q.source_currency, payee["currency"],
                                payee, PAYER_MSISDN)
    res = _hub("POST", "/quotes", json={
        "amount_minor": q.amount_minor, "source_currency": q.source_currency,
        "target_currency": payee["currency"], "payee_id_type": q.payee_type,
        "payee_identifier": q.payee_id, "purpose": "P2P"})
    out = {"quote_id": res["quoteId"], "payee_dfsp": res["payeeFsp"],
           "target_currency": res["conversion"]["targetCurrency"],
           "converted_minor": _minor(res["transferAmount"]),
           "fee_minor": _minor(res["feeAmount"]),
           "rate": res["conversion"]["rate"], "ilp_packet": res["ilpPacket"],
           "condition": res["condition"]}
    with db() as c:
        c.execute("INSERT INTO quotes_cache VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                  "ON CONFLICT(quote_id) DO UPDATE SET status=excluded.status, updated_at=excluded.updated_at",
                  (out["quote_id"], q.payee_id, out["payee_dfsp"], q.amount_minor,
                   q.source_currency, out["target_currency"], out["converted_minor"],
                   out["fee_minor"], out["rate"], out["ilp_packet"], out["condition"],
                   "fulfilled", now_iso(), now_iso()))
    return out

def _minor(m: dict) -> int:
    return fspiop.read_minor(m["amount"])

def _payee_for(ptype: str, identifier: str) -> dict:
    """Payee details, local hub or cache. In real mode a transfer starts
    from the cache; a cold payee means the caller looks it up first."""
    with db() as c:
        row = c.execute("SELECT * FROM parties_cache WHERE party_type=? AND party_id=?",
                        (ptype, identifier)).fetchone()
    if row is not None:
        return {"partyIdType": ptype, "partyIdentifier": identifier, "partyName": row["name"],
                "dfsp": row["dfsp"], "currency": row["currency"], "account": row["account"]}
    if _real_hub():
        raise HTTPException(400, f"payee {identifier} not resolved yet: call /mojaloop/lookup and wait for the party callback")
    try:
        return _hub("GET", f"/parties/{ptype}/{identifier}")
    except HTTPException as e:
        if e.status_code == 404:
            raise HTTPException(400, f"unknown payee {identifier} on the hub")
        raise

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

COLS = ("id, idem_key, debtor, payee_type, payee_identifier, payee_dfsp, payee_account, "
        "amount_minor, source_currency, target_currency, purpose, quote_id, hub_transfer_id, "
        "status, reason, ledger_entry_id, created_at, initiated_by, agent_id, "
        "state, payee_name, converted_minor, fee_minor, rate, ilp_packet, condition, updated_at")

@app.post("/mojaloop/transfer")
def transfer(t: TransferIn):
    idem = t.idem_key or f"ml_{t.debtor.id}_{t.payee_id}_{t.amount_minor}_{t.source_currency}"
    with db() as c:
        row = c.execute("SELECT * FROM transfers WHERE idem_key=?", (idem,)).fetchone()
    if row is not None:
        return _public(row)
    tid = new_transfer_id()
    if _real_hub():
        return _transfer_real(t, tid, idem)
    return _transfer_local(t, tid, idem)

def new_transfer_id() -> str:
    return f"xml_{uuid.uuid4().hex[:12]}"

def _insert_transfer(values: dict):
    cols = list(values.keys())
    sql = f"INSERT INTO transfers ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})"
    with db() as c:
        c.execute(sql, [values[k] for k in cols])

def _update_transfer(tid: str, values: dict):
    sets = ", ".join(f"{k}=?" for k in values)
    with db() as c:
        c.execute(f"UPDATE transfers SET {sets} WHERE id=?", [*values.values(), tid])

def _transfer_local(t: TransferIn, tid: str, idem: str) -> dict:
    party = _payee_for(t.payee_type, t.payee_id)
    fr = _fraud_score({"debtor": t.debtor.id, "payee_identifier": t.payee_id,
                       "amount_minor": t.amount_minor})
    if fr["band"] == "high":
        _insert_transfer(_base_row(tid, idem, t, party) | {"status": "rejected",
                          "reason": f"fraud_{fr['band']}", "state": "rejected"})
        return {"transfer_id": tid, "status": "rejected", "reason": f"fraud_{fr['band']}", "fraud": fr}
    q = quote(QuoteIn(payee_type=t.payee_type, payee_id=t.payee_id,
                      amount_minor=t.amount_minor, source_currency=t.source_currency))
    rq = ml.build_transfer_request(q["quote_id"], q["ilp_packet"], q["condition"],
                                   q["target_currency"], q["converted_minor"], q["payee_dfsp"])
    try:
        res = _hub("POST", "/transfers", json={"quote_id": q["quote_id"],
                                               "amount_minor": t.amount_minor})
    except HTTPException as e:
        _insert_transfer(_base_row(tid, idem, t, party) | {
            "status": "failed", "reason": f"hub_{e.status_code}", "state": "failed",
            "quote_id": q["quote_id"]})
        raise HTTPException(502, f"hub transfer failed: {e.detail}")
    if res.get("state") != "COMMITTED":
        raise HTTPException(502, f"hub did not commit: {res}")
    leg1, leg2 = _settle(tid, t.debtor.id, party["account"], t.amount_minor, q["fee_minor"],
                         t.source_currency, q["target_currency"], q["converted_minor"],
                         q["quote_id"], res["transferId"])
    _insert_transfer(_base_row(tid, idem, t, party) | {
        "status": "settled", "reason": "hub_committed", "state": "settled",
        "quote_id": q["quote_id"], "hub_transfer_id": res["transferId"],
        "ledger_entry_id": leg1["entry_id"], "converted_minor": q["converted_minor"],
        "fee_minor": q["fee_minor"], "rate": q["rate"],
        "ilp_packet": q["ilp_packet"], "condition": q["condition"]})
    with db() as c:
        row = c.execute("SELECT * FROM transfers WHERE id=?", (tid,)).fetchone()
    out = _public(row)
    out.update({"fraud": fr, "leg1_entry_id": leg1["entry_id"], "leg2_entry_id": leg2["entry_id"]})
    return out

def _base_row(tid: str, idem: str, t: TransferIn, party: dict) -> dict:
    return {"id": tid, "idem_key": idem, "debtor": t.debtor.id, "payee_type": t.payee_type,
            "payee_identifier": t.payee_id, "payee_dfsp": party["dfsp"],
            "payee_account": _creditor_account(party["dfsp"], party.get("partyName", "")),
            "amount_minor": t.amount_minor, "source_currency": t.source_currency,
            "target_currency": party["currency"], "purpose": t.purpose,
            "created_at": now_iso(), "initiated_by": t.initiated_by,
            "agent_id": t.agent_id or "", "payee_name": party.get("partyName", "")}

def _settle(tid: str, debtor_id: str, creditor_acct: str, amount_minor: int, fee_minor: int,
            src_ccy: str, dst_ccy: str, converted_minor: int,
            quote_id: str, hub_transfer_id: str):
    fx_src = f"ml:fx:{src_ccy}"
    fx_tgt = f"ml:fx:{dst_ccy}"
    _ensure_ledger_account(fx_src, f"Mojaloop hub float {src_ccy}", src_ccy)
    _ensure_ledger_account(fx_tgt, f"Mojaloop hub float {dst_ccy}", dst_ccy)
    _ensure_ledger_account(creditor_acct, f"{creditor_acct} (via Mojaloop)", dst_ccy)
    leg1 = _ledger("POST", "/entries", json={
        "idem_key": f"ml_out_{tid}",
        "meta": f"mojaloop leg 1 {debtor_id} -> hub float {src_ccy} ({quote_id})",
        "lines": [{"account_id": debtor_id, "direction": "debit", "amount_minor": amount_minor + fee_minor},
                  {"account_id": fx_src, "direction": "credit", "amount_minor": amount_minor + fee_minor}]})
    leg2 = _ledger("POST", "/entries", json={
        "idem_key": f"ml_in_{tid}",
        "meta": f"mojaloop leg 2 hub float {dst_ccy} -> {creditor_acct} ({hub_transfer_id})",
        "lines": [{"account_id": fx_tgt, "direction": "debit", "amount_minor": converted_minor},
                  {"account_id": creditor_acct, "direction": "credit", "amount_minor": converted_minor}]})
    return leg1, leg2

# ---- real-hub async flow -----------------------------------------------------

def _transfer_real(t: TransferIn, tid: str, idem: str) -> dict:
    fr = _fraud_score({"debtor": t.debtor.id, "payee_identifier": t.payee_id,
                       "amount_minor": t.amount_minor})
    with db() as c:
        cached = c.execute("SELECT * FROM parties_cache WHERE party_type=? AND party_id=?",
                           (t.payee_type, t.payee_id)).fetchone()
    if fr["band"] == "high":
        party = {"dfsp": cached["dfsp"] if cached else "", "currency": "",
                 "partyName": cached["name"] if cached else ""}
        _insert_transfer(_base_row(tid, idem, t, party) | {"status": "rejected",
                          "reason": f"fraud_{fr['band']}", "state": "rejected"})
        return {"transfer_id": tid, "status": "rejected", "reason": f"fraud_{fr['band']}", "fraud": fr}
    if cached is None:
        _insert_transfer(_base_row(tid, idem, t, {"dfsp": "", "currency": "", "partyName": ""}) | {
            "status": "pending", "state": "pending_party"})
        _fspiop("parties", "GET", f"/parties/{t.payee_type}/{t.payee_id}")
        with db() as c:
            row = c.execute("SELECT * FROM transfers WHERE id=?", (tid,)).fetchone()
        return _public(row) | {"note": "payee lookup sent; the party callback continues the flow"}
    return _kick_quote(tid, t)

def _kick_quote(tid: str, t: TransferIn) -> dict:
    payee = _payee_for(t.payee_type, t.payee_id)
    req = ml.build_quote_request(t.amount_minor, t.source_currency, payee["currency"],
                                 payee, PAYER_MSISDN, t.purpose)
    _update_transfer(tid, {"state": "pending_quote", "quote_id": req["quoteId"],
                           "target_currency": payee["currency"],
                           "payee_dfsp": payee["dfsp"],
                           "payee_account": _creditor_account(payee["dfsp"], payee.get("partyName", "")),
                           "updated_at": now_iso()})
    status = _fspiop("quotes", "POST", "/quotes", req, destination=payee["dfsp"])
    if status >= 400:
        _update_transfer(tid, {"status": "failed", "state": "failed",
                               "reason": f"hub_quote_{status}", "updated_at": now_iso()})
    with db() as c:
        row = c.execute("SELECT * FROM transfers WHERE id=?", (tid,)).fetchone()
    return _public(row) | {"note": "quote request sent; the quote callback continues the flow"}

@app.put("/callbacks/parties/{ptype}/{pid}")
async def party_callback(ptype: str, pid: str, request: Request):
    payload = await request.json()
    party = payload.get("party", payload)
    dfsp = party.get("dfsp") or party.get("fspId") or (party.get("partyIdInfo", {}) or {}).get("fspId", "")
    name = party.get("partyName") or party.get("name", "")
    currency = party.get("currency") or (party.get("partyIdInfo", {}) or {}).get("currency", "")
    if not dfsp:
        return _record("party_error", pid, payload)
    with db() as c:
        c.execute("INSERT INTO parties_cache VALUES (?,?,?,?,?,?,?) "
                  "ON CONFLICT(party_type, party_id) DO UPDATE SET dfsp=excluded.dfsp, name=excluded.name, "
                  "currency=excluded.currency, account=excluded.account, updated_at=excluded.updated_at",
                  (ptype, pid, dfsp, name, currency,
                   ml.DFSPS[dfsp]["account"] if dfsp in ml.DFSPS else f"dfsp:{dfsp.lower()}:main",
                   now_iso()))
        c.execute("INSERT INTO callbacks VALUES (?,?,?,?,?)",
                  (f"cb_{uuid.uuid4().hex[:12]}", "party", pid, json.dumps(payload), now_iso()))
        waiting = c.execute("SELECT id FROM transfers WHERE payee_type=? AND payee_identifier=? "
                            "AND state='pending_party' ORDER BY created_at", (ptype, pid)).fetchall()
    for w in waiting:
        with db() as c:
            row = c.execute("SELECT * FROM transfers WHERE id=?", (w["id"],)).fetchone()
        t = TransferIn(debtor=Party(scheme="wallet", id=row["debtor"]),
                       payee_type=ptype, payee_id=pid, amount_minor=row["amount_minor"],
                       source_currency=row["source_currency"], purpose=row["purpose"],
                       idem_key=row["idem_key"], initiated_by=row["initiated_by"],
                       agent_id=row["agent_id"])
        if row["status"] != "pending":
            continue
        _kick_quote(w["id"], t)
    return {"ok": True, "kind": "party", "ref_id": pid}

@app.put("/callbacks/quotes/{quote_id}/fulfil")
async def quote_fulfil(quote_id: str, request: Request):
    payload = await request.json()
    if not _real_hub():
        return _record("quote", quote_id, payload)
    ta = payload.get("transferAmount", {})
    dst_ccy = ta.get("currency", "")
    converted = fspiop.read_minor(ta.get("amount", "0"))
    payee_dfsp = payload.get("payeeFsp", "")
    with db() as c:
        row = c.execute("SELECT * FROM transfers WHERE quote_id=?", (quote_id,)).fetchone()
    if row is None:
        return _record("quote", quote_id, payload)
    fee = _fee_for(row["amount_minor"], row["source_currency"], dst_ccy)
    _update_transfer(row["id"], {"state": "pending_transfer", "converted_minor": converted,
                                 "fee_minor": fee, "target_currency": dst_ccy,
                                 "payee_dfsp": payee_dfsp,
                                 "payee_account": _creditor_account(payee_dfsp, row["payee_name"]),
                                 "ilp_packet": payload.get("ilpPacket", ""),
                                 "condition": payload.get("condition", ""),
                                 "updated_at": now_iso()})
    body = {"transferId": f"tr_{uuid.uuid4().hex[:12]}", "quoteId": quote_id,
            "payeeFsp": payee_dfsp, "payerFsp": ml.PAYER_DFSP,
            "amount": ta, "ilpPacket": payload.get("ilpPacket", ""),
            "condition": payload.get("condition", ""),
            "expiration": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 60))}
    _update_transfer(row["id"], {"hub_transfer_id": body["transferId"], "updated_at": now_iso()})
    status = _fspiop("transfers", "POST", "/transfers", body, destination=payee_dfsp)
    if status >= 400:
        _update_transfer(row["id"], {"status": "failed", "state": "failed",
                                     "reason": f"hub_transfer_{status}", "updated_at": now_iso()})
    return {"ok": True, "kind": "quote", "ref_id": quote_id}

@app.put("/callbacks/quotes/{quote_id}/error")
async def quote_error(quote_id: str, request: Request):
    payload = await request.json()
    if not _real_hub():
        return _record("quote_error", quote_id, payload)
    with db() as c:
        row = c.execute("SELECT * FROM transfers WHERE quote_id=?", (quote_id,)).fetchone()
    if row is not None:
        reason = (payload.get("errorInformation", {}) or {}).get("errorCode", "") or "quote_error"
        _update_transfer(row["id"], {"status": "failed", "state": "failed",
                                     "reason": reason, "updated_at": now_iso()})
    return {"ok": True, "kind": "quote_error", "ref_id": quote_id}

@app.put("/callbacks/transfers/{transfer_id}/fulfil")
async def transfer_fulfil(transfer_id: str, request: Request):
    payload = await request.json()
    if not _real_hub():
        return _record("transfer", transfer_id, payload, new_status="settled")
    with db() as c:
        row = c.execute("SELECT * FROM transfers WHERE hub_transfer_id=?", (transfer_id,)).fetchone()
    if row is None:
        return _record("transfer", transfer_id, payload)
    leg1, leg2 = _settle(row["id"], row["debtor"], row["payee_account"], row["amount_minor"],
                         row["fee_minor"] or 0, row["source_currency"], row["target_currency"],
                         row["converted_minor"] or 0, row["quote_id"] or "", transfer_id)
    _update_transfer(row["id"], {"status": "settled", "state": "settled", "reason": "hub_committed",
                                 "ledger_entry_id": leg1["entry_id"], "updated_at": now_iso()})
    return {"ok": True, "kind": "transfer", "ref_id": transfer_id,
            "leg1_entry_id": leg1["entry_id"], "leg2_entry_id": leg2["entry_id"]}

@app.put("/callbacks/transfers/{transfer_id}/abort")
async def transfer_abort(transfer_id: str, request: Request):
    payload = await request.json()
    if not _real_hub():
        return _record("transfer_abort", transfer_id, payload, new_status="aborted")
    with db() as c:
        row = c.execute("SELECT * FROM transfers WHERE hub_transfer_id=?", (transfer_id,)).fetchone()
    if row is not None:
        reason = (payload.get("errorInformation", {}) or {}).get("errorCode", "") or "hub_abort"
        _update_transfer(row["id"], {"status": "failed", "state": "failed",
                                     "reason": reason, "updated_at": now_iso()})
    return {"ok": True, "kind": "transfer_abort", "ref_id": transfer_id}

def _record(kind: str, ref_id: str, payload: dict, new_status: Optional[str] = None):
    with db() as c:
        c.execute("INSERT INTO callbacks VALUES (?,?,?,?,?)",
                  (f"cb_{uuid.uuid4().hex[:12]}", kind, ref_id, json.dumps(payload), now_iso()))
        if new_status:
            c.execute("UPDATE transfers SET status=?, updated_at=? WHERE hub_transfer_id=? AND status IN ('pending','failed')",
                      (new_status, now_iso(), ref_id))
    return {"ok": True, "kind": kind, "ref_id": ref_id}

def _public(row) -> dict:
    return {"transfer_id": row["id"], "status": row["status"], "reason": row["reason"],
            "state": row["state"], "payee_dfsp": row["payee_dfsp"],
            "payee_account": row["payee_account"],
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
        cbs = c.execute("SELECT id, kind, ref_id, received_at FROM callbacks WHERE ref_id IN (?,?) ORDER BY received_at",
                        (row["hub_transfer_id"], row["quote_id"])).fetchall()
    out["callbacks"] = [dict(x) for x in cbs]
    return out
