#!/usr/bin/env python3
"""Export the OpenAPI contract each service serves, into api/ (checked in).

Run from the repo root after changing an endpoint:

    python scripts/export_openapi.py
"""
import json, os, sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "libs"))

from services.ledger.app import app as ledger_app
from services.switch.app import app as switch_app
from services.mojaloop.app import app as mojaloop_app

out = os.path.join(ROOT, "api")
os.makedirs(out, exist_ok=True)
for name, app in (("ledger", ledger_app), ("switch", switch_app), ("mojaloop", mojaloop_app)):
    spec = app.openapi()
    with open(os.path.join(out, f"{name}.json"), "w") as f:
        json.dump(spec, f, indent=2, sort_keys=True)
    print(f"api/{name}.json: {len(spec['paths'])} paths")
