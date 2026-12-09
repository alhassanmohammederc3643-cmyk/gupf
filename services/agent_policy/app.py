"""Agent Policy Engine service: stores rules, decides, tracks daily spend, writes an audit trail."""
from __future__ import annotations
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from gupf_common.models import PolicyRule
from gupf_common import policy_store
from gupf_common import policy as policy_mod

policy_store.init()
app = FastAPI(title="GUPF Agent Policy Engine", version="0.1.0")

class DecideIn(BaseModel):
    agent_id: str
    amount_minor: int
    rail: str
    creditor: dict            # {"id": ..., "scheme": ...}
    initiated_by: str = "agent"
    idem_key: str = ""
    debtor: str = ""

@app.get("/health")
def health():
    return {"ok": True}

@app.put("/policies/{agent_id}", status_code=201)
def put_policy(agent_id: str, rule: PolicyRule):
    rule.agent_id = agent_id
    policy_store.put_rule(rule)
    return {"agent_id": agent_id, "active": rule.active}

@app.get("/policies/{agent_id}")
def get_policy(agent_id: str):
    rule = policy_store.get_rule(agent_id)
    if not rule:
        raise HTTPException(404, "no policy for agent")
    return rule.model_dump()

@app.post("/decide")
def decide(d: DecideIn):
    rule = policy_store.get_rule(d.agent_id)
    transfer = {"amount_minor": d.amount_minor, "rail": d.rail,
                "creditor": d.creditor, "initiated_by": d.initiated_by}
    result = policy_mod.decide(rule, transfer, policy_store.daily_spent(d.agent_id))
    policy_store.audit(d.agent_id, "decision", str(result))
    if result["decision"] in ("allow", "require_approval") and d.idem_key:
        policy_store.record_spend_if_absent(d.agent_id, d.amount_minor, d.idem_key)
    return result

@app.get("/audit/{agent_id}")
def audit(agent_id: str, limit: int = 50):
    with policy_store.db() as c:
        rows = c.execute("SELECT event, detail, created_at FROM audit WHERE agent_id=? ORDER BY id DESC LIMIT ?",
                         (agent_id, limit)).fetchall()
    return [dict(r) for r in rows]
