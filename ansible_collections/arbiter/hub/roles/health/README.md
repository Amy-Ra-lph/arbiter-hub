# arbiter.hub.health

Cluster-wide health checks, dispatched per inventory group.

## Requirements

- Reachable nodes; no changes are made (read-only checks)

## Role Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `arbiter_api_port` | no | `8400` | Hub API health port |
| `arbiter_idm_hostname` | no | `ansible_fqdn` | IdM host for OIDC discovery |
| `arbiter_eda_port` | no | `5001` | EDA port (reference only) |

## Checks

- `idm_checks.yml` — `ipactl status`, OIDC discovery, Keylime verifier
- `hub_checks.yml` — API `/health`, nginx, EDA controller
- `agent_checks.yml` — Keylime agent, Falco, MCP sidecars

## Dependencies

None.

## Example Playbook

```yaml
- hosts: all
  roles:
    - arbiter.hub.health
```

## IdP Modes

Applies to all modes; IdM checks are skipped when no `idm` group is present.
