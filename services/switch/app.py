"""Core switch: routing across rails, ISO 20022 message handling, request-to-pay,
agent-policy and fraud gates, settlement via the ledger. Rails are simulated adapters."""
from __future__ import annotations
import os, sqlite3, time, threading
from typing import Optional
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from gupf_common import iso20022
from gupf_common.models import (Party, RTP, RTPRequest, TransferRequest, TransferResult, new_id, now_iso)
from gupf_common import fraud as fraud_mod
from gupf_common import policy as policy_mod
from gupf_common import policy_store as _ps

import httpx
from contextlib import contextmanager
LEDGER_URL = os.environ.get("LEDGER_URL", "http://localhost:8000")
POLICY_URL = os.environ.get("POLICY_URL", "")   # empty -> in-process policy module
FRAUD_URL = os.environ.get("FRAUD_URL", "")
SWITCH_DB = os.environ.get("SWITCH_DB", "switch.db")

app = FastAPI(title="GUPF Switch", version="0.1.0")

SCHEMA = """
CREATE TABLE IF NOT EXISTS transfers(
  id TEXT PRIMARY KEY, idem_key TEXT UNIQUE, debtor TEXT, creditor TEXT,
  amount_minor INTEGER, currency TEXT, rail TEXT, status TEXT, reason TEXT,
  pacs008_msg_id TEXT, ledger_entry_id TEXT, created_at TEXT, initiated_by TEXT, agent_id TEXT);
CREATE TABLE IF NOT EXISTS participants(
  id TEXT PRIMARY KEY, name TEXT, scheme TEXT, rail TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS rtp(
  id TEXT PRIMARY KEY, payee TEXT, amount_minor INTEGER, currency TEXT, reference TEXT,
  status TEXT, created_at TEXT);
"""

SEED_PARTICIPANTS = [
    ("bank:gcb:main", "GCB Bank treasury", "bank", "gip"),
    ("bank:adb:main", "ADB Bank treasury", "bank", "gip"),
    ("bank:stanbic:main", "Stanbic treasury", "bank", "gip"),
    ("wallet:mtn:main", "MTN MoMo float", "wallet", "mmi"),
    ("wallet:telecel:main", "Telecel Cash float", "wallet", "mmi"),
    ("wallet:at:main", "AT Money float", "wallet", "mmi"),
    ("ecedi:central:main", "e-Cedi central float", "ecedi", "ecedi"),
]

_INITED: set = set()
_INIT_LOCK = threading.Lock()

