# Arbiter Hub — TMM Quick Start (Image Mode)

Stand up a 4-node Arbiter Hub demo using bootc (RHEL Image Mode).
Each node is a qcow2 disk image built from a Containerfile.
Firstboot scripts handle all enrollment and configuration automatically.

## Architecture

```
┌─────────────────┐    ┌─────────────────┐    ┌─────────────────┐    ┌─────────────────┐
│  IdM Identity   │    │   Attestation   │    │    Signing      │    │     Agent       │
│                 │    │   (Hub)         │    │                 │    │                 │
│  IPA Server     │    │  Hub API+DB+UI  │    │  Keylime        │    │  Keylime Agent  │
│  ahdapa OIDC    │◄───│  EDA pipeline   │    │   verifier +    │    │  Falco eBPF     │
│  DNS            │    │  MCP server     │    │   registrar     │    │  SPIRE Agent    │
│                 │    │  SPIRE Server   │    │  cosign/Rekor   │    │  Demo workloads │
│                 │    │  nginx TLS      │    │  OCI registry   │    │                 │
└─────────────────┘    └─────────────────┘    └─────────────────┘    └─────────────────┘
     idm.X.Y              hub.X.Y              signing.X.Y            agent.X.Y
```

## Prerequisites

- 4 VMs (Fedora 44 or RHEL 10, 4 GB RAM / 2 vCPU each, 40 GB disk)
- VMs on the same network, can reach each other
- A workstation with `podman` to build images (or pull pre-built)
- SSH key access to the VMs

## Option A: Pull Pre-Built Images (fastest)

```bash
# Pull all 4 bootc images
for img in idm-identity arbiter-attestation arbiter-signing arbiter-agent; do
    podman pull quay.io/rhel-security/${img}:latest
done
```

