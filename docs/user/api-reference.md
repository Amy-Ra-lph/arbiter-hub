# Arbiter Hub API Reference

FastAPI application, version `0.1.0`. OpenAPI JSON is served at `/openapi.json`; interactive docs at `/docs` (unless disabled by the deployment).

## Base URL

| Access path | Example | Notes |
|---|---|---|
| Through nginx | `https://hub.example.com/api/…` | nginx strips `/api/` and proxies to `127.0.0.1:8400/` |
| Direct (Hub host only) | `http://127.0.0.1:8400/…` | Plain HTTP on loopback; API is not published externally |

Paths below are **relative to the API root**. Add `/api` when going through nginx.

Two routes intentionally keep an `/api` prefix inside the app because external senders use them directly: `POST /api/alerts/falco` and `POST /api/webhooks` (plus `GET/DELETE /api/webhooks`).

## Authentication

### OIDC bearer token (normal)

```bash
SECRET=$(cat /etc/arbiter-hub/ahdapa-client-secret)
TOKEN=$(curl -sk -X POST https://idm.example.com/idp/token \
  -d 'grant_type=client_credentials' \
  -d 'client_id=arbiter-hub' \
  --data-urlencode "client_secret=$SECRET" \
  --data-urlencode 'scope=openid attestation-admin' \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])')

curl -sk -H "Authorization: Bearer $TOKEN" https://hub.example.com/api/workloads
```

The token endpoint is `https://<idm>/idp/token` (ahdapa). Discovery: `GET https://<idm>/idp/.well-known/openid-configuration`. Default access-token lifetime is **900 s**.

### Scopes → roles

| Scope | Role | Permissions |
|---|---|---|
| `attestation-admin` | admin | everything: read/register/attest/enroll/revoke/remediate/rotate/sign/verify/policies/audit/backends/KBS/webhooks |
| `attestation-operator` | operator | read, register, attest, enroll, remediate, verify, audit, backends, compliance, reattest |
| `attestation-pipeline` | pipeline | read, attest, ci_enroll, rotate, sign, verify, compliance, backends |
| `attestation-viewer` | viewer | read workloads/audit/backends/compliance, verify |
| `attestation-agent` | agent | read workloads/compliance/backends/audit, verify, request_reattest |

Requests without a valid token → **401**. Valid token without the required permission → **403**.

### SPNEGO (Kerberos)

```bash
kinit admin
curl -sk --negotiate -u : https://hub.example.com/api/workloads
```

### Local auth (standalone / demo fallback)

Enabled when `ARBITER_AUTH_MODE=local` or `ARBITER_LOCAL_ADMIN_ENABLED=true`.

```bash
curl -sk -X POST https://hub.example.com/api/auth/local \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"…"}'
# {"access_token":"…","token_type":"bearer","expires_in":…}
```

Rate limit: 10/minute.

## Rate limits

SlowAPI, keyed by client address **and request path** (each distinct resource path has its own budget — see caveat below).

| Route | Limit |
|---|---|
| `POST /workloads/{id}/attest` | 10/minute |
| `POST /workloads` | 30/minute |
| `POST /workloads/{id}/enroll` | 10/minute |
| `POST /enroll` (CI) | 5/minute |
| `POST /workloads/{id}/rotate` | 10/minute |
| `POST /workloads/{id}/rotate-and-verify` | 5/minute |
| `POST /api/alerts/falco` | 60/minute |
| `POST /auth/local` | 10/minute |
| `POST /sign` | 5/minute |
| `POST /verify` | 20/minute |

Exceeding a limit returns **429**:

```json
{"error": "Rate limit exceeded: 10 per 1 minute"}
```

Caveat: because the key includes the path, calls to 100 different workload IDs can each consume their own 10/minute budget. Do not rely on these limits as a global per-caller quota.

## Endpoints

### Health & status

