from __future__ import annotations
import time, uuid
from typing import Literal, Optional
from pydantic import BaseModel, Field

Scheme = Literal["bank", "wallet", "ecedi"]
Rail = Literal["gip", "ghanapay", "mmi", "ecedi"]

def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"

class Party(BaseModel):
    scheme: Scheme
    id: str          # ledger account id, e.g. "bank:gcb:main" or "wallet:mtn:233201234567"
    name: str = ""

class TransferRequest(BaseModel):
    debtor: Party
    creditor: Party
    amount_minor: int = Field(gt=0)
    currency: str = "GHS"
    rail: Optional[Rail] = None
    purpose: str = ""
    end_to_end_id: str = ""
    idem_key: Optional[str] = None
    initiated_by: Literal["human", "agent"] = "human"
    agent_id: Optional[str] = None

class TransferResult(BaseModel):
    transfer_id: str
    status: Literal["settled", "pending", "rejected"]
    rail: Rail
    reason: str = ""
    pacs008_msg_id: str = ""
    pacs002_status: str = ""
    fraud: Optional[dict] = None
    policy: Optional[dict] = None
    ledger_entry_id: str = ""

class RTPRequest(BaseModel):
    payee: Party
    amount_minor: int = Field(gt=0)
    currency: str = "GHS"
    reference: str = ""
    expires_at: Optional[str] = None

class RTP(BaseModel):
    rtp_id: str
    payee: Party
    amount_minor: int
    currency: str
    reference: str = ""
    status: Literal["open", "fulfilled", "expired", "cancelled"] = "open"
    created_at: str = Field(default_factory=now_iso)
    fulfilled_by: Optional[TransferResult] = None

class PolicyRule(BaseModel):
    agent_id: str
    max_single_minor: int = 500_00
    daily_limit_minor: int = 2000_00
    approval_threshold_minor: int = 100_00
    allowed_rails: list[Rail] = ["gip", "mmi", "ghanapay", "ecedi"]
    allowed_counterparties: list[str] = []   # empty = any; prefixes like "wallet:mtn:" or "bank:gcb:"
    active: bool = True
