#!/bin/bash
# SELinux audit — verify enforcing mode, policy modules, booleans,
# AVC denials, and persistent file contexts on Arbiter Hub nodes.
# CI-callable: exits 0 on pass, 1 on fail.
#
# Usage: selinux-audit.sh [hub|agent|signing]

set -euo pipefail

ROLE="${1:-hub}"
FAIL=0
WARN=0

pass() { echo "  PASS: $*"; }
fail() { echo "  FAIL: $*"; FAIL=$((FAIL + 1)); }
warn() { echo "  WARN: $*"; WARN=$((WARN + 1)); }

echo "=== SELinux Audit (role=$ROLE) ==="

# 1. Enforcing mode
echo "--- Enforcement ---"
MODE=$(getenforce 2>/dev/null || echo "unknown")
if [[ "$MODE" == "Enforcing" ]]; then
    pass "SELinux is Enforcing"
else
    fail "SELinux is $MODE, expected Enforcing"
fi

# 2. Required policy modules
echo "--- Policy modules ---"
LOADED=$(semodule -l 2>/dev/null | awk '{print $1}')

REQUIRED=("arbiter_hub")
case "$ROLE" in
    agent) REQUIRED+=("swtpm_systemd") ;;
    hub|server) REQUIRED+=("swtpm_systemd") ;;
esac

for mod in "${REQUIRED[@]}"; do
    if echo "$LOADED" | grep -qx "$mod"; then
        pass "Module $mod loaded"
    else
        fail "Module $mod NOT loaded"
    fi
done

# 3. AVC denials (recent = last 10 minutes)
echo "--- AVC denials ---"
AVC_OUTPUT=$(ausearch -m avc -ts recent --raw 2>/dev/null || true)
AVC_COUNT=$(echo "$AVC_OUTPUT" | grep -c "denied" 2>/dev/null || echo "0")
if [[ "$AVC_COUNT" -gt 0 ]]; then
    fail "$AVC_COUNT AVC denial(s) in last 10 minutes"
    echo "$AVC_OUTPUT" | head -20
    echo "  --- audit2allow suggestion ---"
    echo "$AVC_OUTPUT" | audit2allow -R 2>/dev/null | head -20 || true
else
    pass "No AVC denials"
fi

# 4. Required booleans
echo "--- Booleans ---"
declare -A BOOLS
case "$ROLE" in
    hub|server) BOOLS=([httpd_can_network_connect]=on) ;;
    agent) ;; # no special booleans required
    signing) ;; # no special booleans required
esac

for bool in "${!BOOLS[@]}"; do
    CURRENT=$(getsebool "$bool" 2>/dev/null | awk -F'> *' '{print $2}' || echo "unknown")
    if [[ "$CURRENT" == "${BOOLS[$bool]}" ]]; then
        pass "$bool=$CURRENT"
    else
        fail "$bool=$CURRENT, expected ${BOOLS[$bool]}"
    fi
done

# 5. Persistent file contexts (detect volatile chcon labels)
echo "--- File context persistence ---"
VOLATILE_PATHS=()
case "$ROLE" in
    hub|server)
        [[ -d /var/www/spire ]] && VOLATILE_PATHS+=("/var/www/spire")
        ;;
    agent)
        [[ -f /var/lib/swtpm-bin ]] && VOLATILE_PATHS+=("/var/lib/swtpm-bin")
        ;;
esac

for path in "${VOLATILE_PATHS[@]}"; do
    RELABEL=$(restorecon -nRv "$path" 2>/dev/null | grep -c "relabeled" || echo "0")
    if [[ "$RELABEL" -gt 0 ]]; then
        warn "$path has volatile labels (would change on restorecon)"
        restorecon -nRv "$path" 2>/dev/null || true
    else
        pass "$path labels are persistent"
    fi
done

# 6. dontaudit check (optional — only if --deep flag passed)
if [[ "${2:-}" == "--deep" ]]; then
    echo "--- Deep audit (dontaudit disabled) ---"
    echo "  Disabling dontaudit rules temporarily..."
    semodule -DB 2>/dev/null || warn "Could not disable dontaudit rules"
    echo "  Exercise workload paths now, then re-run without --deep"
    echo "  Re-enable with: semodule -B"
fi

# Summary
echo ""
echo "=== Results: $FAIL failure(s), $WARN warning(s) ==="
if [[ $FAIL -gt 0 ]]; then
    echo "AUDIT: FAIL"
    exit 1
else
    echo "AUDIT: PASS"
    exit 0
fi
