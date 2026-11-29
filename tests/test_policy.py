from gupf_common.policy import decide
from gupf_common.models import PolicyRule

RULE = PolicyRule(agent_id="a1", max_single_minor=500_00, daily_limit_minor=2000_00,
                  approval_threshold_minor=100_00, allowed_rails=["gip"], allowed_counterparties=["bank:"])

def tr(amount, rail="gip", cp="bank:gcb:main", by="agent"):
    return {"amount_minor": amount, "rail": rail, "creditor": {"id": cp}, "initiated_by": by}

def test_human_initiated_always_allowed():
    assert decide(RULE, tr(10_000_00, by="human"))["decision"] == "allow"

def test_no_policy_denies_agent():
    assert decide(None, tr(100))["decision"] == "deny"

def test_rail_and_counterparty():
    assert decide(RULE, tr(100, rail="mmi"))["decision"] == "deny"
    assert decide(RULE, tr(100, cp="wallet:mtn:x"))["decision"] == "deny"

def test_thresholds():
    assert decide(RULE, tr(50_00))["decision"] == "allow"
    assert decide(RULE, tr(150_00))["decision"] == "require_approval"
    assert decide(RULE, tr(600_00))["decision"] == "deny"
    assert decide(RULE, tr(100), daily_spent_minor=2_000_00)["decision"] == "deny"
