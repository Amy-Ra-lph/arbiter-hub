CONFIDENTIALITY: RH ONLY

# Self-Healing Infrastructure Integration Design

**Arbiter Hub × Satellite "Towards a self-healing infrastructure"**

Status: PROPOSAL — for joint working session with Matt Yee / Sean Cavanaugh

## Overview

Satellite's self-healing loop (Satellite → EDA → AO → AAP) handles vulnerability detection and patching. Arbiter Hub adds a trust verification layer: TPM attestation, behavioral monitoring, and post-patch hardening. This design shows where and how they hook together.

```
                     ┌─────────────────────────────────────────────────────────────────┐
                     │                   SHARED EDA SPINE                              │
                     │                                                                 │
  ┌──────────┐       │  ┌─────────────┐    ┌──────────┐    ┌──────────┐    ┌────────┐  │
  │ Satellite │──CVE──┤─▶│ ATTEST GATE │───▶│    AO    │───▶│   AAP    │───▶│ HARDEN │  │
  │  (detect) │  event│  │  (new rule) │    │(workflow)│    │ (patch)  │    │  (new) │  │
  └──────────┘       │  └──────┬──────┘    └──────────┘    └────┬─────┘    └───┬────┘  │
                     │         │ FAIL                           │ done         │ done  │
                     │         ▼                                ▼              ▼       │
                     │  ┌──────────────┐                 ┌───────────┐  ┌───────────┐  │
                     │  │  QUARANTINE  │                 │ RE-ATTEST │  │  RE-ATTEST │  │
                     │  └──────────────┘                 └───────────┘  └───────────┘  │
                     └─────────────────────────────────────────────────────────────────┘
                                           ▲         │
                              events       │         │ state changes
                                           │         ▼
                                    ┌──────────────────────┐
                                    │    ARBITER HUB API    │
                                    │  /workloads /attest   │
                                    │  /webhooks /health    │
                                    └──────┬───────────────┘
                                           │
                               ┌───────────┼───────────┐
                               ▼           ▼           ▼
                          ┌────────┐  ┌────────┐  ┌──────────────┐
                          │Keylime │  │ Falco  │  │ enforcement  │
                          │  TPM   │  │  eBPF  │  │    -mcp      │
                          └────────┘  └────────┘  └──────────────┘
```

## Component 1: Attestation Gate

**What:** New EDA rule that intercepts Satellite CVE events and checks host trust before remediation proceeds.

**Why:** If a host's boot chain is compromised, patching it is pointless — the attacker controls the kernel. Gate checks attestation first, routes compromised hosts to quarantine instead of patching.

### Event flow

```
Satellite CVE webhook ──▶ EDA (port 5001)
                              │
                    ┌─────────┴─────────┐
                    │ Rule:             │
                    │ attest_gate       │
                    │                   │
                    │ action:           │
                    │  run_playbook:    │
                    │   attest_check.yml│
                    └─────────┬─────────┘
                              │
                   attest_check.yml:
                    1. GET /workloads/{host}/attest
                    2. if verdict == "pass" → run patch.yml
                    3. if verdict != "pass" → run quarantine.yml
```

### EDA rulebook addition

New rule in `eda/rulebooks/attestation.yml`:

```yaml
    - name: Attestation gate for Satellite CVE remediation
      condition: >-
        event.event_type == "satellite_cve" and
        event.remediation_ready == true
      action:
        run_playbook:
          name: playbooks/attest_gate.yml
          extra_vars:
            host_fqdn: "{{ event.host_fqdn }}"
            cve_id: "{{ event.cve_id }}"
            errata_id: "{{ event.errata_id }}"
            satellite_job_id: "{{ event.satellite_job_id }}"
```

### Gate playbook (`playbooks/attest_gate.yml`)

