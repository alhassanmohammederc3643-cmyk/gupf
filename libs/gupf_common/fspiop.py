"""FSPIOP wire helpers for talking to a real Mojaloop connector.

Mojaloop speaks FSPIOP over HTTP: every request carries the interoperability
content type plus FSPIOP-Source / FSPIOP-Destination headers, requests are
answered 202 Accepted, and the actual result arrives later as a PUT callback
to the requesting scheme's callback URL. These helpers build those headers
and shapes; the adapter (services/mojaloop/app.py) runs its full flow
asynchronously when ML_HUB_URL points at a real hub instead of the local
simulated one.
"""
from __future__ import annotations

import time

VERSION = "1.1"

SERVICE_CONTENT_TYPES = {
    "parties": "application/vnd.interoperability.parties+json",
    "quotes": "application/vnd.interoperability.quotes+json",
    "transfers": "application/vnd.interoperability.transfers+json",
}

def now_rfc1123() -> str:
    from email.utils import formatdate
    return formatdate(timeval=None, usegmt=True)

def headers(service: str, source: str, destination: str = "",
            method: str = "POST") -> dict:
    """FSPIOP headers for one request. Content-Type / Accept follow the
    resource (parties, quotes, transfers)."""
    ctype = f"{SERVICE_CONTENT_TYPES[service]};version={VERSION}"
    h = {
        "FSPIOP-Source": source,
        "FSPIOP-Service": service,
        "Date": now_rfc1123(),
        "Content-Type": ctype,
        "Accept": ctype,
    }
    if destination:
        h["FSPIOP-Destination"] = destination
    return h

def party_uri(party_id_type: str, party_id: str, sub_id: str = "") -> str:
    return f"/parties/{party_id_type}/{party_id}" + (f"/{sub_id}" if sub_id else "")

def money(minor: int, currency: str) -> dict:
    return {"currency": currency, "amount": f"{minor / 100:.2f}"}

def read_minor(amount: str) -> int:
    return round(float(amount) * 100)
