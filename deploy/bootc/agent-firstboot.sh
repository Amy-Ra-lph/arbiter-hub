#!/usr/bin/env bash
# Arbiter Hub agent node firstboot — runs once after bootc image deploys
# Enrolls IPA client, configures Keylime agent, deploys demo workloads, registers with Hub
set -euo pipefail

STAMP="/var/lib/arbiter-hub/.agent-firstboot-complete"
CONFIG="/etc/arbiter-hub/config.env"
LOG="/var/log/arbiter-agent-firstboot.log"

[ -f "$STAMP" ] && { echo "Already provisioned, skipping"; exit 0; }

exec > >(tee -a "$LOG") 2>&1
echo "=== Arbiter Agent firstboot: $(date -Iseconds) ==="

if [ ! -f "$CONFIG" ]; then
    echo "ERROR: $CONFIG not found — inject via cloud-init userdata"
    exit 1
fi
source "$CONFIG"

: "${IPA_DOMAIN:?Set IPA_DOMAIN in config.env}"
: "${IPA_ADMIN_PASSWORD:?Set IPA_ADMIN_PASSWORD in config.env}"
HOSTNAME="${AGENT_HOSTNAME:-$(hostname -f)}"
IDM_HOST="${IDM_HOSTNAME:?Set IDM_HOSTNAME in config.env}"
HUB_HOST="${HUB_HOSTNAME:?Set HUB_HOSTNAME in config.env}"
# Front-door contract: nginx exposes the API only under /api/ (it strips the
# prefix). A bare https://host reaches the UI. See SESSION-DEMO-PATCHING.
HUB_API="${HUB_API_URL:-https://${HUB_HOST}/api}"

# Token-exchange client id created on the IdM node (defined statically in
# clients.toml there); the SPIFFE demo scripts read it from this file.
if [ -n "${ARBITER_SPIFFE_CLIENT_ID:-}" ]; then
    echo "$ARBITER_SPIFFE_CLIENT_ID" > /etc/arbiter-hub/spiffe-client-id
    chmod 644 /etc/arbiter-hub/spiffe-client-id
fi

# Step 1: IPA client enrollment
echo "Enrolling IPA client..."
echo "$IPA_ADMIN_PASSWORD" | ipa-client-install \
    --domain="$IPA_DOMAIN" \
    --server="$IDM_HOST" \
    --hostname="$HOSTNAME" \
    --principal=admin \
    --password="$IPA_ADMIN_PASSWORD" \
    --mkhomedir \
    --no-ntp \
    --unattended || echo "IPA client may already be enrolled"

# Step 2: Keylime agent config
echo "Configuring Keylime agent..."
REGISTRAR_IP="${IDM_HOST}"
KEYLIME_CONF="/etc/keylime/agent.conf"

if [ -f "$KEYLIME_CONF" ]; then
    # registrar_ip must be a quoted TOML string — an unquoted hostname is a
    # parser error ("invalid TOML value").
    if grep -q '^registrar_ip' "$KEYLIME_CONF"; then
        sed -i "s|^registrar_ip.*|registrar_ip = \"${REGISTRAR_IP}\"|" "$KEYLIME_CONF"
    else
        printf 'registrar_ip = "%s"\n' "$REGISTRAR_IP" >> "$KEYLIME_CONF"
    fi

    # The packaged config binds the agent API to loopback and advertises
    # 127.0.0.1 as contact_ip. The verifier runs on the IdM node and must
    # reach the agent's port 9002, so bind all interfaces and advertise the
    # node's routable address.
    AGENT_IP_ADDR="${AGENT_IP:-$(hostname -I | awk '{print $1}')}"
    sed -i 's|^ip = .*|ip = "0.0.0.0"|' "$KEYLIME_CONF"
    if grep -q '^contact_ip' "$KEYLIME_CONF"; then
        sed -i "s|^contact_ip.*|contact_ip = \"${AGENT_IP_ADDR}\"|" "$KEYLIME_CONF"
    else
        printf 'contact_ip = "%s"\n' "$AGENT_IP_ADDR" >> "$KEYLIME_CONF"
    fi

    # Fedora 44 ships keylime_port_t for 8881/8892/9002 but not the swtpm
    # ports; without this the agent is denied connecting to its own TPM
    # (avc: denied { name_connect } dest=2321).
    semanage port -a -t keylime_port_t -p tcp 2321 2>/dev/null \
        || semanage port -m -t keylime_port_t -p tcp 2321 2>/dev/null || true
    semanage port -a -t keylime_port_t -p tcp 2322 2>/dev/null \
        || semanage port -m -t keylime_port_t -p tcp 2322 2>/dev/null || true
