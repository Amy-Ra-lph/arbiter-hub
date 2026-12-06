#!/usr/bin/env bash
# Arbiter Hub node firstboot — runs once after bootc image deploys
# Enrolls IPA client, requests TLS cert, configures nginx, starts containers + EDA
set -euo pipefail

STAMP="/var/lib/arbiter-hub/.hub-firstboot-complete"
CONFIG="/etc/arbiter-hub/config.env"
LOG="/var/log/arbiter-hub-firstboot.log"

[ -f "$STAMP" ] && { echo "Already provisioned, skipping"; exit 0; }

exec > >(tee -a "$LOG") 2>&1
echo "=== Arbiter Hub firstboot: $(date -Iseconds) ==="

if [ ! -f "$CONFIG" ]; then
    echo "ERROR: $CONFIG not found — inject via cloud-init userdata"
    exit 1
fi
source "$CONFIG"

: "${IPA_DOMAIN:?Set IPA_DOMAIN in config.env}"
: "${IPA_ADMIN_PASSWORD:?Set IPA_ADMIN_PASSWORD in config.env}"
: "${DB_PASSWORD:?Set DB_PASSWORD in config.env}"
HOSTNAME="${HUB_HOSTNAME:-$(hostname -f)}"
IDM_HOST="${IDM_HOSTNAME:?Set IDM_HOSTNAME in config.env}"
if [ -z "${WEBHOOK_SECRET:-}" ]; then
    WEBHOOK_SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
    # Generated locally: agent nodes cannot know this value unless the shared
    # config.env pins WEBHOOK_SECRET, which makes their Falco alerts fail auth.
    echo "WARNING: WEBHOOK_SECRET was auto-generated; set the same value in every node's config.env or Falco alerts will be rejected"
fi
ARBITER_SERVICE_PASSWORD="${ARBITER_SERVICE_PASSWORD:-$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')}"
API_PORT="${API_PORT:-8400}"
MCP_PORT="${MCP_PORT:-8401}"
# Must match the port published by deploy/quadlet/arbiter-hub-ui.container
# (PublishPort=127.0.0.1:8080:8080); nginx proxies location / here.
UI_PORT="${UI_PORT:-8080}"
EDA_PORT="${EDA_PORT:-5001}"
AGENT_HOST="${AGENT_HOSTNAME:-agent}"
ENFORCEMENT_MCP_PORT="${ENFORCEMENT_MCP_PORT:-8900}"
LINUX_MCP_PORT="${LINUX_MCP_PORT:-8000}"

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

# Step 2: TLS cert from IPA via certmonger
echo "Requesting TLS certificate..."
mkdir -p /etc/pki/arbiter-hub
ipa-getcert request \
    -w -k /etc/pki/arbiter-hub/server.key \
    -f /etc/pki/arbiter-hub/server.crt \
    -D "$HOSTNAME" \
    -K "HTTP/$HOSTNAME" \
    -N "CN=$HOSTNAME" \
    -C "systemctl reload nginx" || echo "certmonger request may already exist"

# Step 3: SPNEGO keytab for API container (Kerberos service auth)
# Allows agents to authenticate with host keytab instead of shared password
echo "Configuring Kerberos service authentication..."
SPNEGO_KEYTAB="/etc/arbiter-hub/http.keytab"
SPNEGO_AVAILABLE=false
if command -v ipa &>/dev/null; then
    # Acquire an admin ticket FIRST. The old ordering checked `klist -s` before
    # any kinit, which on a fresh host is always false, so this branch never ran.
    echo "$IPA_ADMIN_PASSWORD" | kinit admin 2>/dev/null || true
    if klist -s 2>/dev/null; then
        ipa service-add "HTTP/$HOSTNAME" 2>/dev/null || echo "HTTP service principal may already exist"
        ipa-getkeytab -s "$IDM_HOST" -p "HTTP/$HOSTNAME" -k "$SPNEGO_KEYTAB" 2>/dev/null || true
        if [ -s "$SPNEGO_KEYTAB" ]; then
            chmod 640 "$SPNEGO_KEYTAB"
            SPNEGO_AVAILABLE=true
        fi
    fi
fi
if [ "$SPNEGO_AVAILABLE" = false ]; then
    echo "SPNEGO unavailable — password auth only"
fi

