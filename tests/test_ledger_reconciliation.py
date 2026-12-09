def test_reconciliation_balanced_after_posts(ledger_client):
    ledger_client.post("/accounts", json={"id": "a", "owner": "A", "opening_balance_minor": 1000})
    ledger_client.post("/accounts", json={"id": "b", "owner": "B"})
    ledger_client.post("/entries", json={
        "idem_key": "k1",
        "lines": [{"account_id": "a", "direction": "debit", "amount_minor": 400},
                  {"account_id": "b", "direction": "credit", "amount_minor": 400}]})
    r = ledger_client.get("/reconciliation").json()
    assert r["balanced"] is True
    # opening entry (capital debit 1000 + credit 1000) plus the transfer entry
    assert r["debit_minor_total"] == 1400
    assert r["credit_minor_total"] == 1400
    assert r["accounts"] == 3  # a, b and the auto-created capital account
    assert r["entries"] == 2
