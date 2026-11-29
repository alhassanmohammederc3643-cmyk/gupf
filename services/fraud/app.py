"""Fraud scoring service: rules engine now, trained model later behind the same API."""
from __future__ import annotations
from fastapi import FastAPI
from pydantic import BaseModel, Field
from gupf_common import fraud as fraud_mod

app = FastAPI(title="GUPF Fraud Scoring", version="0.1.0")

class ScoreIn(BaseModel):
    amount_minor: int
    debtor: str = ""
    creditor: str = ""
    known_counterparty: bool = False
    recent_transfers_1h: int = 0
    hour: int | None = Field(default=None, ge=0, le=23)

@app.get("/health")
def health():
    return {"ok": True}

@app.post("/score")
def score(s: ScoreIn):
    return fraud_mod.score(s.amount_minor, s.debtor, s.creditor,
                           s.known_counterparty, s.recent_transfers_1h, s.hour)