```yaml
---
- name: Attestation gate — check trust before patch
  hosts: localhost
  gather_facts: false
  vars:
    hub_api: "https://hub.arbiter.demo"
  tasks:
    - name: Look up workload by host FQDN
      ansible.builtin.uri:
        url: "{{ hub_api }}/workloads?hostname={{ host_fqdn }}"
        headers:
          Authorization: "Bearer {{ hub_token }}"
        return_content: true
      register: workload_lookup

    - name: Trigger fresh attestation
      ansible.builtin.uri:
        url: "{{ hub_api }}/workloads/{{ workload_lookup.json.items[0].id }}/attest"
        method: POST
        headers:
          Authorization: "Bearer {{ hub_token }}"
        return_content: true
      register: attest_result
      when: workload_lookup.json.items | length > 0

    - name: Route — attestation passed, proceed to patch
      ansible.builtin.include_role:
        name: satellite_patch
      vars:
        target_host: "{{ host_fqdn }}"
        errata: "{{ errata_id }}"
      when: attest_result.json.verdict == "pass"

    - name: Route — attestation failed, quarantine
      ansible.builtin.include_role:
        name: quarantine_host
      vars:
        target_host: "{{ host_fqdn }}"
        reason: "TPM attestation failed before CVE remediation ({{ cve_id }})"
      when: attest_result.json.verdict != "pass"
```

### Hub API requirement

Current `GET /workloads` supports `?state=` filter. Needs new filter: `?hostname=` — resolve Satellite FQDN to workload ID. This is a one-line addition to `server/api/workloads.py:53`.

### Authentication

Gate playbook authenticates to Hub API via SPIRE JWT-SVID → ahdapa token exchange (see Component 4). Fallback for initial prototype: static OAuth2 client credentials stored in EDA vault.

---

## Component 2: Bidirectional Event Bridge

### Hub → Satellite direction (attestation events)

Hub already dispatches `state_transition` webhooks (HMAC-signed, 6 dispatch points across attestation, alerts, workloads, enrollment, rotation). Satellite needs to consume these.

**Option A — foreman_enforcement webhook receiver (recommended for demo):**
foreman_enforcement plugin registers a background job that receives Hub webhooks and updates the host's trust status in Satellite's host facts.

```
Hub webhook ──POST──▶ foreman_enforcement /api/webhook
                              │
                              ▼
                       Update host param:
                       arbiter_trust_status = "failed"
                       arbiter_last_attest = "2026-12-09T..."
```

foreman_enforcement already fetches from Hub's `/enforcement/api/findings/hosts.json`. Adding a webhook receiver means Satellite gets push updates (real-time attestation failures) instead of only pull (dashboard refresh).

**Option B — Satellite host fact import (production):**
Hub webhook → small receiver script → `hammer host set-parameter` to store attestation status as a Satellite host parameter. This feeds into Satellite's existing host-based filtering and reporting without plugin dependency.

### Satellite → Hub direction (CVE events)

Satellite emits host events (errata applicable, CVE detected, remediation complete) via its webhook/event system. Hub needs an ingestion endpoint.

**New Hub endpoint:** `POST /external-events`

```python
@router.post("/external-events")
async def ingest_external_event(
    event: ExternalEvent,
    session: AsyncSession = Depends(get_session),
    caller: CallerIdentity = Depends(require_permission("events:write")),
):
    """Accept events from Satellite, Insights, or other external sources."""
    workload = await resolve_workload_by_hostname(session, event.host_fqdn)
    if not workload:
        raise HTTPException(404, f"No workload registered for {event.host_fqdn}")

    await record_external_signal(session, workload.id, event)

    if event.event_type == "cve_detected" and event.severity in ("Critical", "Important"):
        await trigger_attestation(session, workload.id)

    return {"status": "accepted", "workload_id": str(workload.id)}
```

**Key behavior:** Critical/Important CVE detection automatically triggers a fresh attestation. If the host was already compromised (the CVE is being exploited, not just present), attestation will catch it.

### Webhook payload alignment

Hub's existing webhook payload:

```json
{
  "event_type": "state_transition",
  "workload_id": "uuid",
  "from_state": "healthy",
  "to_state": "failed",
  "detail": {"rule": "...", "priority": "Critical"},
  "timestamp": "ISO8601"
}
```

