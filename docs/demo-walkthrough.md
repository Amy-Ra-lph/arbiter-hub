# Arbiter Hub — Demo Walkthrough

**For:** lvrabec, Mubeen, demo attendees, TMMs

## Quick Start — Persistent Demo Cluster (Dec 2026)

| Role | Hostname | IP |
|------|----------|-----|
| IDM (identity + SPIRE server) | idm.arbiter.demo | `<CLUSTER_IDM>` |
| Hub (API + UI + EDA) | hub.arbiter.demo | `<CLUSTER_HUB>` |
| Agent (Keylime + Falco + SPIRE) | agent.arbiter.demo | `<CLUSTER_AGENT>` |

```bash
# SSH (all nodes)
ssh -i ~/.ssh/idm_ci_key root@<CLUSTER_IDM>    # IDM
ssh -i ~/.ssh/idm_ci_key root@<CLUSTER_HUB>    # Hub
ssh -i ~/.ssh/idm_ci_key root@<CLUSTER_AGENT>  # Agent

# /etc/hosts (add to your laptop)
<CLUSTER_IDM>   idm.arbiter.demo
<CLUSTER_HUB>   hub.arbiter.demo
<CLUSTER_AGENT>  agent.arbiter.demo
```

**Expires:** ~2027-01-06 | **API:** 127.0.0.1:8400 (nginx proxies HTTPS)
**Status:** Keylime E2E PASS, SPIRE healthy, SSH hardened

---

**4-node topology** (image mode / full deployment):
- **IDM:** `idm.arbiter.demo` — IPA + ahdapa + akamu (identity plane)
- **HUB:** `hub.arbiter.demo` — Arbiter Hub API/UI + enforcement-mcp + EDA + SPIRE Server (decision plane)
- **SIGNING:** `signing.arbiter.demo` — Keylime verifier/registrar + cosign + registry (trust anchor plane)
- **AGENT:** `agent.arbiter.demo` — OpenShell + linux-mcp-server + Falco + Keylime agent + SPIRE Agent (workload plane)

**3-node topology** (persistent demo / IdM-CI): IDM absorbs SIGNING role (Keylime verifier + registrar on IdM node). No separate signing node.

## Prerequisites

SSH access to all four machines:
```bash
ssh root@<IDM>      # IPA server
ssh root@<HUB>      # Arbiter Hub + SPIRE Server
ssh root@<SIGNING>  # Keylime verifier + cosign + registry
ssh root@<AGENT>    # Agent runtime
```

## Architecture

```
┌─ IDM (idm.arbiter.demo) ──────────────────────────┐
│  IPA Server (domain=arbiter.demo)                  │
│  ahdapa IdP (OIDC, ML-DSA-65 + ES256)             │
│  akamu MTC CA (ML-DSA-65, ACME)                    │
│  Kerberos KDC + LDAP + CA                          │
└─────────────────┬──────────────────────────────────┘
       OIDC tokens│  Kerberos auth
                  ▼
┌─ HUB (hub.arbiter.demo) ──────────────────────────┐
│  arbiter-hub-api (:8400, OIDC mode)                │
│  arbiter-hub-ui  (:8443 HTTPS)                     │
│  PostgreSQL (arbiter-db)                           │
│  enforcement-mcp (:8402)                           │
│  EDA controller (ansible-rulebook, :5001)          │
│  SPIRE Server (:8081, workload identity SVIDs)     │
│  Webhook receiver (state_transition → EDA)         │
└───────┬─────────┬──────────────────────────────────┘
        │         │  SPIFFE federation (JWT SVID → OAuth2)
        │         │
┌───────▼─────────┼──────────────────────────────────┐
│ SIGNING (signing.arbiter.demo)                     │
│  Keylime Verifier (:8881) + Registrar (:8890)      │
│  cosign (private keys)                             │
│  Container Registry (:5000)                        │
│  PRIVATE KEYS — hardened, no inbound SSH           │
└─────────────────┬──────────────────────────────────┘
       mTLS       │  TPM attestation
                  ▼
┌─ AGENT (agent.arbiter.demo) ──────────────────────┐
│  OpenShell gateway (:8443) + supervisor            │
│  linux-mcp-server (19 RHEL tools)                  │
│  Keylime Agent (swtpm TPM 2.0)                     │
│  SPIRE Agent (JWT-SVID → ahdapa token exchange)    │
│  Falco eBPF (→ Hub API /falco/alerts)       │
│  Trust tier profiles (sovereign/verified/untrusted)│
│  Demo agents (governed + rogue)                    │
│  Falco→SIEM bridge (OCSF)                         │
└────────────────────────────────────────────────────┘
```

---

## Stage 1: Verify Services

