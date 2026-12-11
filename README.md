# GUPF — Ghana Unified Payment Fabric (reference implementation)

A buildable blueprint for a next-generation Ghanaian national payment fabric:
the proven GhIPSS DNA (central-bank oversight, bank + mobile-money
interoperability, instant GIP rails, biometric inclusion) extended with
e-Cedi/tokenised money, an AI-native agentic payment layer, multi-rail
intelligent routing, offline resilience and first-class PAPSS connectivity.

This repo is the **Python reference implementation** of that plan: a runnable
sandbox (ledger, switch, shared core) with tests for every phase. It is a
reference for builders, not a deployment of national infrastructure (that
remains with Bank of Ghana / GhIPSS).

## Repo map

```
db/schema.sql              Production data model (participants, accounts, double-entry ledger,
                           transfers, agents, policies, approvals, consents, audit log)
docs/blueprint.md          Full architecture: layers, money types, agentic controls, roadmap
docs/governance.md         Roles, liability, audit and kill-switch framework
docs/flows.md              End-to-end flows (normal transfer, agent payment + approval,
                           offline sync, cross-border)
docs/api/openapi.yaml      OpenAPI 3 contract for the switch, wallets and agent endpoints
libs/gupf_common           Shared core: ISO 20022 codec, agent policy engine + store, fraud
                           scoring, offline wallets, programmable e-Cedi, PAPSS corridors
services/ledger            Double-entry ledger: SQLite or PostgreSQL, idempotent entries, atomic
                           balanced posts, /reconciliation endpoint
services/switch            Core switch: multi-rail routing (GIP / GhanaPay / MMI / e-Cedi /
                           RTGS / PAPSS), request-to-pay, agent approvals, audit trail
services/mojaloop          Mojaloop corridor: FSPIOP-style adapter (parties, quotes, transfers,
                           callbacks) plus the simulated hub it talks to
services/core              Phase 0/1 Node.js sandbox, kept for reference
services/fraud             Phase 0/1 stdlib fraud hook (the Python switch scores in-process)
scripts/simulate.py        Participant simulator: N participants, M flows, value conservation
scripts/smoke.sh           End-to-end smoke test against a running stack
docker-compose.yml         One command: ledger + switch with persistent SQLite volumes
docker-compose.postgres.yml  Same stack on PostgreSQL (compose override, --profile free)
.github/workflows/ci.yml   Runs the Python test suite
```

## Quickstart

Python 3.11+:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest                            # the full suite, 51 tests
python scripts/simulate.py 8 40   # participant simulator: flows + value conservation
```

Run the stack locally:

```bash
LEDGER_DB=/tmp/ledger.db uvicorn services.ledger.app:app --port 8000
LEDGER_DB=/tmp/ledger.db SWITCH_DB=/tmp/switch.db \
LEDGER_URL=http://localhost:8000 uvicorn services.switch.app:app --port 8001
HUB_DB=/tmp/hub.db uvicorn services.mojaloop.hub:app --port 8003
ML_DB=/tmp/mojaloop.db uvicorn services.mojaloop.app:app --port 8002
```

Or everything at once with Docker:

```bash
docker compose up --build         # ledger :8000, switch :8001, mojaloop :8002 (hub :8003)
docker compose -f docker-compose.yml -f docker-compose.postgres.yml up --build   # on PostgreSQL
bash scripts/smoke.sh             # fund, pay, e-Cedi, PAPSS, Mojaloop, reconcile - end to end
```

### 60-second tour

Amounts are integer pesewas (GHS minor units): 100000 = GHS 1,000.00.

```bash
# 1. seed accounts (the ledger capital account is auto-created)
curl -X POST localhost:8000/accounts -d '{"id":"bank:gcb:main","owner":"GCB treasury","kind":"bank","opening_balance_minor":10000000}'
curl -X POST localhost:8000/accounts -d '{"id":"wallet:ama:main","owner":"Ama","kind":"wallet","opening_balance_minor":50000}'
curl -X POST localhost:8000/accounts -d '{"id":"wallet:kofi:main","owner":"Kofi","kind":"wallet"}'

# 2. pay through the switch: routes the rail, scores fraud, writes the audit trail
curl -X POST localhost:8001/transfers -d '{"debtor":{"scheme":"wallet","id":"wallet:ama:main"},"creditor":{"scheme":"wallet","id":"wallet:kofi:main"},"amount_minor":2500,"idem_key":"t1"}'

# 3. request-to-pay (Ama asks Kofi first), then fulfil it
curl -X POST localhost:8001/request-to-pay -d '{"debtor":{"scheme":"wallet","id":"wallet:kofi:main"},"creditor":{"scheme":"wallet","id":"wallet:ama:main"},"amount_minor":1200,"idem_key":"rtp1"}'
curl -X POST localhost:8001/request-to-pay/<rtp_id>/fulfil

# 4. conditional e-Cedi voucher, PAPSS corridor quote, offline issue/redeem
curl -X POST localhost:8001/ecedi/issue  -d '{"issuer":{"scheme":"ecedi","id":"ecedi:issuer:1"},"amount_minor":20000,"conditions":{"purpose":"school_fees"}}'
curl -X POST localhost:8001/papss/quote  -d '{"amount_minor":10000,"source_currency":"GHS","target_currency":"NGN"}'

