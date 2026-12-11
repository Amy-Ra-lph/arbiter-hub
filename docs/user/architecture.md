# Arbiter Hub Architecture

## What Is Arbiter Hub?

Arbiter Hub is a federation attestation hub for heterogeneous workload trust. It answers one question — *"should this workload be trusted right now?"* — by combining evidence from TPM attestation (Keylime), runtime security alerts (Falco), image signatures (cosign), and policy checks into a single workload state machine, audit trail, and API. It is not a replacement for Keylime, Falco, or SPIRE; it federates them and records the verdicts.

## Component Map

```
            Browser / CLI / CI ── HTTPS 443 ──┐
                                              │
┌───────────────────────────── HUB ───────────▼──────────────────────────────┐
│ nginx :443 ── /api/ ──► arbiter-hub-api :8400 (loopback)                    │
│            ── /      ──► arbiter-hub-ui  :8080 (loopback)                    │
│            ── /mcp   ──► arbiter-hub-mcp :8401 (loopback)                    │
│            ── /mcp/enforcement ──► agent:8900    ── /mcp/linux ──► agent:8000│
│ PostgreSQL 16 (arbiter-hub-db, not published)                                │
│ SPIRE server :8081      EDA / ansible-rulebook :5001                         │
│ (optional mock-kbs :8085, demo only)                                         │
└──────────┬─────────────────────────────────────────────┬────────────────────┘
           │ OIDC/JWKS, Kerberos, Keylime mTLS           │ SPIRE SVID, Keylime,
           │                                             │ Falco webhook, MCP
┌──────────▼──────────── IDM ──────────┐   ┌────────────▼──────────── AGENT ──┐
│ FreeIPA: KDC, LDAP, CA, DNS          │   │ keylime_agent :9002 + swtpm      │
│ ahdapa OIDC :443/idp (Unix socket)   │
│   └─ admin UI: /idp/ui/admin/        │   │ falco-modern-bpf :8765           │
│ keylime_verifier :8881 (mTLS)        │   │ spire-agent (workload API socket)│
│ keylime_registrar :8890/:8891        │   │ enforcement-mcp :8900            │
│ httpd :443 (TLS termination)         │   │ linux-mcp-server :8000           │
└──────────────────────────────────────┘   │ governed workload containers     │
                                           └──────────────────────────────────┘

Optional: SIGNING node — cosign keypair, container registry :5000
          (can be co-located on the Hub; Keylime may also live here
           instead of on IdM in larger topologies).
```

### API tier (`arbiter-hub-api`)

FastAPI application, container image `quay.io/rhel-security/arbiter-hub-api`, UID 1001, read-only rootfs, published only on `127.0.0.1:8400`. Stateless — all state is in PostgreSQL. Key modules:

| Module | Responsibility |
|---|---|
| `server/api/workloads.py` | Workload CRUD, list/filter, soft delete, revoke, remediate, policies |
| `server/api/attestation.py` | Trigger attestation across the workload's backends |
| `server/api/enrollment.py` | Enroll a workload with Keylime verifier (mTLS) |
| `server/api/ci_enrollment.py` | Idempotent `POST /enroll` for CI |
| `server/api/alerts.py` | Falco webhook ingestion (trusted IP + shared secret) |
| `server/api/kbs.py` | Encrypted secret store, state-gated release |
| `server/api/signing.py` | cosign sign/verify subprocess wrapper |
| `server/api/rotation.py` | Image rotation with optional attestation gate |
| `server/api/auth_config.py` | Auth mode discovery, local login, SPNEGO, whoami |
| `server/api/audit.py` | Append-only audit log queries |
| `server/api/health.py` | Health and backend status |
| `server/state/` | 7-state machine + stale-TTL scheduler |
| `server/backends/` | Pluggable Keylime / Falco / cosign / Rekor / mock adapters |
| `server/ratelimit.py` | Shared SlowAPI limiter (`get_remote_address` key) |
| `server/telemetry/` | OpenTelemetry, Prometheus `/metrics`, OCSF events |

### UI tier (`arbiter-hub-ui`)

React + PatternFly 6 SPA, image `quay.io/rhel-security/arbiter-hub-ui`, UID 1001, served on loopback `:8080` and proxied by nginx at `/`. Talks only to `/api/`. Pages: Dashboard, Workloads, Workload Detail (attest/remediate/revoke), Backends, Policies, KBS Secrets, Audit Log, History, Federation topology, Vulnerabilities (placeholder).

### Database (`arbiter-hub-db`)

