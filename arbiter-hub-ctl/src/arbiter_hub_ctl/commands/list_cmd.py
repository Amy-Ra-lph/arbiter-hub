"""List workloads."""

from rich.console import Console
from rich.table import Table


async def collect(client, state=None, workload_type=None, count=25) -> list[dict]:
    return await client.list_workloads(state=state, workload_type=workload_type, count=count)


def render(items: list[dict], console: Console) -> None:
    # Keep full IDs and principals visible even when stdout is not a TTY
    # (rich defaults to 80 columns there and would clip the table).
    console.width = max(console.width, 160)
    table = Table(show_header=True, header_style="bold")
    table.add_column("ID", min_width=36, no_wrap=True)
    table.add_column("PRINCIPAL", min_width=40, no_wrap=True)
    table.add_column("STATE", no_wrap=True)
    table.add_column("BACKENDS", no_wrap=True)
    table.add_column("REGISTERED", no_wrap=True)
    for item in items:
        table.add_row(
            str(item.get("id", "")),
            str(item.get("ipa_principal", "")),
            str(item.get("current_state", "")),
            ",".join(item.get("backend_types", [])),
            str(item.get("registered_at", "")),
        )
    console.print(table)
