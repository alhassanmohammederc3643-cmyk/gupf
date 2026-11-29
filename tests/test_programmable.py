ISSUER = {"scheme": "ecedi", "id": "ecedi:central:main"}

def _issue(switch, amount_minor=50_000, **conds):
    return switch.post("/ecedi/issue", json={"issuer": ISSUER, "amount_minor": amount_minor,
                                             "conditions": conds}).json()

def test_issue_escrows_value(switch_stack):
    ledger, switch = switch_stack
    v = _issue(switch)
    assert v["status"] == "active" and v["remaining_minor"] == 50_000
    assert ledger.get("/accounts/ecedi:central:main").json()["balance_minor"] == 100_000_00 - 50_000
    assert ledger.get(f"/accounts/{v['account_id']}").json()["balance_minor"] == 50_000

def test_redeem_with_purpose(switch_stack):
    ledger, switch = switch_stack
    ledger.post("/accounts", json={"id": "school:x:main", "owner": "School", "kind": "bank",
                                   "opening_balance_minor": 0})
    v = _issue(switch, purpose="school_fees", max_single_minor=10_000,
               allowed_counterparties=["school:x:main"])
    r = switch.post(f"/ecedi/{v['voucher_id']}/redeem",
                    json={"redeemer": {"scheme": "bank", "id": "school:x:main"},
                          "amount_minor": 8_000, "purpose": "school_fees"}).json()
    assert r["status"] == "active" and r["remaining_minor"] == 42_000
    assert ledger.get("/accounts/school:x:main").json()["balance_minor"] == 8_000

def test_redeem_wrong_counterparty_blocked(switch_stack):
    ledger, switch = switch_stack
    ledger.post("/accounts", json={"id": "stranger:x", "owner": "Stranger", "kind": "bank",
                                   "opening_balance_minor": 0})
    v = _issue(switch, allowed_counterparties=["school:x:main"])
    r = switch.post(f"/ecedi/{v['voucher_id']}/redeem",
                    json={"redeemer": {"scheme": "bank", "id": "stranger:x"}, "amount_minor": 1_000})
    assert r.status_code == 409 and "counterparty_not_allowed" in r.json()["detail"]

def test_redeem_over_cap_blocked(switch_stack):
    ledger, switch = switch_stack
    v = _issue(switch, max_single_minor=1_000)
    r = switch.post(f"/ecedi/{v['voucher_id']}/redeem",
                    json={"redeemer": {"scheme": "wallet", "id": "wallet:mtn:main"},
                          "amount_minor": 5_000})
    assert r.status_code == 409 and "exceeds_max_single" in r.json()["detail"]

def test_redeem_wrong_purpose_blocked(switch_stack):
    ledger, switch = switch_stack
    v = _issue(switch, purpose="school_fees")
    r = switch.post(f"/ecedi/{v['voucher_id']}/redeem",
                    json={"redeemer": {"scheme": "wallet", "id": "wallet:mtn:main"},
                          "amount_minor": 1_000, "purpose": "groceries"})
    assert r.status_code == 409 and "purpose_not_allowed" in r.json()["detail"]

def test_redeem_to_zero_then_exhausted(switch_stack):
    ledger, switch = switch_stack
    v = _issue(switch, amount_minor=2_000)
    r1 = switch.post(f"/ecedi/{v['voucher_id']}/redeem",
                     json={"redeemer": {"scheme": "wallet", "id": "wallet:mtn:main"},
                           "amount_minor": 2_000}).json()
    assert r1["status"] == "redeemed"
    r2 = switch.post(f"/ecedi/{v['voucher_id']}/redeem",
                     json={"redeemer": {"scheme": "wallet", "id": "wallet:mtn:main"},
                           "amount_minor": 1_000})
    assert r2.status_code == 409

def test_expire_returns_to_issuer(switch_stack):
    ledger, switch = switch_stack
    v = _issue(switch, amount_minor=30_000)
    r = switch.post(f"/ecedi/{v['voucher_id']}/expire").json()
    assert r["status"] == "expired" and r["returned_minor"] == 30_000
    assert ledger.get("/accounts/ecedi:central:main").json()["balance_minor"] == 100_000_00