Satellite CVE event (proposed, matching Satellite's webhook format):

```json
{
  "event_type": "satellite_cve",
  "host_fqdn": "agent.arbiter.demo",
  "cve_id": "CVE-2026-XXXX",
  "errata_id": "RHSA-2026:XXXX",
  "severity": "Critical",
  "remediation_ready": true,
  "satellite_job_id": "12345"
}
```

Both use HMAC-SHA256 signatures. Hub's `compute_hmac_signature` (`webhooks.py:24`) and Satellite's webhook signing are compatible — same `sha256=hex` format.

---

## Component 3: foreman_enforcement Enrichment

Current `FleetSecurityHub.jsx` shows:
- Compliance verdict (passed/total)
- SELinux mode
- fapolicyd active status
- AIDE changed files

### New columns for self-healing integration

| Column | Source | Purpose |
|--------|--------|---------|
| **Trust Status** | Hub API `GET /workloads/{id}` → `state` | healthy/failed/stale badge |
| **Last Attestation** | Hub API `GET /workloads/{id}/attestations?limit=1` | Timestamp + verdict |
| **CVE + Trust Risk** | Satellite CVE count × attestation state | Composite risk score |
| **Remediation Eligible** | Computed: trust=healthy AND cve_count > 0 | Shows which hosts can be patched |

### Data flow change

```
Current:
  FleetSecurityHub ──GET──▶ /enforcement/api/findings/hosts.json
                                    (enforcement data only)

Proposed:
  FleetSecurityHub ──GET──▶ /enforcement/api/findings/hosts.json
                   ──GET──▶ hub.arbiter.demo/workloads?state=all
                                    (attestation data)
                   ──GET──▶ satellite.lab/api/v2/hosts?search=...
                                    (CVE counts)
                        │
                        ▼
                   Merged view: compliance + trust + vulnerability
```

### Risk score formula

```
risk_score = cve_weight × trust_weight

cve_weight:
  0 CVEs           → 0
  Low/Moderate     → 1
  Important        → 3
  Critical         → 5

trust_weight:
  healthy          → 1  (normal patching)
  stale            → 2  (needs re-attestation)
  failed           → 5  (quarantine, do not patch)

risk_score > 10   → Red badge, quarantine recommended
risk_score 3-10   → Yellow badge, attest before patch
risk_score < 3    → Green badge, proceed with remediation
```

### UI mockup (FleetSecurityHub)

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│  Fleet Security Hub                                                    [⟳]    │
├──────┬────────────┬──────────┬───────────┬──────────┬──────────┬──────────────┤
│ Host │  SELinux   │ fapolicyd│   Trust   │   CVEs   │   Risk   │   Action     │
├──────┼────────────┼──────────┼───────────┼──────────┼──────────┼──────────────┤
│ web1 │ enforcing  │  active  │ ● healthy │  2 (Low) │  ● 2    │ Patch        │
│ web2 │ enforcing  │  active  │ ● failed  │ 1 (Crit) │  ● 25   │ Quarantine   │
│ db1  │ enforcing  │  active  │ ● healthy │  0       │  ● 0    │ —            │
│ app1 │ permissive │ inactive │ ● stale   │ 3 (Imp)  │  ● 18   │ Attest first │
└──────┴────────────┴──────────┴───────────┴──────────┴──────────┴──────────────┘
```

---

## Component 4: SPIRE Workload Identity for Handoff Chain

### Current state (static credentials)

```
Satellite ──webhook secret──▶ EDA ──service account──▶ AO ──AAP token──▶ AAP
```

Each arrow = static credential that must be rotated manually.

### Proposed state (SPIRE JWT-SVID)

```
Satellite ──JWT-SVID──▶ EDA ──JWT-SVID──▶ AO ──JWT-SVID──▶ AAP
     │                    │                 │                 │
     └──SPIRE agent───────┴──SPIRE agent────┴──SPIRE agent───┘
                              │
                     SPIRE Server (on Hub)
                              │
                     ahdapa token exchange
                              │
                     IPA service principals
```

### SPIRE workload entries needed

```
spiffe://arbiter.demo/workload/satellite       → Satellite server
spiffe://arbiter.demo/workload/eda-controller   → EDA on Hub
spiffe://arbiter.demo/workload/automation-orch  → Automation Orchestrator
spiffe://arbiter.demo/workload/aap-controller   → AAP controller
```

Each component:
1. SPIRE agent runs on host (attested via join_token or x509pop)
2. Workload gets JWT-SVID (5m TTL, auto-renewed)
3. JWT-SVID → ahdapa token exchange (RFC 8693) → OAuth2 access token
4. OAuth2 token authenticates the handoff

### Authentication flow for attestation gate

```
EDA needs to call Hub API to check attestation:

1. EDA playbook fetches JWT-SVID:
   spire-agent api fetch jwt -audience arbiter-hub -socketPath ...

2. Token exchange:
   curl -X POST https://idm.arbiter.demo/idp/oauth2/token \
     -d "grant_type=urn:ietf:params:oauth:grant-type:token-exchange" \
     -d "subject_token=${JWT_SVID}" \
     -d "subject_token_type=urn:ietf:params:oauth:token-type:jwt"

3. Use OAuth2 token:
   curl -H "Authorization: Bearer ${OAUTH2_TOKEN}" \
     https://hub.arbiter.demo/workloads?hostname=...
```

### Phased rollout

| Phase | Auth method | Scope |
|-------|-------------|-------|
| Demo (now) | Static OAuth2 client_credentials | EDA → Hub only |
| Prototype | SPIRE on Hub + Satellite hosts | EDA → Hub, Satellite plugin → Hub |
| Production | Full SPIRE mesh + ahdapa exchange | All 4 handoffs |

---

## Component 5: Post-Patch Hardening

### Current flow (Satellite self-healing)

```
Satellite detects CVE → EDA → AO → AAP patches host → DONE
```

### Extended flow (with Arbiter Hub)

```
Satellite detects CVE → EDA → attest gate → AO → AAP patches host
                                                        │
                                                        ▼
                                               AAP callback → EDA
                                                        │
                                                        ▼
                                               enforcement-mcp hardening
                                                (fapolicyd + SELinux + AIDE)
                                                        │
                                                        ▼
                                               Hub re-attestation
                                                (verify host still trusted)
                                                        │
                                                        ▼
                                                      DONE
```

### New EDA rule for post-patch hardening

```yaml
    - name: Post-patch hardening via enforcement-mcp
      condition: >-
        event.event_type == "remediation_complete" and
        event.source == "satellite_aap" and
        event.status == "success"
      action:
        run_playbook:
          name: playbooks/post_patch_harden.yml
          extra_vars:
            host_fqdn: "{{ event.host_fqdn }}"
            cve_id: "{{ event.cve_id }}"
            errata_id: "{{ event.errata_id }}"
```

### Hardening playbook (`playbooks/post_patch_harden.yml`)

```yaml
---
- name: Post-patch hardening
  hosts: "{{ host_fqdn }}"
  become: true
  tasks:
    - name: Update fapolicyd rules for patched packages
      arbiter.hub.enforcement_policy:
        backend: fapolicyd
        action: refresh_trust
        scope: rpm

    - name: Tighten SELinux booleans for CVE category
      arbiter.hub.enforcement_policy:
        backend: selinux
        action: apply_cve_hardening
        cve_id: "{{ cve_id }}"

    - name: Refresh AIDE baseline after patch
      arbiter.hub.enforcement_policy:
        backend: aide
        action: update_baseline

    - name: Trigger re-attestation to verify host integrity
      ansible.builtin.uri:
        url: "https://hub.arbiter.demo/workloads/{{ workload_id }}/attest"
        method: POST
        headers:
          Authorization: "Bearer {{ hub_token }}"
      register: post_patch_attest

    - name: Report — host patched and re-attested
      ansible.builtin.debug:
        msg: >-
          {{ host_fqdn }}: patched ({{ errata_id }}),
          hardened (fapolicyd+SELinux+AIDE),
          re-attested ({{ post_patch_attest.json.verdict }})
```

---

## Implementation Phases

### Phase 1 — Joint Demo (1-2 weeks)

Smallest useful integration: attestation gate + foreman_enforcement trust column.

| Task | Owner | Effort |
|------|-------|--------|
| Add `?hostname=` filter to Hub `/workloads` endpoint | Arbiter team | 2h |
| Write `attest_gate.yml` playbook | Arbiter team | 4h |
| Add attestation gate rule to `attestation.yml` rulebook | Arbiter team | 1h |
| Add Trust Status column to `FleetSecurityHub.jsx` | Arbiter team | 4h |
| Configure Satellite webhook → EDA for CVE events | Satellite TMM team | 2h |
| Test on persistent demo cluster + satellite.lab | Joint | 4h |

**Demo story:** Satellite detects a CVE on `agent.arbiter.demo`. Before patching, EDA checks Arbiter Hub — host is TPM-attested and trusted, so patch proceeds. Then simulate a rogue kernel module, Keylime fails attestation, next CVE remediation gets blocked, host quarantined. Approver sees both CVE count and trust status in Satellite UI.

### Phase 2 — Bidirectional Events + Hardening (2-4 weeks)

| Task | Owner | Effort |
|------|-------|--------|
| Build `POST /external-events` Hub endpoint | Arbiter team | 8h |
| foreman_enforcement webhook receiver for Hub events | Arbiter team | 8h |
| Post-patch hardening playbook + EDA rule | Arbiter team | 8h |
| Risk score formula in FleetSecurityHub | Arbiter team | 4h |
| Satellite → Hub CVE event webhook configuration | Satellite TMM | 4h |

### Phase 3 — SPIRE Identity for Handoff Chain (4-6 weeks)

| Task | Owner | Effort |
|------|-------|--------|
| SPIRE agent on Satellite host | Arbiter team | 8h |
| Workload entries for Satellite + AO + AAP | Arbiter team | 4h |
| Ansible lookup plugin for SPIRE JWT-SVID fetch | Arbiter team | 16h |
| ahdapa federation policy for Satellite workload | Arbiter team | 4h |
| Replace static creds in EDA→Hub, Satellite→Hub paths | Joint | 8h |
| Replace static creds in EDA→AO, AO→AAP paths | Satellite TMM | 8h |

---

## Open Questions

1. **Satellite webhook format** — Does Satellite emit CVE detection as a webhook today, or only through EDA source plugin? Need to confirm with Matt Yee.
2. **AO integration point** — Does Automation Orchestrator support pre-task API checks natively, or does the gate need to be purely in the EDA rulebook?
3. **Host identity mapping** — How does Satellite identify hosts (FQDN? UUID? subscription ID?) vs how Hub identifies workloads (UUID + name)? Need a resolution table.
4. **Shared vs separate EDA** — Demo can use one EDA instance. Production may want Satellite's EDA separate from Hub's. Event forwarding between EDA instances needs design.
5. **Lightspeed AI advisory** — Matt's deck shows vLLM providing AI advisory at the AO stage. Can attestation status be part of that advisory context?

---

## Existing Code Touchpoints

| File | Change |
|------|--------|
| `server/api/workloads.py:53` | Add `?hostname=` query filter |
| `eda/rulebooks/attestation.yml` | Add attestation gate rule |
| `eda/playbooks/` (new) | `attest_gate.yml`, `post_patch_harden.yml` |
| `server/api/` (new) | `external_events.py` — ingest endpoint |
| `foreman_enforcement/ui/src/pages/FleetSecurityHub.jsx` | Trust Status column, risk score |
| `foreman_enforcement/ui/src/api.js` | Hub API fetch for workload attestation data |
| `server/main.py:147` | Mount new external_events router |
