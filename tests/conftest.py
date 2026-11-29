import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "services"))

import pytest

@pytest.fixture()
def ledger_client(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGER_DB", str(tmp_path / "ledger.db"))
    from fastapi.testclient import TestClient
    from services.ledger.app import app
    return TestClient(app)

@pytest.fixture()
def switch_stack(tmp_path, monkeypatch):
    """Ledger + switch + policy in one process, pointed at a temp DB each."""
    monkeypatch.setenv("LEDGER_DB", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("SWITCH_DB", str(tmp_path / "switch.db"))
    monkeypatch.setenv("POLICY_DB", str(tmp_path / "policy.db"))
    monkeypatch.setenv("LEDGER_URL", "asgi:ledger")
    monkeypatch.setenv("POLICY_URL", "")
    monkeypatch.setenv("FRAUD_URL", "")
    from fastapi.testclient import TestClient
    from services.ledger.app import app as ledger_app
    from services.switch.app import app as switch_app
    ledger = TestClient(ledger_app)
    switch = TestClient(switch_app)
    for pid, owner, kind in [
        ("bank:gcb:main", "GCB Bank treasury", "bank"),
        ("wallet:mtn:main", "MTN MoMo float", "wallet"),
        ("wallet:telecel:main", "Telecel Cash float", "wallet"),
        ("ecedi:central:main", "e-Cedi central float", "ecedi"),
        ("gupf:suspense:main", "Suspense", "expense"),
    ]:
        assert ledger.post("/accounts", json={"id": pid, "owner": owner, "kind": kind,
                                              "opening_balance_minor": 100_000_00}).status_code == 201
    return ledger, switch
