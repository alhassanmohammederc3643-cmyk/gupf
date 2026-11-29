# Architecture

```mermaid
graph TB
  subgraph Access["Access Layer"]
    Apps["Apps / API clients"]
    Agents["Human + AI agents"]
  end
  subgraph Intelligence["Intelligence & Agentic Layer"]
    Fraud["Fraud scoring"]
    Policy["Agent policy engine"]
    Router["Multi-rail router"]
  end
  subgraph Core["Core Switch"]
    Switch["Switch + ISO 20022 gateway"]
    RTP["Request-to-pay"]
  end
  subgraph Settlement["Settlement & Ledger"]
    Ledger["Double-entry ledger"]
    Suspense["Suspense / holds"]
    ECedi["e-Cedi participants"]
  end
  Apps --> Switch
  Agents --> Policy --> Switch
  Switch --> Fraud
  Switch --> Router --> Ledger
  Switch --> RTP
  Ledger --> Suspense
  Ledger --> ECedi
```

## Design notes

- **Hybrid settlement, honest scope.** The real GhIPSS Next blueprint keeps an
  RTGS core plus a permissioned DLT for wholesale/CBDC. The reference
  implementation collapses both into one double-entry ledger with participant
  `kind` = `bank | wallet | ecedi`, which is enough to get interop semantics
  right; the DLT layer is a swap-in behind the same settlement API.
- **ISO 20022 subset.** pain.001 inbound, pacs.008 on the wire between
  participants, pacs.002 for status. Builders and parsers are namespace-tolerant
  and roundtrip-tested. Full message coverage is incremental from here.
- **Agent safety is a first-class rail.** Agents never touch the ledger
  directly. They go through the switch, which enforces policy then either
  settles or parks the credit on `gupf:suspense:main` until a human approves.
  Everything an agent does lands in the policy audit table.
- **Rails are adapters.** `gip`, `mmi`, `ghanapay`, `ecedi` differ today only
  in routing semantics; each can grow its own adapter (fees, settlement
  windows, real upstream connectors) without touching the switch contract.
- **Offline-first is Phase 4.** Signed transaction queues with later sync fit
  the existing idempotency model; designed for, not yet built.
