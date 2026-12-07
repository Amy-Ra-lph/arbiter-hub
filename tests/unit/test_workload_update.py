"""Verify PATCH /workloads/{id} updates metadata correctly."""

import uuid
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient

from server.main import create_app
from server.models.db import WorkloadState, WorkloadType, get_session

AUTH_HEADERS = {
    "X-Caller-Principal": "admin@TEST.REALM",
    "X-Caller-Type": "admin",
    "X-Caller-Roles": "attestation-admin",
    "X-Caller-Scopes": "*",
}

WORKLOAD_ID = uuid.uuid4()


class FakeWorkload:
    id = WORKLOAD_ID
    ipa_principal = "host/agent.test@TEST.REALM"
    display_name = "agent-test"
    workload_type = WorkloadType.BOOTC
    current_state = WorkloadState.REGISTERED
    backend_types = ["keylime"]
    stale_ttl_seconds = 3600
    registered_at = datetime.now(UTC)
    last_attested_at = None
    artifact_ref = None
    artifact_digest = None
    previous_artifact_digest = None
    metadata_ = {"role": "agent", "hostname": "agent.test"}
    deleted_at = None


class FakeResult:
    def __init__(self, obj=None):
        self._obj = obj

    def scalar_one_or_none(self):
        return self._obj

    def scalar_one(self):
        return self._obj


class FakeSession:
    def __init__(self):
        self.workload = FakeWorkload()
        self.added = []

    async def execute(self, stmt):
        return FakeResult(self.workload)

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        pass

    async def refresh(self, obj):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


_session = FakeSession()


async def fake_session():
    yield _session


@pytest.mark.asyncio
async def test_patch_workload_merges_metadata():
    """PATCH /workloads/{id} merges new metadata keys into existing."""
    global _session
    _session = FakeSession()
    app = create_app()
    app.dependency_overrides[get_session] = fake_session
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.patch(
            f"/workloads/{WORKLOAD_ID}",
            json={"metadata": {
                "keylime_agent_uuid": "d432fbb3-test",
                "keylime_agent_ip": "10.0.0.6",
            }},
            headers=AUTH_HEADERS,
        )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["metadata"]["keylime_agent_uuid"] == "d432fbb3-test"
    assert body["metadata"]["keylime_agent_ip"] == "10.0.0.6"
    assert body["metadata"]["role"] == "agent"
    assert body["metadata"]["hostname"] == "agent.test"


@pytest.mark.asyncio
async def test_patch_workload_updates_display_name():
    """PATCH /workloads/{id} can update display_name."""
    global _session
    _session = FakeSession()
    app = create_app()
    app.dependency_overrides[get_session] = fake_session
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.patch(
            f"/workloads/{WORKLOAD_ID}",
            json={"display_name": "renamed-agent"},
            headers=AUTH_HEADERS,
        )

    assert resp.status_code == 200, resp.text
    assert _session.workload.display_name == "renamed-agent"


@pytest.mark.asyncio
async def test_patch_workload_404_when_not_found():
    """PATCH returns 404 for nonexistent workload."""
    app = create_app()

    class EmptySession(FakeSession):
        async def execute(self, stmt):
            return FakeResult(None)

    _empty = EmptySession()

    async def empty():
        yield _empty

    app.dependency_overrides[get_session] = empty
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.patch(
            f"/workloads/{uuid.uuid4()}",
            json={"metadata": {"foo": "bar"}},
            headers=AUTH_HEADERS,
        )

    assert resp.status_code == 404
