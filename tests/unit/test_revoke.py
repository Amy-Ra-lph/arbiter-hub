"""Verify revoke endpoint calls backend revoke() and fires webhook."""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from server.backends.base import BackendRegistry
from server.main import create_app
from server.models.db import WorkloadState, WorkloadType, get_session


@dataclass
class MockWorkloadForRevoke:
    ipa_principal: str
    display_name: str
    workload_type: WorkloadType
    backend_types: list[str]
    stale_ttl_seconds: int = 3600
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    current_state: WorkloadState = WorkloadState.HEALTHY
    registered_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_attested_at: datetime | None = None
    metadata_: dict = field(default_factory=dict)

    @property
    def metadata(self):
        return self.metadata_


_revoke_workload = None


class MockSessionForRevoke:
    def __init__(self):
        self.added = []

    async def execute(self, stmt):
        result = MagicMock()
        if _revoke_workload:
            result.scalar_one_or_none = lambda: _revoke_workload
        else:
            result.scalar_one_or_none = lambda: None
        return result

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        pass

    async def refresh(self, obj):
        pass

    async def rollback(self):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


async def mock_revoke_session():
    yield MockSessionForRevoke()


class TrackingBackend:
    def __init__(self):
        self.revoke_called = False
        self.revoke_workload = None

    async def verify(self, workload):
        pass

    async def enroll(self, workload, policy):
        pass

    async def revoke(self, workload):
        self.revoke_called = True
        self.revoke_workload = workload
        return MagicMock(success=True, backend="keylime")

    async def health(self):
        return MagicMock(healthy=True, backend="keylime")


@pytest.mark.asyncio
async def test_revoke_calls_backend_revoke():
    """Revoking a workload must call backend.revoke() for each configured backend."""
    global _revoke_workload

    wl = MockWorkloadForRevoke(
        ipa_principal="agent@TEST.REALM",
        display_name="revoke-test",
        workload_type=WorkloadType.SERVICE,
        backend_types=["keylime"],
        current_state=WorkloadState.HEALTHY,
    )
    _revoke_workload = wl

    tracking = TrackingBackend()
    app = create_app()
    app.dependency_overrides[get_session] = mock_revoke_session
    app.state.backend_registry = BackendRegistry()
    app.state.backend_registry.register("keylime", tracking)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            f"/workloads/{wl.id}/revoke",
            json={"justification": "test revocation"},
            headers={
                "X-Caller-Principal": "admin@TEST.REALM",
                "X-Caller-Type": "admin",
                "X-Caller-Roles": "attestation-admin",
                "X-Caller-Scopes": "*",
            },
        )

    _revoke_workload = None

    assert resp.status_code == 200, f"Got {resp.status_code}: {resp.text}"
    assert tracking.revoke_called, "backend.revoke() was not called during revocation"


@pytest.mark.asyncio
async def test_revoke_sends_webhook():
    """Revocation must dispatch a workload.revoked webhook."""
    global _revoke_workload

    wl = MockWorkloadForRevoke(
        ipa_principal="agent@TEST.REALM",
        display_name="revoke-webhook-test",
        workload_type=WorkloadType.SERVICE,
        backend_types=["keylime"],
        current_state=WorkloadState.HEALTHY,
    )
    _revoke_workload = wl

    app = create_app()
    app.dependency_overrides[get_session] = mock_revoke_session
    app.state.backend_registry = BackendRegistry()
    app.state.backend_registry.register("keylime", TrackingBackend())

    with patch("server.api.workloads.dispatch_webhooks", new_callable=AsyncMock) as mock_wh:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                f"/workloads/{wl.id}/revoke",
                json={"justification": "test webhook"},
                headers={
                    "X-Caller-Principal": "admin@TEST.REALM",
                    "X-Caller-Type": "admin",
                    "X-Caller-Roles": "attestation-admin",
                    "X-Caller-Scopes": "*",
                },
            )

    _revoke_workload = None

    assert resp.status_code == 200
    assert mock_wh.called, "dispatch_webhooks was not called during revocation"
    call_args = mock_wh.call_args
    assert "revoked" in str(call_args), f"Webhook event should contain 'revoked': {call_args}"