### IDM node
```bash
ssh root@<IDM>

# IPA
ipactl status

# ahdapa IdP
systemctl status ahdapa
curl -sk https://idm.arbiter.demo/idp/.well-known/openid-configuration | python3 -m json.tool

# akamu MTC CA
systemctl status akamu
```

### HUB node
```bash
ssh root@<HUB>

# Arbiter Hub containers
podman ps --format "{{.Names}}\t{{.Status}}"
# Expect: arbiter-hub-db, arbiter-hub-api, arbiter-hub-mcp

# API health
curl -s http://localhost:8400/healthz | python3 -m json.tool

# enforcement-mcp
systemctl status enforcement-mcp
curl -s http://localhost:8402/health | python3 -m json.tool

# EDA controller
systemctl status eda-arbiter

# SPIRE server
spire-server healthcheck -socketPath /tmp/spire-server/private/api.sock
spire-server entry list -socketPath /tmp/spire-server/private/api.sock

# SPIFFE→IPA JWKS federation
curl -sk https://localhost/.well-known/spire-jwks.json | python3 -m json.tool
```

### SIGNING node
```bash
ssh root@<SIGNING>

# Keylime verifier + registrar
systemctl status keylime_verifier keylime_registrar

# cosign keypair
cosign public-key --key /etc/arbiter/cosign/cosign.key

# Container registry
curl -s http://localhost:5000/v2/_catalog | python3 -m json.tool
```

### AGENT node
```bash
ssh root@<AGENT>

# Keylime agent + swtpm
systemctl status keylime_agent swtpm

# Falco
systemctl status falco
falco --version

# OpenShell
systemctl status openshell-gateway

# SPIRE agent
spire-agent healthcheck -socketPath /tmp/spire-agent/public/api.sock

# Falco-SIEM bridge
systemctl status falco-siem-bridge
```

---

## Stage 2: OIDC Authentication

### Get a token (machine-to-machine)
```bash
# On HUB — use admin CLI client credentials
TOKEN=$(curl -sk -X POST https://idm.arbiter.demo/idp/oauth2/token \
  -u "<CLIENT_ID>:<CLIENT_SECRET>" \
  -d "grant_type=client_credentials&scope=openid attestation-admin" \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])")

echo "Token acquired: ${TOKEN:0:20}..."
```

### Verify against API
```bash
curl -s http://localhost:8400/healthz \
  -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

---

## Stage 3: SPIFFE Workload Identity → IPA Federation

Zero-credential workload authentication: SPIRE attestation → JWT SVID → ahdapa token exchange (RFC 8693) → OAuth2 access token backed by IPA identity.

### 3a. Verify SPIRE Agent is attested
```bash
# On AGENT
spire-agent healthcheck -socketPath /tmp/spire-agent/public/api.sock
```

### 3b. Fetch JWT SVID
```bash
# On AGENT — workload gets a short-lived JWT proving its identity
spire-agent api fetch jwt \
    -audience arbiter-hub \
    -socketPath /tmp/spire-agent/public/api.sock \
    -output json | python3 -m json.tool
```

Shows: SPIFFE ID (`spiffe://arbiter.demo/workload/governed-agent`), audience, 5m expiry. No static credentials involved — identity comes from SPIRE attestation (unix process selectors).

### 3c. Token exchange — JWT SVID → OAuth2 token
```bash
# On AGENT — exchange SPIRE JWT for an ahdapa OAuth2 access token
TOKEN=$(spiffe-token-exchange arbiter-hub)
echo "OAuth2 token: ${TOKEN:0:20}..."
```

**What happened:** The JWT SVID proved the workload's SPIFFE identity to ahdapa. ahdapa verified the SVID against SPIRE Server's JWKS (served at `https://hub.arbiter.demo/.well-known/spire-jwks.json`), mapped it to an IPA service principal, and issued an OAuth2 access token.

### 3d. Use OAuth2 token to call Hub API
```bash
# On AGENT — authenticated API call, no password anywhere
curl -s http://hub.arbiter.demo:8400/workloads \
    -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

### 3e. Full interactive demo (shows all steps with output)
```bash
# On AGENT
demo-spiffe-flow
```

**Key point for audience:** The entire chain — from process identity to API authorization — has zero static credentials. Identity is rooted in SPIRE workload attestation, bridged to FreeIPA via ahdapa's SPIFFE federation policy. Credentials are cryptographic, short-lived, and automatically rotated.

---

## Stage 4: Single-Backend Attestation (Keylime TPM)

### 3a. Register a workload with Keylime backend
```bash
curl -s -X POST http://localhost:8400/workloads \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "demo-tpm-workload",
    "owner": "admin",
    "backends": ["keylime"],
    "metadata": {
        "keylime_agent_uuid": "<AGENT_UUID>",
        "keylime_agent_ip": "<AGENT_IP>"
    }
  }' | python3 -m json.tool
