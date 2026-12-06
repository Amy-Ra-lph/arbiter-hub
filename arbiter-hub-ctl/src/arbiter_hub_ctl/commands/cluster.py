"""Cluster lifecycle commands — wraps the arbiter.hub Ansible collection."""

from __future__ import annotations

from pathlib import Path
from typing import Any

# src/arbiter_hub_ctl/commands/cluster.py -> parents[4] is the repo root.
COLLECTION_PATH = Path(__file__).resolve().parents[4] / "ansible_collections"
PLAYBOOKS_PATH = COLLECTION_PATH / "arbiter" / "hub" / "playbooks"


class ClusterError(RuntimeError):
    """Raised when ansible-runner is unavailable."""


def _run_playbook(
    playbook: str,
    inventory: str,
    extravars: dict[str, Any] | None = None,
    tags: str | None = None,
    limit: str | None = None,
):
    """Execute a collection playbook via ansible-runner."""
    try:
        import ansible_runner
    except ImportError as exc:  # pragma: no cover - depends on install extras
        raise ClusterError(
            "ansible-runner is not installed; install arbiter-hub-ctl with the 'cluster' extra"
        ) from exc

    cmdline = []
    if tags:
        cmdline.extend(["--tags", tags])
    if limit:
        cmdline.extend(["--limit", limit])

    return ansible_runner.run(
        playbook=str(PLAYBOOKS_PATH / playbook),
        inventory=inventory,
        extravars=extravars or {},
        cmdline=" ".join(cmdline) if cmdline else None,
        envvars={"ANSIBLE_COLLECTIONS_PATH": str(COLLECTION_PATH)},
    )


def install(inventory: str, tags: str | None = None, extravars: dict | None = None):
    return _run_playbook("install.yml", inventory, extravars=extravars, tags=tags)


def upgrade(inventory: str, version: str | None = None, extravars: dict | None = None):
    ev = dict(extravars or {})
    if version:
        ev["arbiter_version"] = version
    return _run_playbook("upgrade.yml", inventory, extravars=ev)


def rollback(inventory: str, extravars: dict | None = None):
    return _run_playbook("rollback.yml", inventory, extravars=extravars)


def migrate(inventory: str, extravars: dict | None = None):
    return _run_playbook("migrate.yml", inventory, extravars=extravars)


def health(inventory: str, extravars: dict | None = None):
    return _run_playbook("health.yml", inventory, extravars=extravars)


def backup(inventory: str, output: str | None = None, extravars: dict | None = None):
    ev = dict(extravars or {})
    if output:
        ev["arbiter_backup_dir"] = output
    return _run_playbook("backup.yml", inventory, extravars=ev)


def succeeded(runner) -> bool:
    return getattr(runner, "status", None) == "successful"
