"""Mojaloop corridor module: FSPIOP-style message building plus the DFSP
registry for the simulated hub.

Real deployments: point ML_HUB_URL at the Mojaloop connector (parties,
quotes, transfers) and the adapter speaks FSPIOP to it, with fulfilments
landing on the adapter's /callbacks endpoints. With ML_HUB_URL empty the
adapter talks to a small in-process hub (services.mojaloop.hub), so the
cross-border flow runs end to end with no external network.

Rates reuse the PAPSS demo table so the two cross-border corridors agree.
ILP packets here are demo base64 JSON; the condition/fulfillment pair is a
placeholder for a real crypto-condition setup.
"""
from __future__ import annotations

import base64, hashlib, json, uuid
from typing import Optional

from gupf_common import papss

HUB_NAME = "gupf-hub"
PAYER_DFSP = "gupf"   # the fabric itself acts as a DFSP on the hub

# The simulated hub's connected DFSPs. `account` is the GUPF ledger account
# the adapter credits when a transfer to this DFSP commits.
DFSPS = {
    "gcb":      {"name": "GCB Bank",             "type": "bank",   "currency": "GHS", "country": "GH", "account": "bank:gcb:main"},
    "mtn":      {"name": "MTN MoMo",             "type": "wallet", "currency": "GHS", "country": "GH", "account": "wallet:mtn:main"},
    "telecel":  {"name": "Telecel Cash",         "type": "wallet", "currency": "GHS", "country": "GH", "account": "wallet:telecel:main"},
    "zenithng": {"name": "Zenith Bank Nigeria",  "type": "bank",   "currency": "NGN", "country": "NG", "account": "bank:zenith:ngn"},
    "kuda":     {"name": "Kuda Microfinance",    "type": "wallet", "currency": "NGN", "country": "NG", "account": "wallet:kuda:ngn"},
    "sgb":      {"name": "Societe Generale Benin", "type": "bank", "currency": "XOF", "country": "BJ", "account": "bank:sgb:xof"},
}

# Demo party directory on the hub: MSISDN -> dfsp key
PARTY_ALIASES = {
    "233201111111": "gcb",
    "233202222222": "mtn",
    "233203333333": "telecel",
    "2348012345678": "zenithng",
    "2348087654321": "kuda",
    "22997112233": "sgb",
}

class UnknownParty(Exception):
    pass

class UnknownDfsp(Exception):
    pass

def lookup_dfsp(identifier: str) -> dict:
    dfsp = PARTY_ALIASES.get(identifier)
    if dfsp is None:
        raise UnknownParty(identifier)
    d = DFSPS[dfsp]
    return {"partyIdType": "MSISDN", "partyIdentifier": identifier,
            "partyName": d["name"], "dfsp": dfsp, "currency": d["currency"],
            "country": d["country"], "account": d["account"]}

def dfsp_by_key(key: str) -> dict:
    if key not in DFSPS:
        raise UnknownDfsp(key)
    return DFSPS[key]

def hub_quote(amount_minor: int, source_ccy: str, target_ccy: str) -> dict:
    """FX the hub applies: PAPSS rates for cross-currency, 1:1 with no fee
    when both sides are in the same currency."""
    if source_ccy == target_ccy:
        return {"corridor": f"{source_ccy}/{target_ccy}", "rate": 1.0,
                "amount_minor": amount_minor, "converted_minor": amount_minor,
                "fee_minor": 0, "source_currency": source_ccy,
                "target_currency": target_ccy}
    q = papss.quote(amount_minor, source_ccy, target_ccy)
    return q

# ---- FSPIOP message builders (demo shapes) ---------------------------------

def money(minor: int, currency: str) -> dict:
    """FSPIOP carries money as major-unit strings; GUPF keeps integer minor
    units internally and formats on the wire."""
    return {"currency": currency, "amount": f"{minor / 100:.2f}"}

def party_element(party_id_type: str, identifier: str, fsp_id: Optional[str] = None,
                  name: str = "") -> dict:
    el = {"partyIdType": party_id_type, "partyIdentifier": identifier}
    if name:
        el["partyName"] = name
    if fsp_id:
        el["fspId"] = fsp_id
    return el

def build_quote_request(amount_minor: int, source_ccy: str, target_ccy: str,
                        payee: dict, payer_identifier: str,
                        purpose: str = "") -> dict:
    quote_id = f"qt_{uuid.uuid4().hex[:12]}"
    transaction_id = f"tx_{uuid.uuid4().hex[:12]}"
    req = {
        "quoteId": quote_id,
        "transactionId": transaction_id,
        "amountType": "SEND",
        "payee": party_element(payee["partyIdType"], payee["partyIdentifier"], payee["dfsp"], payee["partyName"]),
        "payer": party_element("MSISDN", payer_identifier, PAYER_DFSP),
        "amount": money(amount_minor, target_ccy),
        "transactionType": {"scenario": "TRANSFER", "initiator": "PAYER",
                            "initiatorType": "CONSUMER", "subScenario": purpose or "P2P"},
        "sourceCurrency": source_ccy,
    }
    return req

def build_transfer_request(quote_id: str, ilp_packet: str, condition: str,
                           target_ccy: str, converted_minor: int,
                           payee_dfsp: str) -> dict:
    return {
        "transferId": f"tr_{uuid.uuid4().hex[:12]}",
        "quoteId": quote_id,
        "payeeFsp": payee_dfsp,
        "payerFsp": PAYER_DFSP,
        "amount": money(converted_minor, target_ccy),
        "ilpPacket": ilp_packet,
        "condition": condition,
        "expiration": f"{__import__('time').strftime('%Y-%m-%dT%H:%M:%SZ', __import__('time').gmtime(__import__('time').time() + 60))}",
    }

def build_ilp_packet(converted_minor: int, target_ccy: str, payee_dfsp: str,
                     account: str, note: str = "") -> tuple[str, str]:
    """Returns (ilp_packet, condition). The fulfillment the hub holds is
    demo-only; a real chain would commit on the crypto-condition."""
    packet = base64.b64encode(json.dumps({
        "amount": money(converted_minor, target_ccy),
        "destination": f"dfsp.{payee_dfsp}.{account}",
        "data": {"note": note},
    }).encode()).decode()
    fulfillment = uuid.uuid4().hex
    condition = hashlib.sha256(bytes.fromhex(fulfillment)).hexdigest()
    return packet, condition
