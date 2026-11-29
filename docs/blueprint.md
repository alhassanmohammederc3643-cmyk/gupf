# GUPF Blueprint — Ghana Unified Payment Fabric

Next-generation national payment infrastructure for Ghana, designed to evolve
today's GhIPSS capabilities into an intelligent, programmable, multi-money
fabric. Reference architecture for a central bank, national switch, or an
ambitious team building toward it.

## 1. Vision

Keep what works — centralised Bank of Ghana oversight, genuine
bank/mobile-money interoperability, instant GIP rails, e-zwich biometric
inclusion, GhanaPay's zero-fee/interest features, the ISO 20022 migration —
and add:

- **Multi-money**: e-Cedi (retail CBDC, in pilot), tokenised bank deposits
  and controlled digital assets sit alongside commercial-bank money and
  mobile-money floats.
- **AI-native + agentic**: authorised AI agents transact inside strict
  policy envelopes, with human approval gates and full audit trails.
- **Programmable**: conditional releases, escrow, split payments, atomic
  multi-leg settlement.
- **Connected**: deep PAPSS integration as a first-class rail, plus selected
  global corridors.
- **Resilient + inclusive**: offline-capable payments, USSD/QR/voice/agent
  channels, quantum-resistant crypto from the start.

## 2. Layered architecture

### 2.1 Identity & trust
Enhanced Ghana Card + multi-modal biometrics + W3C Verifiable Credentials.
Zero-knowledge selective disclosure: prove attributes ("over 18, resident")
without exposing the full record. Privacy-preserving KYC/AML that still
satisfies BoG and international requirements.

### 2.2 Settlement & ledger (hybrid)
- Modernised RTGS core for high-value finality in central-bank money.
- Permissioned DLT/shared ledger for wholesale CBDC, tokenised deposits and
  inter-institution netting.
- Native e-Cedi (retail + wholesale).
- Programmable settlement via policy engines / smart contracts.

### 2.3 Messaging, interoperability & orchestration
Full ISO 20022 end-to-end. Open, standardised APIs and event-driven
microservices so any licensed bank, MMO, fintech or authorised agent can
plug in. **Intelligent multi-rail routing** (implemented in
`services/core/src/router.js`): GIP / GhanaPay / MMI / e-Cedi / PAPSS / RTGS
chosen automatically for cost, speed and compliance.

### 2.4 Intelligence & agentic layer
- Real-time fraud, risk scoring and anomaly detection (graph neural nets +
  behavioural biometrics in production; the `services/fraud` hook defines
  the interface).
- **Agentic payments**: personal/business AI agents initiate, schedule and
  optimise payments inside policy envelopes — spending caps, payee
  allow-lists, approval thresholds, kill switch (implemented in
  `services/core/src/policy.js`).
- Self-healing operations: predictive maintenance, automated failover,
  intelligent liquidity management.

### 2.5 Access & resilience
Smartphone apps, USSD, enhanced GhQR, voice, wearables, human + digital
agents. True offline/intermittent-connectivity payments with secure later
synchronisation (signed transaction queues / CRDTs). Edge + 5G where
available; progressive enhancement for feature phones. Quantum-resistant
cryptography.

### 2.6 Programmability & value-added services
Recurring conditional payments, splits, invoice-linked flows,
request-to-pay 2.0, tokenised real-world assets within regulatory bounds.
Built-in tools for merchants, government and micro-entrepreneurs (susu,
sponsored wallets, credit scoring from transaction history).

## 3. Money types and when each rail wins

| Rail | Best for | Cost | Settlement |
| --- | --- | --- | --- |
| e-Cedi | Offline, small instant, CBDC pilot scope | Zero (pilot) | ~2s |
| GhanaPay | Bank-wallet flows, consumer zero-fee push | Zero/low | ~3s |
| GIP | Default account-to-account instant | Very low | ~5s |
| MMI | Wallet-to-wallet across telcos | Higher (interchange) | ~10s |
| RTGS | High value, finality required | Flat fee | ~30 min, final |
| PAPSS | African cross-border, local-currency | Moderate | ~2 min |

## 4. Advantages over the current system

- **Robustness**: hybrid ledger + AI monitoring + offline capability +
  multi-rail redundancy reduce single points of failure and
  maintenance-related disruption.
- **Intelligence**: reactive to predictive; autonomous within guardrails.
- **Agent-ready**: safe AI-agent payments are a native capability, not a
  bolt-on — the differentiating layer for Ghanaian builders.
- **Continental scale**: PAPSS as a first-class rail accelerates AfCFTA trade.
- **Cost & speed**: better routing, netting and local-currency PAPSS flows
  compress fees and settlement times further.

## 5. Governance & risk (summary — see governance.md)

BoG / GhIPSS remain core operator and standard-setter; open APIs and
sandboxes for banks, MMOs and licensed fintechs. Strong liability, audit
and kill-switch frameworks for agents. Risks to manage: cybersecurity and
AI model risk, privacy vs surveillance, digital divide, migration
complexity, energy/compute costs, competition vs lock-in.

## 6. Phased path

- **Phase 0 — Foundation (this repo)**: double-entry ledger, account
  abstraction, core switch API, policy engine, fraud interface, schema,
  OpenAPI contract.
- **Phase 1 — Core interoperability**: full participant simulation
  (banks, MMOs, fintech), P2P/P2B/request-to-pay, GhanaPay-style wallet
  features, zero-fee routing.
- **Phase 2 — Intelligence & agentic**: production fraud model, richer
  agent orchestration, approval UX, full audit surfaces.
- **Phase 3 — Advanced money & cross-border**: e-Cedi/tokenised deposit
  ledger, programmable payments (escrow, split, conditional), PAPSS-style
  connector with local-currency netting.
- **Phase 4 — Resilience & hardening**: offline sync, observability, chaos
  and load testing, quantum-resistant options.

## 7. Technology stack (recommended)

- **Switch core**: Mojaloop (open-source, proven in national deployments)
  adapted to Ghana's bank + MMO model; this repo's `services/core` is the
  teaching/reference kernel.
- **Messaging**: ISO 20022 native (jPOS or dedicated libraries).
- **Ledger**: hybrid RTGS + permissioned DLT (Hyperledger Fabric / Corda /
  Substrate); OpenCBDC-style processor for CBDC experiments.
- **Identity**: Ghana Card + open biometric SDKs + W3C VCs + ZK (Circom/snarkjs).
- **AI**: Python/Rust services; scikit-learn for prototypes, ONNX/PyTorch in
  production; LangGraph-style orchestration with governance-as-code.
- **APIs/services**: Kubernetes, Kafka/NATS, Go/Rust for hot paths,
  Node/Python for agent and API layers.
- **Access/offline**: PWAs, USSD gateways, offline-first wallets (CRDT /
  signed queues).
- **Observability/security**: OpenTelemetry, zero-trust networking,
  quantum-resistant libraries where feasible.

## 8. Standing up a real Mojaloop sandbox

This repo's compose file runs the reference kernel, not full Mojaloop.
For the real thing, follow Mojaloop's official deployment guide
(Helm charts on Kubernetes, or the community mini-loop for a single-node
sandbox) and map participants to Ghana's mix: BoG (settlement), two banks,
one MMO per telco (MTN/Telecel/AT), one fintech PSP, one agent network.
The `db/schema.sql` participant kinds match that mapping.