PostgreSQL 16 container, user `postgres` (uid 26), no host port published. Database name `arbiter`. State directory under `/var/lib/pgsql`. The API runs Alembic migrations (`alembic upgrade head`) at firstboot; current head is **008**.

### nginx

TLS termination (`/etc/pki/arbiter-hub/server.crt`, IPA-issued, certmonger auto-renews). Routes:

| Path | Upstream |
|---|---|
| `/api/alerts/falco` | `127.0.0.1:8400/api/alerts/falco` (keeps prefix) |
| `/api/` | `127.0.0.1:8400/` (strips prefix) |
| `/spire-bundle.crt`, `/.well-known/spire-jwks.json` | static files under `/var/www/spire` |
| `/mcp/enforcement` | `agent.arbiter.demo:8900/mcp` |
| `/mcp/linux` | `agent.arbiter.demo:8000/mcp` |
| `/mcp` and `/mcp/` | `127.0.0.1:8401` |
| `/` | `127.0.0.1:8080` |

Sidecar routes disable buffering and use a 300 s read timeout for streamable-HTTP/SSE responses.

### SPIRE server (Hub)

Issues SVIDs to workloads; serves its trust bundle to agents over nginx. SPIFFE identities federate to IPA through a JWKS endpoint generated at firstboot.

### EDA controller (Hub)

`ansible-rulebook` listening on `:5001`, fed by Hub webhooks, used for automated remediation playbooks.

### MCP servers

- `arbiter-hub-mcp` (Hub, loopback `:8401`) — exposes Hub tools.
- `enforcement-mcp` (Agent, `:8900`) — SELinux/fapolicyd/audit intelligence; privileged container with read-only host mounts for `/etc/selinux`, `/sys/fs/selinux`, `/var/log/audit`, `/etc/fapolicyd`, `/var/lib/aide`.
- `linux-mcp-server` (Agent, `:8000`) — journal/system inspection tools.

### IdM node components

| Component | Port | Purpose |
|---|---|---|
| FreeIPA (`dirsrv`, `krb5kdc`, `kadmind`, `named`, `httpd`, Dogtag) | 53, 88, 389, 636, 443, 749, 464, 8080/8443 | Identity, Kerberos, CA, DNS |
| ahdapa | Unix socket behind httpd `/idp/` | OAuth2/OIDC provider (client credentials, auth code + PKCE, RFC 8693 token exchange) |
| keylime_verifier | 8881 (mTLS) | TPM quote verification |
| keylime_registrar | 8890 (HTTP), 8891 (TLS) | Agent registration |

### Agent node components

| Component | Port | Purpose |
|---|---|---|
| keylime_agent + swtpm | 9002 / 2321-2322 | TPM attestation (swtpm for virtual TPM) |
| falco-modern-bpf | 8765 | eBPF runtime security; ships alerts to the Hub |
| spire-agent | workload API socket `/tmp/spire-agent/public/api.sock` | SVID issuance to local workloads |
| enforcement-mcp / linux-mcp-server | 8900 / 8000 | MCP tool servers (proxied by the Hub) |
| governed workloads | — | Containers registered with the Hub |

## Node roles and trust boundaries

- **IdM** is the identity plane: Kerberos, LDAP, CA, DNS, OIDC, and the Keylime verifier. Keeping it separate from the Hub means Hub compromise does not directly yield CA or directory control.
- **Hub** is the control plane: state, policy, API, UI, audit. It never holds TPM secrets; it holds Keylime mTLS client credentials and the OIDC client secret.
- **Agent** is the data plane: it produces evidence (TPM quotes, Falco alerts, SVIDs) and runs the governed workloads.

## Data flow

### Workload registration

```
agent/CI ── POST /enroll ──► Hub API
                              ├─ creates Workload (state REGISTERED) + audit row
                              ├─ (optional) Keylime verifier enrollment over mTLS
                              ├─ (optional) IPA service principal (CLI, before Hub call)
                              └─ auto_attest → ATTESTING
```

### Attestation loop

```
POST /workloads/{id}/attest
  └─ Hub API selects FOR UPDATE, transitions to ATTESTING
      ├─ for each backend_type:
      │    keylime → verifier mTLS API → agent :9002 → TPM quote
      │    falco   → in-process alert/state check
      │    cosign  → subprocess signature verification
      └─ composite verdict → HEALTHY / FAILED / STALE
         + AttestationRecord + StateTransition + audit row
```

### Alert flow

