import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from server.backends.base import AttestationBackend
from server.backends.falco import FalcoBackend
from server.models.db import (
    AttestationRecord,
    AttestationVerdict,
    BackendType,
    Workload,
    WorkloadState,
    WorkloadType,
)


def test_falco_implements_protocol():
    fb = FalcoBackend(healthz_url="http://localhost:8765/healthz")
    assert isinstance(fb, AttestationBackend)


@pytest.mark.asyncio
async def test_falco_verify_returns_pass():
    fb = FalcoBackend(healthz_url="http://localhost:8765/healthz")
    result = await fb.verify(MagicMock())
    assert result.verdict == AttestationVerdict.PASS
    assert result.backend == "falco"


@pytest.mark.asyncio
async def test_falco_health_unreachable():
    fb = FalcoBackend(healthz_url="http://127.0.0.1:1/healthz")
    health = await fb.health()
    assert health.healthy is False
    assert health.backend == "falco"


@pytest.mark.asyncio
async def test_falco_enroll_is_noop():
    fb = FalcoBackend(healthz_url="http://localhost:8765/healthz")
    result = await fb.enroll(MagicMock(), {})
    assert result.success is True


@pytest.mark.asyncio
async def test_falco_revoke_is_noop():
    fb = FalcoBackend(healthz_url="http://localhost:8765/healthz")
    result = await fb.revoke(MagicMock())
    assert result.success is True


@dataclass
class _FalcoWorkload:
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    ipa_principal: str = "agent@EXAMPLE.COM"
    display_name: str = "Test Agent"
    workload_type: str = "agentic"
    current_state: str = "attesting"
    backend_types: list = field(default_factory=lambda: ["falco"])
    stale_ttl_seconds: int = 3600
    registered_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_attested_at: datetime | None = field(
        default_factory=lambda: datetime.now(UTC) - timedelta(hours=1)
    )
    metadata_: dict = field(default_factory=dict)


def _make_falco_workload(**overrides):
    return _FalcoWorkload(**overrides)


class _MockAsyncSession:
    """Async context manager that returns configured alert query results."""

    def __init__(self, alerts):
        self._alerts = alerts

    async def execute(self, stmt):
        result = MagicMock()
        result.scalars.return_value.all.return_value = self._alerts
        return result

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


def _mock_session_factory(alerts: list):
    """Create a mock session factory that returns given alert records."""

    def factory():
        return _MockAsyncSession(alerts)

    return factory


@pytest.mark.asyncio
async def test_falco_verify_pass_no_recent_alerts():
    """PASS when no Falco alerts recorded since last attestation."""
    fb = FalcoBackend(
        healthz_url="http://localhost:8765/healthz",
        session_factory=_mock_session_factory(alerts=[]),
    )
    wl = _make_falco_workload()
    result = await fb.verify(wl)
    assert result.verdict == AttestationVerdict.PASS


@pytest.mark.asyncio
async def test_falco_verify_fail_with_recent_alert():
    """FAIL when a Falco alert exists for this workload since last attestation."""
    alert_record = MagicMock()
    alert_record.detail = {"rule": "Write below root", "priority": "Warning"}
    alert_record.created_at = datetime.now(UTC) - timedelta(minutes=5)

    fb = FalcoBackend(
        healthz_url="http://localhost:8765/healthz",
        session_factory=_mock_session_factory(alerts=[alert_record]),
    )
    wl = _make_falco_workload()
    result = await fb.verify(wl)
    assert result.verdict == AttestationVerdict.FAIL
    assert "rule" in result.detail


@pytest.mark.asyncio
async def test_falco_verify_pass_no_history():
    """PASS on first attestation with no alert history (event-driven baseline)."""
    fb = FalcoBackend(
        healthz_url="http://localhost:8765/healthz",
        session_factory=_mock_session_factory(alerts=[]),
    )
    wl = _make_falco_workload(last_attested_at=None)
    result = await fb.verify(wl)
    assert result.verdict == AttestationVerdict.PASS