fi

# swtpm socket for virtual TPM (lab/demo — production uses hardware TPM)
# No /dev/tpm* here, so the agent must be pointed at swtpm over TCP.
if command -v swtpm &>/dev/null; then
    echo "Virtual TPM detected, configuring swtpm..."
    TPMSTATE=/var/lib/swtpm-agent
    mkdir -p "$TPMSTATE"

    # Fedora 44 SELinux denies systemd exec of swtpm_exec_t (203/EXEC).
    # A copy labelled bin_t runs. Tracked as a Fedora policy bug, not a repo bug.
    SWTPM_BIN=/usr/bin/swtpm
    if cp /usr/bin/swtpm /var/lib/swtpm-bin 2>/dev/null; then
        chmod 755 /var/lib/swtpm-bin
        chcon -t bin_t /var/lib/swtpm-bin 2>/dev/null || true
        SWTPM_BIN=/var/lib/swtpm-bin
    fi

    swtpm_setup --tpmstate "$TPMSTATE" --tpm2 --createek --create-ek-cert \
        --create-platform-cert 2>/dev/null || true

    cat > /etc/systemd/system/swtpm-agent.service <<SWTPM
[Unit]
Description=Software TPM for Keylime agent
Before=keylime_agent.service

[Service]
Type=simple
ExecStart=${SWTPM_BIN} socket --tpmstate dir=${TPMSTATE} --tpm2 --ctrl type=tcp,port=2322 --server type=tcp,port=2321 --flags startup-clear,not-need-init
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
SWTPM
    systemctl daemon-reload
    systemctl enable --now swtpm-agent
fi

# TCTI drop-in: without this the agent panics creating a TPM context.
mkdir -p /etc/systemd/system/keylime_agent.service.d
cat > /etc/systemd/system/keylime_agent.service.d/tcti.conf <<TCTI
[Unit]
After=swtpm-agent.service
Wants=swtpm-agent.service

[Service]
# swtpm does not auto-initialize on this build. Flush leaked transient objects
# (0x902 is TPM_RC_OBJECT_MEMORY after crash loops) and issue Startup, or the
# agent fails CreatePrimary.
ExecStartPre=-/usr/bin/tpm2_flushcontext -t -T swtpm:host=127.0.0.1,port=2321
ExecStartPre=-/usr/bin/tpm2_startup -c -T swtpm:host=127.0.0.1,port=2321
Environment="TCTI=swtpm:host=127.0.0.1,port=2321"
Environment="TPM2TOOLS_TCTI=swtpm:host=127.0.0.1,port=2321"
TCTI
# The verifier rejects the tenant unless the agent trusts the CV CA; the IdM
# node publishes it at /keylime-ca.crt (see idm-firstboot.sh).
mkdir -p /var/lib/keylime/cv_ca
if curl -sf --cacert /etc/ipa/ca.crt "https://${IDM_HOST}/keylime-ca.crt" \
        -o /var/lib/keylime/cv_ca/cacert.crt; then
    chown -R keylime:keylime /var/lib/keylime/cv_ca
    chmod 640 /var/lib/keylime/cv_ca/cacert.crt
else
    echo "WARNING: could not fetch keylime CV CA from https://${IDM_HOST}/keylime-ca.crt"
fi

systemctl daemon-reload
systemctl enable --now keylime_agent

# Step 3: Falco configuration
echo "Configuring Falco..."
# The Hub rejects unsigned Falco alerts when its ARBITER_WEBHOOK_SECRET is set.
# Both nodes read WEBHOOK_SECRET from the shared config.env; fail early here so
# a missing value cannot silently produce 401s at alert-ingest time.
: "${WEBHOOK_SECRET:?Set WEBHOOK_SECRET in config.env (must match ARBITER_WEBHOOK_SECRET on the Hub)}"
if [ -f /etc/falco/falco.yaml ]; then
    sed -i 's|^json_output:.*|json_output: true|' /etc/falco/falco.yaml
    sed -i 's|^json_include_output_property:.*|json_include_output_property: true|' /etc/falco/falco.yaml

    # Ship alerts to the Hub. nginx fronts the API; the alert route keeps its
    # /api prefix (see nginx-arbiter-hub.conf.template).
    mkdir -p /etc/falco/config.d
    cat > /etc/falco/config.d/http-output.yaml <<FALCOHTTP