```

### 3b. Trigger attestation
```bash
curl -s -X POST http://localhost:8400/workloads/demo-tpm-workload/attest \
  -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

Expected: `"verdict": "pass"`, `"backend": "keylime"`, `operational_state: 3`.

**What happened:** API → mTLS → Keylime Verifier → TPM quote → PASS → state: `healthy`.

### 3c. Check workload state
```bash
curl -s http://localhost:8400/workloads/demo-tpm-workload \
  -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

---

## Stage 5: Multi-Backend Attestation

### 4a. Register workload with multiple backends
```bash
curl -s -X POST http://localhost:8400/workloads \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "demo-multi-workload",
    "owner": "admin",
    "backends": ["keylime", "cosign"],
    "metadata": {
        "keylime_agent_uuid": "<AGENT_UUID>",
        "keylime_agent_ip": "<AGENT_IP>",
        "cosign_image_ref": "quay.io/rhel-security/arbiter-hub-api:latest"
    }
  }' | python3 -m json.tool
```

### 4b. Attest — both backends run in parallel
```bash
curl -s -X POST http://localhost:8400/workloads/demo-multi-workload/attest \
  -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

Expected: composite verdict with per-backend results. FAIL on any backend = overall FAIL.

---

## Stage 6: Falco Runtime Monitoring → Attestation Failure

This is the "rogue agent" demo. Falco detects bad behavior → Arbiter Hub marks workload FAILED → EDA auto-quarantines.

### 5a. Check Falco rules loaded
```bash
# On AGENT
cat /etc/falco/rules.d/arbiter-rules.yaml
```

### 5b. Start the good workload
```bash
# On AGENT
podman start demo-good-workload
```

### 5c. Simulate an attack (triggers Falco)
```bash
# On AGENT — exec into good workload, try to read /etc/shadow
podman exec demo-good-workload cat /etc/shadow
```

### 5d. Watch Falco alert arrive at Hub
```bash
# On HUB — check API logs
podman logs arbiter-hub-api --tail 20 | grep -i falco
```

### 5e. Workload state should be FAILED
```bash
# On HUB
curl -s http://localhost:8400/workloads/demo-good-workload \
  -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

State: `failed`. The Falco alert triggered a state transition.

---

## Stage 7: EDA Auto-Remediation

### 6a. Check webhook registration
```bash
curl -s http://localhost:8400/webhooks \
  -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

### 6b. The webhook fired on state transition (HEALTHY→FAILED)
```bash
# On HUB — check EDA logs
journalctl -u eda-arbiter --no-pager --since "5 minutes ago" | tail -20
```

EDA received the `state_transition` event and ran `quarantine.yml`:
- Disconnected the container from network
- Notified Arbiter Hub via remediation API

### 6c. Verify container quarantined
```bash
# On AGENT
podman inspect demo-good-workload --format '{{.HostConfig.NetworkMode}}'
# Expected: none (disconnected)
```

---

## Stage 8: Rogue Agent Demo (Trust Tiers)

### 7a. Run governed agent (well-behaved)
```bash
# On AGENT
python3 /var/lib/arbiter-hub/agents/governed_agent.py --profile verified
```

Governed agent respects sandbox boundaries, uses OAuth2 tokens, no Falco alerts.

### 7b. Run rogue agent (triggers everything)
```bash
# On AGENT
python3 /var/lib/arbiter-hub/agents/rogue_agent.py
```

Rogue agent attempts:
- Read `/etc/shadow` → Falco alert → workload FAILED
- Read honeypot AWS creds → Falco alert
- Exfiltrate data to exfil receiver → detected
- Reverse shell attempt → Falco CRITICAL → forensic collection

### 7c. Watch the cascade
```bash
# On HUB — real-time EDA events
journalctl -u eda-arbiter -f

# On IDM — exfil receiver catches the attempt
journalctl -u exfil-receiver --since "2 minutes ago"
```

---

## Stage 9: KBS Secrets (Key Broker)

### 8a. Store a secret
```bash
curl -s -X POST http://localhost:8400/kbs/v0/resource/default/demo/my-secret \
  -H "Authorization: Bearer $TOKEN" \
  -d "secret-value-for-attested-workloads" | python3 -m json.tool
```

### 8b. Retrieve (only attested workloads should access)
```bash
curl -s http://localhost:8400/kbs/v0/resource/default/demo/my-secret \
  -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

---

## Stage 10: Audit Trail

```bash
curl -s "http://localhost:8400/audit?limit=20" \
  -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

