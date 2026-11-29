# GUPF - Ghana Unified Payment Fabric (reference implementation)

A modular, AI-native, multi-money payment fabric blueprint, built from the
"GhIPSS Next" design conversation (Grok, Nov 2026). It is a **reference
implementation**, not production infrastructure: rails are simulated, but the
plumbing - double-entry settlement, ISO 20022 messages, agent policy gates,
fraud scoring, idempotency - is real and testable.

## What is in the box

| Service | Port | What it does |
| --- | --- | --- |
| `services/ledger` | 8000 | Double-entry ledger. SQLite WAL, idempotent entries, atomic balanced posts, opening balances. |
| `services/switch` | 8001 | Core switch. Multi-rail routing (GIP / GhanaPay / MMI / e-Cedi), pain.001 + pacs.008 + pacs.002 handling, request-to-pay, agent holds on a suspense account. |
| `services/agent_policy` | 8002 | Agent Policy Engine. Per-agent rules (max single, daily limit, approval threshold, rail + counterparty allow-lists), daily spend tracking, full audit trail. |
| `services/fraud` | 8003 | Rules-based fraud scoring (velocity, new counterparty, large amounts, odd hours). Same API later for a trained model. |

Rails are simulated adapters over one shared ledger. `gip` = bank-linked
instant transfer, `mmi` = wallet-to-wallet interoperability, `ecedi` = central
bank money, `ghanapay` = wallet feature rail. Routing is automatic from the
participant schemes and can be overridden per request.

## Agent-initiated payments (the interesting part)

An agent-initiated transfer goes through three gates before settlement:

1. **Fraud gate** - high band rejects outright.
2. **Policy gate** - rail and counterparty allow-lists, max-single and daily limits.
3. **Approval gate** - above the threshold the switch debits the debtor, parks
   the credit on a suspense account, and marks the transfer `pending` until a
   human calls `POST /transfers/{id}/approve`. Approval releases the hold;
   denial reverses it.

Daily spend is recorded once per idempotency key, so approvals never
double-count.

## Quickstart

```bash
pip install -e ".[dev]"
uvicorn services.ledger.app:app --port 8000 &
uvicorn services.switch.app:app --port 8001 &
# policy + fraud run in-process by default; set POLICY_URL / FRAUD_URL to run them standalone

curl -X POST localhost:8000/accounts -H 'content-type: application/json' \
  -d '{"id":"bank:gcb:main","owner":"GCB","opening_balance_minor":10000000}'
curl -X POST localhost:8001/transfers -H 'content-type: application/json' \
  -d '{"debtor":{"scheme":"bank","id":"bank:gcb:main"},"creditor":{"scheme":"wallet","id":"wallet:mtn:main"},"amount_minor":5000,"idem_key":"demo-1"}'
```

Or `docker compose up` for all four services. `pytest` runs the suite.

## Phase mapping (Grok blueprint, weeks ignored per instruction)

- Phase 0 (foundation): ledger, ISO 20022 subset, participants - done.
- Phase 1 (interoperability): multi-rail routing, P2P / P2B / request-to-pay, participant simulation - done.
- Phase 2 (intelligence + agentic): policy engine, fraud rules, agent holds - done as skeletons; swap the fraud `score()` for a trained model without changing the API.
- Phase 3 (advanced money): e-Cedi participant type exists; tokenised deposits, programmable escrow/split and a PAPSS connector are stubs for the next PR.
- Phase 4 (hardening): offline wallets, chaos/load testing, quantum-resistant options - not started.

`docs/architecture.md` carries the layered diagram and design notes.