http_output:
  enabled: true
  url: "https://hub.arbiter.demo/api/alerts/falco"
  user_agent: "falco/arbiter-agent"
  insecure: true
  headers:
    X-Arbiter-Webhook-Secret: "${WEBHOOK_SECRET}"
json_output: true
json_include_output_property: true
FALCOHTTP
fi
systemctl enable --now falco-modern-bpf

# Step 4: SPIRE agent setup
echo "Configuring SPIRE agent..."
SPIRE_SERVER="${HUB_HOST}"
SPIRE_CONF="/etc/spire/agent/agent.conf"

if [ -f "$SPIRE_CONF" ]; then
    sed -i "s|__SPIRE_SERVER__|${SPIRE_SERVER}|" "$SPIRE_CONF"

    # Fetch bootstrap cert from SPIRE server
    if [ -n "${SPIRE_JOIN_TOKEN:-}" ]; then
        # hub-firstboot serves the bundle at https://<hub>/spire-bundle.crt.
        # The hub's TLS cert is IPA-issued, so /etc/ipa/ca.crt is the correct
        # trust anchor. The previous scp failed (no root SSH trust) and then
        # silently substituted /etc/ipa/ca.crt as the SPIRE bundle, which is a
        # different CA — the agent could never attest.
        echo "Fetching SPIRE trust bundle over HTTPS..."
        for i in $(seq 1 10); do
            curl -sf --cacert /etc/ipa/ca.crt \
                "https://${SPIRE_SERVER}/spire-bundle.crt" \
                -o /var/lib/spire/agent/bootstrap.crt && break
            sleep 5
        done
        if [ ! -s /var/lib/spire/agent/bootstrap.crt ]; then
            echo "ERROR: could not fetch SPIRE bundle from https://${SPIRE_SERVER}/spire-bundle.crt"
            echo "       refusing to fall back to the IPA CA — it cannot sign SPIRE SVIDs"
            exit 1
        fi
        chown spire:spire /var/lib/spire/agent/bootstrap.crt 2>/dev/null || true

        # Write join token to agent service override
        mkdir -p /etc/systemd/system/spire-agent.service.d
        cat > /etc/systemd/system/spire-agent.service.d/join-token.conf <<SPIRETOK
[Service]
ExecStart=
ExecStart=/usr/local/bin/spire-agent run -config /etc/spire/agent/agent.conf -joinToken ${SPIRE_JOIN_TOKEN}
# The agent runs as user spire but the unix workload attestor must read
# /proc/<pid>/exe of root-owned workloads. Without cap_sys_ptrace every
# fetch fails with "readlink /proc/PID/exe: permission denied" and
# "No identity issued".
AmbientCapabilities=cap_sys_ptrace
SPIRETOK

        systemctl daemon-reload

        # Restrict the workload API socket directory. The agent creates the
        # socket 0777 by default; the enclosing directory is what actually
        # gates access, so lock it to spire:spire 0750. Root (the governed
        # agent container and demo scripts) bypasses directory permissions.
        install -d -m 0750 -o spire -g spire /tmp/spire-agent /tmp/spire-agent/public
        cat > /etc/tmpfiles.d/spire-agent.conf <<'TMPF'
d /tmp/spire-agent 0750 spire spire -
d /tmp/spire-agent/public 0750 spire spire -
TMPF

        systemctl enable --now spire-agent
        echo "SPIRE agent started with join token"
    else
        echo "SPIRE_JOIN_TOKEN not set — SPIRE agent deferred to manual start"
    fi
fi

# Step 5: Canary SSH key (needs runtime entropy, can't bake in image)
echo "Generating canary SSH key..."
mkdir -p /root/.ssh
ssh-keygen -t ed25519 -f /root/.ssh/id_canary -N "" -C "DEMO-CANARY-DO-NOT-USE" 2>/dev/null || true
chmod 600 /root/.ssh/id_canary

