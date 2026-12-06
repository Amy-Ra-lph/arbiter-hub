"""Hub health and backend status."""

from rich.console import Console


async def collect(client) -> dict:
    return {"health": await client.health(), "backends": await client.backends()}


def render(payload: dict, hub_url: str, console: Console) -> bool:
    health = payload["health"]
    backends = payload["backends"]
    count = health.get("backend_count", len(backends))
    console.print(
        f"Hub: {hub_url} — OK (v{health.get('version', 'unknown')}, {count} backends)"
    )
    healthy = True
    for name, info in backends.items():
        if info.get("healthy"):
            console.print(f"  ✓ {name}: healthy")
        else:
            healthy = False
            detail = info.get("detail") or ""
            suffix = f" ({detail})" if detail else ""
            console.print(f"  ✗ {name}: unhealthy{suffix}")
    if not health.get("backends_healthy", True):
        healthy = False
    return healthy