# Step 4: nginx config from template
echo "Configuring nginx TLS termination..."
if [ -f /etc/nginx/conf.d/arbiter-hub.conf.template ]; then
    sed -e "s|__HOSTNAME__|$HOSTNAME|g" \
        -e "s|__API_PORT__|$API_PORT|g" \
        -e "s|__MCP_PORT__|$MCP_PORT|g" \
        -e "s|__UI_PORT__|$UI_PORT|g" \
        -e "s|__EDA_PORT__|$EDA_PORT|g" \
        -e "s|__AGENT_HOST__|$AGENT_HOST|g" \
        -e "s|__ENFORCEMENT_MCP_PORT__|$ENFORCEMENT_MCP_PORT|g" \
        -e "s|__LINUX_MCP_PORT__|$LINUX_MCP_PORT|g" \
        /etc/nginx/conf.d/arbiter-hub.conf.template \
        > /etc/nginx/conf.d/arbiter-hub.conf
fi
setsebool -P httpd_can_network_connect on 2>/dev/null || true
systemctl enable --now nginx

# Step 5: Container env drop-ins
echo "Configuring container environment..."
mkdir -p /etc/containers/systemd/arbiter-hub-api.container.d \
         /etc/containers/systemd/arbiter-hub-db.container.d

# DB password
cat > /etc/containers/systemd/arbiter-hub-db.container.d/password.conf <<DROPIN
[Container]
Environment=POSTGRESQL_PASSWORD=${DB_PASSWORD}
DROPIN

# Service auth: SPNEGO (primary) + password (fallback)
SPNEGO_MOUNT=""
SPNEGO_ENV=""
if [ "$SPNEGO_AVAILABLE" = true ] && [ -f "$SPNEGO_KEYTAB" ]; then
    SPNEGO_MOUNT="Volume=${SPNEGO_KEYTAB}:/etc/arbiter-hub/http.keytab:ro,Z"
    SPNEGO_ENV="Environment=ARBITER_SPNEGO_ENABLED=true
Environment=ARBITER_SPNEGO_KEYTAB=/etc/arbiter-hub/http.keytab
Environment=ARBITER_SPNEGO_PRINCIPAL=HTTP/$HOSTNAME"
fi

# Step 5a: OIDC resource-server auth + IPA CA trust bundle
# New code is fail-closed: it refuses to start without ARBITER_AUTH_MODE.
# Minimal UBI has no update-ca-trust, so build a combined CA (system + IPA CA)
# and point httpx at it via SSL_CERT_FILE for JWKS TLS verification.
echo "Configuring OIDC auth + IPA CA trust bundle..."
OIDC_ISSUER="${OIDC_ISSUER:-https://${IDM_HOST}/idp}"
OIDC_CLIENT_ID="${OIDC_CLIENT_ID:-arbiter-hub}"
OIDC_UI_CLIENT_ID="${OIDC_UI_CLIENT_ID:-arbiter-hub-ui}"
COMBINED_CA=/etc/arbiter/combined-ca-bundle.pem
mkdir -p /etc/arbiter
{
    cat /etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem 2>/dev/null || true
    cat /etc/ipa/ca.crt 2>/dev/null || true
} > "$COMBINED_CA"

cat > /etc/containers/systemd/arbiter-hub-api.container.d/service-auth.conf <<DROPIN
[Container]
Environment=ARBITER_AUTH_MODE=oidc
Environment=ARBITER_OIDC_ISSUER=${OIDC_ISSUER}
Environment=ARBITER_OIDC_CLIENT_ID=${OIDC_CLIENT_ID}
Environment=ARBITER_OIDC_UI_CLIENT_ID=${OIDC_UI_CLIENT_ID}
Environment=SSL_CERT_FILE=${COMBINED_CA}
Volume=${COMBINED_CA}:${COMBINED_CA}:ro,Z
Environment=ARBITER_LOCAL_ADMIN_ENABLED=true
Environment=ARBITER_LOCAL_ADMIN_PASSWORD=${ARBITER_SERVICE_PASSWORD}
${SPNEGO_ENV}
${SPNEGO_MOUNT}
DROPIN

# Step 5c: OIDC auth mode + IPA CA trust for the API.
# The assessment-fixed images refuse to start without ARBITER_AUTH_MODE and
# verify the IdM JWKS over TLS. The minimal UBI image has no update-ca-trust,
# so hand it a combined bundle via SSL_CERT_FILE.
#   - role claim: ahdapa puts roles in the scope claim, not realm_access.roles
#   - audience:   client_credentials tokens carry their own client_id as aud,
#                 so leave the audience check off for the demo
if [ ! -f /etc/arbiter/combined-ca-bundle.pem ]; then
    mkdir -p /etc/arbiter
    # Host bundle (Fedora bootc image) — the API container is not up yet here.
    cat /etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem \
        > /etc/arbiter/combined-ca-bundle.pem 2>/dev/null || : > /etc/arbiter/combined-ca-bundle.pem
    cat /etc/ipa/ca.crt >> /etc/arbiter/combined-ca-bundle.pem 2>/dev/null || true
    chmod 644 /etc/arbiter/combined-ca-bundle.pem