# 5. cross-border over the Mojaloop corridor: who is behind the MSISDN, then send
curl -X POST localhost:8002/mojaloop/lookup    -d '{"type":"MSISDN","id":"2348012345678"}'
curl -X POST localhost:8002/mojaloop/quote     -d '{"payee_id":"2348012345678","amount_minor":10000,"source_currency":"GHS"}'
curl -X POST localhost:8002/mojaloop/transfer  -d '{"debtor":{"scheme":"wallet","id":"wallet:ama:main"},"payee_id":"2348012345678","amount_minor":2500,"source_currency":"GHS"}'

# 6. prove the books balance
curl localhost:8000/reconciliation
```

Agent payments: a policy rule (caps, allow-lists, approval threshold, kill
switch) lives in `gupf_common.policy_store` or behind `POLICY_URL`. A transfer
with `initiated_by: agent` is scored against the rule; anything above the
auto-approve threshold returns `pending` and waits:

```bash
curl -X POST localhost:8001/transfers/<transfer_id>/approve -d '{"approved":true,"approver":"ama"}'
```

## What is built vs specified

| Piece | State |
| --- | --- |
| Double-entry ledger, balances, idempotency, reconciliation | Working + tested |
| Multi-rail router (GIP / GhanaPay / MMI / e-Cedi / RTGS / PAPSS) | Working heuristics + tested |
| ISO 20022 (pain.001 / pacs.008 / pacs.002) | Working + tested |
| Agent Policy Engine (caps, allow-lists, kill switch, approvals) | Working + tested |
| Fraud scoring (in-process rules; swap for a trained model later) | Working + tested |
| Programmable e-Cedi (conditional vouchers: purpose locks, caps, expiry) | Working + tested |
| PAPSS cross-border corridors (quotes, FX legs, two-leg settlement) | Working + tested |
| Offline wallets (HMAC carry vouchers, escrowed pool, double-spend-proof) | Working + tested |
| Production schema, OpenAPI contract, governance model | Specified, ready to build against |
| Mojaloop corridor adapter (FSPIOP parties, quotes, transfers, callbacks, two-leg settlement) | Working + tested (simulated hub AND real-hub FSPIOP mode, 7 async tests) |

## Design invariants

- **The books cannot drift**: balances derive from double-entry entries; even
  opening balances post as capital entries, and `/reconciliation` proves it.
- **Agents live inside envelopes**: every agent payment passes the policy
  engine; anything above the auto-approve threshold waits for a human.
- **Every decision explains itself**: routing, policy and fraud outcomes all
  carry human-readable reasons and land in the audit log.
- **Central-bank finality stays central**: high value settles RTGS-style;
  the fabric routes, it does not replace the central bank.

See `docs/blueprint.md` for the full picture and the phased path.

## Phases shipped

- **Phase 0/1 - foundation**: ledger, switch, routing, ISO 20022, agent policy engine, fraud scoring, request-to-pay.
- **Phase 2 - participants and flows**: participant simulator (`python scripts/simulate.py`), P2P and P2B flows, value-conservation checks.
- **Phase 3 - programmable money + cross-border**: conditional e-Cedi vouchers (`/ecedi/issue|redeem|expire`: purpose locks, per-spend caps, counterparty allow-lists, expiry), PAPSS corridors (`/papss/quote|send`: FX legs, purpose codes, two-leg settlement).
- **Phase 4 - offline + hardening**: offline wallets (`/offline/issue|redeem`): HMAC-signed carry vouchers, escrowed pool, ledger idempotency defeats double spend.
- **Phase 5 - operations**: Dockerfiles + compose for the Python stack with persisted SQLite, `/reconciliation` endpoint, `scripts/smoke.sh`, deterministic fraud-test seam (`GUPF_FRAUD_HOUR`).
- **Phase 7 - cross-border over Mojaloop**: `services/mojaloop` adapter speaks FSPIOP-style parties / quotes / transfers with hub callbacks, settles every committed transfer in two ledger legs (`ml:fx:*` floats), and reuses the PAPSS demo rates so both corridors agree. `ML_HUB_URL` empty runs the simulated hub synchronously. Point it at a real Mojaloop connector and the adapter goes FSPIOP-native: signed interoperability headers, async 202s, party/quote/transfer callbacks, error and abort handling, with settlement still in two ledger legs on transfer fulfilment. `tests/test_fspiop.py` runs the async chain against a fake hub that answers like a real connector.
- **Phase 6 - storage & contract**: PostgreSQL behind the same SQL path (set `LEDGER_DB` / `SWITCH_DB` to a `postgres://` URL; pg8000 driver, sqlite3-compatible adapter in `libs/gupf_common/db.py`), checked-in OpenAPI contract via `scripts/export_openapi.py`.

Everything is still a reference implementation: rails simulated, plumbing real.


## Storage: SQLite or PostgreSQL

Both services read their database from one env var (`LEDGER_DB`, `SWITCH_DB`).
A plain path is SQLite (default, zero deps); a `postgres://` or
`postgresql://` URL switches the same SQL to Postgres through the adapter in
`libs/gupf_common/db.py` (pg8000). Same placeholders, same row access, same
constraint errors, so there is exactly one code path. Postgres-backed flows
are integration-tested in `tests/test_postgres.py` (skipped when no server
is reachable; `GUPF_PG_URL` overrides the address).

## API contract

`api/ledger.json` and `api/switch.json` are the checked-in OpenAPI specs the
services actually serve (`/openapi.json` on each port). After changing an
endpoint, regenerate with `python scripts/export_openapi.py`.
