# arbiter.hub.agent

Configures the agent node: Keylime agent + swtpm, Falco alert shipping,
SPIRE agent, governed-agent and MCP sidecars, and Hub registration.

## Requirements

- RHEL 9.x / Fedora 40+ bootc image with `keylime_agent`, `falco`, `spire-agent`
- `swtpm` for lab/demo virtual TPMs

## Role Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `arbiter_agent_hostname` | no | `ansible_fqdn` | Agent hostname |
| `arbiter_idm_hostname` | enterprise yes | — | IdM/registrar host |
| `arbiter_hub_hostname` | yes | — | Hub hostname (Falco/SPIRE/API) |
| `arbiter_webhook_secret` | yes | — | Must match the Hub's secret |
| `arbiter_agent_ip` | no | default route IP | Advertised Keylime address |
| `arbiter_spire_join_token` | no | — | SPIRE join token; empty defers start |
| `arbiter_agent_principal` | no | `host/<fqdn>@REALM` | Hub registration principal |
| `arbiter_demo_dir` | no | `/var/opt/demo/agents` | governed-agent files |
| `arbiter_mcp_images` | no | quay.io images | MCP sidecar images |
| `arbiter_enforcement_mcp_port` / `arbiter_linux_mcp_port` | no | 8900/8000 | MCP ports |
| `arbiter_idp_type` | no | `ahdapa` | Switches registrar/auth targets |

## Dependencies

- `arbiter.hub.common`
- `community.general`, `containers.podman`

## Example Playbook

```yaml
- hosts: agent
  roles:
    - arbiter.hub.agent
  vars:
    arbiter_hub_hostname: hub.example.com
    arbiter_webhook_secret: !vault |
      $ANSIBLE_VAULT;1.1;AES256
      ...
```

## IdP Modes

- `ahdapa` / `keycloak` — IPA enrollment, Keylime on IdM, SPNEGO auth
- `local` — Keylime on the Hub, local token auth