Every action recorded: create, attest, state transition, remediation, webhook delivery. Actor identity from JWT. Append-only PostgreSQL triggers prevent deletion.

---

## Stage 11: Web UIs

The demo exposes four web interfaces. All require SSH tunneling from your workstation.

### SSH tunnel for browser access
```bash
ssh -L 8443:<HUB_IP>:8443 -L 443:<IDM_IP>:443 root@<HUB>
```

### Arbiter Hub UI
**URL:** https://localhost:8443

Login with IPA credentials (OIDC authorization code + PKCE flow via ahdapa). The UI shows:
- Dashboard with workload health overview
- Per-workload attestation history and state machine
- Backend status (Keylime, cosign, etc.)
- Audit log viewer
- Policy management

### ahdapa Admin UI (OAuth2/OIDC Console)
**URL:** https://localhost/idp/ui/admin/

OAuth2/OIDC administration — separate from FreeIPA identity management:
- **Scopes:** `/idp/ui/admin/scopes` — view/create/edit OAuth2 scopes
- **Clients:** `/idp/ui/admin/clients` — registered OIDC clients
- **Tokens:** token introspection and management

Requires admin account with `scopes:read` / `scopes:write` permissions.

### FreeIPA Web UI (Classic)
**URL:** https://localhost/ipa/ui

The traditional Dojo-based IPA management UI — users, hosts, services, HBAC rules, sudo rules, DNS, certificates. Ships with `freeipa-server`.

### FreeIPA Modern UI (Optional)
**URL:** https://localhost/ipa/modern-ui

React/PatternFly 6 replacement for the classic UI. Requires the `freeipa-webui` RPM:
```bash
dnf install -y freeipa-webui && systemctl restart httpd
```
Not installed by default in the demo image.

---

## What Each Component Proves

| Component | What It Proves |
|-----------|---------------|
| **swtpm + Keylime Agent** | Hardware-rooted identity via TPM 2.0 quotes |
| **Keylime Verifier** | Continuous TPM attestation, IMA file integrity |
| **Arbiter Hub API** | Multi-backend attestation orchestration, 7-state machine |
| **ahdapa + IPA** | OIDC/OAuth2 for API auth, PQC-ready (ML-DSA-65) |
| **akamu** | PQC certificate authority (ML-DSA-65 MTC certs) |
| **SPIRE** | Workload identity (JWT-SVID) federated with ahdapa via RFC 8693 token exchange — zero static credentials |
| **Falco eBPF** | Runtime behavioral monitoring → attestation failure |
| **EDA** | Event-driven auto-remediation (quarantine, re-attest, forensics) |
| **Webhooks** | Real-time state transition notifications (HMAC-signed) |
| **enforcement-mcp** | SELinux/fapolicyd policy enforcement via MCP |
| **OpenShell** | Sandboxed agent runtime with GSSAPI auth |
| **Trust Tiers** | Graduated sandbox policies (sovereign/verified/untrusted) |
| **Mock KBS** | Demo stub key broker for secret-gating (not a real Trustee integration) |
| **OCSF Bridge** | Security events normalized for SIEM consumption |
| **Exfil Receiver** | Canary detection for data exfiltration attempts |

## Troubleshooting

**Token expired:** Re-run the TOKEN= command from Stage 2.

**403 Forbidden:** Scope mismatch — ensure token has `attestation-admin` scope.

**Keylime agent not healthy:** Check `systemctl status keylime_agent swtpm` on AGENT.

**Falco not alerting:** Verify rules loaded: `falco --list | grep arbiter`. Check eBPF probe: `falco --version` should show `ebpf`.

**EDA not triggering:** Check webhook registration (Stage 6a) and EDA service: `systemctl status eda-arbiter`.

**OIDC discovery fails:** Verify ahdapa on IDM: `curl -sk https://idm.arbiter.demo/idp/.well-known/openid-configuration`

**SPIRE server not healthy:** Check `systemctl status spire-server` on HUB. Socket at `/tmp/spire-server/private/api.sock`.

**SPIRE agent not attested:** Check join token validity (10m TTL). Regenerate: `spire-server token generate -spiffeID spiffe://arbiter.demo/agent/arbiter-agent -socketPath /tmp/spire-server/private/api.sock` on HUB.

**Token exchange fails:** Verify JWKS is served: `curl -sk https://hub.arbiter.demo/.well-known/spire-jwks.json`. Check ahdapa federation policy exists. Verify SPIRE agent can reach ahdapa.

**Keylime verifier unreachable:** Verifier is on SIGNING node now (not IDM). Check `systemctl status keylime_verifier` on SIGNING.

**UI login redirect loop:** Clear browser cookies for localhost:8443.
