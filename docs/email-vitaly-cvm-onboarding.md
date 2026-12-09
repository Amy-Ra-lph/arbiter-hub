Subject: Arbiter Hub — CVM attestation integration, need your Azure CVM

Vitaly,

We're adding real Trustee-based CVM attestation to Arbiter Hub and I'd like to use one of your Azure CVMs as the first onboarded workload.

**Context:** Arbiter Hub is a 3-node attestation platform (IdM + Hub + Agent) that federates multiple attestation backends — Keylime for TPM/IMA, Falco for runtime eBPF, cosign for image signatures. We're adding Trustee as the CVM backend for TEE launch attestation. The Hub aggregates verdicts from all backends and drives remediation via EDA/AAP.

**What we need from you:**

1. An Azure SEV-SNP CVM (DCasv5) you can stand up — RHEL 9 preferred
2. `snpguest` installed on it (for SNP report extraction)
3. Network path from the CVM to our demo Hub (`<CLUSTER_HUB>`:8400) — WireGuard tunnel is fine if you still have the setup from the Blastwall PoC

**What we've built for you:**

- Multi-platform CVM guest agent script (`tools/cvm-guest-agent.sh`) that auto-detects TEE type (SNP/TDX/SE), extracts evidence, authenticates, and registers with the Hub in one command
- Service account auth for the initial demo — no IPA install required on the CVM. IPA enrollment is wired as a follow-on for full identity binding
- Trustee integration using `coco_as_builtin` (same approach you landed on after the Keylime→Trustee pivot in the Blastwall PoC)

**Your onboarding would be:**

```bash
# On the CVM:
curl -O https://hub.arbiter.demo/tools/cvm-guest-agent.sh
chmod +x cvm-guest-agent.sh

ARBITER_HUB_URL=https://hub.arbiter.demo/api \
ARBITER_CLIENT_SECRET=<I'll send this separately> \
./cvm-guest-agent.sh
```

That's it. The script detects `/dev/sev-guest`, extracts the SNP report, authenticates via service account, and registers with the Hub. Your CVM shows up on the dashboard with Trustee attestation status.

**Architecture note:** We're using Trustee as the abstraction layer for all CVM platforms (Azure, GCP, bare metal, IBM Z). Your Azure SNP work is the first target, but the same guest agent script works across platforms — it detects TEE type and cloud provider automatically. Your findings from the Blastwall PoC on Azure CVM ≠ KVM SEV-SNP are exactly why we went with Trustee over trying to extend Keylime for TEE validation.

**Timeline:** I can have the Hub-side Trustee deployment ready this week. Once you have a CVM up, the onboarding takes about 10 minutes.

Let me know if you can spin up a CVM and I'll send you the service account credentials and WireGuard config for the demo cluster.

Amy
