"""Revoke a workload."""

from rich.console import Console


async def previous_state(client, workload_id: str) -> str:
    try:
        workload = await client.get_workload(workload_id)
    except Exception:
        return "unknown"
    return str(workload.get("current_state", "unknown"))


async def revoke(client, workload_id: str, justification: str) -> dict:
    return await client.revoke(workload_id, justification)


def render(result: dict, workload_id: str, prior_state: str, console: Console) -> None:
    console.print(f"✓ Revoked: {workload_id}")
    console.print(f"  Previous state: {prior_state}")
    console.print(f"  New state: {result.get('status', 'revoked')}")
