# Trustee CVM Integration Design

Add real Trustee attestation to Arbiter Hub for CVM workloads across all platforms. Replaces mock-kbs with upstream Trustee for CVM launch attestation. First target: Vitaly's Azure SEV-SNP CVM. Architecture supports all cloud + bare metal TEE platforms.

## Keylime vs Trustee — Complementary, Not Overlapping

| | Trustee | Keylime |
|---|---|---|
| **What it proves** | "Is this a real CVM with correct firmware?" | "Is the OS inside unmodified at runtime?" |
| **Attestation type** | Launch-time (SNP report, TDX quote) | Runtime (TPM quotes, IMA log) |
| **Root of trust** | Hardware TEE (AMD PSP / Intel SGX) | TPM 2.0 (hw or vTPM via SVSM) |
| **When needed** | CVM provisioning / periodic re-attest | Continuous integrity monitoring |

A CVM workload can use both: `backend_types: ["trustee", "keylime"]` — Trustee proves launch integrity, Keylime proves runtime integrity. Same composite pattern as `keylime + falco` today.

**For Vitaly's Azure demo: Trustee alone is sufficient.** Adding Keylime inside the CVM (via SVSM vTPM) is a follow-on.

Upstream work: [Trustee PR #980](https://github.com/confidential-containers/trustee/pull/980) adds Keylime as a backend attestation service for Trustee's KBS — confirms the complementary design.

## Current State

| Component | Status |
|---|---|
| `BackendType.CVM` enum | Added (server + UI) |
| `mock_attestation` backend | Exists, talks KBS API (`/kbs/v0/attest`, `/kbs/v0/health`) |
| `TrusteeBackend` class | Exists in worktree (`secrets-handling`), same KBS API |
| `mock-kbs/` | FastAPI simulator with fake SNP report generation |
| `Containerfile.kbs` | Builds mock-kbs container |
| `mock-kbs.container` quadlet | Deploys on port 8085 |
| Demo cluster Trustee | **Not deployed** — `ARBITER_TRUSTEE_URL` not set |

## CVM Platform Matrix

Trustee is the abstraction layer — it has verifiers for all major TEE types. One backend, all platforms.

| Platform | TEE Type | Evidence Format | Trustee Verifier | Guest Tool | Cloud Attestation Service |
|---|---|---|---|---|---|
| **Azure DCasv5/ECasv5** | AMD SEV-SNP | SNP attestation report | `snp` | `snpguest` | MAA (optional) |
| **Azure DCesv5/ECesv5** | Intel TDX | TD Quote | `tdx` | `tdx-tools` | MAA (optional) |
| **AWS (coming)** | AMD SEV-SNP | SNP report via vTPM | `snp` | `snpguest` | AWS Attestation (N/A yet) |
| **GCP C3D** | AMD SEV-SNP | SNP report | `snp` | `snpguest` | GCP Confidential Computing API |
| **GCP C3** | Intel TDX | TD Quote | `tdx` | `tdx-tools` | GCP Confidential Computing API |
| **IBM Z (s390x)** | Secure Execution | SE attestation | `se` | `pvattest` | IBM Attestation Service |
| **Bare metal (AMD EPYC)** | SEV-SNP | SNP report | `snp` | `snpguest` | None (direct VCEK chain) |
| **Bare metal (Intel Xeon)** | TDX | TD Quote | `tdx` | `tdx-tools` | None (direct Intel certs) |

### Why Trustee, not per-cloud backends

Could write `AzureCVMBackend`, `GCPCVMBackend`, etc. — wrong approach:
- Trustee already handles all TEE evidence formats
- One KBS API, all platforms: `/kbs/v0/attest` takes `tee_type` + `evidence`
- Reference value provisioning (RVPS) works the same regardless of cloud
- CoCo community maintains the verifiers — we don't have to

The CVM guest agent detects platform and passes the right `tee_type`. Trustee does the rest.

### What varies per platform

| Concern | What changes | Where it's configured |
|---|---|---|
| **Evidence extraction** | Different guest tool (`snpguest` vs `tdx-tools` vs `pvattest`) | Guest agent script |
| **Cert chain** | AMD VCEK vs Intel PCK vs IBM SE certs | Trustee `vendor_certs_dir` |
| **Reference values** | Expected launch measurements per image | Trustee RVPS store |
| **Network path** | Cloud attestation service endpoint (MAA, GCP API) | Optional — Trustee can verify locally |

## CVM Authentication — Dual Path

### Path 1: Service Account (Vitaly's demo, immediate)

CVM authenticates to Hub via OIDC client credentials. No IPA dependency on the CVM.

```
CVM → OIDC token (client_credentials grant) → Hub API → /ci/enroll
```

Setup:
1. Create OIDC client `arbiter-cvm-agent` in ahdapa with scope `attestation-agent`
2. Distribute client_id + client_secret to CVM (podman secret, cloud metadata, or env)
3. Guest agent uses credentials to get token, registers workload

Pros: No IPA install on CVM, works in any network, fast to set up.
Cons: Shared credential per CVM fleet — no per-host identity binding.

### Path 2: IPA Enrollment (Full Citizen, production path)

CVM is IPA-enrolled with its own host principal. Same identity model as any RHEL host.

```
CVM → ipa-client-install → host/<fqdn>@REALM
    → kinit / SPNEGO or ahdapa device-code
    → Hub API → /ci/enroll with ipa_principal
```

Setup:
1. IPA-enroll the CVM (`ipa-client-install` or cloud-init kickstart)
2. CVM authenticates via SPNEGO keytab or ahdapa device-code flow
3. `ipa_principal` = `host/<fqdn>@REALM` — same as any IdM client workload
4. HBAC rules gate which CVMs can enroll with which backends/tiers

Pros: Per-host identity, HBAC authorization, certificate lifecycle via certmonger, kuipa keytab sealing.
Cons: Requires IPA reachability from CVM network.

### Implementation: Both paths from day 1

The guest agent supports both — detects which is available:

```bash
if klist -k /etc/krb5.keytab 2>/dev/null | grep -q "host/"; then
    # IPA enrolled — use SPNEGO or ahdapa
    AUTH_METHOD="ipa"
    PRINCIPAL=$(klist -k /etc/krb5.keytab | grep host/ | head -1 | awk '{print $NF}')
else
    # Service account fallback
    AUTH_METHOD="service_account"
    PRINCIPAL="cvm/$(hostname -s)@${REALM}"
fi
```

The Hub doesn't care which auth method — both produce a valid bearer token. The `ipa_principal` field in the enrollment request carries the identity either way.

## Design

### Phase 1: Rename + Real Trustee (Demo Target)

#### 1a. Rename backend: `mock_attestation` → `trustee`

Rename the backend registration name in `main.py` lifespan from `"mock_attestation"` to `"trustee"`. The class already talks Trustee's KBS API — only the registry key changes.

**Files:**
- `server/main.py:85-94` — change `registry.register("mock_attestation", ...)` to `registry.register("trustee", ...)`
- `server/backends/mock_attestation.py` → `server/backends/trustee.py` (move + rename class `MockAttestationBackend` → `TrusteeBackend`; update all `backend="mock_attestation"` strings to `backend="trustee"`)
- `server/models/db.py` — keep `MOCK_ATTESTATION` enum value for migration compat, but add note it's deprecated
- `ui/src/utils/datatypes/globalDataTypes.ts` — add `TRUSTEE = "trustee"` (already exists in enum)
- `deploy/quadlet/mock-kbs.container` → `deploy/quadlet/trustee.container`

No DB migration needed — `backend_types` stores strings, not enum ordinals. Existing workloads with `mock_attestation` in their `backend_types` array would need a one-line SQL update:

```sql
UPDATE workloads SET backend_types = array_replace(backend_types, 'mock_attestation', 'trustee');
```

#### 1b. Deploy real Trustee on Hub node

Replace mock-kbs container with upstream Trustee:

```ini
# deploy/quadlet/trustee.container
[Unit]
Description=Trustee KBS — CVM attestation service
After=network-online.target

[Container]
Image=ghcr.io/confidential-containers/staged-images/kbs:latest
PublishPort=8085:8085
Network=arbiter.network
Volume=/etc/arbiter/trustee:/etc/kbs:ro
Environment=KBS_CONFIG_FILE=/etc/kbs/kbs-config.toml

[Service]
Restart=on-failure
TimeoutStartSec=60

[Install]
WantedBy=default.target
```

Trustee config (`/etc/arbiter/trustee/kbs-config.toml`):

```toml
[global]
insecure_http = true      # internal pod network; TLS terminates at nginx
attestation_token_type = "CoCo"

[attestation_service]
# Use builtin AS (no external Keylime yet — that's the follow-on)
attestation_service_type = "builtin"

[attestation_service.builtin_config]
work_dir = "/var/lib/kbs"
policy_engine = "opa"

[attestation_service.builtin_config.rvps_config]
store_type = "LocalFs"
remote_addr = ""

[attestation_service.builtin_config.snp_verifier]
# AMD VCEK cert chain validation
vendor_certs_dir = "/etc/kbs/amd-certs"
```

AMD VCEK certs: download from AMD KDS for the platform. For Azure CVMs, Microsoft publishes the THIM (Trusted Hardware Identity Management) endpoint that provides the cert chain.

#### 1c. API container env update

Add to `arbiter-hub-api` container environment:

```bash
ARBITER_TRUSTEE_URL=http://trustee:8085
```

Requires API container restart (one-time).

#### 1d. Ansible role updates

Add to `deploy/ansible/roles/arbiter_hub/defaults/main.yml`:

```yaml
arbiter_hub_trustee_enabled: false
arbiter_hub_trustee_image: "ghcr.io/confidential-containers/staged-images/kbs:latest"
arbiter_hub_trustee_port: 8085
```

### Phase 2: CVM Guest Agent (Multi-Platform)

Lightweight agent that runs on any CVM. Detects TEE type, extracts evidence, authenticates (service account or IPA), registers with Hub.

**Script: `tools/cvm-guest-agent.sh`**

```bash
#!/bin/bash
set -euo pipefail
# CVM Guest Agent — multi-platform TEE attestation enrollment

HUB_URL="${ARBITER_HUB_URL:-https://hub.arbiter.demo/api}"
IDP_URL="${ARBITER_IDP_URL:-https://idm.arbiter.demo/idp/realms/arbiter}"
REALM="${ARBITER_REALM:-ARBITER.DEMO}"

# --- 1. Detect TEE type ---
detect_tee() {
    if [ -c /dev/sev-guest ]; then
        echo "snp"
    elif [ -c /dev/tdx_guest ] || [ -d /sys/firmware/tdx ]; then
        echo "tdx"
    elif [ -f /sys/firmware/uv/prot_virt_guest ] && [ "$(cat /sys/firmware/uv/prot_virt_guest)" = "1" ]; then
        echo "se"  # IBM Secure Execution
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

# --- 2. Extract attestation evidence ---
extract_evidence() {
    case "$TEE_TYPE" in
        snp)
            # AMD SEV-SNP — snpguest from github.com/virtee/snpguest
            snpguest report --random --vmpl 0 2>/dev/null | base64 -w0
            ;;
        tdx)
            # Intel TDX — tdx-tools
            tdx_attest quote 2>/dev/null | base64 -w0
            ;;
        se)
            # IBM Secure Execution — pvattest
            pvattest create --output /tmp/se-evidence.bin 2>/dev/null
            base64 -w0 < /tmp/se-evidence.bin
            rm -f /tmp/se-evidence.bin
            ;;
    esac
}

TEE_EVIDENCE=$(extract_evidence)
if [ -z "$TEE_EVIDENCE" ]; then
    echo "ERROR: Failed to extract TEE evidence"
    exit 1
fi
echo "Evidence extracted (${#TEE_EVIDENCE} bytes base64)"

# --- 3. Detect platform ---
detect_platform() {
    if dmidecode -s system-manufacturer 2>/dev/null | grep -qi microsoft; then
        echo "azure"
    elif dmidecode -s system-manufacturer 2>/dev/null | grep -qi "Amazon EC2\|AWS"; then
        echo "aws"
    elif dmidecode -s system-manufacturer 2>/dev/null | grep -qi google; then
        echo "gcp"
    elif dmidecode -s system-manufacturer 2>/dev/null | grep -qi ibm; then
        echo "ibm"
    else
        echo "baremetal"
    fi
}

PLATFORM=$(detect_platform)
echo "Platform: $PLATFORM"

# --- 4. Authenticate — IPA first, service account fallback ---
get_token() {
    # Try IPA keytab (full citizen path)
    if klist -k /etc/krb5.keytab 2>/dev/null | grep -q "host/"; then
        PRINCIPAL=$(klist -k /etc/krb5.keytab | grep "host/" | head -1 | awk '{print $NF}')
        AUTH_METHOD="ipa"
        echo "Auth: IPA ($PRINCIPAL)" >&2

        # Get OIDC token via ahdapa device-code or SPNEGO
        kinit -k -t /etc/krb5.keytab "$PRINCIPAL" 2>/dev/null
        # Use SPNEGO to get OIDC token from ahdapa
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

        curl -sk "${IDP_URL}/protocol/openid-connect/token" \
            -d "grant_type=client_credentials" \
            -d "client_id=${ARBITER_CLIENT_ID:-arbiter-cvm-agent}" \
            -d "client_secret=${ARBITER_CLIENT_SECRET:?Set ARBITER_CLIENT_SECRET}" \
            -d "scope=openid attestation-agent" \
            | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])"
    fi
}

TOKEN=$(get_token)

# --- 5. Register with Arbiter Hub ---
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
    200|201) echo "✓ Enrolled: $(echo "$BODY" | python3 -c "import sys,json; d=json.load(sys.stdin); print(f'ID={d[\"workload_id\"]} state={d[\"state\"]}')")" ;;
    409)     echo "⚠ Already enrolled" ;;
    *)       echo "✗ Failed (HTTP $HTTP_CODE): $BODY"; exit 1 ;;
esac
```

**Or via arbiter-hub-ctl:**

```bash
arbiter-hub-ctl workload quick-enroll \
    --name "azure-cvm-$(hostname -s)" \
    --backends trustee \
    --type cvm
```

### Phase 3: UI Enhancement (Follow-on)

- CVM workload detail page shows SNP report fields (measurement, policy, guest SVN, platform version)
- Trustee backend card on Backends page shows "Trustee KBS" with SNP verification icon
- Attestation history shows TEE evidence alongside verdict

## Deployment Sequence for Demo

1. **Build & push Trustee container** to hub node (or pull upstream image)
2. **Write Trustee config** (`kbs-config.toml`) on hub at `/etc/arbiter/trustee/`
3. **Start Trustee container** on port 8085
4. **Verify**: `curl http://localhost:8085/kbs/v0/health`
5. **Update API env**: add `ARBITER_TRUSTEE_URL=http://trustee:8085` → restart API
6. **Verify**: `curl /backends` now shows `trustee: { healthy: true }`
7. **Vitaly provisions Azure CVM** with SEV-SNP enabled
8. **Run guest agent** on CVM → registers with Hub
9. **Verify**: CVM workload appears on dashboard, Trustee attestation passes

## Vitaly's Onboarding Runbook (Azure SEV-SNP)

### Prerequisites
- Azure subscription with CVM-capable VM sizes (DCasv5/ECasv5)
- Service account credentials for Hub auth (OIDC client `arbiter-cvm-agent`)
- `snpguest` binary on the CVM (from `github.com/virtee/snpguest`)
- Network path: CVM → Hub API (10.0.198.15:8400 or via tunnel)

### Steps

1. **Create OIDC client for CVM fleet** (on IdM/ahdapa — one-time):
   ```bash
   # On idm.arbiter.demo
   ipa oauthclient-add arbiter-cvm-agent \
       --client-secret=<generated> \
       --redirect-uri=https://hub.arbiter.demo/auth/callback \
       --scope="openid attestation-agent"
   ```

2. **Provision Azure CVM:**
   ```bash
   az vm create \
       --resource-group arbiter-demo \
       --name vitaly-cvm-01 \
       --size Standard_DC4as_v5 \
       --image RedHat:rhel-cvm:93_gen2:latest \
       --security-type ConfidentialVM \
       --os-disk-security-encryption-type VMGuestStateOnly \
       --admin-username azureuser
   ```

3. **Install snpguest on CVM:**
   ```bash
   dnf install -y rust cargo
   cargo install snpguest
   ```

4. **Verify SEV-SNP active:**
   ```bash
   ls -la /dev/sev-guest
   dmesg | grep -i sev
   # Should show: "SEV-SNP: SNP guest request communication initialized"
   ```

5. **Register with Arbiter Hub (service account):**
   ```bash
   curl -O https://hub.arbiter.demo/tools/cvm-guest-agent.sh
   chmod +x cvm-guest-agent.sh

   ARBITER_HUB_URL=https://hub.arbiter.demo/api \
   ARBITER_IDP_URL=https://idm.arbiter.demo/idp/realms/arbiter \
   ARBITER_CLIENT_ID=arbiter-cvm-agent \
   ARBITER_CLIENT_SECRET=<secret> \
   ./cvm-guest-agent.sh
   ```

6. **Verify on dashboard:** CVM workload appears with state HEALTHY, backend "trustee", platform "azure"

### Follow-on: IPA-enroll for full citizen identity

Once network path is confirmed:
```bash
ipa-client-install --server=idm.arbiter.demo --domain=arbiter.demo \
    --principal=admin --password=Secret123 --unattended

# Re-run guest agent — it auto-detects IPA keytab and uses SPNEGO
./cvm-guest-agent.sh
# Now shows: "Auth: IPA (host/vitaly-cvm-01.arbiter.demo@ARBITER.DEMO)"
```

## Other Cloud Runbooks (Template)

### GCP Confidential VM (SEV-SNP)

```bash
gcloud compute instances create vitaly-cvm-gcp \
    --machine-type=c3d-standard-4 \
    --confidential-compute-type=SEV_SNP \
    --image-family=rhel-9 --image-project=rhel-cloud \
    --zone=us-central1-a

# Same guest agent — auto-detects snp + gcp
./cvm-guest-agent.sh
```

### GCP Confidential VM (TDX)

```bash
gcloud compute instances create vitaly-cvm-tdx \
    --machine-type=c3-standard-4 \
    --confidential-compute-type=TDX \
    --image-family=rhel-9 --image-project=rhel-cloud \
    --zone=us-central1-a

# Guest agent detects /dev/tdx_guest → tee_type=tdx
./cvm-guest-agent.sh
```

### Bare Metal (AMD EPYC SEV-SNP)

```bash
# BIOS: enable SEV-SNP (PSP firmware ≥ 1.51)
# Host kernel: CONFIG_KVM_AMD_SEV=y, sev_snp module loaded
# Guest: launch with -object sev-snp-guest

# Same guest agent inside the VM
./cvm-guest-agent.sh
# Shows: "Platform: baremetal", "TEE type: snp"
```

### IBM Z Secure Execution

```bash
# SE-enabled LPAR with pvattest tooling
dnf install -y s390-tools  # provides pvattest

./cvm-guest-agent.sh
# Shows: "Platform: ibm", "TEE type: se"
```

## Effort Estimate

| Phase | Work | Estimate |
|---|---|---|
| 1a. Backend rename | Move file, update strings, SQL migration | 1h |
| 1b. Deploy Trustee | Container config, AMD certs, start | 2h |
| 1c. API env + restart | Add env var, restart container | 15min |
| 1d. Ansible role | Add trustee vars/tasks | 1h |
| 2a. Guest agent script | Multi-platform detect + dual auth | 3h |
| 2b. OIDC client setup | Create arbiter-cvm-agent in ahdapa | 30min |
| 3. UI enhancement | CVM detail fields, Trustee card, platform badge | 3h (follow-on) |

**Demo-ready (Phase 1+2): ~8h total.**

## Open Questions

1. **AMD cert chain for Azure**: Pull from Azure THIM endpoint at runtime (Trustee can do this automatically via `vendor_certs_dir` or fetch mode), or bundle?
2. **Network path**: Can Vitaly's Azure CVM reach the demo cluster (10.0.198.*)? Options: VPN, SSH tunnel, or public-facing Hub endpoint.
3. **Re-attestation interval**: How often should the CVM re-prove its TEE integrity? Trustee tokens have a TTL — suggest 1h default matching `default_stale_ttl_seconds`.
4. **SVSM follow-on**: Add Keylime runtime attestation inside CVM via SVSM vTPM? Azure SVSM support is in preview — would enable `["trustee", "keylime"]` composite.
5. **Reference values provisioning**: Who maintains the expected launch measurements per CVM image? Needs an RVPS update workflow when VM images change.
6. **IBM Z**: Does Vitaly have access to an s390x LPAR for SE testing, or is that a separate effort?
