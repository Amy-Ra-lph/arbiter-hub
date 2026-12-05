"""Enroll a workload: IPA service principal first, then Hub registration."""

from rich.console import Console


def derive_principal(name: str, realm: str) -> str:
    return f"service/{name}@{realm}"


async def enroll(
    client,
    name: str,
    principal: str,
    workload_type: str,
    backend_types: list[str],
    ipa_client=None,
    http=None,
) -> dict:
    ipa_result = None
    if ipa_client is not None and http is not None:
        ipa_result = await ipa_client.ensure_service(http, principal)

    hub_result = await client.enroll(
        principal=principal,
        display_name=name,
        workload_type=workload_type,
        backend_types=backend_types,
    )
    return {"ipa": ipa_result, "hub": hub_result}


def render(result: dict, name: str, principal: str, console: Console) -> None:
    ipa = result.get("ipa")
    if ipa is None:
        console.print("⚠ IPA: skipped (no [idm] config)", markup=False)
    else:
        status = "created" if ipa.get("created") else "already exists"
        console.print(f"✓ IPA: {ipa.get('principal', principal)} ({status})")

    hub_result = result["hub"]
    detail = hub_result.get("detail") or {}
    action = str(detail.get("action", ""))
    state = hub_result.get("state", "unknown")
    if action.startswith("existing") or action == "in_progress":
        console.print(f"⚠ Already enrolled: {name}")
        console.print(f"  ID: {hub_result.get('workload_id', '')}")
        console.print(f"  State: {state}")
        console.print(f"  Backends: {', '.join(hub_result.get('backends_registered', []))}")
        return

    console.print(f"✓ Enrolled: {name}")
    console.print("  Hub: enrolled")
    console.print(f"  ID: {hub_result.get('workload_id', '')}")
    if principal:
        console.print(f"  Principal: {principal}")
    console.print(f"  State: {state}")
    console.print(f"  Backends: {', '.join(hub_result.get('backends_registered', []))}")
    if hub_result.get("attestation_triggered"):
        console.print("  Attestation: triggered (auto_attest=true)")
    else:
        console.print("  Attestation: not triggered")
