# arbiter.hub.hub

Deploys the attestation Hub: TLS certificate, nginx, quadlet containers,
OIDC/SPNEGO auth, database migrations, the EDA controller, and the SPIRE server.

## Requirements

- RHEL 9.x / Fedora 40+ bootc image with the `arbiter-hub-*` quadlet units
- `podman`, `nginx`, `certmonger` (enterprise), `spire-server`
- Loopback-published API (8400), MCP (8401), UI (8080)

## Role Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `arbiter_hub_hostname` | no | `ansible_fqdn` | Hub hostname |
| `arbiter_idm_hostname` | enterprise yes | — | IdM hostname |
| `arbiter_db_password` | yes | — | PostgreSQL password |
| `arbiter_webhook_secret` | yes | generated | Falco/EDA webhook secret |
| `arbiter_service_password` | no | generated | Local admin fallback password |
| `arbiter_api_port` / `arbiter_mcp_port` / `arbiter_ui_port` | no | 8400/8401/8080 | Service ports |
| `arbiter_eda_port` | no | `5001` | EDA webhook listener |
| `arbiter_agent_hostname` / `arbiter_agent_ip` | no | agent / — | Agent node for EDA + MCP proxy |
| `arbiter_enforcement_mcp_port` / `arbiter_linux_mcp_port` | no | 8900/8000 | MCP sidecar ports |
| `arbiter_spire_trust_domain` | no | `arbiter.demo` | SPIRE trust domain |
| `arbiter_idp_type` | no | `ahdapa` | `ahdapa`, `keycloak`, or `local` |
| `arbiter_local_admin_user` | local mode | `admin` | Standalone admin user |
| `arbiter_local_admin_password` | local mode | — | Standalone admin password |
| `arbiter_local_jwt_secret` | local mode | generated | HS256 signing key |

## Dependencies

- `arbiter.hub.common`
- `arbiter.hub.migrate`
- `community.general`, `containers.podman`, `ansible.posix`

## Example Playbook

```yaml
- hosts: hub
  roles:
    - arbiter.hub.hub
  vars:
    arbiter_db_password: !vault |
      $ANSIBLE_VAULT;1.1;AES256
      ...
```

## IdP Modes

- `ahdapa` (default) — IPA certs, SPNEGO keytab, ahdapa OIDC
- `keycloak` — OIDC against Keycloak
- `local` — local CA, password login, co-located Keylime, no IdM
