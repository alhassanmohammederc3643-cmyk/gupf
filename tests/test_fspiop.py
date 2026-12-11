"""Real-hub mode: FSPIOP headers, 202 + async callback chain, settlement on
transfer fulfilment. The fake hub answers like a real Mojaloop connector."""
import json
import pytest

from fastapi import FastAPI, Request

HUB_REQUESTS: list = []

def fake_hub():
    app = FastAPI()
    quotes: dict = {}

    @app.get("/parties/MSISDN/{pid}")
    def party(pid: str):
        HUB_REQUESTS.append(("GET", f"/parties/MSISDN/{pid}"))
        return {}

    @app.post("/quotes")
    async def create_quote(request: Request):
        body = await request.json()
        HUB_REQUESTS.append(("POST", "/quotes", body))
        return {}

    @app.post("/transfers")
    async def create_transfer(request: Request):
        body = await request.json()
        HUB_REQUESTS.append(("POST", "/transfers", body))
        return {}
    return app

@pytest.fixture()
def real_stack(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGER_DB", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("ML_DB", str(tmp_path / "ml.db"))
    monkeypatch.setenv("LEDGER_URL", "asgi:ledger")
    monkeypatch.setenv("ML_HUB_URL", "http://hub.example")
    HUB_REQUESTS.clear()
    import services.mojaloop.app as a
    from fastapi.testclient import TestClient
    a._FSPIOP_CLIENT.clear()
    client = TestClient(fake_hub(), base_url="http://hub.example")
    monkeypatch.setattr(a, "_hub_fspiop_client", lambda: client)
    from services.ledger.app import app as ledger_app
    ledger = TestClient(ledger_app)
    ml = TestClient(a.app)
    assert ledger.post("/accounts", json={"id": "wallet:mtn:main", "owner": "MTN MoMo float",
                                          "kind": "wallet", "opening_balance_minor": 100_000_00}).status_code == 201
    return ledger, ml

def test_fspiop_headers_shape():
    from gupf_common import fspiop
    h = fspiop.headers("quotes", "gupf", "zenithng")
    assert h["FSPIOP-Source"] == "gupf" and h["FSPIOP-Destination"] == "zenithng"
    assert h["Content-Type"].startswith("application/vnd.interoperability.quotes+json")
    assert h["Date"].endswith("GMT")

def test_health_reports_mode(real_stack):
    ledger, ml = real_stack
    assert ml.get("/health").json()["mode"] == "fspiop"

def test_lookup_pending_until_callback(real_stack):
    ledger, ml = real_stack
    r = ml.post("/mojaloop/lookup", json={"type": "MSISDN", "id": "2348012345678"}).json()
    assert r["status"] == "pending"
    assert HUB_REQUESTS[0][0] == "GET"
    cb = ml.put("/callbacks/parties/MSISDN/2348012345678",
                json={"party": {"partyIdInfo": {"partyIdType": "MSISDN", "partyIdentifier": "2348012345678",
                                                 "fspId": "zenithng", "currency": "NGN"},
                                "name": "Zenith Bank Nigeria"}}).json()
    assert cb["ok"]
    again = ml.post("/mojaloop/lookup", json={"type": "MSISDN", "id": "2348012345678"}).json()
    assert again["dfsp"] == "zenithng" and again["currency"] == "NGN"

def test_transfer_async_chain_settles_on_fulfilment(real_stack):
    ledger, ml = real_stack
    r = ml.post("/mojaloop/transfer", json={
        "debtor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "payee_id": "2348012345678", "amount_minor": 10_000,
        "source_currency": "GHS"}).json()
    assert r["status"] == "pending" and r["state"] == "pending_party"
    assert ledger.get("/accounts/wallet:mtn:main").json()["balance_minor"] == 100_000_00

    # hub answers the party lookup; the adapter kicks the quote itself
    ml.put("/callbacks/parties/MSISDN/2348012345678",
           json={"party": {"partyIdInfo": {"partyIdType": "MSISDN", "partyIdentifier": "2348012345678",
                                           "fspId": "zenithng", "currency": "NGN"},
                           "name": "Zenith Bank Nigeria"}})
    rec = ml.get(f"/transfers/{r['transfer_id']}").json()
    assert rec["state"] == "pending_quote"
    quote_body = next(x for x in HUB_REQUESTS if x[1] == "/quotes")[2]
    assert quote_body["quoteId"].startswith("qt_") and quote_body["payer"]["fspId"] == "gupf"
    qid = rec["quote_id"]

    # quote fulfilment arrives; the adapter sends the transfer request
    fulfil = {"quoteId": qid,
              "transferAmount": {"currency": "NGN", "amount": "2150.00"},
              "payeeFsp": "zenithng",
              "ilpPacket": "eyJkZXN0aW5hdGlvbiI6ICJkZnNwLnplbnBpdGhuZyJ9",
              "condition": "c" * 64}
    ml.put(f"/callbacks/quotes/{qid}/fulfil", json=fulfil)
    rec = ml.get(f"/transfers/{r['transfer_id']}").json()
    assert rec["state"] == "pending_transfer" and rec["hub_transfer_id"].startswith("tr_")
    transfer_body = next(x for x in HUB_REQUESTS if x[1] == "/transfers")[2]
    assert transfer_body["quoteId"] == qid and transfer_body["amount"]["amount"] == "2150.00"

    # transfer fulfilment settles both ledger legs
    ml.put(f"/callbacks/transfers/{rec['hub_transfer_id']}/fulfil",
           json={"completedTimestamp": "2026-12-10T18:00:00.000Z", "fulfilment": "f" * 64})
    rec = ml.get(f"/transfers/{r['transfer_id']}").json()
    assert rec["status"] == "settled" and rec["reason"] == "hub_committed"
    assert ledger.get("/accounts/wallet:mtn:main").json()["balance_minor"] == 100_000_00 - 10_050
    assert ledger.get("/accounts/ml:fx:GHS").json()["balance_minor"] == 10_050
    assert ledger.get("/accounts/ml:fx:NGN").json()["balance_minor"] == -215_000
    assert ledger.get("/accounts/bank:zenith:ngn").json()["balance_minor"] == 215_000
    assert ledger.get("/reconciliation").json()["balanced"]

def test_quote_error_fails_cleanly(real_stack):
    ledger, ml = real_stack
    r = ml.post("/mojaloop/transfer", json={
        "debtor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "payee_id": "2348012345678", "amount_minor": 5_000,
        "source_currency": "GHS"}).json()
    ml.put("/callbacks/parties/MSISDN/2348012345678",
           json={"party": {"partyIdInfo": {"fspId": "zenithng", "currency": "NGN"}, "name": "Zenith"}})
    qid = ml.get(f"/transfers/{r['transfer_id']}").json()["quote_id"]
    ml.put(f"/callbacks/quotes/{qid}/error",
           json={"errorInformation": {"errorCode": "PDPY", "errorDescription": "id not found"}})
    rec = ml.get(f"/transfers/{r['transfer_id']}").json()
    assert rec["status"] == "failed" and rec["reason"] == "PDPY"
    assert ledger.get("/accounts/wallet:mtn:main").json()["balance_minor"] == 100_000_00

def test_known_dfsp_credits_registry_account(real_stack):
    ledger, ml = real_stack
    ledger.post("/accounts", json={"id": "bank:zenith:ngn", "owner": "Zenith NGN",
                                   "kind": "bank", "currency": "NGN"})
    r = ml.post("/mojaloop/transfer", json={
        "debtor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "payee_id": "2348012345678", "amount_minor": 2_000,
        "source_currency": "GHS"}).json()
    ml.put("/callbacks/parties/MSISDN/2348012345678",
           json={"party": {"partyIdInfo": {"fspId": "zenithng", "currency": "NGN"}, "name": "Zenith"}})
    qid = ml.get(f"/transfers/{r['transfer_id']}").json()["quote_id"]
    ml.put(f"/callbacks/quotes/{qid}/fulfil",
           json={"quoteId": qid, "transferAmount": {"currency": "NGN", "amount": "430.00"},
                 "payeeFsp": "zenithng", "ilpPacket": "x", "condition": "y" * 64})
    rec = ml.get(f"/transfers/{r['transfer_id']}").json()
    ml.put(f"/callbacks/transfers/{rec['hub_transfer_id']}/fulfil", json={})
    assert ledger.get("/accounts/bank:zenith:ngn").json()["balance_minor"] == 43_000

def test_idempotent_replay_in_real_mode(real_stack):
    ledger, ml = real_stack
    body = {"debtor": {"scheme": "wallet", "id": "wallet:mtn:main"},
            "payee_id": "2348087654321", "amount_minor": 1_000,
            "source_currency": "GHS", "idem_key": "same"}
    first = ml.post("/mojaloop/transfer", json=body).json()
    second = ml.post("/mojaloop/transfer", json=body).json()
    assert first["transfer_id"] == second["transfer_id"]
    sends = [x for x in HUB_REQUESTS if x[0] == "GET"]
    assert len(sends) == 1  # one party lookup, not one per replay
