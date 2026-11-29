#!/usr/bin/env python3
"""CLI wrapper: run the participant simulator against a fresh in-process stack."""
import os, sys, tempfile, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "libs"))

tmp = tempfile.mkdtemp()
os.environ.update(LEDGER_DB=tmp + "/ledger.db", SWITCH_DB=tmp + "/switch.db",
                  POLICY_DB=tmp + "/policy.db", LEDGER_URL="asgi:ledger",
                  POLICY_URL="", FRAUD_URL="")

from fastapi.testclient import TestClient
from services.ledger.app import app as ledger_app
from services.switch.app import app as switch_app
from gupf_common import simulate

ledger, switch = TestClient(ledger_app), TestClient(switch_app)
n = int(sys.argv[1]) if len(sys.argv) > 1 else 8
flows = int(sys.argv[2]) if len(sys.argv) > 2 else 40
print(json.dumps(simulate.run_simulation(ledger, switch, n_participants=n, n_flows=flows), indent=2))
