import pytest

from server.kbs.gate import check_kbs_gate
from server.kbs.store import decrypt_secret, encrypt_secret
from server.models.db import WorkloadState


def test_encrypt_decrypt_roundtrip():
    key = b"0" * 32  # 256-bit key
    plaintext = "my-secret-password"
    encrypted = encrypt_secret(plaintext, key)
    assert encrypted != plaintext.encode()
    decrypted = decrypt_secret(encrypted, key)
    assert decrypted == plaintext


def test_encrypt_different_key_fails():
    key1 = b"0" * 32
    key2 = b"1" * 32
    encrypted = encrypt_secret("secret", key1)
    with pytest.raises(Exception):
        decrypt_secret(encrypted, key2)


@pytest.mark.asyncio
async def test_gate_allows_healthy_workload():
    result = await check_kbs_gate(
        workload_state=WorkloadState.HEALTHY,
        attestation_age_seconds=100,
        policy_engine=None,
        subject="pipeline",
        resource="secret-1",
    )
    assert result.allowed is True


@pytest.mark.asyncio
async def test_gate_denies_failed_workload():
    result = await check_kbs_gate(
        workload_state=WorkloadState.FAILED,
        attestation_age_seconds=100,
        policy_engine=None,
        subject="pipeline",
        resource="secret-1",
    )
    assert result.allowed is False


@pytest.mark.asyncio
async def test_gate_denies_stale_attestation():
    result = await check_kbs_gate(
        workload_state=WorkloadState.HEALTHY,
        attestation_age_seconds=99999,
        policy_engine=None,
        subject="pipeline",
        resource="secret-1",
        max_attestation_age=3600,
    )
    assert result.allowed is False


# --- Integration tests: KBS retrieve endpoint ---

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from httpx import ASGITransport, AsyncClient

from server.main import create_app
from server.models.db import KBSSecret, Workload, WorkloadType, get_session


@dataclass
class MockWorkloadForKBS:
    ipa_principal: str
    display_name: str
    workload_type: WorkloadType
    backend_types: list[str]
    stale_ttl_seconds: int = 3600
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    current_state: WorkloadState = WorkloadState.HEALTHY
    registered_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_attested_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    metadata_: dict = field(default_factory=dict)

    @property
    def metadata(self):
        return self.metadata_


_kbs_workload = None
_kbs_secret = None


class MockKBSSession:
    def __init__(self):
        self.added = []

    async def execute(self, stmt):
        result = MagicMock()
        stmt_str = str(stmt)
        if "kbs_secrets" in stmt_str:
            result.scalar_one_or_none = lambda: _kbs_secret
        elif "workloads" in stmt_str:
            result.scalar_one_or_none = lambda: _kbs_workload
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


async def mock_kbs_session():
    yield MockKBSSession()


def _make_kbs_app():
    app = create_app()
    app.dependency_overrides[get_session] = mock_kbs_session
    return app


@pytest.mark.asyncio
async def test_kbs_denies_unregistered_caller():
    """A caller whose principal matches no workload must get 403."""
    global _kbs_workload, _kbs_secret
    _kbs_workload = None  # no workload for this principal
    _kbs_secret = MagicMock()
    _kbs_secret.workload_scope = None
    _kbs_secret.required_state = WorkloadState.HEALTHY
    _kbs_secret.encrypted_value = b"encrypted"

    app = _make_kbs_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get(
            "/kbs/v0/resource/myrepo/key/tag1",
            headers={
                "X-Caller-Principal": "unknown@TEST.REALM",
                "X-Caller-Type": "agent",
                "X-Caller-Roles": "attestation-agent",
                "X-Caller-Scopes": "*",
            },
        )

    _kbs_workload = None
    _kbs_secret = None

    assert resp.status_code == 403, (
        f"Unregistered caller got {resp.status_code}, expected 403. Body: {resp.text}"
    )


@pytest.mark.asyncio
async def test_kbs_enforces_required_state():
    """A secret with required_state=HEALTHY rejects a workload in STALE."""
    global _kbs_workload, _kbs_secret

    _kbs_workload = MockWorkloadForKBS(
        ipa_principal="agent@TEST.REALM",
        display_name="kbs-test",
        workload_type=WorkloadType.SERVICE,
        backend_types=["keylime"],
        current_state=WorkloadState.STALE,
        last_attested_at=datetime.now(UTC),
    )
    _kbs_secret = MagicMock()
    _kbs_secret.workload_scope = None
    _kbs_secret.required_state = WorkloadState.HEALTHY
    _kbs_secret.encrypted_value = b"encrypted"

    app = _make_kbs_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get(
            "/kbs/v0/resource/myrepo/key/tag1",
            headers={
                "X-Caller-Principal": "agent@TEST.REALM",
                "X-Caller-Type": "agent",
                "X-Caller-Roles": "attestation-agent",
                "X-Caller-Scopes": "*",
            },
        )

    _kbs_workload = None
    _kbs_secret = None

    assert resp.status_code == 403, (
        f"STALE workload got {resp.status_code}, expected 403. Body: {resp.text}"
    )
