from server.backends.base import AttestationResult, compute_composite_verdict
from server.models.db import AttestationVerdict


def test_composite_all_pass():
    results = [
        AttestationResult(verdict=AttestationVerdict.PASS, backend="keylime", evidence_hash="a"),
        AttestationResult(verdict=AttestationVerdict.PASS, backend="cosign", evidence_hash="b"),
    ]
    assert compute_composite_verdict(results) == AttestationVerdict.PASS


def test_composite_one_fail_one_pass():
    results = [
        AttestationResult(verdict=AttestationVerdict.PASS, backend="keylime", evidence_hash="a"),
        AttestationResult(verdict=AttestationVerdict.FAIL, backend="cosign", evidence_hash="b"),
    ]
    assert compute_composite_verdict(results) == AttestationVerdict.FAIL


def test_composite_one_unavailable_one_pass():
    results = [
        AttestationResult(verdict=AttestationVerdict.PASS, backend="keylime", evidence_hash="a"),
        AttestationResult(
            verdict=AttestationVerdict.UNAVAILABLE, backend="cosign", evidence_hash=""
        ),
    ]
    assert compute_composite_verdict(results) == AttestationVerdict.UNAVAILABLE


def test_composite_fail_trumps_unavailable():
    results = [
        AttestationResult(verdict=AttestationVerdict.FAIL, backend="keylime", evidence_hash="a"),
        AttestationResult(
            verdict=AttestationVerdict.UNAVAILABLE, backend="cosign", evidence_hash=""
        ),
    ]
    assert compute_composite_verdict(results) == AttestationVerdict.FAIL


def test_composite_single_backend():
    results = [
        AttestationResult(verdict=AttestationVerdict.PASS, backend="keylime", evidence_hash="a"),
    ]
    assert compute_composite_verdict(results) == AttestationVerdict.PASS


def test_composite_error_treated_as_unavailable():
    results = [
        AttestationResult(verdict=AttestationVerdict.PASS, backend="keylime", evidence_hash="a"),
        AttestationResult(verdict=AttestationVerdict.ERROR, backend="cosign", evidence_hash=""),
    ]
    assert compute_composite_verdict(results) == AttestationVerdict.UNAVAILABLE


# --- Integration test: UNAVAILABLE recovery from ATTESTING ---

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from server.main import create_app
from server.backends.base import BackendRegistry
from server.models.db import Workload, WorkloadState, WorkloadType, get_session


@dataclass
class MockWorkloadForUnavailable:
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


_unavail_workload = None


class MockSessionForUnavail:
    def __init__(self):
        self.added = []

    async def execute(self, stmt):
        result = MagicMock()
        if _unavail_workload:
            result.scalar_one_or_none = lambda: _unavail_workload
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


async def mock_unavail_session():
    yield MockSessionForUnavail()


class MockUnavailableBackend:
    async def verify(self, workload):
        return AttestationResult(
            verdict=AttestationVerdict.UNAVAILABLE,
            backend="keylime",
            evidence_hash="",
            detail={"reason": "verifier unreachable"},
        )


@pytest.mark.asyncio
async def test_unavailable_from_healthy_goes_stale():
    """HEALTHY workload that gets UNAVAILABLE on attest should not remain stuck in ATTESTING."""
    global _unavail_workload

    wl = MockWorkloadForUnavailable(
        ipa_principal="agent@TEST.REALM",
        display_name="unavail-test",
        workload_type=WorkloadType.SERVICE,
        backend_types=["keylime"],
        current_state=WorkloadState.HEALTHY,
    )
    _unavail_workload = wl

    app = create_app()
    app.dependency_overrides[get_session] = mock_unavail_session
    app.state.backend_registry = BackendRegistry()
    app.state.backend_registry.register("keylime", MockUnavailableBackend())

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            f"/workloads/{wl.id}/attest",
            headers={
                "X-Caller-Principal": "admin@TEST.REALM",
                "X-Caller-Type": "admin",
                "X-Caller-Roles": "attestation-admin",
                "X-Caller-Scopes": "*",
            },
        )

    _unavail_workload = None

    assert resp.status_code == 200, f"Got {resp.status_code}: {resp.text}"
    data = resp.json()
    assert data["verdict"] == "unavailable"
    assert data["state"] != "attesting", (
        f"Workload should not be stuck in ATTESTING after UNAVAILABLE, got state={data['state']}"
    )