#### GET /health — public
```bash
curl -s http://127.0.0.1:8400/health
```
```json
{"status":"ok","service":"arbiter-hub","version":"0.1.0","node_id":"12fc0a3b5052","backends_healthy":true,"backend_count":2}
```

#### GET /backends — public (no auth dependency)
```json
{"keylime":{"healthy":true,"backend":"keylime","last_check":"2026-12-06T15:00:00Z","detail":{}}, "falco":{…}}
```

#### GET /metrics — Prometheus (not in OpenAPI)

#### GET /auth/config — public
Returns the auth mode and OIDC parameters the UI needs:
```json
{"auth_mode":"oidc","issuer":"https://idm.example.com/idp","client_id":"arbiter-hub-ui","scopes":"openid profile attestation-admin","local_auth_enabled":false,"spnego_enabled":true}
```

#### GET /auth/whoami — any authenticated caller
```json
{"principal":"service/perf-workload-0001@ARBITER.DEMO","roles":["attestation-admin"],"actor_type":"service"}
```

#### POST /auth/negotiate — SPNEGO, returns a bearer token; may include `WWW-Authenticate: Negotiate`

### Workloads

#### GET /workloads
Query parameters:

| Name | Type | Default | Notes |
|---|---|---|---|
| `state` | enum | none | `registered`, `attesting`, `healthy`, `stale`, `failed`, `under_remediation`, `rotating`, `revoked` |
| `workload_type` | enum | none | `agentic`, `cvm`, `service`, `bootc` |
| `startIndex` | int ≥1 | 1 | Offset is `startIndex - 1` |
| `count` | int 1–100 | 25 | Page size |

Response (`WorkloadList`):
```json
{"items":[{"id":"…","ipa_principal":"service/…@REALM","display_name":"…","workload_type":"agentic","current_state":"healthy","backend_types":["keylime"],"stale_ttl_seconds":3600,"registered_at":"…","last_attested_at":"…","artifact_ref":null,"artifact_digest":null,"previous_artifact_digest":null,"metadata":{}}],"total":1,"start_index":1,"count":25}
```
Soft-deleted workloads are excluded. Non-admin callers see only workloads whose principal is in their scope list.

#### GET /workloads/{id} — requires `read_workload`
404 if missing, soft-deleted, or out of scope.

#### POST /workloads — requires `register_workload`, 30/minute, 201
```bash
curl -sk -X POST https://hub.example.com/api/workloads \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"ipa_principal":"service/web-01@ARBITER.DEMO","display_name":"web-01","workload_type":"service","backend_types":["keylime","falco"],"stale_ttl_seconds":3600}'
```
Body: `ipa_principal` (1–512), `display_name` (1–255), `workload_type`, `backend_types` (1–10; `keylime`, `trustee`, `cosign`, `rekor`, `falco`, `measured_boot`, `mock_attestation`), `stale_ttl_seconds` 60–604800, optional `artifact_ref`, `artifact_digest`, `metadata`. `backend_type` (singular) is accepted as a compatibility alias. Duplicate principal → **409**.

#### DELETE /workloads/{id} — requires `register_workload`
Soft delete: sets `deleted_at`, writes an audit row, returns `{"status":"deleted","deleted_at":"…"}`. Deleting a `revoked` workload requires the admin role (403 otherwise).

#### GET /workloads/{id}/attestations
Paginated attestation history (`startIndex`, `count`). Items: `{id, workload_id, backend, verdict, evidence_hash, policy_hash, detail, rekor_entry_uuid, created_at}`. Verdicts: `pass`, `fail`, `error`, `unavailable`.

#### GET /workloads/{id}/transitions
Paginated state-transition history: `{id, workload_id, from_state, to_state, triggered_by, justification, rekor_entry_uuid, created_at}`.

#### GET /workloads/{id}/compliance
```json
{"workload_id":"…","compliant":true,"checks":[{"name":"…","passed":true,"detail":"…"}],"evaluated_at":"…"}
```

