"""PostgreSQL backend: the same services against a real Postgres URL.

Skips cleanly when no Postgres is reachable (e.g. CI without a pg service);
run with one available via GUPF_PG_URL, or docker compose up the postgres
override in docker-compose.postgres.yml.
"""
import os
import sys
from urllib.parse import urlparse

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "libs"))

PG_URL = os.environ.get("GUPF_PG_URL", "postgresql://gupf@127.0.0.1:5433/gupf")
_TABLES = ("entry_lines", "entries", "accounts", "transfers", "participants", "rtp", "ecedi_vouchers")


def _pg_open():
    import pg8000.dbapi as pg
    u = urlparse(PG_URL)
    return pg.connect(user=u.username or "postgres", password=u.password or "",
                      host=u.hostname or "127.0.0.1", port=u.port or 5432,
                      database=(u.path or "/postgres").lstrip("/"))


try:
    _c = _pg_open(); _c.close(); _PG = True
except Exception:
    _PG = False

pytestmark = pytest.mark.skipif(not _PG, reason="no PostgreSQL reachable")


@pytest.fixture()
def pg_stack(tmp_path, monkeypatch):
    import services.ledger.app as ledger_mod
    import services.switch.app as switch_mod
    with _pg_open() as raw:
        for t in _TABLES:
            raw.cursor().execute(f"DROP TABLE IF EXISTS {t}")
        raw.commit()
    ledger_mod._INITED.clear()
    switch_mod._INITED.clear()
    monkeypatch.setenv("LEDGER_DB", PG_URL)
    monkeypatch.setenv("SWITCH_DB", PG_URL)
    monkeypatch.setenv("POLICY_DB", str(tmp_path / "policy.db"))
    monkeypatch.setenv("LEDGER_URL", "asgi:ledger")
    monkeypatch.setenv("POLICY_URL", "")
    monkeypatch.setenv("FRAUD_URL", "")
    from fastapi.testclient import TestClient
    ledger, switch = TestClient(ledger_mod.app), TestClient(switch_mod.app)
    for pid, owner, kind in [("bank:gcb:main", "GCB Bank treasury", "bank"),
                             ("wallet:mtn:main", "MTN MoMo float", "wallet"),
                             ("wallet:telecel:main", "Telecel Cash float", "wallet"),
                             ("gupf:suspense:main", "Suspense", "expense")]:
        assert ledger.post("/accounts", json={"id": pid, "owner": owner, "kind": kind,
                                              "opening_balance_minor": 100_000_00}).status_code == 201
    return ledger, switch


def test_postgres_full_flow(pg_stack):
    ledger, switch = pg_stack
    r = switch.post("/transfers", json={
        "debtor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "creditor": {"scheme": "wallet", "id": "wallet:telecel:main"},
        "amount_minor": 2_500, "idem_key": "pg-t1"}).json()
    assert r["status"] == "settled" and r["rail"] == "mmi"
    dup = switch.post("/transfers", json={
        "debtor": {"scheme": "wallet", "id": "wallet:mtn:main"},
        "creditor": {"scheme": "wallet", "id": "wallet:telecel:main"},
        "amount_minor": 2_500, "idem_key": "pg-t1"}).json()
    assert dup["transfer_id"] == r["transfer_id"]
    rec = ledger.get("/reconciliation").json()
    assert rec["balanced"] is True
    # the data really lives in Postgres, not in a stray sqlite file
    with _pg_open() as raw:
        cur = raw.cursor()
        cur.execute("SELECT COUNT(*) FROM accounts")
        assert cur.fetchone()[0] >= 5
        cur.execute("SELECT COUNT(*) FROM transfers")
        assert cur.fetchone()[0] == 1


def test_ledger_idem_key_idempotent_on_postgres(pg_stack):
    ledger, _ = pg_stack
    body = {"lines": [{"account_id": "wallet:mtn:main", "direction": "debit", "amount_minor": 100},
                      {"account_id": "wallet:telecel:main", "direction": "credit", "amount_minor": 100}],
            "idem_key": "pg-e1"}
    r1 = ledger.post("/entries", json=body).json()
    r2 = ledger.post("/entries", json=body).json()
    assert r1["duplicate"] is False and r2["duplicate"] is True and r2["entry_id"] == r1["entry_id"]
