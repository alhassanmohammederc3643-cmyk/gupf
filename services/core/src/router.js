// Intelligent multi-rail routing for GUPF (sandbox heuristics).
// Picks the cheapest/fastest suitable simulated rail and explains itself.

const RAILS = {
  GIP: { name: 'GhIPSS Instant Pay', feeBps: 5, settlesInSeconds: 5, max: null },
  GHANAPAY: { name: 'GhanaPay wallet rail', feeBps: 0, settlesInSeconds: 3, max: null },
  MMI: { name: 'Mobile Money Interoperability', feeBps: 75, settlesInSeconds: 10, max: null },
  ECEDI: { name: 'e-Cedi (retail CBDC, pilot)', feeBps: 0, settlesInSeconds: 2, max: 500_000_00 },
  RTGS: { name: 'RTGS high-value', feeBps: 0, flatFee: 5_000_00, settlesInSeconds: 1800, min: 1_000_000_00 },
  PAPSS: { name: 'PAPSS cross-border (Africa)', feeBps: 100, settlesInSeconds: 120, max: null },
};

export function routeTransfer({ amount, debtorType, creditorType, crossBorder = false, prefersOffline = false }) {
  const reasons = [];

  if (crossBorder) {
    reasons.push('cross-border payment routes over PAPSS for local-currency settlement');
    return { rail: 'PAPSS', ...RAILS.PAPSS, reasons };
  }
  if (amount >= (RAILS.RTGS.min || Infinity)) {
    reasons.push('amount is high-value; RTGS gives finality in central-bank money');
    return { rail: 'RTGS', ...RAILS.RTGS, reasons };
  }
  if (prefersOffline || debtorType === 'ecedi' || creditorType === 'ecedi') {
    if (amount <= RAILS.ECEDI.max) {
      reasons.push('e-Cedi leg involved (or offline preference); CBDC rail is instant and fee-free in pilot');
      return { rail: 'ECEDI', ...RAILS.ECEDI, reasons };
    }
    reasons.push('e-Cedi pilot cap exceeded; falling through to account rails');
  }
  if (debtorType === 'wallet' && creditorType === 'wallet') {
    reasons.push('wallet-to-wallet across schemes uses MMI');
    return { rail: 'MMI', ...RAILS.MMI, reasons };
  }
  if (debtorType === 'wallet' || creditorType === 'wallet') {
    reasons.push('bank-wallet flow uses GhanaPay zero-fee rail where possible');
    return { rail: 'GHANAPAY', ...RAILS.GHANAPAY, reasons };
  }
  reasons.push('default account-to-account instant rail is GIP');
  return { rail: 'GIP', ...RAILS.GIP, reasons };
}

export const RAIL_TABLE = RAILS;