#### POST /workloads/{id}/attest — requires `trigger_attestation`, 10/minute
```bash
curl -sk -X POST -H "Authorization: Bearer $TOKEN" \
  https://hub.example.com/api/workloads/$ID/attest
```
Response:
```json
{"workload_id":"…","verdict":"pass","state":"healthy","attestation_id":"…","per_backend":[{"backend":"falco","verdict":"pass"}],"message":null}
```
`verdict` is the composite (`pass`, `fail`, `error`, `unavailable`); the workload moves to `healthy`, `failed`, or `stale`. 404 unknown workload; 409 invalid transition.

#### POST /workloads/{id}/revoke — requires `revoke_workload`
Body `{"justification":"…"}` (required, ≤4096). Returns `{"status":"revoked","transition_id":"…"}`. Dispatches `workload.revoked` webhooks and asks each backend to revoke (best-effort). 409 if the transition is invalid.

#### POST /workloads/{id}/remediate — requires `remediate_workload`
Body `{"justification": optional}`. Moves `failed` → `under_remediation`. Returns `{"status":"under_remediation","transition_id":"…"}`.

### Attendance / enrollment

#### POST /workloads/{id}/enroll — requires `enroll_workload`, 10/minute
Registers the workload's agent with the Keylime verifier, then optionally triggers attestation.

Body (`EnrollRequest`): `tpm_policy` (default `{"mask":"0x0"}`), `runtime_policy` (string), `runtime_policy_name`, `ak_tpm`, `mtls_cert`, `auto_attest` (default true).

Response (`EnrollResult`): `{"workload_id":"…","success":true,"backend":"keylime","state":"healthy","attestation_triggered":true,"detail":{}}`.

Requires workload state `registered`, `failed`, or `under_remediation` (else 409); requires at least one `keylime` backend (400 otherwise).

#### POST /enroll — CI enrollment, requires `ci_enroll`, 5/minute
Idempotent: returns an existing workload if healthy/in-progress, cleans and re-enrolls a `failed` workload, 409 for `revoked`.

```bash
curl -sk -X POST https://hub.example.com/api/enroll \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"ipa_principal":"service/ci-1@ARBITER.DEMO","display_name":"ci-1","workload_type":"agentic","backend_types":["keylime"],"auto_attest":true}'
```

Body: `ipa_principal`, `display_name` (≤256), `workload_type`, `backend_types` (list of strings, 1–10), optional `artifact_ref` (≤1024), `image_digest` (≤256), `metadata`, `auto_attest` (default true).

Response (`CIEnrollResponse`): `{"workload_id":"…","state":"attesting","attestation_triggered":true,"backends_registered":["keylime"],"detail":{}}`.

### Policies

#### GET /policies — paginated
#### POST /policies — requires `create_policy`, 201
Body: `{"name","policy_type" (default "simple"),"policy_content" (JSON object),"scope" (optional),"active" (default true)}`.
#### PATCH /policies/{id} — requires `update_policy`
Body: any of `{"active","policy_content","scope"}`.

### Alerts

#### POST /api/alerts/falco — 60/minute
No bearer token required, but two auth paths:

1. `ARBITER_WEBHOOK_SECRET` set (production): sender must be in `ARBITER_ALERT_TRUSTED_IPS` (**403** otherwise) **and** send `X-Arbiter-Webhook-Secret` matching the secret (**401** otherwise), compared in constant time.
2. Secret unset (legacy/dev): sender must be trusted or hold `trigger_attestation`.

```bash
curl -sk -X POST https://hub.example.com/api/alerts/falco \
  -H 'Content-Type: application/json' \
  -H "X-Arbiter-Webhook-Secret: $WEBHOOK_SECRET" \
  -d '{"output":"…","priority":"Warning","rule":"…","output_fields":{"container.id":"<container-id>"}}'
```
Looks up a workload by `metadata.container_id` / Falco `container.id`; transitions it to `failed` when matched. Response includes `transitioned` and the hostname; unknown containers are accepted with `{"transitioned":false,"detail":"no workload for container=…"}`.

