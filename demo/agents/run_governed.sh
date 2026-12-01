#!/bin/sh
# Container entrypoint for the governed-agent demo workload.
# python:3.12-slim does not ship httpx; install it, then exec the agent with
# the flags it actually accepts (all config is CLI args, not env).
set -e
pip install --no-cache-dir --quiet --root-user-action=ignore httpx
exec python3 /app/governed_agent.py \
  --hub-url "${HUB_URL:-http://hub.arbiter.demo:8400}" \
  --idp-url "${IDP_URL:-https://idm.arbiter.demo/idp}" \
  --client-id "${CLIENT_ID:-arbiter-hub}" \
  --client-secret "${CLIENT_SECRET:-}" \
  --target-host "${TARGET_HOST:-agent.arbiter.demo}" \
  --loop "${LOOP:-30}"
