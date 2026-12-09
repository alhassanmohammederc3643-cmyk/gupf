from gupf_common import simulate

def test_p2p_transfer(switch_stack):
    ledger, switch = switch_stack
    r = switch.post("/transfers", json={
        "debtor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "creditor": {"scheme": "wallet", "id": "wallet:telecel:main"},
        "amount_minor": 2500}).json()
    assert r["status"] == "settled" and r["rail"] == "mmi"
    assert ledger.get("/accounts/wallet:mtn:main").json()["balance_minor"] == 100_000_00 - 2500
    assert ledger.get("/accounts/wallet:telecel:main").json()["balance_minor"] == 100_000_00 + 2500

def test_p2b_request_to_pay(switch_stack):
    ledger, switch = switch_stack
    rtp = switch.post("/request-to-pay", json={
        "payee": {"scheme": "bank", "id": "bank:gcb:main", "name": "Melcom"},
        "amount_minor": 12_000, "reference": "receipt-1"}).json()
    assert rtp["status"] == "open"
    res = switch.post(f"/request-to-pay/{rtp['rtp_id']}/fulfill",
                      json={"scheme": "wallet", "id": "wallet:telecel:main"}).json()
    assert res["status"] == "settled"
    assert switch.get(f"/request-to-pay/{rtp['rtp_id']}").json()["status"] == "fulfilled"
    assert ledger.get("/accounts/bank:gcb:main").json()["balance_minor"] == 100_000_00 + 12_000

def test_participant_simulation(switch_stack):
    ledger, switch = switch_stack
    summary = simulate.run_simulation(ledger, switch, n_participants=6, n_flows=20, seed=7)
    assert summary["settled"] + summary["rejected"] == 20
    assert summary["value_before_minor"] == summary["value_after_minor"]
