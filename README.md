# GUPF — Ghana Unified Payment Fabric (reference implementation)

A buildable blueprint for a next-generation Ghanaian national payment fabric:
the proven GhIPSS DNA (central-bank oversight, bank + mobile-money
interoperability, instant GIP rails, biometric inclusion) extended with
e-Cedi/tokenised money, an AI-native agentic payment layer, multi-rail
intelligent routing, offline resilience and first-class PAPSS connectivity.

This repo is the **Phase 0/1 foundation** of the plan: a runnable sandbox
core plus the full architecture, data model, API contract and governance
model. It is a reference implementation for builders, not a deployment of
national infrastructure (that remains with Bank of Ghana / GhIPSS).

## Repo map

```
db/schema.sql              Production data model (participants, accounts, double-entry ledger,
                           transfers, agents, policies, approvals, consents, audit log)
docs/blueprint.md          Full architecture: layers, money types, agentic controls, roadmap
docs/governance.md         Roles, liability, audit and kill-switch framework
docs/flows.md              End-to-end flows (normal transfer, agent payment + approval,
                           offline sync, cross-border)
docs/api/openapi.yaml      OpenAPI 3 contract for the switch, wallets and agent endpoints
services/core              Zero-dependency Node.js switch: ledger + router + policy engine + API
services/fraud             Stdlib-only Python fraud scoring hook (ML-shaped interface)
docker-compose.yml         One-command sandbox: core + fraud + Postgres with schema loaded
.github/workflows/ci.yml   Runs the test suites
```

## Quickstart

No dependencies needed for the core (Node 20+) and fraud (Python 3.10+):

```bash
# terminal 1
python3 services/fraud/fraud_service.py        # fraud hook on :8090

# terminal 2
cd services/core && npm start                  # switch API on :8080

# tests
cd services/core && npm test
```

Or everything at once with Docker:

```bash
docker compose up --build
```

### 60-second tour

```bash
# 1. participants + accounts
curl -X POST localhost:8080/participants -d '{"name":"Demo Bank","kind":"bank"}'
curl -X POST localhost:8080/accounts -d '{"participantId":"<bank>","type":"settlement","overdraftAllowed":true}'
curl -X POST localhost:8080/accounts -d '{"participantId":"<bank>","type":"bank","holder":"Alice"}'
curl -X POST localhost:8080/accounts -d '{"participantId":"<bank>","type":"wallet","holder":"Bob"}'

# 2. fund Alice (sandbox settlement account), then pay Bob
curl -X POST localhost:8080/transfers -d '{"debtorAccountId":"<settlement>","creditorAccountId":"<alice>","amount":100000}'
curl -X POST localhost:8080/transfers -d '{"debtorAccountId":"<alice>","creditorAccountId":"<bob>","amount":25000}'

# 3. register an AI agent with a policy envelope, then let it pay
curl -X POST localhost:8080/agents -d '{"ownerAccountId":"<alice>","label":"MINI","policy":{"maxPerTx":50000,"requireApprovalAbove":10000}}'
curl -X POST localhost:8080/transfers -d '{"debtorAccountId":"<alice>","creditorAccountId":"<bob>","amount":15000,"agentId":"<agent>"}'
# -> 202 PENDING_APPROVAL (above auto-approve threshold)
curl -X POST localhost:8080/transfers/<id>/approve -d '{"approver":"alice"}'
```

Amounts are integer pesewas (GHS minor units): 100000 = GHS 1,000.00.

## What is built vs specified

| Piece | State |
| --- | --- |
| Double-entry ledger, balances, approval flow | Working + tested |
| Multi-rail router (GIP / GhanaPay / MMI / e-Cedi / RTGS / PAPSS) | Working heuristics + tested |
| Agent Policy Engine (caps, allow-lists, kill switch) | Working + tested |
| Fraud scoring interface | Working heuristic stub (swap in ML) |
| Production schema, OpenAPI contract, governance model | Specified, ready to build against |
| ISO 20022 parser, Mojaloop adapter, e-Cedi ledger, offline sync | Specified in blueprint; next build targets |
| Real Mojaloop deployment | See docs/blueprint.md §8 — use upstream Mojaloop sandboxes |

## Design invariants

- **The books cannot drift**: balances derive from double-entry entries.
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

Everything is still a reference implementation: rails simulated, plumbing real.
