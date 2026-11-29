"""Participant simulator: seeds participants and drives P2P and P2B flows
through the ledger + switch, asserting conservation of value."""
from __future__ import annotations
import random

def _scheme(pid: str) -> str:
    return "wallet" if "wallet" in pid else ("ecedi" if "ecedi" in pid else "bank")

def run_simulation(ledger, switch, n_participants: int = 6, n_flows: int = 20, seed: int = 7) -> dict:
    rng = random.Random(seed)
    parts = []
    for i in range(n_participants):
        pid = f"sim:p{i}"
        kind = "wallet" if i % 2 else "bank"
        r = ledger.post("/accounts", json={"id": pid, "owner": f"sim participant {i}",
                                           "kind": kind, "opening_balance_minor": 100_000_00})
        assert r.status_code == 201, r.text
        parts.append(pid)

    def bal(pid): return ledger.get(f"/accounts/{pid}").json()["balance_minor"]
    before = sum(bal(p) for p in parts)

    settled = rejected = 0
    for _ in range(n_flows):
        a, b = rng.sample(parts, 2)
        amt = rng.randrange(500, 50_000)
        if rng.random() < 0.3:  # P2B: business requests, person fulfils
            rtp = switch.post("/request-to-pay", json={
                "payee": {"scheme": _scheme(b), "id": b, "name": f"merchant {b}"},
                "amount_minor": amt, "reference": "sim"}).json()
            res = switch.post(f"/request-to-pay/{rtp['rtp_id']}/fulfill",
                              json={"scheme": _scheme(a), "id": a}).json()
        else:  # P2P: direct transfer
            res = switch.post("/transfers", json={
                "debtor": {"scheme": _scheme(a), "id": a},
                "creditor": {"scheme": _scheme(b), "id": b},
                "amount_minor": amt}).json()
        if res["status"] == "settled":
            settled += 1
        else:
            rejected += 1

    after = sum(bal(p) for p in parts)
    assert before == after, f"value not conserved: {before} -> {after}"
    return {"participants": n_participants, "flows": n_flows, "settled": settled,
            "rejected": rejected, "value_before_minor": before, "value_after_minor": after}