fi
cat > /etc/containers/systemd/arbiter-hub-api.container.d/auth-mode.conf <<DROPIN
[Container]
Environment=ARBITER_AUTH_MODE=oidc
Environment=ARBITER_OIDC_ISSUER=https://${HOSTNAME}/idp
Environment=ARBITER_OIDC_CLIENT_ID=arbiter-hub
Environment=ARBITER_OIDC_UI_CLIENT_ID=arbiter-hub-ui
# Spaces must be quoted or Quadlet truncates the value to its first word.
Environment=ARBITER_OIDC_UI_SCOPES="openid profile attestation-admin"
# Browser tokens and the local nginx/podman gateways hit the Falco alert route
# without a bearer token; trust them explicitly (upstream default list may differ).
Environment=ARBITER_ALERT_TRUSTED_IPS=10.89.0.1,127.0.0.1,::1,${AGENT_IP:-10.0.0.1}
# Falco alert ingestion requires this header; the agent's Falco http_output
# sends the same value (WEBHOOK_SECRET in the shared config.env).
Environment=ARBITER_WEBHOOK_SECRET=${WEBHOOK_SECRET}
Environment=ARBITER_OIDC_ROLE_CLAIM=
Environment=ARBITER_OIDC_AUDIENCE=
Environment=SSL_CERT_FILE=/etc/arbiter/certs/combined-ca-bundle.pem
Volume=/etc/arbiter/combined-ca-bundle.pem:/etc/arbiter/certs/combined-ca-bundle.pem:ro,Z
DROPIN

# Step 5b: Podman secrets referenced by the quadlets
# arbiter-hub-db/-api mount these as Secret=...; nothing else creates them, and
# without them the units fail with "no secret with name or id".
echo "Creating podman secrets..."
podman secret inspect arbiter-hub-db-password >/dev/null 2>&1 \
    || printf '%s' "$DB_PASSWORD" | podman secret create arbiter-hub-db-password -
podman secret inspect arbiter-hub-admin-password >/dev/null 2>&1 \
    || printf '%s' "$ARBITER_SERVICE_PASSWORD" | podman secret create arbiter-hub-admin-password -

# Step 6: Start quadlet containers
echo "Starting containers..."
systemctl daemon-reload
systemctl start arbiter-hub-db arbiter-hub-api arbiter-hub-mcp arbiter-hub-ui

# Wait for API
for i in $(seq 1 30); do
    curl -sf http://localhost:${API_PORT}/health >/dev/null 2>&1 && break
    sleep 2
done

# Step 6b: Database migrations
# The image ships alembic but nothing runs it; without this every table-backed
# route fails with "relation ... does not exist" while /health still returns 200.
echo "Applying database migrations..."
podman exec -e ALEMBIC_DB_PASSWORD="$DB_PASSWORD" arbiter-hub-api \
    alembic upgrade head || echo "WARNING: alembic upgrade failed — check API logs"

# Step 7: EDA controller
echo "Configuring EDA controller..."
mkdir -p /etc/arbiter
echo "$WEBHOOK_SECRET" > /etc/arbiter/webhook-secret
chmod 600 /etc/arbiter/webhook-secret

# EDA inventory with resolved values.
# /opt is a read-only composefs mount on bootc, so the generated inventory lives
# in /var/lib and is handed to ansible-rulebook explicitly.
EDA_INVENTORY_DIR="/var/lib/arbiter-eda/inventory"
mkdir -p "$EDA_INVENTORY_DIR"
if [ -d /opt/arbiter-eda/inventory ]; then
    cp -an /opt/arbiter-eda/inventory/. "$EDA_INVENTORY_DIR/" 2>/dev/null || true
fi
cat > "$EDA_INVENTORY_DIR/hosts.yml" <<EDAINV
---
all:
  vars:
    arbiter_api_url: http://localhost:${API_PORT}
    arbiter_webhook_secret: ${WEBHOOK_SECRET}
    arbiter_service_password: ${ARBITER_SERVICE_PASSWORD}
  children:
    server:
      hosts:
        ${HOSTNAME}:
          ansible_connection: local
    client:
      hosts:
        ${AGENT_HOSTNAME:-agent}:
          ansible_host: ${AGENT_IP:-127.0.0.1}