```
Falco (agent) ── HTTPS POST + X-Arbiter-Webhook-Secret ──► nginx ──► /api/alerts/falco
  └─ trusted IP + secret check → workload lookup by container ID
      └─ transition to FAILED → webhook dispatch → EDA rulebook → remediation
```

### Authentication

| Client | Mechanism |
|---|---|
| Browser | OIDC authorization code + PKCE (`arbiter-hub-ui` client), or SPNEGO when enabled |
| API/CLI/CI | OIDC client credentials (`arbiter-hub` client) → Bearer token |
| Agents | SPNEGO (host keytab) with password fallback |
| Inter-service | mTLS with IPA CA; SPIFFE SVIDs via SPIRE |

Roles are derived from OIDC scopes (`attestation-admin`, `attestation-operator`, `attestation-pipeline`, `attestation-viewer`, `attestation-agent`). The API maps scopes to permissions in `server/auth/rbac.py`.

## Security model

Verified on the reference deployment (2026-12-06):

- **TLS 1.3** negotiated on Hub and IdM; certificates issued by the IPA CA, 2-year validity, auto-renewed by certmonger.
- **SELinux enforcing** on all three nodes.
- **API/UI/MCP bound to loopback**; only nginx and explicitly proxied sidecars are externally reachable. PostgreSQL is not published.
- **Containers**: API/MCP run UID 1001 with read-only rootfs; DB runs as `postgres`. `enforcement-mcp` is privileged by design (SELinux/audit mounts) and is the main container-hardening exception.
- **RBAC**: unauthenticated and invalid-token requests return 401; insufficient scope returns 403; agents see only workloads in their scope.
- **Rate limiting**: SlowAPI is wired (`server/ratelimit.py`, `app.state.limiter`, `SlowAPIMiddleware`). Limits are declared per route (see API reference). Note: the key is the request path + client address, so distinct resource IDs each get their own budget — a caller can spread load across many workloads; per-caller quotas are recommended.
- **Audit log** is append-only: database triggers reject UPDATE and DELETE on `audit_log`.
- **Soft delete**: `DELETE /workloads/{id}` sets `deleted_at`; history is preserved. Deleting a revoked workload requires the admin role.
- **Webhook ingestion** requires a trusted source IP *and* the shared webhook secret when `ARBITER_WEBHOOK_SECRET` is set; without a secret it falls back to caller authorization.
- **Falco alert auth** uses the shared `WEBHOOK_SECRET` from `config.env`.

Known gaps documented in the security audit: no host firewall in the reference images, X-Forwarded/plaintext API on published ports in older quadlets (fixed to loopback in the repo), SPIRE workload socket permissions (0750 in current firstboot), and root SSH with password authentication enabled.

## Database schema

| Table | Purpose |
|---|---|
| `workloads` | Principal, display name, type, backend list, state, TTL, artifact refs, `deleted_at` |
| `attestation_records` | One row per backend result: verdict, evidence/policy hashes, detail JSON |
| `state_transitions` | from/to state, triggered_by, justification, Rekor UUID |
| `audit_log` | Append-only actor/action/target/detail events |
| `policies` | Named policy documents, scope, active flag |
| `kbs_secrets` | Encrypted secret values, required state, workload scope, rotation timestamp |
| `webhook_registrations` | Outbound webhook URL, event list, HMAC secret |
| `alembic_version` | Current migration revision |

Migrations live in `alembic/versions/` (001 initial schema → 008 soft delete). `workloads.deleted_at` is `timestamp with time zone`, added idempotently (`ADD COLUMN IF NOT EXISTS`) so databases patched by hand do not need a stamp.

State machine (`server/state/machine.py`):

| State | Meaning | Allowed transitions |
|---|---|---|
| `registered` | Enrolled, never attested | → attesting |
| `attesting` | Attestation in progress | → healthy, failed, stale |
| `healthy` | Last attestation passed | → attesting, stale, failed, rotating, revoked |
| `stale` | TTL expired without re-attestation | → attesting |
| `failed` | Attestation failed | → under_remediation, revoked |
| `under_remediation` | Active remediation | → attesting |
| `rotating` | Image rotation in progress | → attesting, failed |
| `revoked` | Trust withdrawn | terminal (no transitions) |

## Telemetry

- OpenTelemetry traces on API requests.
- Prometheus metrics at `/metrics` (attestation counts, state distribution, backend latency).
- OCSF-formatted security events.
- Outbound webhooks for `workload.revoked`, state transitions, and attestation outcomes.
