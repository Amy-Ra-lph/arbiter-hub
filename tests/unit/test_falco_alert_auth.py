"""Verify Falco alert ingestion requires authentication and validates container IDs."""

from unittest.mock import MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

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


TRUSTED_HEADERS = {
    "X-Caller-Principal": "falco@TEST.REALM",
    "X-Caller-Type": "admin",
    "X-Caller-Roles": "attestation-admin",
    "X-Caller-Scopes": "*",
}

ALERT_PAYLOAD = {
    "rule": "test-rule",
    "priority": "Warning",
    "output": "test output",
    "output_fields": {"container.id": "abc123def456"},
}


def _configure_secret(monkeypatch, secret=""):
    from pydantic import SecretStr

    from server.api import alerts

    monkeypatch.setattr(alerts, "settings", type("S", (), {"webhook_secret": SecretStr(secret)})())
    monkeypatch.setattr(alerts, "_ALERT_TRUSTED_IPS", {"127.0.0.1", "10.0.0.9"})


async def _post(headers=None, client_ip="127.0.0.1"):
    from httpx import ASGITransport, AsyncClient

    from server.main import create_app
    from server.models.db import get_session

    app = create_app()
    app.dependency_overrides[get_session] = mock_alert_session
    transport = ASGITransport(app=app, client=(client_ip, 4321))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/api/alerts/falco", json=ALERT_PAYLOAD, headers=headers or {})


@pytest.mark.asyncio
async def test_alert_with_correct_webhook_secret_accepted(monkeypatch):
    _configure_secret(monkeypatch, "shh-secret")
    resp = await _post({"X-Arbiter-Webhook-Secret": "shh-secret"})
    assert resp.status_code == 200, resp.text


@pytest.mark.asyncio
async def test_alert_without_webhook_secret_rejected_when_configured(monkeypatch):
    _configure_secret(monkeypatch, "shh-secret")
    resp = await _post()
    assert resp.status_code == 401, resp.text


@pytest.mark.asyncio
async def test_alert_with_wrong_webhook_secret_rejected(monkeypatch):
    _configure_secret(monkeypatch, "shh-secret")
    resp = await _post({"X-Arbiter-Webhook-Secret": "wrong"})
    assert resp.status_code == 401, resp.text


@pytest.mark.asyncio
async def test_alert_from_untrusted_ip_rejected_even_with_secret(monkeypatch):
    _configure_secret(monkeypatch, "shh-secret")
    resp = await _post({"X-Arbiter-Webhook-Secret": "shh-secret"}, client_ip="203.0.113.7")
    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_alert_without_configured_secret_keeps_auth_fallback(monkeypatch):
    _configure_secret(monkeypatch, "")
    resp = await _post(TRUSTED_HEADERS)
    assert resp.status_code == 200, resp.text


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
