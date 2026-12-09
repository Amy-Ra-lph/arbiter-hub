#!/bin/bash
# arbiter-post-upgrade — detect image version change, run post-upgrade hooks.
#
# Runs on every boot via arbiter-post-upgrade.service. Compares the current
# booted image version against a stamp file. On version change: runs hooks
# from /usr/local/lib/arbiter-hub/post-upgrade.d/ in sorted order.

set -euo pipefail

STAMP_FILE="/var/lib/arbiter-hub/.image-version"
HOOKS_DIR="/usr/local/lib/arbiter-hub/post-upgrade.d"

log() { logger -t arbiter-post-upgrade "$*"; echo "arbiter-post-upgrade: $*"; }

# ── Detect role ────────────────────────────────────────────────────
# Role is determined from /etc/arbiter-hub/role if it exists, or
# inferred from hostname pattern (e.g. hub1, agent2, signing1).

detect_role() {
    if [[ -f /etc/arbiter-hub/role ]]; then
        cat /etc/arbiter-hub/role
        return
    fi

    local hn
    hn=$(hostname -s 2>/dev/null || echo "unknown")
    case "$hn" in
        *hub*|*server*)   echo "hub" ;;
        *agent*|*client*) echo "agent" ;;
        *sign*|*attest*)  echo "signing" ;;
        *)                echo "unknown" ;;
    esac
}

# ── Get current image version ──────────────────────────────────────

get_image_version() {
    local version
    version=$(bootc status --json 2>/dev/null | \
        python3 -c "import sys,json; print(json.load(sys.stdin)['status']['booted']['image']['image']['image'])" 2>/dev/null) || true

    if [[ -z "$version" ]]; then
        # Fallback: try rpm-ostree or bootc status text parsing
        version=$(bootc status 2>/dev/null | grep -oP 'Image: \K.*' | head -1) || true
    fi

    echo "${version:-unknown}"
}

CURRENT_VERSION=$(get_image_version)
ARBITER_ROLE=$(detect_role)

log "Boot detected — image: $CURRENT_VERSION, role: $ARBITER_ROLE"

# ── Run hooks ──────────────────────────────────────────────────────

run_hooks() {
    if [[ ! -d "$HOOKS_DIR" ]]; then
        log "No hooks directory ($HOOKS_DIR), skipping"
        return 0
    fi

    local hooks
    hooks=$(find "$HOOKS_DIR" -maxdepth 1 -name '*.sh' -executable | sort)
    if [[ -z "$hooks" ]]; then
        log "No executable hooks in $HOOKS_DIR"
        return 0
    fi

    export ARBITER_ROLE
    export ARBITER_IMAGE_VERSION="$CURRENT_VERSION"

    local hook rc
    for hook in $hooks; do
        log "Running hook: $(basename "$hook")"
        rc=0
        "$hook" 2>&1 | while IFS= read -r line; do log "  $line"; done || rc=$?
        if [[ $rc -ne 0 ]]; then
            log "WARNING: hook $(basename "$hook") exited $rc (continuing)"
        fi
    done
    log "All hooks complete"
}

# ── Version comparison ─────────────────────────────────────────────

if [[ -f "$STAMP_FILE" ]]; then
    PREV_VERSION=$(cat "$STAMP_FILE")
    if [[ "$CURRENT_VERSION" != "$PREV_VERSION" ]]; then
        log "Version changed: $PREV_VERSION -> $CURRENT_VERSION"
        run_hooks
        mkdir -p "$(dirname "$STAMP_FILE")"
        echo "$CURRENT_VERSION" > "$STAMP_FILE"
        log "Stamp file updated"
    else
        log "Version unchanged ($CURRENT_VERSION), nothing to do"
    fi
else
    log "First boot stamp: $CURRENT_VERSION"
    mkdir -p "$(dirname "$STAMP_FILE")"
    echo "$CURRENT_VERSION" > "$STAMP_FILE"
    run_hooks
fi
