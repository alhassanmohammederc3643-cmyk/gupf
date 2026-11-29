import { test } from 'node:test';
import assert from 'node:assert/strict';
import { PolicyEngine } from '../src/policy.js';

test('small in-envelope spend is allowed', () => {
  const pe = new PolicyEngine();
  const a = pe.registerAgent({ ownerAccountId: 'acc_owner', label: 'MINI' });
  const d = pe.evaluate({ agentId: a.id, amount: 5_000, rail: 'GIP', payeeAccountId: 'acc_payee' });
  assert.equal(d.decision, 'allow');
});

test('above auto-approve threshold needs owner approval', () => {
  const pe = new PolicyEngine();
  const a = pe.registerAgent({ ownerAccountId: 'acc_owner' });
  const d = pe.evaluate({ agentId: a.id, amount: 20_000, rail: 'GIP', payeeAccountId: 'acc_payee' });
  assert.equal(d.decision, 'needs_approval');
});

test('caps, rails and payee lists deny with reasons', () => {
  const pe = new PolicyEngine();
  const a = pe.registerAgent({ ownerAccountId: 'acc_owner', policy: { maxPerTx: 1_000, allowedRails: ['GIP'], blockedPayees: ['acc_bad'] } });
  assert.equal(pe.evaluate({ agentId: a.id, amount: 2_000, rail: 'GIP', payeeAccountId: 'x' }).decision, 'deny');
  assert.equal(pe.evaluate({ agentId: a.id, amount: 500, rail: 'PAPSS', payeeAccountId: 'x' }).decision, 'deny');
  const d = pe.evaluate({ agentId: a.id, amount: 500, rail: 'GIP', payeeAccountId: 'acc_bad' });
  assert.equal(d.decision, 'deny');
  assert.ok(d.reasons.some((r) => r.includes('blocked')));
});

test('daily cap accumulates across recorded spends', () => {
  const pe = new PolicyEngine();
  const a = pe.registerAgent({ ownerAccountId: 'acc_owner', policy: { maxDaily: 10_000, maxPerTx: 10_000, requireApprovalAbove: 10_000 } });
  pe.recordSpend(a.id, 6_000);
  pe.recordSpend(a.id, 3_000);
  const d = pe.evaluate({ agentId: a.id, amount: 2_000, rail: 'GIP', payeeAccountId: 'x' });
  assert.equal(d.decision, 'deny');
  assert.ok(d.reasons.some((r) => r.includes('daily cap')));
});

test('kill switch stops everything', () => {
  const pe = new PolicyEngine();
  const a = pe.registerAgent({ ownerAccountId: 'acc_owner' });
  pe.flipKillSwitch(a.id, true);
  const d = pe.evaluate({ agentId: a.id, amount: 100, rail: 'GIP', payeeAccountId: 'x' });
  assert.equal(d.decision, 'deny');
  assert.ok(d.reasons.some((r) => r.includes('kill switch')));
});
