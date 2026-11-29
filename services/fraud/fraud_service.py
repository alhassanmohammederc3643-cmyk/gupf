#!/usr/bin/env python3
"""GUPF fraud scoring hook (stdlib only).

POST /score with JSON {amount, rail, agentInitiated, newPayee, hour?}
returns {score: 0..1, label: allow|review|block, reasons: [...]}.

This is a transparent heuristic stand-in for the ML service in the blueprint
(graph neural nets + behavioural biometrics). The interface is the contract:
swap the internals for an ONNX/PyTorch model without touching the switch.
"""
import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

PORT = int(__import__("os").environ.get("PORT", 8090))


def score(payload: dict) -> dict:
    amount = int(payload.get("amount", 0))  # minor units (pesewas)
    rail = payload.get("rail", "GIP")
    hour = payload.get("hour")
    if hour is None:
        hour = datetime.now(timezone.utc).hour

    s = 0.0
    reasons = []

    if amount >= 5_000_000_00:  # >= GHS 5,000,000
        s += 0.45
        reasons.append("very high value")
    elif amount >= 500_000_00:  # >= GHS 5,000
        s += 0.2
        reasons.append("high value")

    if hour < 5 or hour >= 23:
        s += 0.15
        reasons.append("unusual hour")

    if payload.get("agentInitiated"):
        s += 0.1
        reasons.append("agent-initiated")
    if payload.get("newPayee"):
        s += 0.1
        reasons.append("first-time payee")
    if rail == "PAPSS":
        s += 0.1
        reasons.append("cross-border")

    s = round(min(s, 1.0), 2)
    label = "block" if s >= 0.8 else "review" if s >= 0.5 else "allow"
    return {"score": s, "label": label, "reasons": reasons}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/score":
            self.send_error(404)
            return
        length = int(self.headers.get("content-length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        body = json.dumps(score(payload)).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        body = b'{"status":"ok","service":"gupf-fraud"}'
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
