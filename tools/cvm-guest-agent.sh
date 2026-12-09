#!/bin/bash
set -euo pipefail
# CVM Guest Agent — multi-platform TEE attestation enrollment for Arbiter Hub
# Detects TEE type, extracts evidence, authenticates, registers with Hub.
# Supports: AMD SEV-SNP, Intel TDX, IBM Secure Execution
# Auth: IPA keytab (if enrolled) or OIDC service account (fallback)

HUB_URL="${ARBITER_HUB_URL:-https://hub.arbiter.demo/api}"
IDP_URL="${ARBITER_IDP_URL:-https://idm.arbiter.demo/idp/realms/arbiter}"
REALM="${ARBITER_REALM:-ARBITER.DEMO}"
CLIENT_ID="${ARBITER_CLIENT_ID:-arbiter-cvm-agent}"

# --- Detect TEE type ---
detect_tee() {
    if [ -c /dev/sev-guest ]; then
        echo "snp"
    elif [ -c /dev/tdx_guest ] || [ -d /sys/firmware/tdx ]; then
        echo "tdx"
    elif [ -f /sys/firmware/uv/prot_virt_guest ] && [ "$(cat /sys/firmware/uv/prot_virt_guest)" = "1" ]; then
        echo "se"
    else
        echo ""
    fi
}

TEE_TYPE=$(detect_tee)
if [ -z "$TEE_TYPE" ]; then
    echo "ERROR: No supported TEE detected (/dev/sev-guest, /dev/tdx_guest, or SE)"
    exit 1
fi
echo "TEE type: $TEE_TYPE"

# --- Extract attestation evidence ---
extract_evidence() {
    case "$TEE_TYPE" in
        snp)
            if ! command -v snpguest &>/dev/null; then
                echo "ERROR: snpguest not found — install from github.com/virtee/snpguest" >&2
                exit 1
            fi
            snpguest report --random --vmpl 0 2>/dev/null | base64 -w0
            ;;
        tdx)
            if ! command -v tdx_attest &>/dev/null; then
                echo "ERROR: tdx_attest not found — install tdx-tools" >&2
                exit 1
            fi
            tdx_attest quote 2>/dev/null | base64 -w0
            ;;
        se)
            if ! command -v pvattest &>/dev/null; then
                echo "ERROR: pvattest not found — install s390-tools" >&2
                exit 1
            fi
            local tmpfile
            tmpfile=$(mktemp)
            pvattest create --output "$tmpfile" 2>/dev/null
            base64 -w0 < "$tmpfile"
            rm -f "$tmpfile"
            ;;
    esac
}

TEE_EVIDENCE=$(extract_evidence)
if [ -z "$TEE_EVIDENCE" ]; then
    echo "ERROR: Failed to extract TEE evidence"
    exit 1
fi
echo "Evidence extracted (${#TEE_EVIDENCE} bytes base64)"

# --- Detect platform ---
detect_platform() {
    local mfg
    mfg=$(dmidecode -s system-manufacturer 2>/dev/null || echo "unknown")
    case "$mfg" in
        *[Mm]icrosoft*) echo "azure" ;;
        *[Aa]mazon*|*AWS*) echo "aws" ;;
        *[Gg]oogle*) echo "gcp" ;;
        *IBM*) echo "ibm" ;;
        *) echo "baremetal" ;;
    esac
}

PLATFORM=$(detect_platform)
echo "Platform: $PLATFORM"

# --- Authenticate ---
get_token() {
    # Try IPA keytab first (full citizen path)
    if klist -k /etc/krb5.keytab 2>/dev/null | grep -q "host/"; then
        PRINCIPAL=$(klist -k /etc/krb5.keytab | grep "host/" | head -1 | awk '{print $NF}')
        AUTH_METHOD="ipa"
        echo "Auth: IPA ($PRINCIPAL)" >&2
        kinit -k -t /etc/krb5.keytab "$PRINCIPAL" 2>/dev/null
        curl -sk --negotiate -u : \
            "${IDP_URL}/protocol/openid-connect/token" \
            -d "grant_type=urn:ietf:params:oauth:grant-type:token-exchange" \
            -d "subject_token_type=urn:ietf:params:oauth:token-type:access_token" \
            -d "requested_token_type=urn:ietf:params:oauth:token-type:access_token" \
            -d "scope=openid attestation-agent" \
            | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])"
    else
        # Service account fallback
        PRINCIPAL="cvm/$(hostname -s)@${REALM}"
        AUTH_METHOD="service_account"
        echo "Auth: service account ($PRINCIPAL)" >&2
        if [ -z "${ARBITER_CLIENT_SECRET:-}" ]; then
            echo "ERROR: Set ARBITER_CLIENT_SECRET for service account auth" >&2
            exit 1
        fi
        curl -sk "${IDP_URL}/protocol/openid-connect/token" \
            -d "grant_type=client_credentials" \
            -d "client_id=${CLIENT_ID}" \
            -d "client_secret=${ARBITER_CLIENT_SECRET}" \
            -d "scope=openid attestation-agent" \
            | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])"
    fi
}

TOKEN=$(get_token)

# --- Register with Arbiter Hub ---
echo "Registering with Hub at $HUB_URL ..."
RESPONSE=$(curl -sk -w "\n%{http_code}" -X POST "${HUB_URL}/ci/enroll" \
    -H "Authorization: Bearer ${TOKEN}" \
    -H "Content-Type: application/json" \
    -d "{
        \"ipa_principal\": \"${PRINCIPAL}\",
        \"display_name\": \"${PLATFORM^^} CVM $(hostname -s)\",
        \"workload_type\": \"cvm\",
        \"backend_types\": [\"trustee\"],
        \"metadata\": {
            \"tee_type\": \"${TEE_TYPE}\",
            \"tee_evidence\": \"${TEE_EVIDENCE}\",
            \"platform\": \"${PLATFORM}\",
            \"auth_method\": \"${AUTH_METHOD}\"
        },
        \"auto_attest\": true
    }")

HTTP_CODE=$(echo "$RESPONSE" | tail -1)
BODY=$(echo "$RESPONSE" | head -n -1)

case "$HTTP_CODE" in
    200|201)
        echo "✓ Enrolled: $(echo "$BODY" | python3 -c "import sys,json; d=json.load(sys.stdin); print(f'ID={d[\"workload_id\"]} state={d[\"state\"]}')")"
        ;;
    409)
        echo "⚠ Already enrolled"
        ;;
    *)
        echo "✗ Failed (HTTP $HTTP_CODE): $BODY"
        exit 1
        ;;
esac
