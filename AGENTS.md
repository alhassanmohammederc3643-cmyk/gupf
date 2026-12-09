# Conventions for agents working on this repo

- Python 3.11+, stdlib-first: SQLite over an ORM dependency, xml.etree for ISO 20022, FastAPI for services.
- Every service: `app.py` (FastAPI) + `main.py` (uvicorn entry), `GET /health`.
- Money is integer minor units (pesewas) everywhere. Never floats.
- Entries must balance and be idempotent (`idem_key`). Tests assert both.
- New behavior gets a test in `tests/` before the PR.
- Branch + PR for any change; main is the reviewed trunk.
- No real credentials, keys, or personal data in the repo - rails are simulated.