EDAINV
chmod 600 "$EDA_INVENTORY_DIR/hosts.yml"

# EDA systemd unit
cat > /etc/systemd/system/arbiter-eda.service <<EDASVC
[Unit]
Description=Arbiter Hub EDA Controller (ansible-rulebook)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=/usr/local/bin/ansible-rulebook \
  --rulebook /opt/arbiter-eda/rulebooks/attestation.yml \
  --inventory /var/lib/arbiter-eda/inventory/hosts.yml \
  --source-dir /opt/arbiter-eda/plugins/event_source
WorkingDirectory=/opt/arbiter-eda
Environment=ARBITER_WEBHOOK_SECRET=${WEBHOOK_SECRET}
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EDASVC

systemctl daemon-reload
systemctl enable --now arbiter-eda

# Step 8: Register webhook
# NOTE: the API runs in a container, so a "localhost" webhook URL points at the
# container itself and every delivery fails ("All connection attempts failed").
# EDA listens on the host — address it by the hub's hostname.
echo "Registering EDA webhook..."
for i in $(seq 1 10); do
    HTTP=$(curl -s -o /dev/null -w "%{http_code}" -X POST http://localhost:${API_PORT}/api/webhooks \
        -H "Content-Type: application/json" \
        -H "Origin: http://localhost:${API_PORT}" \
        -d "{\"url\":\"http://${HOSTNAME}:${EDA_PORT}/\",\"events\":[\"state_transition\"],\"secret\":\"${WEBHOOK_SECRET}\",\"active\":true}" 2>/dev/null)
    [ "$HTTP" = "200" ] || [ "$HTTP" = "201" ] || [ "$HTTP" = "409" ] && break
    sleep 3
done
echo "Webhook registration: HTTP $HTTP"

# Step 9: SPIRE server
# The unit is enabled in the image but firstboot must ensure it is actually
# running; otherwise the health wait below expires and all workload
# registration is silently skipped.
echo "Starting SPIRE server..."
systemctl enable --now spire-server 2>/dev/null || true
for i in $(seq 1 60); do
    spire-server healthcheck -socketPath /tmp/spire-server/private/api.sock 2>/dev/null && break
    sleep 2
done

if spire-server healthcheck -socketPath /tmp/spire-server/private/api.sock 2>/dev/null; then
    echo "SPIRE server healthy"

    # Export trust bundle for agent nodes and serve it for HTTPS bootstrap
    # (agent-firstboot fetches /spire-bundle.crt; scp between VMs has no trust).
    mkdir -p /etc/arbiter/spire /var/www/spire
    spire-server bundle show -socketPath /tmp/spire-server/private/api.sock \
        > /etc/arbiter/spire/bundle.crt 2>/dev/null
    chmod 644 /etc/arbiter/spire/bundle.crt
    # Filename must match the nginx location (location = /spire-bundle.crt)
    # and the agent's fetch URL.
    cp /etc/arbiter/spire/bundle.crt /var/www/spire/spire-bundle.crt
    chmod 644 /var/www/spire/spire-bundle.crt

    # Export JWKS for ahdapa federation (JWT SVID verification).
    # SPIRE 1.11 dropped `bundle show -format jwks` (pem|spiffe only), so build
    # the JWKS from the SPKI keys in the JSON bundle.
    spire-server bundle show -socketPath /tmp/spire-server/private/api.sock \
        -output json > /etc/arbiter/spire/bundle.json 2>/dev/null || true
    chmod 644 /etc/arbiter/spire/bundle.json
    mkdir -p /var/www/spire/.well-known
    python3 - /etc/arbiter/spire/bundle.json /var/www/spire/.well-known/spire-jwks.json <<'PY' \
        || echo "WARNING: JWKS generation failed — ahdapa federation will not work"
import base64, hashlib, json, sys

src, dst = sys.argv[1], sys.argv[2]
data = json.load(open(src))
auths = data.get("jwt_authorities") or data.get("bundle", {}).get("jwt_authorities") or []

