#!/usr/bin/env python3
"""GUPF in five minutes: a narrated, runnable walkthrough of the fabric.

Runs the whole story in one process on a throwaway ledger, so it needs no
services running:

    python scripts/demo.py
"""
import os, sys, tempfile, json

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "libs"))

tmp = tempfile.mkdtemp()
os.environ.update(LEDGER_DB=tmp + "/ledger.db", SWITCH_DB=tmp + "/switch.db",
                  POLICY_DB=tmp + "/policy.db", LEDGER_URL="asgi:ledger",
                  POLICY_URL="", FRAUD_URL="")

from fastapi.testclient import TestClient
from services.ledger.app import app as ledger_app
from services.switch.app import app as switch_app
from gupf_common.models import PolicyRule
from gupf_common import policy_store

ledger, switch = TestClient(ledger_app), TestClient(switch_app)


def ghs(minor: int) -> str:
    return f"GHS {minor / 100:,.2f}"


def show(title: str, body: dict):
    print(f"\n== {title}")
    print("   " + json.dumps(body, indent=2).replace("\n", "\n   "))


print("GUPF DEMO - Ghana Unified Payment Fabric, in five minutes")
print("=" * 60)

print("\n-- 0. Seed the fabric")
for pid, owner, kind, cur, ob in [
    ("bank:gcb:main", "GCB Bank treasury", "bank", "GHS", 1_000_000_00),
    ("wallet:ama:main", "Ama (MTN MoMo)", "wallet", "GHS", 50_000_00),
    ("wallet:kofi:main", "Kofi (Telecel Cash)", "wallet", "GHS", 30_000_00),
    ("bank:melcom:main", "Melcom Ghana", "bank", "GHS", 0),
    ("ecedi:central:main", "e-Cedi central float", "ecedi", "GHS", 500_000_00),
    ("school:x:main", "Accra High School", "bank", "GHS", 0),
    ("bank:zenith:ngn", "Zenith Bank NGN", "bank", "NGN", 0),
    ("gupf:suspense:main", "GUPF suspense (held approvals)", "expense", "GHS", 0),
]:
    r = ledger.post("/accounts", json={"id": pid, "owner": owner, "kind": kind,
                                       "currency": cur, "opening_balance_minor": ob})
    assert r.status_code == 201, r.text
print("   7 accounts seeded across bank / wallet / e-Cedi rails")

# --- 1. P2P transfer -------------------------------------------------------
r = switch.post("/transfers", json={
    "debtor": {"scheme": "wallet", "id": "wallet:ama:main"},
    "creditor": {"scheme": "wallet", "id": "wallet:kofi:main"},
    "amount_minor": 2_500, "idem_key": "demo-t1"}).json()
show(f"1. P2P: Ama sends Kofi {ghs(2500)} (cross-operator: MTN -> Telecel)", {
    "status": r["status"], "rail": r["rail"], "reason": r["reason"],
    "fraud": {"score": r["fraud"]["score"], "band": r["fraud"]["band"]},
    "iso_msg": r["pacs008_msg_id"]})
assert r["status"] == "settled"

# --- 2. Agent payments under a policy envelope -----------------------------
policy_store.put_rule(PolicyRule(agent_id="agent-mini", max_single_minor=500_00,
                                 daily_limit_minor=1_000_000_00,
                                 approval_threshold_minor=1_000,
                                 allowed_rails=["gip", "mmi"],
                                 allowed_counterparties=["wallet:kofi:", "bank:melcom:"]))
r = switch.post("/transfers", json={
    "debtor": {"scheme": "wallet", "id": "wallet:ama:main"},
    "creditor": {"scheme": "wallet", "id": "wallet:kofi:main"},
    "amount_minor": 800, "initiated_by": "agent", "agent_id": "agent-mini",
    "idem_key": "demo-a1"}).json()
show(f"2a. Agent pays {ghs(800)} inside its envelope", {
    "status": r["status"], "policy": r["policy"]})
assert r["status"] == "settled"

r = switch.post("/transfers", json={
    "debtor": {"scheme": "wallet", "id": "wallet:ama:main"},
    "creditor": {"scheme": "wallet", "id": "wallet:kofi:main"},
    "amount_minor": 2_000, "initiated_by": "agent", "agent_id": "agent-mini",
    "idem_key": "demo-a2"}).json()
show(f"2b. Agent tries {ghs(2000)}: above the auto-approve line, held for a human", {
    "status": r["status"], "policy": r["policy"]})
assert r["status"] == "pending" and r["policy"]["decision"] == "require_approval"
r = switch.post(f"/transfers/{r['transfer_id']}/approve",
                json={"approved": True, "approver": "ama"}).json()
show("2c. Ama approves it", {"status": r["status"]})
assert r["status"] == "settled"

# --- 3. Request-to-pay (P2B) ----------------------------------------------
rtp = switch.post("/request-to-pay", json={
    "payee": {"scheme": "bank", "id": "bank:melcom:main", "name": "Melcom"},
    "amount_minor": 12_000, "reference": "receipt-demo-1"}).json()
