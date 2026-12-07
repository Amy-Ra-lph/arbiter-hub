#!/bin/sh
# Container entrypoint for the rogue-agent demo workload.
# python:3.12-slim does not ship httpx; install it, then exec the agent.
set -e
pip install --no-cache-dir --quiet --root-user-action=ignore httpx
exec python3 /app/rogue_agent.py "$@"
