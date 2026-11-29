// GUPF core switch API - zero-dependency Node HTTP server.
// Wires the ledger, rail router, agent policy engine and fraud hook together.
import http from 'node:http';
import { Ledger } from './ledger.js';
import { PolicyEngine } from './policy.js';
import { routeTransfer, RAIL_TABLE } from './router.js';

const PORT = process.env.PORT || 8080;
const FRAUD_URL = process.env.FRAUD_URL || 'http://localhost:8090/score';

export const ledger = new Ledger();
export const policies = new PolicyEngine();
export const auditLog = [];

function audit(event, detail) {
  auditLog.push({ at: new Date().toISOString(), event, detail });
}

async function fraudScore(payload) {
  try {
    const res = await fetch(FRAUD_URL, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(1500),
    });
    return await res.json();
  } catch {
    return { score: 0, label: 'unavailable', degraded: true };
  }
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    let data = '';
    req.on('data', (c) => { data += c; if (data.length > 1e6) req.destroy(); });
    req.on('end', () => { try { resolve(data ? JSON.parse(data) : {}); } catch (e) { reject(e); } });
    req.on('error', reject);
  });
}

function send(res, code, obj) {
  const body = JSON.stringify(obj, null, 2);
  res.writeHead(code, { 'content-type': 'application/json' });
  res.end(body);
}

const routes = [];
const route = (method, pattern, handler) => {
  const keys = [];
  const rx = new RegExp('^' + pattern.replace(/:([a-zA-Z]+)/g, (_, k) => { keys.push(k); return '([^/]+)'; }) + '$');
  routes.push({ method, rx, keys, handler });
};

route('GET', '/health', async () => [200, { status: 'ok', service: 'gupf-core', rails: Object.keys(RAIL_TABLE) }]);

route('POST', '/participants', async (b) => [201, ledger.addParticipant(b)]);

route('POST', '/accounts', async (b) => [201, ledger.openAccount(b)]);

route('GET', '/accounts/:id', async (_b, p) => {
  const a = ledger.accounts.get(p.id);
  if (!a) return [404, { error: 'account not found' }];
  return [200, { ...a, balance: ledger.balance(a.id) }];
});

route('GET', '/ledger/:accountId', async (_b, p) => [
  200, { accountId: p.accountId, balance: ledger.balance(p.accountId), entries: ledger.entriesFor(p.accountId) },
]);

route('POST', '/quote', async (b) => {
  const debtor = ledger.accounts.get(b.debtorAccountId);
  const creditor = ledger.accounts.get(b.creditorAccountId);
  if (!debtor || !creditor) return [404, { error: 'account not found' }];
  return [200, routeTransfer({ amount: b.amount, debtorType: debtor.type, creditorType: creditor.type, crossBorder: !!b.crossBorder, prefersOffline: !!b.prefersOffline })];
});

route('POST', '/transfers', async (b) => {
  const debtor = ledger.accounts.get(b.debtorAccountId);
  const creditor = ledger.accounts.get(b.creditorAccountId);
  if (!debtor || !creditor) return [404, { error: 'debtor or creditor account not found' }];

  const routed = routeTransfer({
    amount: b.amount, debtorType: debtor.type, creditorType: creditor.type,
    crossBorder: !!b.crossBorder, prefersOffline: !!b.prefersOffline,
  });

  const fraud = await fraudScore({ amount: b.amount, rail: routed.rail, agentInitiated: !!b.agentId, newPayee: true });
  if (fraud.label === 'block') {
    audit('fraud_block', { amount: b.amount, fraud });
    return [403, { error: 'blocked by fraud screening', fraud }];
  }

  let requiresApproval = false;
  let policyDecision = null;
  if (b.agentId) {
    policyDecision = policies.evaluate({ agentId: b.agentId, amount: b.amount, rail: routed.rail, payeeAccountId: b.creditorAccountId });
    if (policyDecision.decision === 'deny') {
      audit('policy_deny', { agentId: b.agentId, policyDecision });
      return [403, { error: 'denied by agent policy', policyDecision }];
    }
    requiresApproval = policyDecision.decision === 'needs_approval';
  }

  try {
    const t = ledger.initiate({
      debtorAccountId: b.debtorAccountId, creditorAccountId: b.creditorAccountId,
      amount: b.amount, rail: routed.rail, narration: b.narration || '',
      agentId: b.agentId || null, requiresApproval,
    });
    if (b.agentId && t.status === 'POSTED') policies.recordSpend(b.agentId, b.amount);
    audit('transfer', { id: t.id, status: t.status, rail: routed.rail, fraud, policyDecision });
    return [t.status === 'POSTED' ? 201 : 202, { transfer: t, routing: routed, fraud, policyDecision }];
  } catch (e) {
    if (e.code === 'FUNDS') return [402, { error: e.message }];
    throw e;
  }
});

route('POST', '/transfers/:id/approve', async (_b, p) => {
  const t = ledger.approve(p.id, _b.approver || 'owner');
  if (t.agentId) policies.recordSpend(t.agentId, t.amount);
  audit('approved', { id: t.id, by: _b.approver || 'owner' });
  return [200, t];
});

route('POST', '/transfers/:id/reject', async (b, p) => {
  const t = ledger.reject(p.id, b.reason || 'rejected by owner');
  audit('rejected', { id: t.id, reason: t.rejectedReason });
  return [200, t];
});

route('GET', '/transfers/:id', async (_b, p) => [200, ledger.getTransfer(p.id)]);

route('POST', '/agents', async (b) => {
  const a = policies.registerAgent(b);
  audit('agent_registered', { id: a.id, owner: a.ownerAccountId });
  return [201, a];
});

route('GET', '/agents/:id', async (_b, p) => [200, policies.mustGet(p.id)]);

route('PUT', '/agents/:id/policy', async (b, p) => {
  const a = policies.updatePolicy(p.id, b);
  audit('policy_updated', { id: p.id, patch: b });
  return [200, a];
});

route('POST', '/agents/:id/kill', async (b, p) => {
  const a = policies.flipKillSwitch(p.id, b.on !== false);
  audit('kill_switch', { id: p.id, on: a.policy.killSwitch });
  return [200, a];
});

route('GET', '/audit', async () => [200, auditLog.slice(-200)]);

export function createServer() {
  return http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url, 'http://x');
      for (const r of routes) {
        if (r.method !== req.method) continue;
        const m = url.pathname.match(r.rx);
        if (!m) continue;
        const params = Object.fromEntries(r.keys.map((k, i) => [k, m[i + 1]]));
        const body = ['POST', 'PUT', 'PATCH'].includes(req.method) ? await readBody(req) : {};
        const [code, obj] = await r.handler(body, params);
        return send(res, code, obj);
      }
      send(res, 404, { error: 'not found' });
    } catch (e) {
      send(res, e.code === 'VALIDATION' || e.code === 'STATE' ? 400 : e.code === 'NOT_FOUND' ? 404 : 500, { error: e.message, code: e.code || 'INTERNAL' });
    }
  });
}

if (process.argv[1] && process.argv[1].endsWith('server.js')) {
  createServer().listen(PORT, () => console.log(`gupf-core listening on :${PORT}`));
}
