# arbiter.hub.common

Shared prerequisites for every node role: config.env parsing, validation, IPA
client enrollment, and (standalone mode) the local CA and node certificates.

## Requirements

- RHEL 9.x / Fedora 40+ with `ipa-client` (enterprise mode)
- `openssl` (standalone mode)

## Role Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `arbiter_ipa_domain` | yes | — | IPA DNS domain |
| `arbiter_ipa_realm` | no | — | Kerberos realm (upper-case) |
| `arbiter_ipa_admin_password` | yes | — | IPA admin password |
| `arbiter_config_env_path` | no | `/etc/arbiter-hub/config.env` | config.env location |
| `arbiter_config_env_required` | no | `true` | fail when config.env is missing |
| `arbiter_skip_ipa_client` | no | `false` | skip `ipa-client-install` |
| `arbiter_idp_type` | no | `ahdapa` | `ahdapa`, `keycloak`, or `local` |
| `arbiter_node_hostname` | no | `ansible_fqdn` | hostname to enroll |
| `arbiter_local_ca_dir` | no | `/var/lib/arbiter-hub/ca` | standalone CA directory |
| `arbiter_local_ca_cn` | no | `Arbiter Hub Local CA` | standalone CA CN |
| `arbiter_local_ca_validity_days` | no | `3650` | CA/cert validity |
| `arbiter_local_admin_password` | local mode | — | standalone admin password |

## Dependencies

None.

## Example Playbook

```yaml
- hosts: hub
  roles:
    - arbiter.hub.common
  vars:
    arbiter_ipa_domain: example.com
    arbiter_ipa_admin_password: !vault |
      $ANSIBLE_VAULT;1.1;AES256
      ...
```

## IdP Modes

- `ahdapa` (default) — FreeIPA + ahdapa OIDC
- `keycloak` — FreeIPA + Keycloak
- `local` — standalone; local CA and local users, no IdM
