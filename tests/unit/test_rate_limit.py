"""Verify SlowAPI limits are enforced on sensitive routes."""

import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from server.api import attestation
from server.main import create_app
from server.models.db import get_session

AUTH_HEADERS = {
    "X-Caller-Principal": "admin@TEST.REALM",
    "X-Caller-Type": "admin",
    "X-Caller-Roles": "attestation-admin",
    "X-Caller-Scopes": "*",
}


class EmptySession:
    async def execute(self, stmt):
        class Result:
            def scalar_one_or_none(self):
                return None

        return Result()

    async def commit(self):
        pass

    async def rollback(self):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


async def empty_session():
    yield EmptySession()


@pytest.fixture(autouse=True)
def reset_limiter():
    attestation.limiter.reset()
    yield
    attestation.limiter.reset()


@pytest.mark.asyncio
async def test_attestation_route_is_rate_limited():
    """11th attest request within a minute must be rejected with 429."""
    app = create_app()
    app.dependency_overrides[get_session] = empty_session
    transport = ASGITransport(app=app)
    workload_id = uuid.uuid4()

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        statuses = []
        for _ in range(11):
            resp = await client.post(
                f"/workloads/{workload_id}/attest", headers=AUTH_HEADERS
            )
            statuses.append(resp.status_code)

    assert statuses[:10] == [404] * 10, statuses
    assert statuses[10] == 429, f"request 11 returned {statuses[10]}, expected 429: {statuses}"


@pytest.mark.asyncio
async def test_app_exposes_limiter_and_handler():
    app = create_app()
    assert app.state.limiter is not None
    assert any(
        getattr(handler, "__name__", "") == "_rate_limit_exceeded_handler"
        for handler in app.exception_handlers.values()
    ), app.exception_handlers
