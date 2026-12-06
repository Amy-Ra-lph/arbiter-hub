"""Verify Falco alert ingestion requires authentication and validates container IDs."""

import pytest
from httpx import ASGITransport, AsyncClient
from unittest.mock import MagicMock

from server.main import create_app
from server.models.db import get_session


class MockAlertSession:
    def __init__(self):
        self.added = []

    async def execute(self, stmt):
        result = MagicMock()
        result.scalars = lambda: MagicMock(all=lambda: [])
        return result

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        pass

    async def rollback(self):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


async def mock_alert_session():
    yield MockAlertSession()


@pytest.mark.asyncio
async def test_alert_no_default_ip_trust():
    """Default config has no trusted IPs — the auth check always runs."""
    from server.api import alerts
    assert not alerts._ALERT_TRUSTED_IPS or alerts._ALERT_TRUSTED_IPS == set(), (
        f"Default trusted IPs should be empty, got {alerts._ALERT_TRUSTED_IPS}"
    )


@pytest.mark.asyncio
async def test_alert_with_valid_auth_accepted():
    """Alerts with correct auth headers are accepted."""
    app = create_app()
    app.dependency_overrides[get_session] = mock_alert_session

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/api/alerts/falco",
            json={
                "rule": "test-rule",
                "priority": "Warning",
                "output": "test output",
                "output_fields": {"container.id": "abc123def456"},
            },
            headers={
                "X-Caller-Principal": "falco@TEST.REALM",
                "X-Caller-Type": "admin",
                "X-Caller-Roles": "attestation-admin",
                "X-Caller-Scopes": "*",
            },
        )

    assert resp.status_code == 200, f"Authenticated alert rejected: {resp.status_code} {resp.text}"


@pytest.mark.asyncio
async def test_alert_rejects_short_container_id():
    """Container IDs shorter than 12 hex characters are rejected."""
    app = create_app()
    app.dependency_overrides[get_session] = mock_alert_session

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/api/alerts/falco",
            json={
                "rule": "test-rule",
                "priority": "Warning",
                "output": "test output",
                "output_fields": {"container.id": "abc"},
            },
            headers={
                "X-Caller-Principal": "admin@TEST.REALM",
                "X-Caller-Type": "admin",
                "X-Caller-Roles": "attestation-admin",
                "X-Caller-Scopes": "*",
            },
        )

    assert resp.status_code == 400, (
        f"Short container ID accepted with {resp.status_code}, expected 400"
    )
