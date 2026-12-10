"""Mojaloop corridor: lookup, quote, transfer, callback handling, idempotency."""
import pytest

@pytest.fixture()
def ml_stack(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGER_DB", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("ML_DB", str(tmp_path / "ml.db"))
    monkeypatch.setenv("LEDGER_URL", "asgi:ledger")
    monkeypatch.setenv("ML_HUB_URL", "")
    from fastapi.testclient import TestClient
    from services.ledger.app import app as ledger_app
    from services.mojaloop.app import app as adapter_app
    ledger = TestClient(ledger_app)
    ml = TestClient(adapter_app)
    assert ledger.post("/accounts", json={"id": "wallet:mtn:main", "owner": "MTN MoMo float",
                                          "kind": "wallet", "opening_balance_minor": 100_000_00}).status_code == 201
    assert ledger.post("/accounts", json={"id": "wallet:telecel:main", "owner": "Telecel Cash float",
                                          "kind": "wallet", "opening_balance_minor": 50_000_00}).status_code == 201
    return ledger, ml

def test_hub_parties_and_dfsp_registry():
    from fastapi.testclient import TestClient
    from services.mojaloop.hub import app as hub_app
    hub = TestClient(hub_app)
    names = [d["dfsp"] for d in hub.get("/dfsp").json()]
    assert set(names) >= {"gcb", "mtn", "zenithng", "kuda"}
    p = hub.get("/parties/MSISDN/2348012345678").json()
    assert p["dfsp"] == "zenithng" and p["currency"] == "NGN"
    assert hub.get("/parties/MSISDN/000").status_code == 404

def test_lookup(ml_stack):
    ledger, ml = ml_stack
    r = ml.post("/mojaloop/lookup", json={"type": "MSISDN", "id": "2348087654321"}).json()
    assert r["dfsp"] == "kuda"
    assert ml.post("/mojaloop/lookup", json={"type": "MSISDN", "id": "000"}).status_code == 404

def test_quote_matches_papss_rates(ml_stack):
    ledger, ml = ml_stack
    from gupf_common import papss
    q = ml.post("/mojaloop/quote", json={"payee_id": "2348012345678", "amount_minor": 10_000,
                                         "source_currency": "GHS"}).json()
    expect = papss.quote(10_000, "GHS", "NGN")
    assert q["converted_minor"] == expect["converted_minor"] == 215_000
    assert q["fee_minor"] == expect["fee_minor"] == 50
    assert q["quote_id"].startswith("qt_") and q["condition"]

def test_transfer_two_legs_and_reconciliation(ml_stack):
    ledger, ml = ml_stack
    ledger.post("/accounts", json={"id": "bank:zenith:ngn", "owner": "Zenith NGN",
                                   "kind": "bank", "currency": "NGN"})
    r = ml.post("/mojaloop/transfer", json={
        "debtor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "payee_id": "2348012345678", "amount_minor": 10_000,
        "source_currency": "GHS"}).json()
    assert r["status"] == "settled" and r["payee_dfsp"] == "zenithng"
    assert r["hub_transfer_id"].startswith("tr_")
    # debtor pays amount + 50 bps fee; hub floats and creditor carry the legs
    assert ledger.get("/accounts/wallet:mtn:main").json()["balance_minor"] == 100_000_00 - 10_050
    assert ledger.get("/accounts/ml:fx:GHS").json()["balance_minor"] == 10_050
    assert ledger.get("/accounts/ml:fx:NGN").json()["balance_minor"] == -215_000
    assert ledger.get("/accounts/bank:zenith:ngn").json()["balance_minor"] == 215_000
    assert ledger.get("/reconciliation").json()["balanced"]

def test_transfer_idempotent_replay(ml_stack):
    ledger, ml = ml_stack
    body = {"debtor": {"scheme": "wallet", "id": "wallet:mtn:main"},
            "payee_id": "2348012345678", "amount_minor": 5_000,
            "source_currency": "GHS", "idem_key": "same-key"}
    first = ml.post("/mojaloop/transfer", json=body).json()
    second = ml.post("/mojaloop/transfer", json=body).json()
    assert first["transfer_id"] == second["transfer_id"]
    assert ledger.get("/accounts/wallet:mtn:main").json()["balance_minor"] == 100_000_00 - 5_000 - round(5_000 * 50 / 10_000)

def test_same_currency_corridor_has_no_fx(ml_stack):
    ledger, ml = ml_stack
    r = ml.post("/mojaloop/transfer", json={
        "debtor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "payee_id": "233203333333", "amount_minor": 2_000,
        "source_currency": "GHS"}).json()
    assert r["status"] == "settled" and r["target_currency"] == "GHS"
    assert ledger.get("/accounts/wallet:telecel:main").json()["balance_minor"] == 50_000_00 + 2_000
    assert ledger.get("/accounts/wallet:mtn:main").json()["balance_minor"] == 100_000_00 - 2_000

def test_unknown_payee_rejected(ml_stack):
    ledger, ml = ml_stack
    r = ml.post("/mojaloop/transfer", json={
        "debtor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "payee_id": "999", "amount_minor": 100})
    assert r.status_code == 400
    assert ledger.get("/accounts/wallet:mtn:main").json()["balance_minor"] == 100_000_00

def test_hub_rejects_quote_replay(ml_stack):
    from fastapi.testclient import TestClient
    from services.mojaloop.hub import app as hub_app
    hub = TestClient(hub_app)
    q = ml_stack[1].post("/mojaloop/quote", json={"payee_id": "2348087654321", "amount_minor": 1_000,
                                                  "source_currency": "GHS"}).json()
    ok = hub.post("/transfers", json={"quote_id": q["quote_id"], "amount_minor": 1_000})
    assert ok.status_code == 201 and ok.json()["state"] == "COMMITTED"
    replay = hub.post("/transfers", json={"quote_id": q["quote_id"], "amount_minor": 1_000})
    assert replay.status_code == 409
    wrong = hub.post("/transfers", json={"quote_id": q["quote_id"], "amount_minor": 999_999})
    assert wrong.status_code in (404, 409)  # quote already consumed

def test_callbacks_record_and_close(ml_stack):
    ledger, ml = ml_stack
    ledger.post("/accounts", json={"id": "bank:zenith:ngn", "owner": "Zenith NGN",
                                   "kind": "bank", "currency": "NGN"})
    r = ml.post("/mojaloop/transfer", json={
        "debtor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "payee_id": "2348012345678", "amount_minor": 500,
        "source_currency": "GHS"}).json()
    hub_id = r["hub_transfer_id"]
    qcb = ml.put(f"/callbacks/quotes/{r['quote_id']}/fulfil", json={"note": "quote done"})
    assert qcb.json()["ok"]
    assert ml.put(f"/callbacks/transfers/{hub_id}/fulfil", json={"state": "COMMITTED"}).json()["ok"]
    rec = ml.get(f"/transfers/{r['transfer_id']}").json()
    assert rec["status"] == "settled" and len(rec["callbacks"]) == 2
    assert {c["kind"] for c in rec["callbacks"]} == {"quote", "transfer"}
