"""Enroll a workload through the CI enrollment endpoint."""

from rich.console import Console


def derive_principal(name: str, realm: str) -> str:
    return f"service/{name}@{realm}"


async def enroll(client, name: str, principal: str, workload_type: str, backend_types: list[str]) -> dict:
    return await client.enroll(
        principal=principal,
        display_name=name,
        workload_type=workload_type,
        backend_types=backend_types,
    )


def render(result: dict, name: str, principal: str, console: Console) -> None:
    detail = result.get("detail") or {}
    action = str(detail.get("action", ""))
    state = result.get("state", "unknown")
    if action.startswith("existing") or action == "in_progress":
        console.print(f"⚠ Already enrolled: {name}")
        console.print(f"  ID: {result.get('workload_id', '')}")
        console.print(f"  State: {state}")
        console.print(f"  Backends: {', '.join(result.get('backends_registered', []))}")
        return

    console.print(f"✓ Enrolled: {name}")
    console.print(f"  ID: {result.get('workload_id', '')}")
    if principal:
        console.print(f"  Principal: {principal}")
    console.print(f"  State: {state}")
    console.print(f"  Backends: {', '.join(result.get('backends_registered', []))}")
    if result.get("attestation_triggered"):
        console.print("  Attestation: triggered (auto_attest=true)")
    else:
        console.print("  Attestation: not triggered")
