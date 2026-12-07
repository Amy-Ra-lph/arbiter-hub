"""Standalone (arbiter_idp_type=local) auth endpoint tests."""

from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from server.api import auth_config
from server.models.db import get_session


def _hash(password: str, username: str) -> str:
    from server.auth.local import _hash_password

    return _hash_password(password, f"arbiter-hub-local-user:{username}")


class FakeResult:
    def __init__(self, row):
        self._row = row

    def scalar_one_or_none(self):
        return self._row


class FakeSession:
    def __init__(self, row):
        self.row = row

    async def execute(self, stmt):
        return FakeResult(self.row)


@pytest.fixture
def local_settings(monkeypatch):
    from pydantic import SecretStr

    fake = SimpleNamespace(
        idp_type="local",
        auth_mode="local",
        local_admin_enabled=False,
        local_admin_password=SecretStr(""),
        local_signing_key="unit-test-signing-key",
        local_jwt_expiry=3600,
    )
    monkeypatch.setattr(auth_config, "settings", fake)
    return fake


def _client(row):
    from server.main import create_app

    app = create_app()

    async def override():
        yield FakeSession(row)

    app.dependency_overrides[get_session] = override
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_token_endpoint_disabled_unless_local_idp(monkeypatch):
    from pydantic import SecretStr

    fake = SimpleNamespace(
        idp_type="ahdapa",
        auth_mode="oidc",
        local_admin_enabled=False,
        local_admin_password=SecretStr(""),
        local_signing_key="k",
        local_jwt_expiry=3600,
    )
    monkeypatch.setattr(auth_config, "settings", fake)
    async with _client(None) as client:
        resp = await client.post("/auth/token", data={"username": "admin", "password": "x"})
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_token_endpoint_issues_jwt_for_local_user(local_settings):
    user = SimpleNamespace(
        username="ops",
        password_hash=_hash("s3cret", "ops"),
        scopes="attestation-admin",
    )
    async with _client(user) as client:
        resp = await client.post("/auth/token", data={"username": "ops", "password": "s3cret"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"]


@pytest.mark.asyncio
async def test_token_endpoint_rejects_wrong_password(local_settings):
    user = SimpleNamespace(username="ops", password_hash=_hash("s3cret", "ops"), scopes="")
    async with _client(user) as client:
        resp = await client.post("/auth/token", data={"username": "ops", "password": "wrong"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_token_endpoint_rejects_unknown_user(local_settings):
    async with _client(None) as client:
        resp = await client.post("/auth/token", data={"username": "ghost", "password": "x"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_token_endpoint_requires_form_fields(local_settings):
    async with _client(None) as client:
        resp = await client.post("/auth/token", data={"username": "ops"})
    assert resp.status_code == 422
