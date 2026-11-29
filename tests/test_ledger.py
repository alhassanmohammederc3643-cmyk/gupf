def test_balanced_entry_and_idempotency(ledger_client):
    ledger_client.post("/accounts", json={"id": "a", "owner": "A", "opening_balance_minor": 1000})
    ledger_client.post("/accounts", json={"id": "b", "owner": "B"})
    r = ledger_client.post("/entries", json={
        "idem_key": "k1",
        "lines": [{"account_id": "a", "direction": "debit", "amount_minor": 250},
                  {"account_id": "b", "direction": "credit", "amount_minor": 250}]})
    assert r.status_code == 201 and r.json()["duplicate"] is False
    r2 = ledger_client.post("/entries", json={
        "idem_key": "k1",
        "lines": [{"account_id": "a", "direction": "debit", "amount_minor": 250},
                  {"account_id": "b", "direction": "credit", "amount_minor": 250}]})
    assert r2.json()["duplicate"] is True
    assert ledger_client.get("/accounts/a").json()["balance_minor"] == 750
    assert ledger_client.get("/accounts/b").json()["balance_minor"] == 250

def test_unbalanced_rejected(ledger_client):
    ledger_client.post("/accounts", json={"id": "a", "owner": "A"})
    ledger_client.post("/accounts", json={"id": "b", "owner": "B"})
    r = ledger_client.post("/entries", json={
        "lines": [{"account_id": "a", "direction": "debit", "amount_minor": 100},
                  {"account_id": "b", "direction": "credit", "amount_minor": 90}]})
    assert r.status_code == 422

def test_history(ledger_client):
    ledger_client.post("/accounts", json={"id": "a", "owner": "A", "opening_balance_minor": 500})
    h = ledger_client.get("/accounts/a/history").json()
    assert any(x["direction"] == "credit" and x["amount_minor"] == 500 for x in h)