### Signing

#### POST /sign — requires `sign_artifact`, 5/minute
Body `{"artifact_ref":"registry/image@sha256:…","key_ref": optional}`. Runs `cosign sign --yes`; 503 if cosign is missing, 504 on timeout, 500 on failure.
Response `{"status":"signed","artifact_ref":"…","output":"…"}`.

#### POST /verify — requires `verify_artifact`, 20/minute
Body `{"artifact_ref":"…"}`. Response `{"verified":true|false,"artifact_ref":"…","output"|"error":"…"}`.

### Image rotation

#### POST /workloads/{id}/rotate — requires `trigger_attestation`, 10/minute
Body `{"artifact_ref":"…","artifact_digest":"sha256:…","auto_attest":true}`. Requires state `healthy`; 409 if the digest already matches.
Flow: healthy → rotating → attesting (cosign verify) → healthy or failed.
Response: `{"workload_id","previous_digest","new_digest","new_ref","state","attestation_triggered"}`.

#### POST /workloads/{id}/rotate-and-verify — 5/minute
Same body; runs rotation, attestation, and a compliance gate. Returns `GateCheckResult`:
`{"workload_id","gate_passed","state","compliance":{…},"attestation_current":bool,"detail":{}}`.

### Key Broker Service (KBS)

All KBS routes are under the `/kbs/v0` prefix.

| Endpoint | Permission |
|---|---|
| `GET /kbs/v0/health` | public |
| `GET /kbs/v0/resources` | `manage_kbs` |
| `POST /kbs/v0/resource/{repo}/{secret_type}/{tag}` | `manage_kbs` |
| `GET /kbs/v0/resource/{repo}/{secret_type}/{tag}` | any authenticated caller, then state-gated |

Store body: `{"value":"…","required_state":"healthy","workload_scope": optional}`. Secret release requires the caller to be a registered workload in the required state (and within `workload_scope` when set); otherwise **403**. A missing secret returns **404**. Values are encrypted at rest with the KBS key.

### Webhooks (outbound)

#### POST /api/webhooks — requires `register_webhook`, 201
Body `{"url":"https://…","events":["workload.revoked", …],"secret":"…"}` (secret used to HMAC-sign deliveries).
#### GET /api/webhooks — requires `read_workload`
#### DELETE /api/webhooks/{id} — requires `register_webhook`

### Audit

#### GET /audit — requires `read_audit`
Query: `actor`, `action`, `startIndex`, `count`. Returns the same pagination envelope with `{id, actor, actor_type, action, target_type, target_id, detail, created_at}`.

## Error responses

FastAPI's default handler returns `{"detail": "<message>"}` for 4xx/5xx. Rate limiting returns `{"error": "Rate limit exceeded: …"}`. Validation errors (422) return FastAPI's `{"detail":[{"loc":…,"msg":…,"type":…}]}`.

| Code | Meaning |
|---|---|
| 400 | Malformed request / unsupported backend combination |
| 401 | Missing/invalid bearer token, or bad webhook secret |
| 403 | Authenticated but lacking permission/scope, untrusted alert source, KBS gate not met |
| 404 | Unknown, soft-deleted, or out-of-scope resource (scope failures masquerade as 404) |
| 405/422 | Wrong method / schema validation |
| 409 | Duplicate principal, invalid state transition, no-op rotation, revoked workload re-enroll |
| 429 | Rate limit exceeded |
| 500/503/504 | Backend registry missing, cosign unavailable, upstream timeout |

## Pagination

All list endpoints accept `startIndex` (1-based) and `count` (1–100, default 25) and return:

```json
{"items":[…],"total":123,"start_index":1,"count":25}
```

`GET /api/webhooks` is the exception: it returns a bare JSON array.

## Versioning

No URL versioning. The API reports `version: "0.1.0"` in `/health`. Treat additive fields as compatible; breaking changes require a deployment note.
