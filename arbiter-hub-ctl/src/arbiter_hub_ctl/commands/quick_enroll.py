"""Quick-enroll: auto-detect healthy backends and register in one command."""

from rich.console import Console


async def detect_and_enroll(
    client,
    name: str,
    principal: str,
    workload_type: str,
    backend_override: list[str] | None,
    ipa_client=None,
    http=None,
) -> dict:
    if backend_override:
        backend_types = backend_override
    else:
        backends_health = await client.backends()
        backend_types = [
            name for name, info in backends_health.items() if info.get("healthy")
        ]
        if not backend_types:
            return {"error": "no healthy backends detected", "backends": backends_health}

    ipa_result = None
    if ipa_client is not None and http is not None:
        ipa_result = await ipa_client.ensure_service(http, principal)

    hub_result = await client.enroll(
        principal=principal,
        display_name=name,
        workload_type=workload_type,
        backend_types=backend_types,
    )
    return {
        "ipa": ipa_result,
        "hub": hub_result,
        "auto_detected_backends": backend_override is None,
        "backends_used": backend_types,
    }


def render(result: dict, name: str, principal: str, console: Console) -> None:
    if "error" in result:
        console.print(f"✗ {result['error']}")
        return

    if result.get("auto_detected_backends"):
        console.print(
            f"✓ Auto-detected backends: {', '.join(result['backends_used'])}"
        )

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
        return

    console.print(f"✓ Enrolled: {name}")
    console.print(f"  ID: {hub_result.get('workload_id', '')}")
    console.print(f"  Principal: {principal}")
    console.print(f"  State: {state}")
    console.print(
        f"  Backends: {', '.join(hub_result.get('backends_registered', []))}"
    )
    if hub_result.get("attestation_triggered"):
        console.print("  Attestation: triggered")
    else:
        console.print("  Attestation: not triggered")
