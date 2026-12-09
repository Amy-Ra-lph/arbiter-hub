#!/bin/bash
# SELinux reconciliation after bootc image upgrade.
# Loads new/updated policy modules, relabels persistent /var dirs,
# and reconciles booleans that may differ between old and new image.
#
# Runs before other hooks (numbered 05) because container-update and
# db-migrate hooks depend on correct SELinux contexts.

set -euo pipefail

STAMP="/var/lib/arbiter-hub/.selinux-policy-version"
POLICY_DIR="/usr/share/selinux/packages"
CHANGED=0

log() { echo "selinux-relabel: $*"; }

# ── Step 1: Load new or updated policy modules ─────────────────────
#
# RPM %post runs semodule -i at image build time, but the host's
# /var/lib/selinux policy store is persistent — new modules from a
# bootc upgrade don't appear until explicitly loaded.

load_policy_modules() {
    [[ -d "$POLICY_DIR" ]] || return 0

    local loaded
    loaded=$(semodule -l 2>/dev/null | awk '{print $1}')

    local pp mod_name
    for pp in "$POLICY_DIR"/*.pp; do
        [[ -f "$pp" ]] || continue
        mod_name=$(basename "$pp" .pp)

        if ! echo "$loaded" | grep -qx "$mod_name"; then
            log "Loading new policy module: $mod_name"
            if semodule -i "$pp" 2>&1; then
                CHANGED=1
            else
                log "WARNING: semodule -i $pp failed (rc=$?)"
            fi
        else
            # Check if module was updated by comparing checksum
            local current_hash new_hash
            current_hash=$(semodule -l --full 2>/dev/null | awk -v m="$mod_name" '$1==m {print $3}')
            new_hash=$(sha256sum "$pp" 2>/dev/null | awk '{print $1}')
            if [[ -n "$current_hash" && -n "$new_hash" && "$current_hash" != "$new_hash" ]]; then
                log "Updating policy module: $mod_name"
                if semodule -i "$pp" 2>&1; then
                    CHANGED=1
                else
                    log "WARNING: semodule -i $pp update failed (rc=$?)"
                fi
            fi
        fi
    done
}

# ── Step 2: Diff-based relabel (upstream selinux-policy pattern) ────
#
# Replicates the %selinux_relabel_pre/%selinux_relabel_post RPM macro
# pattern from selinux-policy (rpm.macros). On mutable RHEL, RPM
# scriptlets save file_contexts before update and run fixfiles -C after
# to only relabel paths where context definitions changed. On bootc,
# scriptlets don't run on the host, so we do it here.

FILE_CONTEXT_FILE="/etc/selinux/targeted/contexts/files/file_contexts"
FILE_CONTEXT_PRE="/var/lib/arbiter-hub/.file_contexts.pre"

relabel_changed_contexts() {
    if [[ ! -f "$FILE_CONTEXT_FILE" ]]; then
        log "No file_contexts found — skipping relabel"
        return 0
    fi

    if [[ -f "$FILE_CONTEXT_PRE" ]]; then
        # Compare old vs new file_contexts — only relabel changed paths
        if ! diff -q "$FILE_CONTEXT_PRE" "$FILE_CONTEXT_FILE" &>/dev/null; then
            log "file_contexts changed — running diff-based relabel"
            fixfiles -C "$FILE_CONTEXT_PRE" restore 2>&1 | while IFS= read -r line; do
                [[ -n "$line" ]] && log "  $line"
            done
            CHANGED=1
        else
            log "file_contexts unchanged — no relabel needed"
        fi
    else
        # First run — no baseline to diff against. Do a targeted relabel
        # of arbiter data dirs that are known to need correct contexts.
        log "No file_contexts baseline — running initial targeted relabel"
        local dirs=(
            /var/www/spire
            /var/lib/swtpm-agent
            /var/lib/arbiter-hub
            /etc/arbiter
        )
        local dir relabel_output
        for dir in "${dirs[@]}"; do
            if [[ -e "$dir" ]]; then
                relabel_output=$(restorecon -Rv "$dir" 2>&1) || true
                if [[ -n "$relabel_output" ]]; then
                    log "Relabeled: $dir"
                    echo "$relabel_output" | while IFS= read -r line; do
                        log "  $line"
                    done
                    CHANGED=1
                fi
            fi
        done
    fi

    # Save current file_contexts as baseline for next upgrade
    cp -f "$FILE_CONTEXT_FILE" "$FILE_CONTEXT_PRE"
}

# ── Step 3: Reconcile booleans ─────────────────────────────────────
#
# Build-time setsebool -P writes to the image's /var/lib/selinux,
# but the host's persistent store may have different values from the
# prior image. Declare required booleans here.

reconcile_booleans() {
    local -A required_booleans=(
        [httpd_can_network_connect]=on
    )

    local bool required current
    for bool in "${!required_booleans[@]}"; do
        required="${required_booleans[$bool]}"
        current=$(getsebool "$bool" 2>/dev/null | awk -F'> *' '{print $2}' || echo "")

        if [[ -n "$current" && "$current" != "$required" ]]; then
            log "Setting boolean $bool=$required (was $current)"
            setsebool -P "$bool" "$required" 2>/dev/null || \
                log "WARNING: setsebool -P $bool $required failed"
            CHANGED=1
        fi
    done
}

# ── Execute ────────────────────────────────────────────────────────

log "Starting SELinux post-upgrade reconciliation"

load_policy_modules
relabel_changed_contexts
reconcile_booleans

# Record what policy version we reconciled against
POLICY_VER=$(rpm -q selinux-policy 2>/dev/null || echo "unknown")
mkdir -p "$(dirname "$STAMP")"
echo "$POLICY_VER" > "$STAMP"

if [[ $CHANGED -eq 1 ]]; then
    log "SELinux changes applied (policy: $POLICY_VER)"
else
    log "No SELinux changes needed (policy: $POLICY_VER)"
fi
