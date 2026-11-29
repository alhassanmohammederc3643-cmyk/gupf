"""Programmable e-Cedi: conditional value. A voucher is escrowed CBDC with
spend conditions the switch enforces at redemption time."""
from __future__ import annotations
from typing import Optional

def check_redeem(conditions: dict, amount_minor: int, redeemer_id: str,
                 purpose: str, now_iso: str) -> tuple[bool, str]:
    exp = conditions.get("expires_at")
    if exp and now_iso > exp:
        return False, "voucher_expired"
    want_purpose = conditions.get("purpose", "")
    if want_purpose and purpose != want_purpose:
        return False, "purpose_not_allowed"
    cap = conditions.get("max_single_minor")
    if cap and amount_minor > cap:
        return False, "exceeds_max_single"
    allowed = conditions.get("allowed_counterparties") or []
    if allowed and redeemer_id not in allowed:
        return False, "counterparty_not_allowed"
    return True, "ok"
