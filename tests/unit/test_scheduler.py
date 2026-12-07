"""Tests for StalenessScheduler — advisory lock and configured interval."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from server.state.scheduler import StalenessScheduler


def test_scheduler_uses_configured_interval():
    """Scheduler must accept and use a configured interval, not hard-code 30s."""
    s = StalenessScheduler(interval_seconds=120)
    assert s.interval == 120


def test_scheduler_default_interval():
    s = StalenessScheduler()
    assert s.interval == 60


@pytest.mark.asyncio
async def test_scheduler_acquires_advisory_lock():
    """Scheduler loop must attempt pg_try_advisory_lock before running checks."""
    s = StalenessScheduler(interval_seconds=1, registry=MagicMock())

    mock_session = AsyncMock()
    lock_result = MagicMock()
    lock_result.scalar.return_value = True
    mock_session.execute.return_value = lock_result
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=False)

    async def mock_async_session():
        return mock_session

    with patch("server.state.scheduler.async_session", return_value=mock_session):
        with patch.object(
            s, "_proactive_reattest", new_callable=AsyncMock, return_value=0
        ):
            with patch(
                "server.state.scheduler.check_stale_workloads",
                new_callable=AsyncMock,
                return_value=[],
            ):
                # Run one iteration by calling _run_once
                await s._run_once()

    # The first execute call should be the advisory lock
    first_call = mock_session.execute.call_args_list[0]
    lock_sql = str(first_call[0][0])
    assert "pg_try_advisory_lock" in lock_sql
