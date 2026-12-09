"""Core switch: routing across rails, ISO 20022 message handling, request-to-pay,
agent-policy and fraud gates, settlement via the ledger. Rails are simulated adapters."""
from __future__ import annotations
import json, os, sqlite3, sys, time, threading

# Allow `uvicorn services.switch.app:app` from the repo root without setting
# PYTHONPATH: the shared core lives under libs/.
_LIBS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "libs"))
if _LIBS not in sys.path:
    sys.path.insert(0, _LIBS)
from typing import Optional
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from gupf_common import iso20022
from gupf_common import db as dbmod
from gupf_common.models import (Party, RTP, RTPRequest, TransferRequest, TransferResult, new_id, now_iso)
from gupf_common import fraud as fraud_mod
from gupf_common import policy as policy_mod
from gupf_common import policy_store as _ps
from gupf_common import offline as offline_mod, papss as papss_mod, programmable as programmable_mod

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
  amount_minor BIGINT, currency TEXT, rail TEXT, status TEXT, reason TEXT,
  pacs008_msg_id TEXT, ledger_entry_id TEXT, created_at TEXT, initiated_by TEXT, agent_id TEXT);
CREATE TABLE IF NOT EXISTS participants(
  id TEXT PRIMARY KEY, name TEXT, scheme TEXT, rail TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS rtp(
  id TEXT PRIMARY KEY, payee TEXT, amount_minor BIGINT, currency TEXT, reference TEXT,
  status TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS ecedi_vouchers(
  id TEXT PRIMARY KEY, issuer TEXT, amount_minor BIGINT, currency TEXT,
  conditions_json TEXT, remaining_minor BIGINT, status TEXT, created_at TEXT);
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
    c = dbmod.connect(os.environ.get("SWITCH_DB", "switch.db"))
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
            c.execute("INSERT INTO participants VALUES (?,?,?,?,1) ON CONFLICT(id) DO NOTHING", (pid, name, scheme, rail))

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
    hour_override = os.environ.get("GUPF_FRAUD_HOUR")  # test seam; unset in production
    return fraud_mod.score(tr["amount_minor"], tr["debtor"], tr["creditor"],
                           _known_counterparty(tr["debtor"], tr["creditor"]),
                           _recent_transfers_1h(tr["debtor"]),
                           hour=int(hour_override) if hour_override is not None else None)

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

# ---- programmable e-Cedi ---------------------------------------------------

class VoucherConditionsIn(BaseModel):
    purpose: str = ""
    expires_at: Optional[str] = None
    max_single_minor: Optional[int] = None
    allowed_counterparties: list[str] = []

class IssueVoucherIn(BaseModel):
    issuer: Party
    amount_minor: int
    currency: str = "GHS"
    conditions: VoucherConditionsIn = VoucherConditionsIn()

class RedeemVoucherIn(BaseModel):
    redeemer: Party
    amount_minor: int
    purpose: str = ""

@app.post("/ecedi/issue", status_code=201)
def issue_voucher(v: IssueVoucherIn):
    vid = new_id("ecv")
    acct = f"ecedi:voucher:{vid}"
    _ledger("POST", "/accounts", json={"id": acct, "owner": "Programmable e-Cedi voucher",
                                       "kind": "ecedi", "currency": v.currency})
    entry = _ledger("POST", "/entries", json={
        "idem_key": f"ecedi_issue_{vid}",
        "meta": f"issue voucher {vid} from {v.issuer.id}",
        "lines": [{"account_id": v.issuer.id, "direction": "debit", "amount_minor": v.amount_minor},
                  {"account_id": acct, "direction": "credit", "amount_minor": v.amount_minor}]})
    with db() as c:
        c.execute("INSERT INTO ecedi_vouchers VALUES (?,?,?,?,?,?,?,?)",
                  (vid, v.issuer.id, v.amount_minor, v.currency,
                   v.conditions.model_dump_json(), v.amount_minor, "active", now_iso()))
    return {"voucher_id": vid, "account_id": acct, "amount_minor": v.amount_minor,
            "remaining_minor": v.amount_minor, "status": "active",
            "conditions": v.conditions.model_dump(), "ledger_entry_id": entry["entry_id"]}

def _voucher_row(vid: str):
    with db() as c:
        row = c.execute("SELECT * FROM ecedi_vouchers WHERE id=?", (vid,)).fetchone()
    if not row:
        raise HTTPException(404, "unknown voucher")
    return row

@app.get("/ecedi/{voucher_id}")
def get_voucher(voucher_id: str):
    r = _voucher_row(voucher_id)
    return {"voucher_id": r["id"], "issuer": r["issuer"], "amount_minor": r["amount_minor"],
            "remaining_minor": r["remaining_minor"], "status": r["status"],
            "conditions": json.loads(r["conditions_json"])}

@app.post("/ecedi/{voucher_id}/redeem")
def redeem_voucher(voucher_id: str, r: RedeemVoucherIn):
    row = _voucher_row(voucher_id)
    if row["status"] != "active":
        raise HTTPException(409, f"voucher is {row['status']}")
    conds = json.loads(row["conditions_json"])
    ok, why = programmable_mod.check_redeem(conds, r.amount_minor, r.redeemer.id, r.purpose, now_iso())
    if not ok:
        raise HTTPException(409, why)
    if r.amount_minor > row["remaining_minor"]:
        raise HTTPException(409, "amount exceeds remaining value")
    acct = f"ecedi:voucher:{voucher_id}"
    idem = f"ecedi_redeem_{voucher_id}_{row['remaining_minor']}"
    entry = _ledger("POST", "/entries", json={
        "idem_key": idem,
        "meta": f"redeem voucher {voucher_id} by {r.redeemer.id}",
        "lines": [{"account_id": acct, "direction": "debit", "amount_minor": r.amount_minor},
                  {"account_id": r.redeemer.id, "direction": "credit", "amount_minor": r.amount_minor}]})
    if entry.get("duplicate"):
        return {"voucher_id": voucher_id, "status": "already_redeemed", "entry_id": entry["entry_id"]}
    remaining = row["remaining_minor"] - r.amount_minor
    status = "redeemed" if remaining == 0 else "active"
    with db() as c:
        c.execute("UPDATE ecedi_vouchers SET remaining_minor=?, status=? WHERE id=?",
                  (remaining, status, voucher_id))
    return {"voucher_id": voucher_id, "remaining_minor": remaining, "status": status,
            "entry_id": entry["entry_id"]}

@app.post("/ecedi/{voucher_id}/expire")
def expire_voucher(voucher_id: str):
    row = _voucher_row(voucher_id)
    if row["status"] != "active":
        raise HTTPException(409, f"voucher is {row['status']}")
    acct = f"ecedi:voucher:{voucher_id}"
    entry = _ledger("POST", "/entries", json={
        "idem_key": f"ecedi_expire_{voucher_id}",
        "meta": f"expire voucher {voucher_id}, return to issuer",
        "lines": [{"account_id": acct, "direction": "debit", "amount_minor": row["remaining_minor"]},
                  {"account_id": row["issuer"], "direction": "credit", "amount_minor": row["remaining_minor"]}]})
    with db() as c:
        c.execute("UPDATE ecedi_vouchers SET remaining_minor=0, status='expired' WHERE id=?", (voucher_id,))
    return {"voucher_id": voucher_id, "status": "expired",
            "returned_minor": row["remaining_minor"], "entry_id": entry["entry_id"]}

# ---- PAPSS cross-border ----------------------------------------------------

class PapssQuoteIn(BaseModel):
    amount_minor: int
    source_currency: str = "GHS"
    target_currency: str = "NGN"

class PapssSendIn(BaseModel):
    debtor: Party
    creditor: Party
    amount_minor: int
    source_currency: str = "GHS"
    target_currency: str = "NGN"
    purpose: str = "P2P"

@app.post("/papss/quote")
def papss_quote(q: PapssQuoteIn):
    try:
        return papss_mod.quote(q.amount_minor, q.source_currency, q.target_currency)
    except papss_mod.UnknownCorridor as e:
        raise HTTPException(400, f"unknown corridor {e}")

def _ensure_fx_account(ccy: str):
    acct = f"papss:fx:{ccy}"
    try:
        _ledger("GET", f"/accounts/{acct}")
    except HTTPException:
        _ledger("POST", "/accounts", json={"id": acct, "owner": f"PAPSS fx float {ccy}",
                                           "kind": "settlement", "currency": ccy})
    return acct

@app.post("/papss/send")
def papss_send(p: PapssSendIn):
    if not papss_mod.check_purpose(p.purpose):
        raise HTTPException(400, "purpose not a PAPSS purpose code")
    try:
        q = papss_mod.quote(p.amount_minor, p.source_currency, p.target_currency)
    except papss_mod.UnknownCorridor as e:
        raise HTTPException(400, f"unknown corridor {e}")
    tr = {"debtor": p.debtor.id, "creditor": p.creditor.id, "amount_minor": p.amount_minor,
          "rail": "papss", "initiated_by": "human", "agent_id": ""}
    fr = _fraud_score(tr)
    tid = new_id("xpapss")
    if fr["band"] == "high":
        with db() as c:
            c.execute("INSERT INTO transfers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (tid, f"papss_{tid}", p.debtor.id, p.creditor.id, p.amount_minor,
                       f"{p.source_currency}>{p.target_currency}", "papss", "rejected",
                       f"fraud_{fr['score']}_{fr['band']}", "", "", now_iso(), "human", ""))
        return {"transfer_id": tid, "status": "rejected", "reason": f"fraud_{fr['band']}", "fraud": fr}
    fx_src = _ensure_fx_account(p.source_currency)
    fx_tgt = _ensure_fx_account(p.target_currency)
    leg1 = _ledger("POST", "/entries", json={
        "idem_key": f"papss_out_{tid}",
        "meta": f"papss leg 1 {p.debtor.id} -> fx {p.source_currency}",
        "lines": [{"account_id": p.debtor.id, "direction": "debit", "amount_minor": p.amount_minor + q["fee_minor"]},
                  {"account_id": fx_src, "direction": "credit", "amount_minor": p.amount_minor + q["fee_minor"]}]})
    leg2 = _ledger("POST", "/entries", json={
        "idem_key": f"papss_in_{tid}",
        "meta": f"papss leg 2 fx {p.target_currency} -> {p.creditor.id}",
        "lines": [{"account_id": fx_tgt, "direction": "debit", "amount_minor": q["converted_minor"]},
                  {"account_id": p.creditor.id, "direction": "credit", "amount_minor": q["converted_minor"]}]})
    with db() as c:
        c.execute("INSERT INTO transfers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (tid, f"papss_{tid}", p.debtor.id, p.creditor.id, p.amount_minor,
                   f"{p.source_currency}>{p.target_currency}", "papss", "settled", "papss_settled",
                   "", leg1["entry_id"], now_iso(), "human", ""))
    return {"transfer_id": tid, "status": "settled", "quote": q, "fraud": fr,
            "leg1_entry_id": leg1["entry_id"], "leg2_entry_id": leg2["entry_id"]}

