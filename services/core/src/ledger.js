// Double-entry ledger for GUPF.
// Every transfer posts exactly two balanced entries (debit + credit) in the
// same currency. Account balances are derived from entries, never stored,
// so the books cannot drift. Amounts are integer pesewas (GHS minor units).

export class LedgerError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

let seq = 0;
const nextId = (prefix) =>
  `${prefix}_${Date.now().toString(36)}_${(seq++).toString(36)}${Math.random().toString(36).slice(2, 8)}`;

export class Ledger {
  constructor() {
    this.participants = new Map(); // id -> participant
    this.accounts = new Map(); // id -> account
    this.entries = []; // {id, transferId, accountId, direction, amount, at}
    this.transfers = new Map(); // id -> transfer record
  }

  addParticipant({ name, kind, settlement = 'direct' }) {
    if (!name || !kind) throw new LedgerError('VALIDATION', 'participant needs name and kind');
    const p = { id: nextId('prt'), name, kind, settlement, createdAt: new Date().toISOString() };
    this.participants.set(p.id, p);
    return p;
  }

  openAccount({ participantId, type, currency = 'GHS', holder, overdraftAllowed = false }) {
    const valid = ['bank', 'wallet', 'ecedi', 'agent_float', 'settlement'];
    if (!valid.includes(type)) throw new LedgerError('VALIDATION', `account type must be one of ${valid.join(', ')}`);
    if (type !== 'settlement' && !this.participants.has(participantId)) {
      throw new LedgerError('NOT_FOUND', 'participant not found');
    }
    const a = {
      id: nextId('acc'), participantId, type, currency,
      holder: holder || null, overdraftAllowed, createdAt: new Date().toISOString(),
    };
    this.accounts.set(a.id, a);
    return a;
  }

  balance(accountId) {
    let bal = 0;
    for (const e of this.entries) {
      if (e.accountId !== accountId) continue;
      bal += e.direction === 'credit' ? e.amount : -e.amount;
    }
    return bal;
  }

  entriesFor(accountId) {
    return this.entries.filter((e) => e.accountId === accountId);
  }

  getTransfer(id) {
    const t = this.transfers.get(id);
    if (!t) throw new LedgerError('NOT_FOUND', 'transfer not found');
    return t;
  }

  // Stage a transfer. Policy/approval decisions happen in the server layer;
  // a transfer only posts when status is APPROVED or not requiring approval.
  initiate({ debtorAccountId, creditorAccountId, amount, rail, narration = '', agentId = null, requiresApproval = false }) {
    const debtor = this.accounts.get(debtorAccountId);
    const creditor = this.accounts.get(creditorAccountId);
    if (!debtor || !creditor) throw new LedgerError('NOT_FOUND', 'debtor or creditor account not found');
    if (!Number.isInteger(amount) || amount <= 0) throw new LedgerError('VALIDATION', 'amount must be a positive integer (minor units)');
    if (debtor.currency !== creditor.currency) throw new LedgerError('VALIDATION', 'cross-currency not supported in sandbox');
    if (debtorAccountId === creditorAccountId) throw new LedgerError('VALIDATION', 'debtor and creditor must differ');

    const t = {
      id: nextId('trx'), debtorAccountId, creditorAccountId, amount,
      currency: debtor.currency, rail, narration, agentId,
      status: requiresApproval ? 'PENDING_APPROVAL' : 'APPROVED',
      createdAt: new Date().toISOString(), postedAt: null, rejectedReason: null,
    };
    this.transfers.set(t.id, t);
    if (t.status === 'APPROVED') this.post(t.id);
    return t;
  }

  approve(id, approver = 'owner') {
    const t = this.getTransfer(id);
    if (t.status !== 'PENDING_APPROVAL') throw new LedgerError('STATE', `transfer is ${t.status}, not PENDING_APPROVAL`);
    t.status = 'APPROVED';
    t.approvedBy = approver;
    this.post(id);
    return t;
  }

  reject(id, reason = 'rejected') {
    const t = this.getTransfer(id);
    if (t.status !== 'PENDING_APPROVAL') throw new LedgerError('STATE', `transfer is ${t.status}, not PENDING_APPROVAL`);
    t.status = 'REJECTED';
    t.rejectedReason = reason;
    return t;
  }

  post(id) {
    const t = this.getTransfer(id);
    if (t.status === 'POSTED') throw new LedgerError('STATE', 'already posted');
    if (t.status !== 'APPROVED') throw new LedgerError('STATE', `cannot post while ${t.status}`);
    const debtor = this.accounts.get(t.debtorAccountId);
    const projected = this.balance(t.debtorAccountId) - t.amount;
    if (projected < 0 && !debtor.overdraftAllowed) {
      t.status = 'REJECTED';
      t.rejectedReason = 'insufficient funds';
      throw new LedgerError('FUNDS', 'insufficient funds');
    }
    const at = new Date().toISOString();
    this.entries.push(
      { id: nextId('ent'), transferId: t.id, accountId: t.debtorAccountId, direction: 'debit', amount: t.amount, at },
      { id: nextId('ent'), transferId: t.id, accountId: t.creditorAccountId, direction: 'credit', amount: t.amount, at },
    );
    t.status = 'POSTED';
    t.postedAt = at;
    return t;
  }

  // Conservation invariant: every posted transfer leaves the system balanced.
  assertConserved() {
    let debits = 0, credits = 0;
    for (const e of this.entries) {
      if (e.direction === 'debit') debits += e.amount; else credits += e.amount;
    }
    if (debits !== credits) throw new LedgerError('INVARIANT', `books out of balance: ${debits} vs ${credits}`);
    return true;
  }
}