Skip to [Convert to qcow2](#convert-to-qcow2).

## Option B: Build From Source

```bash
git clone https://github.com/Amy-Ra-lph/arbiter-hub.git
cd arbiter-hub

# Build all 4 images
./deploy/bootc/build-all.sh --registry=localhost

# Or build individually
podman build -t localhost/idm-identity:latest \
    -f deploy/bootc/Containerfile.idm-identity .
podman build -t localhost/arbiter-attestation:latest \
    -f deploy/bootc/Containerfile.arbiter-attestation .
podman build -t localhost/arbiter-signing:latest \
    -f deploy/bootc/Containerfile.arbiter-signing .
podman build -t localhost/arbiter-agent:latest \
    -f deploy/bootc/Containerfile.arbiter-agent .
```

## Convert to qcow2

```bash
REGISTRY="${REGISTRY:-quay.io/rhel-security}"  # or localhost if built from source
mkdir -p output

for img in idm-identity arbiter-attestation arbiter-signing arbiter-agent; do
    echo "=== Converting ${img} ==="
    sudo podman run --rm -it --privileged --pull=newer \
        -v ./output:/output \
        quay.io/centos-bootc/bootc-image-builder:latest \
        --type qcow2 ${REGISTRY}/${img}:latest
    mv output/qcow2/disk.qcow2 output/${img}.qcow2
    echo "  → output/${img}.qcow2"
done
```

## Configure

Pick a domain (e.g., `arbiter.demo`) and create a `config.env` for each node.
See `deploy/bootc/config.env.example` for all variables.

### IdM node — config.env

```bash
IPA_REALM=ARBITER.DEMO
IPA_DOMAIN=arbiter.demo
IPA_ADMIN_PASSWORD=<pick-a-strong-password>
IPA_DS_PASSWORD=<pick-a-strong-password>
IDM_HOSTNAME=idm.arbiter.demo
DNS_FORWARDER=8.8.8.8
AHDAPA_INSTALL=yes
```

### Hub (Attestation) node — config.env

```bash
IPA_DOMAIN=arbiter.demo
IPA_ADMIN_PASSWORD=<same-as-idm>
IDM_HOSTNAME=idm.arbiter.demo
HUB_HOSTNAME=hub.arbiter.demo
SIGNING_HOSTNAME=signing.arbiter.demo
AGENT_HOSTNAME=agent.arbiter.demo
DB_PASSWORD=<pick-an-alphanumeric-password>
WEBHOOK_SECRET=<uuidgen-or-random-string>
```

### Signing node — config.env

```bash
IPA_DOMAIN=arbiter.demo
IPA_ADMIN_PASSWORD=<same-as-idm>
IDM_HOSTNAME=idm.arbiter.demo
SIGNING_HOSTNAME=signing.arbiter.demo
HUB_HOSTNAME=hub.arbiter.demo
```

### Agent node — config.env

```bash
IPA_DOMAIN=arbiter.demo
IPA_ADMIN_PASSWORD=<same-as-idm>
IDM_HOSTNAME=idm.arbiter.demo
HUB_HOSTNAME=hub.arbiter.demo
SIGNING_HOSTNAME=signing.arbiter.demo
AGENT_HOSTNAME=agent.arbiter.demo
SPIRE_JOIN_TOKEN=<generated-after-hub-boots>
```

## Deploy

### Boot order matters: IdM first, then Hub + Signing, then Agent.

The IdM node must be fully running before the others can IPA-enroll.

**Step 1 — Boot IdM**

Create the VM with the IdM qcow2 and inject config.env via cloud-init:

```yaml
# idm-userdata.yaml (cloud-init)
#cloud-config
write_files:
  - path: /etc/arbiter-hub/config.env
    owner: root:root
    permissions: '0600'
    content: |
      IPA_REALM=ARBITER.DEMO
      IPA_DOMAIN=arbiter.demo
      IPA_ADMIN_PASSWORD=YourPasswordHere
      IPA_DS_PASSWORD=YourPasswordHere
      IDM_HOSTNAME=idm.arbiter.demo
      DNS_FORWARDER=8.8.8.8
      AHDAPA_INSTALL=yes

hostname: idm
fqdn: idm.arbiter.demo

runcmd:
  - systemctl start arbiter-idm-firstboot || true
```

Launch the VM with your hypervisor. Example for libvirt:

```bash
virt-install --name arbiter-idm \
    --memory 4096 --vcpus 2 \
    --import --disk output/idm-identity.qcow2 \
    --cloud-init user-data=idm-userdata.yaml \
    --os-variant fedora-unknown --noautoconsole
```

Wait ~10 minutes for IPA installation. Verify:

```bash
ssh root@<idm-ip> "ipactl status"
```

**Step 2 — Add DNS entries on IdM** (or use /etc/hosts on all nodes)

```bash
ssh root@<idm-ip> << 'DNS'
kinit admin <<< "YourPasswordHere"
ipa dnsrecord-add arbiter.demo hub  --a-rec=<hub-ip>
ipa dnsrecord-add arbiter.demo signing --a-rec=<signing-ip>
ipa dnsrecord-add arbiter.demo agent --a-rec=<agent-ip>
DNS
```

**Step 3 — Boot Hub + Signing** (can be parallel)

Same pattern: create cloud-init userdata with the node's config.env,
boot the qcow2. Firstboot handles IPA enrollment + all services.

Wait ~8 minutes. Verify Hub:

```bash
ssh root@<hub-ip> "curl -sf http://localhost:8400/health | python3 -m json.tool"
```

**Step 4 — Get SPIRE join token from Hub**

```bash
ssh root@<hub-ip> \
    "spire-server token generate \
        -spiffeID spiffe://arbiter.demo/agent/arbiter-agent \
        -socketPath /tmp/spire-server/private/api.sock -ttl 3600"
# Output: Token: <token-value>
```

Put this token in the Agent's config.env as `SPIRE_JOIN_TOKEN=<token-value>`.

**Step 5 — Boot Agent**

Same cloud-init pattern with the SPIRE token included. Wait ~5 minutes.

Verify Keylime attestation:

```bash
ssh root@<hub-ip> "curl -sf http://localhost:8400/health | python3 -m json.tool"
# Look for backends_healthy: true
```

## Verify the Demo

```bash
# UI: open in browser
https://<hub-hostname>/

# API health
curl -sk https://<hub-hostname>/api/health | python3 -m json.tool

# Keylime attestation status (needs auth token after OIDC is configured)
# In dev mode:
curl -s http://<hub-ip>:8400/workloads | python3 -m json.tool
```

## Troubleshooting

| Problem | Check |
|---------|-------|
| IPA enrollment fails | IdM DNS reachable? `dig _ldap._tcp.arbiter.demo SRV @<idm-ip>` |
| Hub API won't start | DB password has special chars? Use alphanumeric only |
| Keylime agent not attested | `systemctl status keylime_agent` on agent, check registrar reachable |
| SPIRE agent fails | Join token expired (1h TTL)? Regenerate on Hub |
| Containers not pulling | `podman login quay.io` if images are private |
| Firstboot didn't run | `journalctl -u arbiter-*-firstboot` for logs |

## What You Get

Working demo with:
- **Composite attestation** — Keylime (TPM) + Falco (eBPF) + cosign (image signatures)
- **OIDC auth** via IPA/ahdapa — group-based RBAC (admin/operator/viewer)
- **EDA remediation** — Falco alerts trigger Ansible playbooks
- **SPIRE workload identity** — SPIFFE SVIDs for service-to-service auth
- **React UI** — dashboard, workload list, attestation history, policy management
- **MCP server** — Claude/AI tool access to attestation APIs

## Repo Reference

| Repo | Contents |
|------|----------|
| [arbiter-hub](https://github.com/Amy-Ra-lph/arbiter-hub) | Everything: server, UI, Containerfiles, deploy, Ansible, docs |

All 4 bootc images build from the single `arbiter-hub` repo.
No other repos needed for image mode deployment.
