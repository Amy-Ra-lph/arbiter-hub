"""Verify all idempotency playbooks pass --check mode (CI-safe, no infra)."""

import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
COLLECTION_ROOT = REPO_ROOT / "ansible_collections" / "arbiter" / "hub"

PLAYBOOKS = [
    "test_common_idempotency.yml",
    "test_hub_idempotency.yml",
    "test_agent_idempotency.yml",
    "test_migrate_idempotency.yml",
    "test_health_idempotency.yml",
]
# The idm role is excluded: ipa-server-install cannot be dry-run.


@pytest.mark.parametrize("playbook", PLAYBOOKS)
def test_idempotency_check_mode(playbook):
    result = subprocess.run(
        [
            "ansible-playbook",
            str(REPO_ROOT / "tests" / "integration" / playbook),
            "--check",
            "--diff",
            "-i",
            str(REPO_ROOT / "tests" / "integration" / "inventory.ini"),
        ],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        env={
            **dict(__import__("os").environ),
            "ANSIBLE_COLLECTIONS_PATH": str(REPO_ROOT / "ansible_collections"),
        },
        timeout=300,
    )
    assert result.returncode == 0, (
        f"{playbook} failed --check:\n{result.stderr}\n{result.stdout}"
    )
