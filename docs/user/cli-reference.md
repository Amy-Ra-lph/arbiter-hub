# arbiter-hub-ctl Reference

`arbiter-hub-ctl` is the operator CLI for Arbiter Hub. It talks to the Hub API over HTTPS, can optionally create IPA service principals during enrollment, and prints either human-readable tables or JSON.

## Installation

From the repository:

```bash
cd arbiter-hub-ctl
python3 -m pip install .
# or, for development
python3 -m pip install -e '.[dev]'
arbiter-hub-ctl --help
```

Requires Python 3.12+, `click`, `httpx`, `rich`.

## Configuration

The CLI reads a TOML file, searched in this order:

1. `--config <path>`
2. `$ARBITER_HUB_CONFIG`
3. `~/.config/arbiter-hub/config.toml`
4. `/etc/arbiter-hub/config.toml`

Full example:

```toml
[hub]
url = "https://hub.arbiter.demo"

[auth]
idp_url = "https://idm.arbiter.demo/idp"
client_id = "arbiter-hub"
# Either inline (discouraged) or a file:
# client_secret = "…"
client_secret_file = "/etc/arbiter-hub/ahdapa-client-secret"
scopes = ["openid", "attestation-admin"]

[defaults]
workload_type = "agentic"          # default for `workload enroll --type`
backend_types = ["keylime", "falco"]  # default for `workload enroll --backends`
stale_ttl = 3600
realm = "ARBITER.DEMO"             # used to derive service/<name>@<realm>
target_host = "agent.arbiter.demo" # written to generated env files

# Optional. When present, `workload enroll` also creates the IPA service
# principal before calling the Hub. Omit for a Hub-only enrollment.
[idm]
url = "https://idm.arbiter.demo"
realm = "ARBITER.DEMO"
auth_method = "password"   # "keytab" is accepted by the config loader but the
                           # IPA session provider does not implement it yet
admin_user = "admin"
```

The IPA admin password is **not** stored in the file: the CLI reads
`ARBITER_IDM_ADMIN_PASSWORD` or prompts (`hide_input=True`).

Precedence: command-line flags → environment (`ARBITER_HUB_CONFIG`, `ARBITER_IDM_ADMIN_PASSWORD`) → config file → built-in defaults.

## Global options

| Option | Default | Description |
|---|---|---|
| `--config PATH` | search order above | Config file path |
| `--json` | off | Emit machine-readable JSON instead of tables/text |
| `--verify / --no-verify` | `--no-verify` | **TLS verification is off by default.** Pass `--verify` in production. |

Global options are accepted by the group and by every command.

## Commands

### status

Show Hub health and backend health.

```bash
arbiter-hub-ctl status
arbiter-hub-ctl --json status
```

Human output: Hub URL, overall health, then one line per backend:

```
Hub: https://hub.arbiter.demo
  ✓ keylime: healthy
  ✓ falco: healthy
```

JSON output is `{"health": {…}, "backends": {…}}` — the raw `GET /health` and
`GET /backends` payloads. **Exit code is 0 only when the hub reports
`backends_healthy` true and every backend is healthy; otherwise 1.**

### workload list

```bash
arbiter-hub-ctl workload list
arbiter-hub-ctl workload list --state healthy --count 50
arbiter-hub-ctl workload list --type agentic
arbiter-hub-ctl --json workload list --state failed
```

| Option | Default | Description |
|---|---|---|
| `--state` | none | Filter by workload state: `registered`, `attesting`, `healthy`, `stale`, `failed`, `under_remediation`, `revoked`, `rotating` |
| `--type` | none | Filter by workload type: `agentic`, `cvm`, `service`, `bootc` |
| `--count` | `25` | Page size (server caps at 100) |

Human output is a table (ID, name, state, type, principal). JSON output is the list of workload objects from `GET /workloads`.

### workload enroll

Register a workload, optionally creating its IPA service principal first.

