"""Tests for the cluster lifecycle commands (ansible-runner wrapper)."""

from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from arbiter_hub_ctl import cli


class FakeRunner:
    def __init__(self, status="successful"):
        self.status = status


@pytest.fixture
def fake_playbook(monkeypatch):
    calls = []

    def _fake(playbook, inventory, extravars=None, tags=None, limit=None):
        calls.append(
            {
                "playbook": playbook,
                "inventory": inventory,
                "extravars": extravars or {},
                "tags": tags,
                "limit": limit,
            }
        )
        return FakeRunner()

    from arbiter_hub_ctl.commands import cluster

    monkeypatch.setattr(cluster, "_run_playbook", _fake)
    return calls


def test_cluster_group_lists_all_commands():
    result = CliRunner().invoke(cli.main, ["cluster", "--help"])
    assert result.exit_code == 0
    for name in ("install", "upgrade", "rollback", "migrate", "health", "backup"):
        assert name in result.output


def test_cluster_install_passes_inventory_and_tags(tmp_path, fake_playbook):
    inv = tmp_path / "inventory.ini"
    inv.write_text("[hub]\nhub.example.test\n")

    result = CliRunner().invoke(cli.main, ["cluster", "install", "--inventory", str(inv), "--tags", "hub"])

    assert result.exit_code == 0
    assert fake_playbook[0]["playbook"] == "install.yml"
    assert fake_playbook[0]["inventory"] == str(inv)
    assert fake_playbook[0]["tags"] == "hub"


def test_cluster_upgrade_forwards_version(tmp_path, fake_playbook):
    inv = tmp_path / "inventory.ini"
    inv.write_text("[hub]\nhub.example.test\n")

    result = CliRunner().invoke(
        cli.main, ["cluster", "upgrade", "--inventory", str(inv), "--version", "v0.2.0"]
    )

    assert result.exit_code == 0
    assert fake_playbook[0]["playbook"] == "upgrade.yml"
    assert fake_playbook[0]["extravars"]["arbiter_version"] == "v0.2.0"


def test_cluster_backup_forwards_output_dir(tmp_path, fake_playbook):
    inv = tmp_path / "inventory.ini"
    inv.write_text("[hub]\nhub.example.test\n")
    out = tmp_path / "backups"

    result = CliRunner().invoke(
        cli.main, ["cluster", "backup", "--inventory", str(inv), "--output", str(out)]
    )

    assert result.exit_code == 0
    assert fake_playbook[0]["playbook"] == "backup.yml"
    assert fake_playbook[0]["extravars"]["arbiter_backup_dir"] == str(out)


def test_cluster_failure_exits_nonzero(tmp_path, monkeypatch):
    inv = tmp_path / "inventory.ini"
    inv.write_text("[hub]\nhub.example.test\n")

    from arbiter_hub_ctl.commands import cluster

    monkeypatch.setattr(cluster, "_run_playbook", lambda *a, **k: FakeRunner(status="failed"))

    result = CliRunner().invoke(cli.main, ["cluster", "health", "--inventory", str(inv)])

    assert result.exit_code == 1
