"""Verify skipped (declared but unconfigured) backends produce UNAVAILABLE."""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from server.backends.base import AttestationResult, BackendRegistry, compute_composite_verdict
from server.main import create_app
from server.models.db import (
    AttestationVerdict,
    Workload,
    WorkloadState,
    WorkloadType,
    get_session,
)


def test_composite_verdict_unavailable_blocks_pass():
    """When one result is UNAVAILABLE, composite must not be PASS."""
    results = [
        AttestationResult(verdict=AttestationVerdict.PASS, backend="keylime", evidence_hash="a"),
        AttestationResult(
            verdict=AttestationVerdict.UNAVAILABLE,
            backend="cosign",
            evidence_hash="",
            detail={"reason": "declared but not configured"},
        ),
    ]
    assert compute_composite_verdict(results) == AttestationVerdict.UNAVAILABLE


# --- Integration test: attestation with unconfigured backend ---


@dataclass
class MockWorkloadForSkip:
    ipa_principal: str
    display_name: str
    workload_type: WorkloadType
    backend_types: list[str]
    stale_ttl_seconds: int = 3600
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    current_state: WorkloadState = WorkloadState.REGISTERED
    registered_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_attested_at: datetime | None = None
    metadata_: dict = field(default_factory=dict)

    @property
    def metadata(self):
        return self.metadata_


_stored_workload = None


class MockSessionForSkip:
    def __init__(self):
        self.added = []

    async def execute(self, stmt):
        result = MagicMock()
        if _stored_workload:
            result.scalar_one_or_none = lambda: _stored_workload
        else:
            result.scalar_one_or_none = lambda: None
        return result

    async def get(self, model, pk, **kw):
        if _stored_workload and pk == _stored_workload.id:
            return _stored_workload
        return None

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


async def mock_session_for_skip():
    yield MockSessionForSkip()


class MockKeylimeBackend:
    async def verify(self, workload):
        return AttestationResult(
            verdict=AttestationVerdict.PASS,
            backend="keylime",
            evidence_hash="mock_hash",
        )

    async def enroll(self, workload, policy):
        return MagicMock(success=True, backend="keylime")

    async def revoke(self, workload):
        return MagicMock(success=True, backend="keylime")

    async def health(self):
        return MagicMock(healthy=True, backend="keylime")


@pytest.mark.asyncio
async def test_attest_with_unconfigured_backend_not_pass():
    """A workload declaring [keylime, cosign] on a hub with only keylime
    configured must NOT get a PASS verdict. The unconfigured cosign
    backend must produce UNAVAILABLE, making the composite UNAVAILABLE."""
    global _stored_workload

    workload = MockWorkloadForSkip(
        ipa_principal="agent@TEST.REALM",
        display_name="skip-test-agent",
        workload_type=WorkloadType.AGENTIC,
        backend_types=["keylime", "cosign"],
    )
    _stored_workload = workload

    app = create_app()
    app.dependency_overrides[get_session] = mock_session_for_skip
    app.state.backend_registry = BackendRegistry()
    app.state.backend_registry.register("keylime", MockKeylimeBackend())
    # cosign NOT registered — this is the gap we're testing

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            f"/workloads/{workload.id}/attest",
            headers={
                "X-Caller-Principal": "admin@TEST.REALM",
                "X-Caller-Type": "admin",
                "X-Caller-Roles": "attestation-admin",
                "X-Caller-Scopes": "*",
            },
        )

    _stored_workload = None

    assert resp.status_code == 200, f"Unexpected status: {resp.status_code} {resp.text}"
    data = resp.json()

    assert data["verdict"] != "pass", (
        f"Verdict must NOT be 'pass' when cosign is declared but unconfigured. "
        f"Got: {data['verdict']}. Per-backend: {data.get('per_backend')}"
    )
    assert data["verdict"] == "unavailable", (
        f"Expected 'unavailable' verdict, got '{data['verdict']}'"
    )
