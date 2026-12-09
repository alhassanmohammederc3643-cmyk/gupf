from gupf_common import iso20022
from services.switch.app import _rail_for
from gupf_common.models import Party

def bank(i="bank:gcb:main"): return Party(scheme="bank", id=i, name="GCB")
def mtn(i="wallet:mtn:main"): return Party(scheme="wallet", id=i, name="MTN MoMo")

def test_rail_routing():
    assert _rail_for(bank(), mtn(), None) == "gip"
    assert _rail_for(mtn("wallet:mtn:main"), mtn("wallet:telecel:main"), None) == "mmi"
    assert _rail_for(bank(), Party(scheme="ecedi", id="ecedi:central:main"), None) == "ecedi"
    assert _rail_for(bank(), mtn(), "ghanapay") == "ghanapay"

def test_p2p_gip_settles(switch_stack):
    ledger, switch = switch_stack
    r = switch.post("/transfers", json={
        "debtor": {"scheme": "bank", "id": "bank:gcb:main"},
        "creditor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "amount_minor": 5000, "idem_key": "t1"}).json()
    assert r["status"] == "settled" and r["rail"] == "gip"
    assert ledger.get("/accounts/bank:gcb:main").json()["balance_minor"] == 100_000_00 - 5000
    assert ledger.get("/accounts/wallet:mtn:main").json()["balance_minor"] == 100_000_00 + 5000
    # idempotent replay
    r2 = switch.post("/transfers", json={
        "debtor": {"scheme": "bank", "id": "bank:gcb:main"},
        "creditor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "amount_minor": 5000, "idem_key": "t1"}).json()
    assert r2["transfer_id"] == r["transfer_id"]
    assert ledger.get("/accounts/bank:gcb:main").json()["balance_minor"] == 100_000_00 - 5000

def test_unknown_participant_rejected(switch_stack):
    ledger, switch = switch_stack
    r = switch.post("/transfers", json={
        "debtor": {"scheme": "bank", "id": "bank:nope:main"},
        "creditor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "amount_minor": 100, "idem_key": "t2"}).json()
    assert r["status"] == "rejected" and "unknown_participant" in r["reason"]

def test_fraud_high_band_rejects(switch_stack, monkeypatch):
    monkeypatch.setenv("GUPF_FRAUD_HOUR", "2")  # force odd-hour scoring, deterministic
    ledger, switch = switch_stack
    r = switch.post("/transfers", json={
        "debtor": {"scheme": "bank", "id": "bank:gcb:main"},
        "creditor": {"scheme": "wallet", "id": "wallet:telecel:main"},
        "amount_minor": 900_00, "idem_key": "t3"}).json()
    assert r["status"] == "rejected" and r["reason"].startswith("fraud_")

def test_agent_flow_requires_approval_then_releases(switch_stack):
    ledger, switch = switch_stack
    pol = {"agent_id": "agent-1", "max_single_minor": 500_00, "daily_limit_minor": 100_000_00,
           "approval_threshold_minor": 1000, "allowed_rails": ["gip", "mmi"],
           "allowed_counterparties": ["wallet:mtn:"]}
    from gupf_common.models import PolicyRule as _PR
    from gupf_common import policy_store as _PS
    _PS.put_rule(_PR(**pol))
    r = switch.post("/transfers", json={
        "debtor": {"scheme": "bank", "id": "bank:gcb:main"},
        "creditor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "amount_minor": 2000, "idem_key": "a1",
        "initiated_by": "agent", "agent_id": "agent-1"}).json()
    assert r["status"] == "pending" and r["policy"]["decision"] == "require_approval"
    # money is held: debtor debited, creditor not yet credited
    bal_cred = ledger.get("/accounts/wallet:mtn:main").json()["balance_minor"]
    ok = switch.post(f"/transfers/{r['transfer_id']}/approve",
                     json={"approved": True, "approver": "human"}).json()
    assert ok["status"] == "settled"
    assert ledger.get("/accounts/wallet:mtn:main").json()["balance_minor"] == bal_cred + 2000

def test_agent_daily_limit_denies(switch_stack):
    ledger, switch = switch_stack
    from gupf_common.models import PolicyRule
    from gupf_common import policy_store
    policy_store.put_rule(PolicyRule(agent_id="agent-2", max_single_minor=500_00,
                                     daily_limit_minor=700, approval_threshold_minor=500_00,
                                     allowed_rails=["gip", "mmi"], allowed_counterparties=[]))
    switch.post("/transfers", json={
        "debtor": {"scheme": "bank", "id": "bank:gcb:main"},
        "creditor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "amount_minor": 500, "idem_key": "d1",
        "initiated_by": "agent", "agent_id": "agent-2"}).json()
    r2 = switch.post("/transfers", json={
        "debtor": {"scheme": "bank", "id": "bank:gcb:main"},
        "creditor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "amount_minor": 500, "idem_key": "d2",
        "initiated_by": "agent", "agent_id": "agent-2"}).json()
    assert r2["status"] == "rejected" and "daily_limit" in r2["reason"]

def test_request_to_pay_flow(switch_stack):
    ledger, switch = switch_stack
    rtp = switch.post("/request-to-pay", json={
        "payee": {"scheme": "bank", "id": "bank:gcb:main", "name": "Merchant"},
        "amount_minor": 1200, "reference": "invoice-7"}).json()
    assert rtp["status"] == "open"
    res = switch.post(f"/request-to-pay/{rtp['rtp_id']}/fulfill", json={
        "scheme": "wallet", "id": "wallet:mtn:main"}).json()
    assert res["status"] == "settled"
    assert switch.get(f"/request-to-pay/{rtp['rtp_id']}").json()["status"] == "fulfilled"