# ---- offline wallets -------------------------------------------------------

def _offline_wallet() -> offline_mod.OfflineWallet:
    return offline_mod.OfflineWallet(os.environ.get("GUPF_OFFLINE_KEY", "dev-offline-key"))

OFFLINE_POOL = "ecedi:offline:pool"

class OfflineIssueIn(BaseModel):
    wallet: Party
    amount_minor: int
    ttl_seconds: int = 7 * 86400

class OfflineRedeemIn(BaseModel):
    token: str
    payee: Party

@app.post("/offline/issue", status_code=201)
def offline_issue(v: OfflineIssueIn):
    try:
        _ledger("GET", f"/accounts/{OFFLINE_POOL}")
    except HTTPException:
        _ledger("POST", "/accounts", json={"id": OFFLINE_POOL, "owner": "Offline e-Cedi pool",
                                           "kind": "ecedi", "currency": "GHS"})
    vch = _offline_wallet().issue(v.wallet.id, v.amount_minor, ttl_seconds=v.ttl_seconds)
    _ledger("POST", "/entries", json={
        "idem_key": f"offline_issue_{vch['voucher_id']}",
        "meta": f"offline voucher {vch['voucher_id']} from {v.wallet.id}",
        "lines": [{"account_id": v.wallet.id, "direction": "debit", "amount_minor": v.amount_minor},
                  {"account_id": OFFLINE_POOL, "direction": "credit", "amount_minor": v.amount_minor}]})
    return {"voucher_id": vch["voucher_id"], "token": vch["token"],
            "amount_minor": v.amount_minor, "expires_at": vch["expires_at"]}

@app.post("/offline/redeem")
def offline_redeem(r: OfflineRedeemIn):
    try:
        plan = _offline_wallet().redeem_plan(r.token, r.payee.id)
    except offline_mod.InvalidVoucher as e:
        raise HTTPException(400, str(e))
    entry = _ledger("POST", "/entries", json={
        "idem_key": plan["idem_key"],
        "meta": f"offline redeem {plan['voucher_id']} to {r.payee.id}",
        "lines": [{"account_id": OFFLINE_POOL, "direction": "debit", "amount_minor": plan["amount_minor"]},
                  {"account_id": r.payee.id, "direction": "credit", "amount_minor": plan["amount_minor"]}]})
    if entry.get("duplicate"):
        return {"voucher_id": plan["voucher_id"], "status": "already_redeemed",
                "payee": r.payee.id, "entry_id": entry["entry_id"]}
    return {"voucher_id": plan["voucher_id"], "status": "settled", "payee": r.payee.id,
            "amount_minor": plan["amount_minor"], "entry_id": entry["entry_id"]}