@contextmanager
def db():
    c = sqlite3.connect(os.environ.get("SWITCH_DB", "switch.db"), timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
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

def init():
    with db() as c:
        for pid, name, scheme, rail in SEED_PARTICIPANTS:
            c.execute("INSERT OR IGNORE INTO participants VALUES (?,?,?,?,1)", (pid, name, scheme, rail))

init()

class TransferIn(BaseModel):
    debtor: Party
    creditor: Party
    amount_minor: int
    currency: str = "GHS"
    rail: Optional[str] = None
    purpose: str = ""
    end_to_end_id: str = ""
    idem_key: Optional[str] = None
    initiated_by: str = "human"
    agent_id: Optional[str] = None

class ApprovalIn(BaseModel):
    approved: bool
    approver: str = "human"

# ---- helpers -------------------------------------------------------------

def _rail_for(d: Party, c: Party, asked: Optional[str]) -> str:
    if asked:
        return asked
    if d.scheme == "ecedi" or c.scheme == "ecedi":
        return "ecedi"
    if d.scheme == "wallet" and c.scheme == "wallet":
        return "mmi"
    return "gip"

_LEDGER_CLIENTS: dict = {}

def _ledger(method: str, path: str, json=None):
    url = os.environ.get("LEDGER_URL", "http://localhost:8000")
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

def _recent_transfers_1h(debtor_id: str) -> int:
    since = time.strftime("%Y-%m-%dT%H:00:00Z", time.gmtime(time.time() - 3600))
    with db() as c:
        return c.execute("SELECT COUNT(*) n FROM transfers WHERE debtor=? AND created_at>?",
                         (debtor_id, since)).fetchone()["n"]

def _known_counterparty(debtor_id: str, cp: str) -> bool:
    with db() as c:
        return c.execute("SELECT COUNT(*) n FROM transfers WHERE debtor=? AND creditor=?",
                         (debtor_id, cp)).fetchone()["n"] > 0

def _fraud_score(tr: dict) -> dict:
    if os.environ.get("FRAUD_URL", ""):
        r = httpx.post(FRAUD_URL + "/score", json=tr, timeout=10)
        return r.json()
    return fraud_mod.score(tr["amount_minor"], tr["debtor"], tr["creditor"],
                           _known_counterparty(tr["debtor"], tr["creditor"]),
                           _recent_transfers_1h(tr["debtor"]))

def _policy_decision(tr: dict) -> dict:
    pdt = {"amount_minor": tr["amount_minor"], "rail": tr["rail"],
           "creditor": {"id": tr["creditor"]}, "initiated_by": "agent",
           "agent_id": tr.get("agent_id")}
    if os.environ.get("POLICY_URL", ""):
        r = httpx.post(os.environ["POLICY_URL"] + "/decide", json=pdt, timeout=10)
        return r.json()
    from gupf_common import policy_store
    rule = policy_store.get_rule(tr.get("agent_id") or "")
    return policy_mod.decide(rule, pdt, policy_store.daily_spent(tr.get("agent_id") or ""))

def _account_ok(acct_id: str) -> bool:
    try:
        _ledger("GET", f"/accounts/{acct_id}")
        return True
    except HTTPException:
        return False

# ---- endpoints -----------------------------------------------------------

@app.get("/health")
def health():
    return {"ok": True}

@app.get("/participants")
def participants():
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM participants WHERE active=1")]

@app.get("/transfers/{transfer_id}")
def get_transfer(transfer_id: str):
    with db() as c:
        row = c.execute("SELECT * FROM transfers WHERE id=? OR idem_key=?", (transfer_id, transfer_id)).fetchone()
    if not row:
        raise HTTPException(404, "unknown transfer")
    return dict(row)

@app.post("/transfers", response_model=TransferResult)
def transfers(t: TransferIn):
    idem = t.idem_key or new_id("idem")
    with db() as c:
        dup = c.execute("SELECT * FROM transfers WHERE idem_key=?", (idem,)).fetchone()
    if dup:
        return _result_from_row(dup)
    rail = _rail_for(t.debtor, t.creditor, t.rail)
    tr = {"debtor": t.debtor.id, "creditor": t.creditor.id, "amount_minor": t.amount_minor,
          "rail": rail, "initiated_by": t.initiated_by, "agent_id": t.agent_id}
    if not _account_ok(t.debtor.id) or not _account_ok(t.creditor.id):
        return _reject(idem, t, rail, "unknown_participant")
    fr = _fraud_score(tr)
    if fr["band"] == "high":
        return _reject(idem, t, rail, f"fraud_{fr['score']}_{fr['band']}", fr)
    pol = _policy_decision(tr) if t.initiated_by == "agent" else {"decision": "allow", "reason": "human_initiated"}
    if pol["decision"] == "deny":
        return _reject(idem, t, rail, f"policy_{pol['reason']}", fr, pol)
    e2e = t.end_to_end_id or idem
    pacs008 = iso20022.build_pacs008(new_id("pacs008"), t.debtor.id, t.creditor.id, t.amount_minor, t.currency, e2e)
    entry = _ledger("POST", "/entries", json={
        "idem_key": "xfer_" + idem,
        "meta": f"transfer {idem} rail {rail}",
        "lines": [{"account_id": t.debtor.id, "direction": "debit", "amount_minor": t.amount_minor},
                  {"account_id": t.creditor.id, "direction": "credit", "amount_minor": t.amount_minor}]})
    if entry.get("duplicate"):
        with db() as c:
            row = c.execute("SELECT * FROM transfers WHERE idem_key=?", (idem,)).fetchone()
        return _result_from_row(row)
    tid = new_id("xfer")
    status = "pending" if pol["decision"] == "require_approval" else "settled"
    if status == "pending":
        # hold: reverse the settlement into a suspense pair until approval
        _ledger("POST", "/entries", json={
            "idem_key": "hold_" + idem,
            "meta": f"hold {idem} awaiting approval",
            "lines": [{"account_id": t.creditor.id, "direction": "debit", "amount_minor": t.amount_minor},
                      {"account_id": "gupf:suspense:main", "direction": "credit", "amount_minor": t.amount_minor}]})
    with db() as c:
        c.execute("INSERT INTO transfers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (tid, idem, t.debtor.id, t.creditor.id, t.amount_minor, t.currency, rail, status,
                   pol.get("reason", ""), "", entry["entry_id"], now_iso(), t.initiated_by, t.agent_id))
    if status == "settled" and t.initiated_by == "agent":
        _ps.record_spend_if_absent(t.agent_id or "", t.amount_minor, idem)
    return TransferResult(transfer_id=tid, status=status, rail=rail, reason=pol.get("reason", ""),
                          pacs008_msg_id=iso20022.parse_pacs008(pacs008)["msg_id"],
                          pacs002_status=status, fraud=fr, policy=pol, ledger_entry_id=entry["entry_id"])

