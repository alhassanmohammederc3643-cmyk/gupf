# GUPF Governance, Liability & Agent Control Model

## Roles

| Role | Powers | Cannot |
| --- | --- | --- |
| Operator (BoG / GhIPSS) | Set standards, certify participants, run settlement, halt rails | Move end-user funds directly |
| Participant (bank, MMO, fintech) | Serve customers, hold float, connect via certified APIs | Change settlement rules, see other participants' customer data |
| Agent owner (person/business) | Register AI agents, set policy envelopes, approve/reject, kill | Exceed their own account authority |
| AI agent | Initiate payments inside its envelope | Act outside policy, self-modify policy, spend during kill switch |

## Agent control framework

1. **Policy envelope** (per agent, set by owner): per-transaction cap,
   daily cap, auto-approve threshold, allowed rails, payee allow/block
   lists. Implemented in `services/core/src/policy.js`.
2. **Approval gates**: any payment above the auto-approve threshold parks
   as `PENDING_APPROVAL`; no money moves until a human approves. Approval
   and rejection are first-class API operations with their own audit events.
3. **Kill switch**: one call (`POST /agents/:id/kill`) freezes the agent
   instantly; evaluation short-circuits to deny while it is on.
4. **Audit**: registration, policy changes, every evaluation outcome,
   approvals, rejections and kill events land in an append-only audit log
   (`GET /audit` in the sandbox; `audit_log` table in the schema).

## Liability (reference posture)

- Agent acts within envelope: owner bears the payment as if made directly.
- Agent acts outside envelope: impossible by construction — the switch
  denies before staging; a bypass is an operator/participant defect and
  liability follows the defect.
- Fraud-screen blocks and reviews are logged with scores and reasons so
  false positives can be appealed with evidence.

## Privacy posture

ZK selective disclosure for identity attributes; fraud models score
behaviour, not identity; audit access is role-scoped; participant data
stays with the participant except settlement-visible fields.

## Certification & sandbox

Participants and agent platforms certify against the OpenAPI contract in
`docs/api/openapi.yaml` plus conformance flows in `docs/flows.md` inside a
regulatory sandbox before production access.
