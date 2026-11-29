from gupf_common import papss

def test_quote_math():
    q = papss.quote(10_000, "GHS", "NGN")
    assert q["converted_minor"] == 215_000
    assert q["fee_minor"] == 50

def test_quote_unknown_corridor():
    try:
        papss.quote(100, "GHS", "JPY")
        assert False
    except papss.UnknownCorridor:
        pass

def test_papss_send_two_legs(switch_stack):
    ledger, switch = switch_stack
    ledger.post("/accounts", json={"id": "bank:zenith:ngn", "owner": "Zenith NGN", "kind": "bank",
                                   "currency": "NGN", "opening_balance_minor": 0})
    r = switch.post("/papss/send", json={
        "debtor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "creditor": {"scheme": "bank", "id": "bank:zenith:ngn"},
        "amount_minor": 10_000, "source_currency": "GHS", "target_currency": "NGN",
        "purpose": "FAMILY_SUPPORT"}).json()
    assert r["status"] == "settled" and r["quote"]["converted_minor"] == 215_000
    # debtor pays amount + fee (50 bps = 50)
    assert ledger.get("/accounts/wallet:mtn:main").json()["balance_minor"] == 100_000_00 - 10_050
    assert ledger.get("/accounts/papss:fx:GHS").json()["balance_minor"] == 10_050
    assert ledger.get("/accounts/papss:fx:NGN").json()["balance_minor"] == -215_000
    assert ledger.get("/accounts/bank:zenith:ngn").json()["balance_minor"] == 215_000

def test_papss_bad_purpose_rejected(switch_stack):
    ledger, switch = switch_stack
    r = switch.post("/papss/send", json={
        "debtor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "creditor": {"scheme": "bank", "id": "bank:gcb:main"},
        "amount_minor": 1000, "purpose": "NOT_A_CODE"})
    assert r.status_code == 400

def test_papss_endpoint_quote(switch_stack):
    ledger, switch = switch_stack
    r = switch.post("/papss/quote", json={"amount_minor": 5000, "source_currency": "GHS",
                                          "target_currency": "USD"}).json()
    assert r["converted_minor"] == round(5000 * 0.093)