def _result_from_row(row, fraud=None, policy=None) -> TransferResult:
    return TransferResult(transfer_id=row["id"], status=row["status"], rail=row["rail"],
                          reason=row["reason"] or "", pacs008_msg_id=row["pacs008_msg_id"] or "",
                          pacs002_status=row["status"], fraud=fraud, policy=policy,
                          ledger_entry_id=row["ledger_entry_id"] or "")

def _reject(idem, t, rail, reason, fr=None, pol=None):
    tid = new_id("xfer")
    with db() as c:
        c.execute("INSERT INTO transfers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (tid, idem, t.debtor.id, t.creditor.id, t.amount_minor, t.currency, rail,
                   "rejected", reason, "", "", now_iso(), t.initiated_by, t.agent_id))
    return TransferResult(transfer_id=tid, status="rejected", rail=rail, reason=reason, fraud=fr, policy=pol)

@app.post("/transfers/{transfer_id}/approve", response_model=TransferResult)
def approve(transfer_id: str, a: ApprovalIn):
    with db() as c:
        row = c.execute("SELECT * FROM transfers WHERE id=? AND status='pending'", (transfer_id,)).fetchone()
    if not row:
        raise HTTPException(404, "no pending transfer with that id")
    if not a.approved:
        # release the hold back to the creditor (no-op) and debit the debtor back
        _ledger("POST", "/entries", json={
            "idem_key": "reversal_" + row["idem_key"],
            "meta": f"reversal {row['id']} denied",
            "lines": [{"account_id": "gupf:suspense:main", "direction": "debit", "amount_minor": row["amount_minor"]},
                      {"account_id": row["debtor"], "direction": "credit", "amount_minor": row["amount_minor"]}]})
        status, reason = "rejected", "approval_denied"
    else:
        _ledger("POST", "/entries", json={
            "idem_key": "release_" + row["idem_key"],
            "meta": f"release {row['id']} approved",
            "lines": [{"account_id": "gupf:suspense:main", "direction": "debit", "amount_minor": row["amount_minor"]},
                      {"account_id": row["creditor"], "direction": "credit", "amount_minor": row["amount_minor"]}]})
        status, reason = "settled", "approved"
        if row["initiated_by"] == "agent":
            _ps.record_spend_if_absent(row["agent_id"] or "", row["amount_minor"], row["idem_key"] or row["id"])
    with db() as c:
        c.execute("UPDATE transfers SET status=?, reason=? WHERE id=?", (status, reason, transfer_id))
    with db() as c:
        row = c.execute("SELECT * FROM transfers WHERE id=?", (transfer_id,)).fetchone()
    return _result_from_row(row)

# ---- request to pay ------------------------------------------------------

@app.post("/request-to-pay", response_model=RTP, status_code=201)
def create_rtp(r: RTPRequest):
    rid = new_id("rtp")
    with db() as c:
        c.execute("INSERT INTO rtp VALUES (?,?,?,?,?,?,?)",
                  (rid, r.payee.model_dump_json(), r.amount_minor, r.currency, r.reference, "open", now_iso()))
    return RTP(rtp_id=rid, payee=r.payee, amount_minor=r.amount_minor, currency=r.currency, reference=r.reference)

@app.get("/request-to-pay/{rtp_id}", response_model=RTP)
def get_rtp(rtp_id: str):
    with db() as c:
        row = c.execute("SELECT * FROM rtp WHERE id=?", (rtp_id,)).fetchone()
    if not row:
        raise HTTPException(404, "unknown rtp")
    d = dict(row)
    return RTP(rtp_id=d["id"], payee=Party.model_validate_json(d["payee"]), amount_minor=d["amount_minor"],
               currency=d["currency"], reference=d["reference"], status=d["status"], created_at=d["created_at"])

@app.post("/request-to-pay/{rtp_id}/fulfill", response_model=TransferResult)
def fulfill_rtp(rtp_id: str, payer: Party, idem_key: Optional[str] = None):
    with db() as c:
        row = c.execute("SELECT * FROM rtp WHERE id=?", (rtp_id,)).fetchone()
    if not row:
        raise HTTPException(404, "unknown rtp")
    if row["status"] != "open":
        raise HTTPException(409, f"rtp is {row['status']}")
    payee = Party.model_validate_json(row["payee"])
    res = transfers(TransferIn(debtor=payer, creditor=payee, amount_minor=row["amount_minor"],
                               currency=row["currency"], purpose=row["reference"], idem_key=idem_key))
    if res.status in ("settled", "pending"):
        with db() as c:
            c.execute("UPDATE rtp SET status=? WHERE id=?", ("fulfilled" if res.status == "settled" else row["status"], rtp_id))
    return res
