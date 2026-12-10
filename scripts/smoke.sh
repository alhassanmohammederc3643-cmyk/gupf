#!/usr/bin/env bash
# Smoke-test the running GUPF sandbox. `docker compose up --build`, then:
# `bash scripts/smoke.sh`
set -euo pipefail
SWITCH="${SWITCH:-http://localhost:8001}"
LEDGER="${LEDGER:-http://localhost:8000}"
MOJALOOP="${MOJALOOP:-http://localhost:8002}"

echo "== health"
curl -fsS "$SWITCH/health" && echo
curl -fsS "$LEDGER/health" && echo

echo "== fund + P2P transfer"
curl -fsS -X POST "$LEDGER/accounts" -H 'content-type: application/json' \
  -d '{"id":"smoke:payer","owner":"Smoke payer","kind":"wallet","opening_balance_minor":100000}' > /dev/null
curl -fsS -X POST "$LEDGER/accounts" -H 'content-type: application/json' \
  -d '{"id":"smoke:payee","owner":"Smoke payee","kind":"wallet"}' > /dev/null
curl -fsS -X POST "$SWITCH/transfers" -H 'content-type: application/json' \
  -d '{"debtor":{"scheme":"wallet","id":"smoke:payer"},"creditor":{"scheme":"wallet","id":"smoke:payee"},"amount_minor":2500}'
echo

echo "== programmable e-Cedi issue"
curl -fsS -X POST "$LEDGER/accounts" -H 'content-type: application/json' \
  -d '{"id":"ecedi:issuer:smoke","owner":"Smoke issuer","kind":"ecedi","opening_balance_minor":500000}' > /dev/null
curl -fsS -X POST "$SWITCH/ecedi/issue" -H 'content-type: application/json' \
  -d '{"issuer":{"scheme":"ecedi","id":"ecedi:issuer:smoke"},"amount_minor":20000,"conditions":{"purpose":"school_fees"}}'
echo

echo "== PAPSS quote"
curl -fsS -X POST "$SWITCH/papss/quote" -H 'content-type: application/json' \
  -d '{"amount_minor":10000,"source_currency":"GHS","target_currency":"NGN"}'
echo

echo "== Mojaloop corridor: lookup, quote, transfer"
curl -fsS -X POST "$MOJALOOP/mojaloop/lookup" -H 'content-type: application/json' \
  -d '{"type":"MSISDN","id":"2348012345678"}'
echo
curl -fsS -X POST "$MOJALOOP/mojaloop/quote" -H 'content-type: application/json' \
  -d '{"payee_id":"2348012345678","amount_minor":10000,"source_currency":"GHS"}'
echo
curl -fsS -X POST "$MOJALOOP/mojaloop/transfer" -H 'content-type: application/json' \
  -d '{"debtor":{"scheme":"wallet","id":"smoke:payer"},"payee_id":"2348012345678","amount_minor":1000,"source_currency":"GHS"}'
echo

echo "== reconciliation"
curl -fsS "$LEDGER/reconciliation"
echo
