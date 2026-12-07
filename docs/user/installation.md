# Installing Arbiter Hub

## Overview

Arbiter Hub is a federation attestation hub: a single control plane that answers *"should this workload be trusted right now?"* for heterogeneous attestation backends (Keylime/TPM, Falco runtime alerts, cosign signatures, policy checks). It records workload state, attestation history, and audit events, and exposes them through an HTTP API, a web UI, and an MCP server for agent tooling.

Two deployment modes are supported:

| Mode | Identity | Status |
|---|---|---|
| **Enterprise** | FreeIPA (Kerberos, LDAP, CA, DNS) + ahdapa OIDC provider + Keylime | Implemented; described below |
| **Standalone** | Local admin account, local CA, co-located Keylime | **Planned** — the API supports `ARBITER_AUTH_MODE=local`, but no firstboot scripts exist yet for a standalone deployment. Treat the standalone sections as design intent, not a supported procedure. |

This guide documents the enterprise topology as deployed and tested: **three nodes** (IdM, Hub, Agent). A fourth *signing* role (cosign keypair + container registry + optionally its own Keylime verifier) exists in the configuration model and in the demo walkthrough; it can be folded into the Hub node for small deployments or run separately. Variables for it are documented under [Signing node](#signing-node-optional).

```
                         ┌──────────────────────────────┐
                         │   Browser / CLI / CI client   │
                         └──────────────┬───────────────┘
                                        │ HTTPS 443
                         ┌──────────────▼───────────────┐
                         │        HUB node              │
                         │ nginx :443                   │
                         │  ├─ /        → UI :8080      │
                         │  ├─ /api/    → API :8400     │
                         │  ├─ /mcp     → MCP :8401     │
                         │  ├─ /mcp/enforcement → agent:8900
                         │  └─ /mcp/linux       → agent:8000
                         │ PostgreSQL, SPIRE server, EDA│
                         └───────┬──────────────┬───────┘
                                 │              │
                 IPA/Keylime     │              │  SPIRE SVID,
                 OIDC, mTLS      │              │  Keylime, Falco
                    ┌────────────▼───┐   ┌──────▼─────────────┐
                    │   IDM node     │   │    AGENT node      │
                    │ FreeIPA        │   │ Keylime agent      │
                    │ ahdapa :443/idp│   │ swtpm / TPM        │
                    │ Keylime        │   │ Falco :8765        │
                    │  verifier :8881│   │ SPIRE agent        │
                    │  registrar     │   │ enforcement-mcp    │
                    │   :8890/:8891  │   │  :8900             │
                    └────────────────┘   │ linux-mcp :8000    │
                                         └────────────────────┘
```

## Prerequisites

### Operating system

- Fedora 44 bootc image mode (the reference deployment), or RHEL 9/10 with bootc.
- Images are built with `bootc` and delivered through Glance/AMI; firstboot scripts run once from `/etc/arbiter-hub/config.env`.

### Hardware (per node)

Measured on the reference deployment (Fedora 44, 2 vCPU):

| Node | vCPU | RAM | Disk | Notes |
|---|---|---|---|---|
| IdM | 2 | 4 GiB | 40 GiB | IPA, ahdapa, Keylime verifier+registrar |
| Hub | 2 | 4 GiB | 40 GiB | API, UI, DB, nginx, SPIRE, EDA |
| Agent | 2 | 4 GiB | 40 GiB | Keylime agent, Falco, SPIRE agent, MCP sidecars |

Disk figures are the `/var` volume (**40 GiB**). Minimum sizing for larger workloads is **TBD — measure on reference deployment**.

### Network

Every node needs a resolvable FQDN (forward and reverse). The IdM node must own DNS for the domain (`ipa-server-install --setup-dns`). Ports:

| Port | Proto | Node | Purpose | Exposure |
|---|---|---|---|---|
| 443 | TCP | Hub, IdM | nginx / httpd TLS termination | external |
| 80 | TCP | Hub, IdM | HTTP (redirect/ACME) | external |
| 8400 | TCP | Hub | Arbiter Hub API | **loopback only** (nginx proxies) |
| 8401 | TCP | Hub | Hub MCP server | loopback only |
| 8080 | TCP | Hub | UI container | loopback only |
| 8080/8443 | TCP | IdM | Dogtag PKI | internal |
| 5001 | TCP | Hub | EDA controller (ansible-rulebook) | internal |
| 8081 | TCP | Hub | SPIRE server API | internal |
| 8881 | TCP | IdM | Keylime verifier (mTLS) | internal |
| 8890/8891 | TCP | IdM | Keylime registrar (8891 TLS) | internal |
| 9002 | TCP | Agent | Keylime agent | internal |
| 8765 | TCP | Agent | Falco gRPC/webhook | internal |
| 8900 | TCP | Agent | enforcement-mcp | internal (hub proxies) |
| 8000 | TCP | Agent | linux-mcp-server | internal (hub proxies) |
| 8085 | TCP | Hub | mock KBS (demo only) | host-published; disable in production |
| 22 | TCP | all | SSH | restricted |
| 53, 88, 389, 636, 464, 749 | TCP/UDP | IdM | DNS, Kerberos, LDAP | internal |

Firewall: the reference images ship **no host firewall** (`firewalld` inactive). Enable one and allow only the rows above before exposing the cluster.

### IdM requirements (enterprise mode)

- Kerberos realm (uppercase DNS domain, e.g. `ARBITER.DEMO`).
- IPA admin password and Directory Server manager password.
- A working DNS forwarder reachable from the IdM node. Do **not** rely on DHCP-provided resolvers: `ipa-server-install` aborts if any forwarder fails its SOA probe.

## Configuration

All nodes read `/etc/arbiter-hub/config.env` (injected by cloud-init or written before firstboot). Copy the template from the repository:

```bash
install -m 600 deploy/bootc/config.env.example /etc/arbiter-hub/config.env
$EDITOR /etc/arbiter-hub/config.env
```

Each node uses a subset. `(REQUIRED)` means firstboot fails without it.

### Shared (all nodes)

| Variable | Default | Description |
|---|---|---|
| `IPA_DOMAIN` | — | **(REQUIRED)** IPA DNS domain, e.g. `arbiter.demo` |
| `IPA_ADMIN_PASSWORD` | — | **(REQUIRED)** IPA admin password (used for enrollment and service principal creation) |

### IdM node

| Variable | Default | Description |
|---|---|---|
| `IPA_REALM` | — | **(REQUIRED)** Kerberos realm, usually uppercase domain |
| `IPA_DS_PASSWORD` | — | **(REQUIRED)** Directory Server manager password |
| `IDM_HOSTNAME` | `hostname -f` | IdM FQDN |
| `DNS_FORWARDER` | `10.11.5.19` | Upstream DNS for `--setup-dns` |
| `AHDAPA_INSTALL` | unset | Set non-empty to install the ahdapa OIDC provider from the packaged IPA kit |
| `AHDAPA_CLIENT_SECRET` | generated | OAuth2 client secret for the `arbiter-hub` client; must match the Hub's copy |
| `AHDAPA_ADMIN_PASSWORD` | `IPA_ADMIN_PASSWORD` | Password for the static `opsadmin` user |

### Hub node

| Variable | Default | Description |
|---|---|---|
| `IDM_HOSTNAME` | — | **(REQUIRED)** IdM server for IPA client enrollment |
| `HUB_HOSTNAME` | `hostname -f` | Hub FQDN (used in nginx server_name, OIDC issuer, SPNEGO principal) |
| `DB_PASSWORD` | — | **(REQUIRED)** PostgreSQL password for `arbiter-hub-db` |
| `WEBHOOK_SECRET` | generated on hub | **(REQUIRED for Falco alert auth)** Shared secret; must be identical on hub and agent. If empty, the hub generates one and agent alerts will be rejected |
| `ARBITER_SERVICE_PASSWORD` | generated | Password fallback for service auth when SPNEGO is unavailable |
| `API_PORT` | `8400` | API listen port |
| `MCP_PORT` | `8401` | Hub MCP port |
| `UI_PORT` | `8080` | UI port |
| `EDA_PORT` | `5001` | EDA webhook listener |
| `AGENT_HOSTNAME` | `agent` | Agent hostname used by nginx sidecar routes and EDA inventory |
| `AGENT_IP` | `127.0.0.1` | Agent IP added to `ARBITER_ALERT_TRUSTED_IPS` |
| `ENFORCEMENT_MCP_PORT` | `8900` | Agent enforcement-mcp port used in the nginx template (read by `hub-firstboot.sh`; not listed in `config.env.example`) |
| `LINUX_MCP_PORT` | `8000` | Agent linux-mcp-server port used in the nginx template (read by `hub-firstboot.sh`; not listed in `config.env.example`) |

### Signing node (optional)

| Variable | Default | Description |
|---|---|---|
| `IDM_HOSTNAME` | — | **(REQUIRED)** IdM server for IPA client enrollment |
| `SIGNING_HOSTNAME` | `hostname -f` | Signing FQDN |
| `HUB_HOSTNAME` | — | **(REQUIRED)** Hub node to export certificates to |
| `COSIGN_PASSWORD` | empty | Passphrase for the cosign keypair (empty = unencrypted) |
| `REGISTRY_PORT` | `5000` | Local container registry port |

### Agent node

| Variable | Default | Description |
|---|---|---|
| `IDM_HOSTNAME` | — | **(REQUIRED)** IdM server for IPA client enrollment |
| `HUB_HOSTNAME` | — | **(REQUIRED)** Hub hostname (also SPIRE server) |
| `HUB_API_URL` | `https://${HUB_HOSTNAME}` | Full Hub API URL |
| `SIGNING_HOSTNAME` | — | **(REQUIRED)** Host running the Keylime registrar (IdM in the 3-node layout) |
| `WEBHOOK_SECRET` | — | **(REQUIRED)** Must match the hub value; Falco sends it as `X-Arbiter-Webhook-Secret` |
| `ARBITER_SERVICE_PASSWORD` | — | Only needed if SPNEGO is unavailable |
| `AGENT_HOSTNAME` | `hostname -f` | Agent FQDN |
| `SPIRE_JOIN_TOKEN` | — | **(REQUIRED)** Join token generated by the SPIRE server |

### Secrets at rest

Production images support TPM-sealed credentials; see `deploy/bootc/production-secrets.md` for the sealing and rotation procedure. Firstboot also creates two podman secrets used by the quadlets:

```bash
podman secret inspect arbiter-hub-db-password || printf '%s' "$DB_PASSWORD" | podman secret create arbiter-hub-db-password -
podman secret inspect arbiter-hub-admin-password || printf '%s' "$ARBITER_SERVICE_PASSWORD" | podman secret create arbiter-hub-admin-password -
```

## Enterprise Installation (with IdM)

The firstboot units are idempotent enough to re-run after fixing a configuration error: `systemctl restart arbiter-idm-firstboot` / `arbiter-hub-firstboot` / `arbiter-agent-firstboot` (unit names vary by image). Logs go to `journalctl -u <unit>` and `/var/log/arbiter-*.log`.

### Step 1: Deploy the IdM node

1. **Install the IPA server** (`idm-firstboot.sh`):

   ```bash
   ipa-server-install \
       --realm="$IPA_REALM" \
       --domain="$IPA_DOMAIN" \
       --hostname="$HOSTNAME" \
       --admin-password="$IPA_ADMIN_PASSWORD" \
       --ds-password="$IPA_DS_PASSWORD" \
       --setup-dns --forwarder="$DNS_FORWARDER" \
       --no-host-dns --unattended
   ```

2. **Add the OAuth2 LDAP schema** for the `ipa-oauth2` plugin and create its DIT containers. Skipping this makes the IPA WebUI fail with `KeyError oauth2Client` (Internal Error 903).

3. **Deploy ahdapa** from the packaged kit if `AHDAPA_INSTALL` is set:

   ```bash
   install -d -m 755 /etc/ahdapa
   # expand the kit's ahdapa.toml with realm/domain/issuer
   chmod 644 /etc/ahdapa/ahdapa.toml
   install -m 644 /usr/share/doc/ahdapa/ipa/ahdapa-gssproxy.conf /etc/gssproxy/20-ahdapa.conf
   install -d /etc/systemd/system/ahdapa.socket.d
   cat > /etc/systemd/system/ahdapa.socket.d/unix.conf <<'SOCKCONF'
   [Socket]
   ListenStream=
   ListenStream=/run/ahdapa/ahdapa.sock
   SocketMode=0660
   SocketGroup=apache
   DirectoryMode=2750
   SOCKCONF
   ```

   ahdapa listens on a Unix socket; httpd proxies `https://<idm>/idp/` to it (`/etc/httpd/conf.d/ipa-idp-proxy.conf`).

4. **Write static OIDC clients and users** to `/etc/ahdapa/clients.toml` (mode `0640 root:ahdapa`) and `/etc/ahdapa/users.toml`:
   - `arbiter-hub` — confidential client, `client_credentials` + authorization code, attestation scopes.
   - `arbiter-hub-ui` — public PKCE client for the SPA; **HTTPS redirect URIs only**.
   - `spiffe-workload` — RFC 8693 token exchange, no client authentication (SVID possession is the credential).
   - Static `opsadmin` user for the admin UI.

5. **Start Keylime verifier and registrar** (mTLS enabled, TLS port 8891, verifier 8881). Verify:

   ```bash
   systemctl is-active keylime_verifier keylime_registrar ahdapa httpd
   ```

### Step 2: Deploy the Hub node

`hub-firstboot.sh` runs these steps in order.

1. **IPA client enrollment**

   ```bash
   echo "$IPA_ADMIN_PASSWORD" | ipa-client-install \
       --domain="$IPA_DOMAIN" --server="$IDM_HOST" --hostname="$HOSTNAME" \
       --principal=admin --password="$IPA_ADMIN_PASSWORD" \
       --mkhomedir --no-ntp --unattended
   ```

2. **TLS certificate from IPA via certmonger**

   ```bash
   mkdir -p /etc/pki/arbiter-hub
   ipa-getcert request -w \
       -k /etc/pki/arbiter-hub/server.key \
       -f /etc/pki/arbiter-hub/server.crt \
       -D "$HOSTNAME" -K "HTTP/$HOSTNAME" -N "CN=$HOSTNAME" \
       -C "systemctl reload nginx"
   ```

3. **SPNEGO keytab** for the API container

   ```bash
   echo "$IPA_ADMIN_PASSWORD" | kinit admin
   ipa service-add "HTTP/$HOSTNAME"
   ipa-getkeytab -s "$IDM_HOST" -p "HTTP/$HOSTNAME" -k /etc/arbiter-hub/http.keytab
   chmod 640 /etc/arbiter-hub/http.keytab
   ```

4. **nginx configuration** from `nginx-arbiter-hub.conf.template` (placeholders `__HOSTNAME__`, `__API_PORT__`, `__MCP_PORT__`, `__UI_PORT__`, `__EDA_PORT__`, `__AGENT_HOST__`, `__ENFORCEMENT_MCP_PORT__`, `__LINUX_MCP_PORT__`), then `setsebool -P httpd_can_network_connect on` and `systemctl enable --now nginx`.

5. **Container environment drop-ins** under `/etc/containers/systemd/*.container.d/`:
   - DB password (`POSTGRESQL_PASSWORD`).
   - OIDC mode (`ARBITER_AUTH_MODE=oidc`, issuer `https://<hub>/idp`, UI client/scopes, `ARBITER_ALERT_TRUSTED_IPS`, `ARBITER_WEBHOOK_SECRET`).
   - Combined CA bundle (`/etc/arbiter/combined-ca-bundle.pem` = host bundle + `/etc/ipa/ca.crt`) for JWKS TLS verification.
   - SPNEGO keytab mount when available.

6. **Start containers and migrate**

   ```bash
   systemctl daemon-reload
   systemctl start arbiter-hub-db arbiter-hub-api arbiter-hub-mcp arbiter-hub-ui
   podman exec -e ALEMBIC_DB_PASSWORD="$DB_PASSWORD" arbiter-hub-api alembic upgrade head
   ```

   Current migration head: **008** (`workloads.deleted_at`).

7. **EDA controller**

   ```bash
   systemctl daemon-reload && systemctl enable --now arbiter-eda
   ```

8. **Register the EDA webhook** (`POST /api/webhooks`) if EDA should receive state-transition events.

9. **SPIRE server**

   ```bash
   systemctl enable --now spire-server
   spire-server healthcheck -socketPath /tmp/spire-server/private/api.sock
   ```

   Bootstrap bundles are served by nginx at `/spire-bundle.crt` and the SPIFFE→IPA JWKS at `/.well-known/spire-jwks.json`.

### Step 3: Deploy the Agent node

`agent-firstboot.sh` runs:

1. **IPA client enrollment** (same command as the hub).
2. **Keylime agent configuration** (`/etc/keylime/agent.conf`): registrar IP, agent IP, contact IP, and SELinux port labels for swtpm (2321/2322). A virtual TPM is created with `swtpm_setup --tpm2 --createek --create-ek-cert` and started as `swtpm-agent.service` before `keylime_agent`.
3. **Falco** (`json_output: true`, `http_output` to `https://<hub>/api/alerts/falco`, `X-Arbiter-Webhook-Secret: ${WEBHOOK_SECRET}`), then `systemctl enable --now falco-modern-bpf`.
4. **SPIRE agent**: fetch the bootstrap bundle from `https://<hub>/spire-bundle.crt`, join with `SPIRE_JOIN_TOKEN`, restrict the workload API socket directory to `0750 spire:spire`, `systemctl enable --now spire-agent`.
5. **Canary SSH key** (demo only) — generated at firstboot because it needs runtime entropy.
6. **Demo workload containers** (governed-agent, enforcement-mcp, linux-mcp-server) — in production replace with your own workloads.
7. **Register workloads with the Hub API** using the service account (SPNEGO or `ARBITER_SERVICE_PASSWORD`).

## Standalone Installation (without IdM) — Planned

Not yet implemented. The API supports local auth (`ARBITER_AUTH_MODE=local`, `POST /auth/local`) and the KBS/mock-KBS containers can run without IPA. The intended topology is two nodes:

- **Hub**: local CA, local admin user, API/UI/DB/nginx, co-located Keylime verifier + registrar.
- **Agent**: Keylime agent + swtpm, Falco, SPIRE agent with a join token (no Kerberos).

Until firstboot scripts for this mode land, use the enterprise procedure with a minimal IPA deployment. Do not treat this section as a runbook.

## Verifying the Installation

```bash
# Hub health (through nginx, public)
curl -sk https://hub.example.com/api/health
# {"status":"ok","service":"arbiter-hub","version":"0.1.0",...,"backends_healthy":true,"backend_count":2}

# Backend detail
curl -sk https://hub.example.com/api/backends

# Unauthenticated workload access must return 401
curl -sk -o /dev/null -w '%{http_code}\n' https://hub.example.com/api/workloads

# CLI health (requires a config file, see cli-reference.md)
arbiter-hub-ctl status

# MCP sidecars through nginx
curl -sk -X POST https://hub.example.com/mcp/enforcement \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"test","version":"1"}}}'

# First enrollment (CLI, enterprise mode with [idm] configured)
arbiter-hub-ctl workload enroll --name demo-agent --backends keylime,falco
```

A healthy install shows: API 200, `backends_healthy: true`, 401 without a token, both MCP initialize calls returning 200 with `mcp-session-id`, and `arbiter-hub-ctl status` exiting 0.

## Upgrading

1. Pull the new bootc image and reboot (`bootc switch` + `systemctl reboot`), or for container-only changes:
   ```bash
   podman pull quay.io/rhel-security/arbiter-hub-api:latest
   systemctl restart arbiter-hub-api arbiter-hub-mcp arbiter-hub-ui
   ```
2. Run migrations inside the API container:
   ```bash
   podman exec -e ALEMBIC_DB_PASSWORD="$DB_PASSWORD" arbiter-hub-api alembic upgrade head
   ```
3. Verify `GET /api/health` and `arbiter-hub-ctl status`.
4. **Rollback:** retag/redeploy the previous image digest, then `alembic downgrade <previous revision>` only if the new migration is reversible. Migration 008 (`deleted_at`) downgrades by dropping the column — data loss for soft-deleted rows. Back up the database before downgrading.

## Troubleshooting Installation

| Symptom | Likely cause | Fix |
|---|---|---|
| `ipa-server-install` aborts on SOA probe | DHCP resolver unreachable | Set `DNS_FORWARDER` explicitly; never rely on DHCP resolvers |
| IPA WebUI returns Internal Error 903 | OAuth2 schema/DIT missing | Apply the `ipa-oauth2` schema and DIT containers before starting httpd |
| `ahdapa` inactive, `/idp/` returns 503 | TCP socket re-activated after reboot | Install `ahdapa.socket.d/unix.conf` (Unix socket path) |
| API container exits at start | `ARBITER_AUTH_MODE` unset | Set it in the API drop-in (`oidc` or `local`) |
| API cannot fetch JWKS | Minimal UBI lacks CA bundle | Build `/etc/arbiter/combined-ca-bundle.pem` and set `SSL_CERT_FILE` |
| `arbiter-hub-api` fails: "no secret with name or id" | podman secrets not created | Create `arbiter-hub-db-password` and `arbiter-hub-admin-password` |
| Falco alerts 401/403 | `WEBHOOK_SECRET` mismatch or IP not trusted | Use the same secret on hub and agent; add agent IP to `ARBITER_ALERT_TRUSTED_IPS` |
| enforcement-mcp fails: `statfs /var/log/audit` | Agent image lacks the directory | Rebuild agent image with `mkdir -p /var/log/audit` (fixed in current Containerfile) |
| `arbiter-hub-ctl` cannot find config | No config file at expected paths | Pass `--config`, set `ARBITER_HUB_CONFIG`, or write `~/.config/arbiter-hub/config.toml` |
| Worker/keylime cannot reach verifier | mTLS trust or port label | Check `keylime_verifier` TLS certs under `/var/lib/keylime/cv_ca` and SELinux port labels |

Logs:

```bash
journalctl -u arbiter-hub-firstboot -u arbiter-idm-firstboot -u arbiter-agent-firstboot
journalctl -u nginx -u keylime_verifier -u keylime_registrar -u keylime_agent -u ahdapa
podman logs arbiter-hub-api arbiter-hub-db
```

Re-running firstboot is safe for most steps (they are guarded with `|| true` / existence checks), but re-running `ipa-server-install` on an installed server is not. Re-run the container and nginx steps individually rather than the whole unit if IPA is already configured.
