"""Generate a .env file compatible with demo/agents/governed_agent.py."""

from __future__ import annotations

from pathlib import Path

from ..config import AppConfig


def build_env(cfg: AppConfig, workload: dict) -> str:
    metadata = workload.get("metadata") or {}
    target_host = metadata.get("target_host") or cfg.defaults.target_host
    principal = workload.get("ipa_principal", "")
    lines = [
        f"HUB_URL={cfg.hub.url}",
        f"IDP_URL={cfg.auth.idp_url}",
        f"CLIENT_ID={cfg.auth.client_id}",
        f"CLIENT_SECRET={cfg.auth.client_secret}",
        f"MCP_URL={cfg.hub.url}/mcp",
        f"TARGET_HOST={target_host}",
        "LOOP=30",
        f"AGENT_PRINCIPAL={principal}",
    ]
    return "\n".join(lines) + "\n"


def write_env(cfg: AppConfig, workload: dict, output: str | None = None) -> Path:
    name = workload.get("display_name") or str(workload.get("id", "workload"))
    path = (Path(output) if output else Path(f"./{name}.env")).resolve()
    path.touch(mode=0o600, exist_ok=True)
    path.write_text(build_env(cfg, workload))
    return path
