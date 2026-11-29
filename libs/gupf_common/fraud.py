"""Rules-based fraud scoring (Phase 2 skeleton: swap score() for a trained model later)."""
from __future__ import annotations
from datetime import datetime, timezone

def score(amount_minor: int, debtor_id: str, counterparty_id: str, known_counterparty: bool,
          recent_transfers_1h: int, hour: int | None = None) -> dict:
    reasons = []
    s = 0
    if not known_counterparty:
        s += 30; reasons.append("new_counterparty")
    if recent_transfers_1h >= 10:
        s += 30; reasons.append("high_velocity")
    elif recent_transfers_1h >= 5:
        s += 15; reasons.append("elevated_velocity")
    if amount_minor >= 500_00:
        s += 20; reasons.append("large_amount")
    h = hour if hour is not None else datetime.now(timezone.utc).hour
    if 0 <= h < 5:
        s += 15; reasons.append("odd_hour")
    s = min(s, 100)
    band = "high" if s >= 60 else ("medium" if s >= 35 else "low")
    return {"score": s, "band": band, "reasons": reasons}
