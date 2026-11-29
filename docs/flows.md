# GUPF end-to-end flows

## 1. Normal instant transfer (GIP)

1. `POST /quote` with debtor/creditor accounts and amount.
2. Router picks GIP (default account-to-account instant rail), returns fee,
   settlement estimate and reasons.
3. `POST /transfers` → fraud hook scores (allow) → ledger stages and posts
   atomically → `201 POSTED`.
4. Both balances reflect immediately; entries visible under
   `GET /ledger/:accountId`.

## 2. Agent-initiated payment with approval (the agentic flow)

1. Owner registers agent: `POST /agents` with policy envelope
   (caps, auto-approve threshold, rails, payee lists).
2. Agent proposes payment: `POST /transfers` with `agentId`.
3. Policy engine evaluates:
   - inside envelope and under threshold → posts immediately, spend recorded;
   - above threshold → `202 PENDING_APPROVAL`, nothing moves;
   - outside envelope → `403` with reasons, event audited.
4. Owner approves: `POST /transfers/:id/approve` → posts; or
   `POST /transfers/:id/reject` → closed with reason.
5. Owner panic button: `POST /agents/:id/kill` → all future evaluations deny.

## 3. Wallet-to-wallet across telcos (MMI)

Debtor and creditor are both `wallet` accounts under different MMO
participants → router selects MMI, applies interchange-level fee estimate,
settles in ~10s. Same ledger mechanics as flow 1.

## 4. High-value corporate payment (RTGS)

Amount >= GHS 1,000,000 → router selects RTGS for finality in central-bank
money; flat fee; settlement window ~30 minutes. In production this legs
into the RTGS core; the sandbox posts instantly but labels the rail.

## 5. Cross-border within Africa (PAPSS)

`crossBorder: true` → PAPSS rail with local-currency settlement (no
USD correspondent leg). Fraud hook adds a cross-border risk weight.

## 6. Offline payment with later sync (specified, Phase 4)

1. Payer's wallet signs a transaction offline (e-Cedi rail, device-held
   CBDC or signed claim on account).
2. Payee accepts the signed payload (QR/NFC/USSD handshake).
3. On connectivity, wallet syncs the signed queue; switch validates
   signatures, checks double-spend against the ledger, posts.
4. Conflicts resolve by signed-queue ordering rules; disputes route to the
   operator with the signed evidence.

## 7. Programmable escrow (specified, Phase 3)

Conditional transfer staged with a release policy (delivery confirmation,
multi-sig, or time lock). Funds are earmarked on the ledger at stage time
(debit to escrow account), released atomically when the policy engine
verifies the condition, refunded on expiry.
