#!/bin/bash
# Pull latest service container images and restart if updated.
set -euo pipefail

log() { echo "container-update: $*"; }

# Only run on hub role (has Quadlet containers)
ROLE="${ARBITER_ROLE:-}"
if [[ "$ROLE" != "hub" && "$ROLE" != "server" ]]; then
    log "Role=$ROLE — no containers to update, skipping"
    exit 0
fi

log "Checking for container image updates..."
UPDATES=$(podman auto-update --dry-run 2>&1 || true)
if echo "$UPDATES" | grep -q "pending"; then
    log "Updates available — pulling..."
    podman auto-update 2>&1 | while IFS= read -r line; do log "  $line"; done
    log "Restarting API for config refresh..."
    systemctl restart arbiter-hub-api.service 2>/dev/null || true
else
    log "All container images up to date"
fi
