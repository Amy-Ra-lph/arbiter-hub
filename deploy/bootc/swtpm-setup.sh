#!/usr/bin/env bash
# swtpm initialization for Arbiter Hub IdM node (lab/demo only)
# Creates EK cert + platform cert for virtual TPM
set -euo pipefail

# /var/lib/swtpm-localca is certmonger's CA database, not TPM state.
TPMSTATE="/var/lib/swtpm-agent"
STAMP="/var/lib/arbiter-hub/.swtpm-setup-complete"

[ -f "$STAMP" ] && { echo "swtpm already initialized"; exit 0; }

echo "Initializing swtpm state..."
mkdir -p "$TPMSTATE"

swtpm_setup \
    --tpmstate "$TPMSTATE" \
    --tpm2 \
    --createek \
    --create-ek-cert \
    --create-platform-cert \
    --lock-nvram

echo "Starting swtpm socket..."
# swtpm_systemd.te provides init_t→swtpm_t domain transition.
# arbiter_hub.fc labels /var/lib/swtpm-bin as swtpm_exec_t.
SWTPM_BIN=/usr/bin/swtpm
if cp /usr/bin/swtpm /var/lib/swtpm-bin 2>/dev/null; then
    chmod 755 /var/lib/swtpm-bin
    restorecon /var/lib/swtpm-bin 2>/dev/null || true
    SWTPM_BIN=/var/lib/swtpm-bin
fi

# Socket mode for Keylime verifier/registrar on this host.
# not-need-init is required when the TPM state was created by swtpm_setup.
exec "$SWTPM_BIN" socket \
    --tpmstate dir="$TPMSTATE" \
    --tpm2 \
    --ctrl type=tcp,port=2322 \
    --server type=tcp,port=2321 \
    --flags startup-clear,not-need-init
