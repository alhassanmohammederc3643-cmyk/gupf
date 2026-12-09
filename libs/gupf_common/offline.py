"""Offline wallets: e-Cedi style vouchers that can be issued online, carried
offline (NFC/SMS/QR), and redeemed later - with double-spend protection via
ledger idempotency. Vouchers are HMAC-signed; only the issuer key can mint them."""
from __future__ import annotations
import base64, hashlib, hmac, json, time, uuid
from typing import Callable, Optional

class InvalidVoucher(Exception):
    pass

def _sign(payload: dict, key: bytes) -> str:
    body = base64.urlsafe_b64encode(json.dumps(payload, sort_keys=True).encode()).decode()
    sig = hmac.new(key, body.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{body}.{sig}"

def _parse(token: str, key: bytes) -> dict:
    try:
        body, sig = token.rsplit(".", 1)
        want = hmac.new(key, body.encode(), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, want):
            raise InvalidVoucher("bad signature")
        return json.loads(base64.urlsafe_b64decode(body.encode()))
    except InvalidVoucher:
        raise
    except Exception:
        raise InvalidVoucher("unparseable voucher")

class OfflineWallet:
    def __init__(self, key: str):
        self.key = key.encode()

    def issue(self, wallet_id: str, amount_minor: int, currency: str = "GHS",
              ttl_seconds: int = 7 * 86400) -> dict:
        vid = "voff_" + uuid.uuid4().hex[:12]
        payload = {"voucher_id": vid, "wallet_id": wallet_id, "amount_minor": amount_minor,
                   "currency": currency, "nonce": uuid.uuid4().hex[:8],
                   "issued_at": int(time.time()), "expires_at": int(time.time()) + ttl_seconds}
        return {**payload, "token": _sign(payload, self.key)}

    def parse(self, token: str) -> dict:
        p = _parse(token, self.key)
        if p["expires_at"] < time.time():
            raise InvalidVoucher("voucher expired")
        return p

    def redeem_plan(self, token: str, payee_id: str) -> dict:
        """Everything the switch needs to settle one redemption. The idem_key is
        derived from the voucher id, so a replayed voucher settles exactly once."""
        p = self.parse(token)
        return {"voucher_id": p["voucher_id"], "wallet_id": p["wallet_id"],
                "amount_minor": p["amount_minor"], "currency": p["currency"],
                "payee_id": payee_id, "idem_key": f"offline_redeem_{p['voucher_id']}"}

    def verify_redeemed(self, token: str) -> str:
        return "offline_redeem_" + self.parse(token)["voucher_id"]