def b64url(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()

def spki_to_jwk(der):
    """Minimal SPKI parser: EC P-256/P-384 only (SPIRE's default key type)."""
    # 3 42 00 04 || X || Y  at the tail of an EC SPKI structure
    if len(der) == 91 and der[26] == 0x04:       # P-256
        crv, x, y = "P-256", der[-64:-32], der[-32:]
    elif len(der) == 120 and der[23] == 0x04:    # P-384
        crv, x, y = "P-384", der[-96:-48], der[-48:]
    else:
        raise ValueError(f"unsupported SPKI length {len(der)} (expected EC key)")
    return {"crv": crv, "kty": "EC", "x": b64url(x), "y": b64url(y)}

keys = []
for a in auths:
    if a.get("tainted"):
        continue
    der = base64.b64decode(a.get("public_key", ""))
    jwk = spki_to_jwk(der)
    # Use SPIRE's own key_id as the JWT `kid`. Computing a thumbprint instead
    # produces keys that never match the SVID header (observed: JWKS had one
    # computed kid, tokens carried SPIRE's key_id → "no key verified token").
    jwk["kid"] = a.get("key_id") or ""
    if not jwk["kid"]:
        continue
    jwk["use"] = "sig"
    jwk["alg"] = "ES256" if jwk["crv"] == "P-256" else "ES384"
    keys.append(jwk)

json.dump({"keys": keys}, open(dst, "w"), indent=2)
print(f"JWKS written: {len(keys)} key(s)")
PY
    cp /var/www/spire/.well-known/spire-jwks.json /etc/arbiter/spire/jwks.json 2>/dev/null || true
    chmod 644 /var/www/spire/.well-known/spire-jwks.json 2>/dev/null || true

    # nginx is denied reading var_t files under SELinux (agent got HTTP 403
    # fetching /spire-bundle.crt). /var/www/spire has no built-in fcontext
    # rule, so restorecon is a no-op — label it explicitly for httpd.
    chcon -R -t httpd_sys_content_t /var/www/spire 2>/dev/null || true

    # JWKS/bundle locations are declared in nginx-arbiter-hub.conf.template
    systemctl reload nginx 2>/dev/null || true

    # Pre-register workload entries
    SOCK="/tmp/spire-server/private/api.sock"

    spire-server entry create -socketPath "$SOCK" \
        -spiffeID "spiffe://arbiter.demo/workload/arbiter-hub-api" \
        -parentID "spiffe://arbiter.demo/agent/arbiter-agent" \
        -selector unix:user:root \
        -dns "$HOSTNAME" 2>/dev/null || echo "Hub API entry may already exist"

    spire-server entry create -socketPath "$SOCK" \
        -spiffeID "spiffe://arbiter.demo/workload/governed-agent" \
        -parentID "spiffe://arbiter.demo/agent/arbiter-agent" \
        -selector unix:user:root 2>/dev/null || echo "governed-agent entry may already exist"

    spire-server entry create -socketPath "$SOCK" \
        -spiffeID "spiffe://arbiter.demo/workload/enforcement-mcp" \
        -parentID "spiffe://arbiter.demo/agent/arbiter-agent" \
        -selector unix:user:root 2>/dev/null || echo "enforcement-mcp entry may already exist"

    echo "SPIRE workload entries registered"

    # Register SPIRE as federation source in ahdapa
    echo "Configuring ahdapa SPIFFE federation..."
    echo "$IPA_ADMIN_PASSWORD" | kinit admin 2>/dev/null || true
    JWKS_URL="https://${HOSTNAME}/.well-known/spire-jwks.json"

    # Create ahdapa federation policy via API. ahdapa runs on the IdM node, not
    # here — hitting https://localhost/idp always failed before this fix.
    curl -sk -b /tmp/ahdapa-firstboot-cookies \
        "https://${IDM_HOST}/idp/api/auth/login" \
        -H "Content-Type: application/json" \
        -d "{\"username\":\"admin\",\"password\":\"${IPA_ADMIN_PASSWORD}\"}" \
        -c /tmp/ahdapa-firstboot-cookies 2>/dev/null

    curl -sk -b /tmp/ahdapa-firstboot-cookies \
        "https://${IDM_HOST}/idp/api/admin/federation/policies" \
        -H "Content-Type: application/json" \
        -d "{
            \"name\": \"spire-arbiter-demo\",
            \"issuer\": \"spiffe://arbiter.demo\",
            \"jwks_uri\": \"${JWKS_URL}\",
            \"subject_mapping\": \"spiffe_to_ipa\",
            \"trust_domain\": \"arbiter.demo\",
            \"enabled\": true
        }" 2>/dev/null && echo "Federation policy created" || echo "Federation policy may already exist"

    rm -f /tmp/ahdapa-firstboot-cookies
else
    echo "SPIRE server not healthy — skipping workload registration"
fi

echo "Auth modes: SPNEGO=$SPNEGO_AVAILABLE password=true"
mkdir -p "$(dirname "$STAMP")"
date -Iseconds > "$STAMP"
echo "=== Hub firstboot complete: $(date -Iseconds) ==="