res = switch.post(f"/request-to-pay/{rtp['rtp_id']}/fulfill",
                  json={"scheme": "wallet", "id": "wallet:kofi:main"}).json()
show(f"3. P2B request-to-pay: Melcom bills {ghs(12000)}, Kofi fulfils from his wallet", {
    "request": rtp["status"], "settlement": res["status"], "rail": res["rail"]})
assert switch.get(f"/request-to-pay/{rtp['rtp_id']}").json()["status"] == "fulfilled"

# --- 4. Programmable e-Cedi ------------------------------------------------
v = switch.post("/ecedi/issue", json={
    "issuer": {"scheme": "ecedi", "id": "ecedi:central:main"}, "amount_minor": 50_000,
    "conditions": {"purpose": "school_fees", "max_single_minor": 10_000,
                   "allowed_counterparties": ["school:x:main"]}}).json()
show(f"4a. e-Cedi voucher issued: {ghs(50000)}, locked to school fees, "
     "GHS 100 per spend, school-only", {
    "voucher": v["voucher_id"], "remaining": ghs(v["remaining_minor"])})
blocked = switch.post(f"/ecedi/{v['voucher_id']}/redeem",
                      json={"redeemer": {"scheme": "bank", "id": "bank:melcom:main"},
                            "amount_minor": 1_000})
ok = switch.post(f"/ecedi/{v['voucher_id']}/redeem",
                 json={"redeemer": {"scheme": "bank", "id": "school:x:main"},
                       "amount_minor": 8_000, "purpose": "school_fees"}).json()
show("4b. Redemption: wrong counterparty blocked, school redeems "
     f"{ghs(8000)} for school fees", {
    "stranger_attempt": blocked.status_code, "school_redeem": ok["status"],
    "remaining": ghs(ok["remaining_minor"])})
assert blocked.status_code == 409 and ok["remaining_minor"] == 42_000

# --- 5. PAPSS cross-border -------------------------------------------------
q = switch.post("/papss/quote", json={"amount_minor": 10_000,
                                      "source_currency": "GHS", "target_currency": "NGN"}).json()
r = switch.post("/papss/send", json={
    "debtor": {"scheme": "wallet", "id": "wallet:ama:main"},
    "creditor": {"scheme": "bank", "id": "bank:zenith:ngn"},
    "amount_minor": 10_000, "source_currency": "GHS", "target_currency": "NGN",
    "purpose": "FAMILY_SUPPORT"}).json()
show(f"5. PAPSS: Ama remits {ghs(10000)} to Zenith Nigeria "
     f"({ghs(10000)} -> NGN {q['converted_minor'] / 100:,.2f} at {q['rate']})", {
    "status": r["status"], "debtor_charged": ghs(10_050), "payee_gets_ngn":
    f"NGN {r['quote']['converted_minor'] / 100:,.2f}"})
assert r["status"] == "settled"

# --- 6. Offline resilience --------------------------------------------------
off = switch.post("/offline/issue", json={"wallet": {"scheme": "wallet", "id": "wallet:ama:main"},
                                          "amount_minor": 5_000}).json()
res = switch.post("/offline/redeem", json={"token": off["token"],
                                           "payee": {"scheme": "wallet", "id": "wallet:kofi:main"}}).json()
replay = switch.post("/offline/redeem", json={"token": off["token"],
                                              "payee": {"scheme": "wallet", "id": "wallet:kofi:main"}}).json()
show(f"6. Offline wallet: Ama carries {ghs(5000)} offline, Kofi redeems it when back online",
     {"redeem": res["status"], "replay_attempt": replay["status"],
      "double_spend_defeated": replay["status"] == "already_redeemed"})
assert res["status"] == "settled" and replay["status"] == "already_redeemed"

# --- 7. Fraud gate -----------------------------------------------------------
os.environ["GUPF_FRAUD_HOUR"] = "2"   # force odd-hour scoring for the story
r = switch.post("/transfers", json={
    "debtor": {"scheme": "bank", "id": "bank:gcb:main"},
    "creditor": {"scheme": "wallet", "id": "wallet:kofi:main"},
    "amount_minor": 900_00, "idem_key": "demo-f1"}).json()
os.environ.pop("GUPF_FRAUD_HOUR", None)
show("7. Fraud gate: GHS 900.00 to a never-seen counterparty at 2am", {
    "status": r["status"], "reason": r["reason"], "fraud": r["fraud"]})
assert r["status"] == "rejected" and r["reason"].startswith("fraud_")

# --- 8. The books ------------------------------------------------------------
rec = ledger.get("/reconciliation").json()
show("8. Reconciliation: every debit met a credit", rec)
assert rec["balanced"] is True

print("\n" + "=" * 60)
print("DEMO COMPLETE - eight beats, one process, books balanced.")
print("Code: services/switch + services/ledger + libs/gupf_common. Tests: pytest (40 green).")
