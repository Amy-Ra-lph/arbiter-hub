"""Smoke test for the arbiter-hub-ctl cluster commands."""

import pytest
from click.testing import CliRunner

pytest.importorskip("arbiter_hub_ctl")

from arbiter_hub_ctl.cli import main  # noqa: E402


def test_cluster_group_exists():
    result = CliRunner().invoke(main, ["cluster", "--help"])
    assert result.exit_code == 0
    for command in ("install", "upgrade", "rollback", "migrate", "health", "backup"):
        assert command in result.output
