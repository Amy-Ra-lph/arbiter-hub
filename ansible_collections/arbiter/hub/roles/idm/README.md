# arbiter.hub.idm

Installs the FreeIPA server, the OAuth2 LDAP schema/DIT, the ahdapa OIDC
provider, and the Keylime verifier/registrar.

## Requirements

- RHEL 9.x / Fedora 40+ with `ipa-server`, `ahdapa`, `keylime` packages
- Ports 53/80/443/389/636/8080/8081/8890/8891 available

## Role Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `arbiter_ipa_realm` | yes | — | Kerberos realm |
| `arbiter_ipa_ds_password` | yes | — | Directory Server password |
| `arbiter_idm_hostname` | no | `ansible_fqdn` | IdM hostname |
| `arbiter_hub_hostname` | no | `hub.arbiter.demo` | Hub hostname (OIDC redirects) |
| `arbiter_dns_forwarder` | no | `10.11.5.19` | DNS forwarder for `--setup-dns` |
| `arbiter_ahdapa_client_secret` | no | generated | `arbiter-hub` client secret |
| `arbiter_ahdapa_admin_password` | no | IPA admin password | Static ops user password |
| `arbiter_ahdapa_rate_limit` | no | `50` | ahdapa auth rate limit |
| `arbiter_spiffe_trust_domain` | no | — | Enables ahdapa SPIFFE federation |
| `arbiter_keylime_tenant_require_ek_cert` | no | `false` | Require EK certs (hardware TPM) |

## Dependencies

- `arbiter.hub.common`
- `freeipa.ansible_freeipa` (service principals)

## Example Playbook

```yaml
- hosts: idm
  roles:
    - arbiter.hub.idm
  vars:
    arbiter_ipa_realm: EXAMPLE.COM
    arbiter_ipa_ds_password: !vault |
      $ANSIBLE_VAULT;1.1;AES256
      ...
```

## IdP Modes

Enterprise only — this role is skipped for `arbiter_idp_type: local`.
