"""PAPSS corridor module: Pan-African Payment and Settlement System style
cross-border payments in local currencies. Rates are a static demo table;
in production they come from the PAPSS quote service."""
from __future__ import annotations

SPREAD_BPS = 50  # 0.5% corridor fee, charged in the source currency

# demo mid rates, minor units of the target per 1 unit of the source
RATES = {
    "GHS/NGN": 21.50, "NGN/GHS": 0.0465,
    "GHS/USD": 0.093, "USD/GHS": 10.75,
    "GHS/XOF": 0.058, "XOF/GHS": 17.25,
    "NGN/USD": 0.0043, "USD/NGN": 232.60,
}

PAPSS_PURPOSES = {"P2P", "FAMILY_SUPPORT", "TRADE_SERVICES", "EDUCATION", "MEDICAL", "TRAVEL"}

class UnknownCorridor(Exception):
    pass

def quote(amount_minor: int, from_ccy: str, to_ccy: str) -> dict:
    pair = f"{from_ccy}/{to_ccy}"
    if pair not in RATES:
        raise UnknownCorridor(pair)
    rate = RATES[pair]
    converted_minor = round(amount_minor * rate)
    fee_minor = round(amount_minor * SPREAD_BPS / 10_000)
    return {"corridor": pair, "rate": rate, "amount_minor": amount_minor,
            "converted_minor": converted_minor, "fee_minor": fee_minor,
            "source_currency": from_ccy, "target_currency": to_ccy}

def check_purpose(purpose: str) -> bool:
    return purpose in PAPSS_PURPOSES
