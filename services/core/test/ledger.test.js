import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Ledger, LedgerError } from '../src/ledger.js';

function setup() {
  const l = new Ledger();
  const bank = l.addParticipant({ name: 'Demo Bank', kind: 'bank' });
  const mmo = l.addParticipant({ name: 'Demo MMO', kind: 'mmo' });
  const settlement = l.openAccount({ participantId: null, type: 'settlement', overdraftAllowed: true });
  const alice = l.openAccount({ participantId: bank.id, type: 'bank', holder: 'Alice' });
  const bob = l.openAccount({ participantId: mmo.id, type: 'wallet', holder: 'Bob' });
  return { l, bank, mmo, settlement, alice, bob };
}

test('double entry keeps books balanced and updates balances', () => {
  const { l, settlement, alice, bob } = setup();
  // Fund Alice from the settlement (system) account.
  l.initiate({ debtorAccountId: settlement.id, creditorAccountId: alice.id, amount: 1_000_00, rail: 'GIP' });
  const t = l.initiate({ debtorAccountId: alice.id, creditorAccountId: bob.id, amount: 250_00, rail: 'MMI' });
  assert.equal(t.status, 'POSTED');
  assert.equal(l.balance(alice.id), 750_00);
  assert.equal(l.balance(bob.id), 250_00);
  assert.equal(l.assertConserved(), true);
});

test('insufficient funds rejects the transfer without posting entries', () => {
  const { l, alice, bob } = setup();
  assert.throws(
    () => l.initiate({ debtorAccountId: alice.id, creditorAccountId: bob.id, amount: 500_00, rail: 'GIP' }),
    (e) => e instanceof LedgerError && e.code === 'FUNDS',
  );
  assert.equal(l.entries.length, 0);
  assert.equal(l.balance(bob.id), 0);
});

test('approval flow: pending transfers do not move money until approved', () => {
  const { l, settlement, alice, bob } = setup();
  l.initiate({ debtorAccountId: settlement.id, creditorAccountId: alice.id, amount: 1_000_00, rail: 'GIP' });
  const t = l.initiate({ debtorAccountId: alice.id, creditorAccountId: bob.id, amount: 900_00, rail: 'GIP', requiresApproval: true, agentId: 'agt_x' });
  assert.equal(t.status, 'PENDING_APPROVAL');
  assert.equal(l.balance(bob.id), 0);
  l.approve(t.id, 'owner');
  assert.equal(l.balance(bob.id), 900_00);
});

test('rejection keeps balances untouched and records the reason', () => {
  const { l, settlement, alice, bob } = setup();
  l.initiate({ debtorAccountId: settlement.id, creditorAccountId: alice.id, amount: 1_000_00, rail: 'GIP' });
  const t = l.initiate({ debtorAccountId: alice.id, creditorAccountId: bob.id, amount: 100_00, rail: 'GIP', requiresApproval: true });
  l.reject(t.id, 'owner declined');
  assert.equal(l.getTransfer(t.id).status, 'REJECTED');
  assert.equal(l.balance(alice.id), 1_000_00);
});

test('validation: positive integer minor units, no self-transfer', () => {
  const { l, alice } = setup();
  assert.throws(() => l.initiate({ debtorAccountId: alice.id, creditorAccountId: alice.id, amount: 1, rail: 'GIP' }), /differ/);
  assert.throws(() => l.initiate({ debtorAccountId: alice.id, creditorAccountId: 'nope', amount: 1, rail: 'GIP' }), /not found/);
  const bob = l.openAccount({ participantId: null, type: 'settlement', overdraftAllowed: true });
  assert.throws(() => l.initiate({ debtorAccountId: bob.id, creditorAccountId: alice.id, amount: -5, rail: 'GIP' }), /positive integer/);
  assert.throws(() => l.initiate({ debtorAccountId: bob.id, creditorAccountId: alice.id, amount: 1.5, rail: 'GIP' }), /positive integer/);
});