```bash
# Enterprise: IPA + Hub
arbiter-hub-ctl workload enroll \
  --name payments-api \
  --type service \
  --backends keylime,falco

# Hub only (no [idm] section in config)
arbiter-hub-ctl workload enroll --name demo-agent --principal service/demo-agent@ARBITER.DEMO

# CI-style, JSON for automation
arbiter-hub-ctl --json workload enroll --name ci-worker --backends keylime
```

| Option | Required | Default | Description |
|---|---|---|---|
| `--name` | yes | — | Display name |
| `--principal` | no | `service/<name>@<defaults.realm>` | IPA principal |
| `--type` | no | `defaults.workload_type` | `agentic`, `cvm`, `service`, `bootc` |
| `--backends` | no | `defaults.backend_types` | Comma-separated backend list, e.g. `keylime,falco` |

Behaviour:

1. If `[idm]` is configured, the CLI authenticates to the IPA JSON API and creates `--principal` (`ipa service-add`) before touching the Hub.
2. Calls `POST /enroll` (CI enrollment). If the principal already exists in a healthy/in-progress state the API returns the existing workload; the CLI prints `⚠ Already enrolled` and exits **0**.
3. A revoked workload returns HTTP 409 — manual re-enrollment is required.

Human output includes the workload ID, state, backends, and whether attestation was triggered. JSON output is the `CIEnrollResponse` object.

### workload revoke

Permanently withdraw trust for a workload.

```bash
arbiter-hub-ctl workload revoke \
  --id 4f0b6c1e-… \
  --justification "suspicious process spawned in container"

# Non-interactive
arbiter-hub-ctl workload revoke --id 4f0b6c1e-… --justification "CVE-2026-1234" --yes
```

| Option | Required | Description |
|---|---|---|
| `--id` | yes | Workload UUID |
| `--justification` | yes | Reason recorded in the audit log |
| `--yes` | no | Skip the confirmation prompt |

Revocation is terminal (`REVOKED`); deleting a revoked workload requires the
`attestation-admin` role (see API reference). Backends are asked to revoke
best-effort, and a `workload.revoked` webhook is dispatched.

### workload generate-env

Write an environment file for `governed_agent.py` / a governed workload container.

```bash
arbiter-hub-ctl workload generate-env --id 4f0b6c1e-…
arbiter-hub-ctl workload generate-env --id 4f0b6c1e-… --output /etc/arbiter/agent.env
```

| Option | Required | Description |
|---|---|---|
| `--id` | yes | Workload UUID |
| `--output` | no | Output path; default `./<display_name>.env` |

The file contains `HUB_URL`, `IDP_URL`, `CLIENT_ID`, **`CLIENT_SECRET`** (the
real OAuth client secret from your ctl config), `MCP_URL`, `TARGET_HOST`,
`LOOP`, and `AGENT_PRINCIPAL`. It is written with the process umask, **not**
forced to 0600 — `chmod 600` it, or pass it to the container as a podman secret.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success (`status` only when the cluster is healthy; `enroll` also returns 0 for an already-enrolled workload) |
| 1 | Any handled error: config load, authentication/token failure, Hub API error, IPA error, network error; also `status` when the cluster is unhealthy |

There is no dedicated exit code for authentication failure. With `--json`, errors
are still printed as human-readable text on **stderr** (the JSON flag affects
successful output only); parse stderr for failures.

## Examples

```bash
# Health gate in a script
if ! arbiter-hub-ctl status >/dev/null; then
    echo "hub unhealthy" >&2; exit 1
fi

# Enroll and capture the ID
ID=$(arbiter-hub-ctl --json workload enroll --name batch-worker --backends keylime \
     | python3 -c 'import sys,json; print(json.load(sys.stdin)["workload_id"])')

# Generate the workload env file
arbiter-hub-ctl workload generate-env --id "$ID" --output /etc/arbiter/batch-worker.env
```
