// Agent Policy Engine for GUPF.
// An AI agent may only move money inside a policy envelope set by its owner.
// Decisions: allow | needs_approval | deny. Every decision is explainable.

export class PolicyEngine {
  constructor() {
    this.agents = new Map(); // id -> {id, ownerAccountId, label, active, policy}
  }

  registerAgent({ ownerAccountId, label, policy = {} }) {
    const id = `agt_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
    const agent = {
      id,
      ownerAccountId,
      label: label || 'agent',
      active: true,
      policy: {
        maxPerTx: policy.maxPerTx ?? 50_000, // pesewas = GHS 500
        maxDaily: policy.maxDaily ?? 200_000, // pesewas = GHS 2,000
        requireApprovalAbove: policy.requireApprovalAbove ?? 10_000, // GHS 100
        allowedRails: policy.allowedRails ?? ['GIP', 'MMI', 'GHANAPAY', 'ECEDI'],
        blockedPayees: policy.blockedPayees ?? [],
        allowedPayees: policy.allowedPayees ?? null, // null = allow-list off
        killSwitch: false,
      },
      spentToday: { day: new Date().toISOString().slice(0, 10), total: 0 },
    };
    this.agents.set(id, agent);
    return agent;
  }

  updatePolicy(agentId, patch) {
    const a = this.mustGet(agentId);
    Object.assign(a.policy, patch);
    return a;
  }

  flipKillSwitch(agentId, on) {
    const a = this.mustGet(agentId);
    a.policy.killSwitch = !!on;
    return a;
  }

  mustGet(agentId) {
    const a = this.agents.get(agentId);
    if (!a) { const e = new Error('agent not found'); e.code = 'NOT_FOUND'; throw e; }
    return a;
  }

  rollDaily(a) {
    const today = new Date().toISOString().slice(0, 10);
    if (a.spentToday.day !== today) a.spentToday = { day: today, total: 0 };
  }

  recordSpend(agentId, amount) {
    const a = this.mustGet(agentId);
    this.rollDaily(a);
    a.spentToday.total += amount;
  }

  // Evaluate a proposed agent-initiated transfer.
  evaluate({ agentId, amount, rail, payeeAccountId }) {
    const reasons = [];
    const a = this.mustGet(agentId);
    this.rollDaily(a);

    if (a.policy.killSwitch) reasons.push('kill switch is on');
    if (!a.active) reasons.push('agent is deactivated');
    if (a.policy.blockedPayees.includes(payeeAccountId)) reasons.push('payee is blocked');
    if (a.policy.allowedPayees && !a.policy.allowedPayees.includes(payeeAccountId)) reasons.push('payee not on allow-list');
    if (!a.policy.allowedRails.includes(rail)) reasons.push(`rail ${rail} not allowed for this agent`);
    if (amount > a.policy.maxPerTx) reasons.push(`amount ${amount} exceeds per-transaction cap ${a.policy.maxPerTx}`);
    if (a.spentToday.total + amount > a.policy.maxDaily) reasons.push(`daily cap ${a.policy.maxDaily} would be exceeded`);

    if (reasons.length) return { decision: 'deny', reasons };

    if (amount > a.policy.requireApprovalAbove) {
      return { decision: 'needs_approval', reasons: [`amount exceeds auto-approve threshold ${a.policy.requireApprovalAbove}`] };
    }
    return { decision: 'allow', reasons: ['within policy envelope'] };
  }
}
