from gupf_common import offline as offline_mod

def test_issue_moves_value_to_pool(switch_stack):
    ledger, switch = switch_stack
    r = switch.post("/offline/issue", json={"wallet": {"scheme": "wallet", "id": "wallet:mtn:main"},
                                            "amount_minor": 5000}).json()
    assert r["voucher_id"] and r["token"]
    assert ledger.get("/accounts/wallet:mtn:main").json()["balance_minor"] == 100_000_00 - 5000
    assert ledger.get("/accounts/ecedi:offline:pool").json()["balance_minor"] == 5000

def test_redeem_then_double_spend_blocked(switch_stack):
    ledger, switch = switch_stack
    r = switch.post("/offline/issue", json={"wallet": {"scheme": "wallet", "id": "wallet:mtn:main"},
                                            "amount_minor": 5000}).json()
    payee = {"scheme": "wallet", "id": "wallet:telecel:main"}
    res = switch.post("/offline/redeem", json={"token": r["token"], "payee": payee}).json()
    assert res["status"] == "settled" and res["amount_minor"] == 5000
    assert ledger.get("/accounts/wallet:telecel:main").json()["balance_minor"] == 100_000_00 + 5000
    # replaying the same voucher must not pay twice
    res2 = switch.post("/offline/redeem", json={"token": r["token"], "payee": payee}).json()
    assert res2["status"] == "already_redeemed"
    assert ledger.get("/accounts/wallet:telecel:main").json()["balance_minor"] == 100_000_00 + 5000

def test_tampered_token_rejected(switch_stack):
    ledger, switch = switch_stack
    r = switch.post("/offline/issue", json={"wallet": {"scheme": "wallet", "id": "wallet:mtn:main"},
                                            "amount_minor": 5000}).json()
    bad = r["token"][:-1] + ("0" if r["token"][-1] != "0" else "1")
    res = switch.post("/offline/redeem", json={"token": bad,
                                               "payee": {"scheme": "wallet", "id": "wallet:telecel:main"}})
    assert res.status_code == 400

def test_expired_voucher_rejected(switch_stack):
    ledger, switch = switch_stack
    r = switch.post("/offline/issue", json={"wallet": {"scheme": "wallet", "id": "wallet:mtn:main"},
                                            "amount_minor": 5000, "ttl_seconds": -10}).json()
    res = switch.post("/offline/redeem", json={"token": r["token"],
                                               "payee": {"scheme": "wallet", "id": "wallet:telecel:main"}})
    assert res.status_code == 400

def test_lib_signature_and_parse():
    w = offline_mod.OfflineWallet("k1")
    v = w.issue("wallet:x", 100)
    assert w.parse(v["token"])["amount_minor"] == 100
    try:
        w.parse(v["token"] + "x")
        assert False
    except offline_mod.InvalidVoucher:
        pass