# Step 5: Demo workload containers
echo "Starting demo workload containers..."
# demo/agents ships in the image at /var/opt/demo/agents. /opt is a read-only
# composefs mount on bootc, so use /var/opt. The previous version swallowed
# every error, so a missing directory or a failed pull looked like "container
# may already exist".
DEMO_DIR="/var/opt/demo/agents"
mkdir -p "$DEMO_DIR"
umask 077
cat > "$DEMO_DIR/governed.env" <<GENV
HUB_URL=${HUB_API}
IDP_URL=https://${IDM_HOST}/idp
CLIENT_ID=${AHDAPA_CLIENT_ID:-arbiter-hub}
CLIENT_SECRET=${ARBITER_OIDC_CLIENT_SECRET:-}
MCP_URL=https://${HUB_HOST}/mcp
TARGET_HOST=${HOSTNAME}
LOOP=30
# Pinned so restarts reuse one workload row instead of minting a new principal.
AGENT_PRINCIPAL=agent/governed-agent@ARBITER.DEMO
GENV
if [ ! -f "$DEMO_DIR/governed_agent.py" ]; then
    echo "ERROR: $DEMO_DIR/governed_agent.py missing from image — governed-agent not started"
elif podman container exists governed-agent; then
    echo "governed-agent container already exists"
else
    podman run -d --name governed-agent \
        --restart=always \
        --env-file /var/opt/demo/agents/governed.env \
        -v /var/opt/demo/agents:/app:ro,Z \
        docker.io/library/python:3.12-slim \
        sh /app/run_governed.sh \
        || echo "ERROR: governed-agent failed to start — inspect: podman logs governed-agent"
fi

# Step 6: Authenticate to Hub API
# Auth cascade: Kerberos SPNEGO (IPA keytab) → password fallback
echo "Authenticating to Arbiter Hub..."
AUTH_METHOD="none"
TOKEN=""

hub_api_auth() {
    # Try 1: Kerberos SPNEGO via host keytab (zero shared secrets)
    if [ -f /etc/krb5.keytab ]; then
        echo "Attempting Kerberos SPNEGO auth..."
        kinit -k -t /etc/krb5.keytab "host/$HOSTNAME" 2>/dev/null
        if klist -s 2>/dev/null; then
            TOKEN=$(curl -sk --negotiate -u : -X POST "${HUB_API}/auth/negotiate" \
                2>/dev/null | python3 -c "import sys,json; print(json.load(sys.stdin).get('access_token',''))" 2>/dev/null || true)
            if [ -n "$TOKEN" ]; then
                AUTH_METHOD="spnego"
                echo "SPNEGO auth succeeded"
                return 0
            fi
            echo "SPNEGO auth failed or not supported by Hub API — falling back to password"
        fi
    fi

    # Try 2: Password auth (for non-IPA setups or Hub API without SPNEGO)
    if [ -n "${ARBITER_SERVICE_PASSWORD:-}" ]; then
        echo "Attempting password auth..."
        TOKEN=$(curl -sk -X POST "${HUB_API}/auth/local" \
            -H "Content-Type: application/json" \
            -d "{\"username\":\"admin\",\"password\":\"${ARBITER_SERVICE_PASSWORD}\"}" \
            2>/dev/null | python3 -c "import sys,json; print(json.load(sys.stdin).get('access_token',''))" 2>/dev/null || true)
        if [ -n "$TOKEN" ]; then
            AUTH_METHOD="password"
            echo "Password auth succeeded"
            return 0
        fi
        echo "Password auth failed"
    fi

    echo "No auth method succeeded"
    return 1
}

# Step 7: Register workloads with Hub API
echo "Registering workloads with Arbiter Hub..."
for i in $(seq 1 20); do
    HTTP=$(curl -sk -o /dev/null -w "%{http_code}" "${HUB_API}/health" 2>/dev/null)
    [ "$HTTP" = "200" ] && break
    echo "Waiting for Hub API... ($i/20)"
    sleep 5
done

if [ "$HTTP" = "200" ]; then
    if hub_api_auth; then
        curl -sk -X POST "${HUB_API}/workloads" \
            -H "Content-Type: application/json" \
            -H "Authorization: Bearer ${TOKEN}" \
            -d "{
                \"name\": \"agent-${HOSTNAME}\",
                \"hostname\": \"${HOSTNAME}\",
                \"workload_type\": \"host\",
                \"attestation_types\": [\"keylime\"],
                \"metadata\": {\"role\": \"agent\", \"falco\": true}
            }" 2>/dev/null || echo "Workload registration may need manual completion"
        echo "Workload registered (auth=$AUTH_METHOD)"
    else
        echo "Auth failed — workload registration deferred to manual step"
    fi
else
    echo "Hub API not reachable — workload registration deferred to manual step"
fi

mkdir -p "$(dirname "$STAMP")"
date -Iseconds > "$STAMP"
echo "=== Agent firstboot complete: $(date -Iseconds) ==="
