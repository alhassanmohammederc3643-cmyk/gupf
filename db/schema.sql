-- GUPF production data model (PostgreSQL 14+).
-- Amounts are BIGINT minor units (pesewas). Balances are derived from
-- ledger_entries; the materialized view is a read cache only.

BEGIN;

CREATE TABLE participants (
  id            TEXT PRIMARY KEY,
  name          TEXT NOT NULL,
  kind          TEXT NOT NULL CHECK (kind IN ('central_bank','bank','savings_loans','rural_bank','mmo','fintech','agent_network','processor')),
  license_ref   TEXT,
  settlement    TEXT NOT NULL DEFAULT 'direct' CHECK (settlement IN ('direct','sponsored')),
  status        TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('pending','active','suspended','closed')),
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE accounts (
  id               TEXT PRIMARY KEY,
  participant_id   TEXT REFERENCES participants(id),
  type             TEXT NOT NULL CHECK (type IN ('bank','wallet','ecedi','agent_float','settlement','escrow')),
  currency         CHAR(3) NOT NULL DEFAULT 'GHS',
  holder_name      TEXT,
  holder_id_ref    TEXT,          -- Ghana Card / verifiable-credential reference
  overdraft_allowed BOOLEAN NOT NULL DEFAULT false,
  status           TEXT NOT NULL DEFAULT 'active',
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX accounts_participant_idx ON accounts (participant_id);

CREATE TABLE transfers (
  id                  TEXT PRIMARY KEY,
  debtor_account_id   TEXT NOT NULL REFERENCES accounts(id),
  creditor_account_id TEXT NOT NULL REFERENCES accounts(id),
  amount              BIGINT NOT NULL CHECK (amount > 0),
  currency            CHAR(3) NOT NULL DEFAULT 'GHS',
  rail                TEXT NOT NULL CHECK (rail IN ('GIP','GHANAPAY','MMI','ECEDI','RTGS','PAPSS','INTERNAL')),
  status              TEXT NOT NULL DEFAULT 'PENDING_APPROVAL'
                      CHECK (status IN ('PENDING_APPROVAL','APPROVED','POSTED','REJECTED','REVERSED')),
  narration           TEXT NOT NULL DEFAULT '',
  agent_id            TEXT,             -- FK added below
  fraud_score         NUMERIC(4,3),
  fraud_label         TEXT,
  routing_reasons     JSONB NOT NULL DEFAULT '[]',
  policy_decision     JSONB,
  iso20022_ref        TEXT,             -- pacs.008 message id in production
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  posted_at           TIMESTAMPTZ,
  rejected_reason     TEXT
);
CREATE INDEX transfers_debtor_idx   ON transfers (debtor_account_id, created_at DESC);
CREATE INDEX transfers_creditor_idx ON transfers (creditor_account_id, created_at DESC);
CREATE INDEX transfers_status_idx   ON transfers (status) WHERE status = 'PENDING_APPROVAL';

-- Append-only double-entry journal. Never UPDATE or DELETE; reverse instead.
CREATE TABLE ledger_entries (
  id           TEXT PRIMARY KEY,
  transfer_id  TEXT NOT NULL REFERENCES transfers(id),
  account_id   TEXT NOT NULL REFERENCES accounts(id),
  direction    TEXT NOT NULL CHECK (direction IN ('debit','credit')),
  amount       BIGINT NOT NULL CHECK (amount > 0),
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ledger_account_idx  ON ledger_entries (account_id, created_at);
CREATE INDEX ledger_transfer_idx ON ledger_entries (transfer_id);

-- Exactly one debit and one credit of equal amount per transfer.
CREATE OR REPLACE FUNCTION assert_balanced_transfer() RETURNS trigger AS $$
DECLARE d BIGINT; c BIGINT;
BEGIN
  SELECT coalesce(sum(amount) FILTER (WHERE direction='debit'),0),
         coalesce(sum(amount) FILTER (WHERE direction='credit'),0)
    INTO d, c FROM ledger_entries WHERE transfer_id = NEW.transfer_id;
  IF d > 0 AND c > 0 AND d <> c THEN
    RAISE EXCEPTION 'unbalanced transfer %: debit % credit %', NEW.transfer_id, d, c;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER ledger_balanced
  AFTER INSERT ON ledger_entries
  FOR EACH ROW EXECUTE FUNCTION assert_balanced_transfer();

CREATE TABLE agents (
  id               TEXT PRIMARY KEY,
  owner_account_id TEXT NOT NULL REFERENCES accounts(id),
  label            TEXT NOT NULL,
  active           BOOLEAN NOT NULL DEFAULT true,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE transfers
  ADD CONSTRAINT transfers_agent_fk FOREIGN KEY (agent_id) REFERENCES agents(id);

CREATE TABLE agent_policies (
  agent_id                TEXT PRIMARY KEY REFERENCES agents(id),
  max_per_tx              BIGINT NOT NULL,
  max_daily               BIGINT NOT NULL,
  require_approval_above  BIGINT NOT NULL,
  allowed_rails           TEXT[] NOT NULL DEFAULT '{GIP,MMI,GHANAPAY,ECEDI}',
  allowed_payees          TEXT[],
  blocked_payees          TEXT[] NOT NULL DEFAULT '{}',
  kill_switch             BOOLEAN NOT NULL DEFAULT false,
  updated_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_by              TEXT NOT NULL
);

CREATE TABLE approvals (
  id           TEXT PRIMARY KEY,
  transfer_id  TEXT NOT NULL REFERENCES transfers(id),
  decision     TEXT NOT NULL CHECK (decision IN ('approved','rejected')),
  decided_by   TEXT NOT NULL,
  reason       TEXT,
  decided_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE consents (
  id           TEXT PRIMARY KEY,
  account_id   TEXT NOT NULL REFERENCES accounts(id),
  grantee      TEXT NOT NULL,            -- participant or agent id
  scope        TEXT[] NOT NULL,          -- e.g. {balance:read, payments:initiate}
  expires_at   TIMESTAMPTZ,
  revoked_at   TIMESTAMPTZ,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Append-only audit trail for every sensitive event.
CREATE TABLE audit_log (
  id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  actor       TEXT NOT NULL,             -- account, agent, participant or operator id
  event       TEXT NOT NULL,             -- transfer, policy_deny, kill_switch, ...
  detail      JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX audit_event_idx ON audit_log (event, at DESC);

-- Read cache: derived balances (refresh on demand or on schedule).
CREATE MATERIALIZED VIEW account_balances AS
SELECT a.id AS account_id,
       coalesce(sum(CASE WHEN e.direction='credit' THEN e.amount ELSE -e.amount END), 0) AS balance
FROM accounts a
LEFT JOIN ledger_entries e ON e.account_id = a.id
GROUP BY a.id;

COMMIT;
