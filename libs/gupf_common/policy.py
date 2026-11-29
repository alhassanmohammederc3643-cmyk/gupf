"""Agent Policy Engine core: pure decision function over a PolicyRule and a proposed transfer."""
from __future__ import annotations
from .models import PolicyRule

def decide(rule: PolicyRule | None, transfer: dict, daily_spent_minor: int = 0) -> dict:
    """transfer: dict with amount_minor, rail, creditor.id, initiated_by."""
    if transfer.get("initiated_by") != "agent":
        return {"decision": "allow", "reason": "human_initiated"}
    if rule is None or not rule.active:
        return {"decision": "deny", "reason": "no_active_policy_for_agent"}
    if transfer["rail"] not in rule.allowed_rails:
        return {"decision": "deny", "reason": f"rail_{transfer['rail']}_not_allowed"}
    cp = transfer["creditor"]["id"]
    if rule.allowed_counterparties and not any(cp.startswith(p) for p in rule.allowed_counterparties):
        return {"decision": "deny", "reason": "counterparty_not_allowlisted"}
    amt = transfer["amount_minor"]
    if amt > rule.max_single_minor:
        return {"decision": "deny", "reason": "exceeds_max_single"}
    if daily_spent_minor + amt > rule.daily_limit_minor:
        return {"decision": "deny", "reason": "exceeds_daily_limit"}
    if amt > rule.approval_threshold_minor:
        return {"decision": "require_approval", "reason": "above_approval_threshold",
                "daily_spent_minor": daily_spent_minor}
    return {"decision": "allow", "reason": "within_policy", "daily_spent_minor": daily_spent_minor}
