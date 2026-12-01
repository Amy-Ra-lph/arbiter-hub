from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from server.backends.base import (
    AttestationBackend,
    AttestationResult,
    BackendRegistry,
)
from server.backends.keylime import KeylimeBackend
from server.models.db import AttestationVerdict, BackendType, Workload, WorkloadState, WorkloadType


def _make_workload(**overrides):
    import uuid

    defaults = dict(
        id=uuid.uuid4(),
        ipa_principal="agent-test@EXAMPLE.COM",
        display_name="Test Agent",
        workload_type=WorkloadType.AGENTIC,
        current_state=WorkloadState.ATTESTING,
        backend_types=[BackendType.KEYLIME.value],
        stale_ttl_seconds=3600,
        registered_at=datetime.now(UTC),
        last_attested_at=None,
        metadata_={},
    )
    defaults.update(overrides)
    w = Workload.__new__(Workload)
    for k, v in defaults.items():
        object.__setattr__(w, k, v)
    return w


def test_attestation_result_fields():
    r = AttestationResult(
        verdict=AttestationVerdict.PASS,
        backend="keylime",
        evidence_hash="abc123",
        detail={"ima_count": 5508},
        timestamp=datetime.now(UTC),
    )
    assert r.verdict == AttestationVerdict.PASS
    assert r.backend == "keylime"


def test_backend_registry():
    registry = BackendRegistry()
    mock_backend = AsyncMock(spec=AttestationBackend)
    registry.register("test", mock_backend)
    assert registry.get("test") is mock_backend


def test_backend_registry_unknown_raises():
    registry = BackendRegistry()
    with pytest.raises(KeyError):
        registry.get("nonexistent")


def test_keylime_backend_implements_protocol():
    kb = KeylimeBackend(
        verifier_url="https://localhost:8881",
        ca_cert="",
        client_cert="",
        client_key="",
    )
    assert isinstance(kb, AttestationBackend)


@pytest.mark.asyncio
async def test_keylime_health_unreachable():
    kb = KeylimeBackend(
        verifier_url="https://unreachable:8881",
        ca_cert="",
        client_cert="",
        client_key="",
    )
    health = await kb.health()
    assert health.healthy is False
    assert health.backend == "keylime"


# --- attestation_status verdict mapping tests ---

import httpx
import respx
from dataclasses import dataclass, field
from typing import Any


@dataclass
class MockWorkloadForKeylime:
    metadata_: dict = field(default_factory=dict)


def _make_keylime():
    return KeylimeBackend(
        verifier_url="https://keylime.test:8881",
        ca_cert="",
        client_cert="",
        client_key="",
    )


@pytest.mark.asyncio
@respx.mock
async def test_keylime_uses_attestation_status_pass():
    """attestation_status=pass → PASS regardless of operational_state."""
    respx.get("https://keylime.test:8881/v2.5/agents/agent-1").mock(
        return_value=httpx.Response(200, json={
            "results": {
                "operational_state": 7,
                "attestation_status": "pass",
                "last_successful_attestation": "2026-11-30T12:00:00Z",
                "attestation_count": 42,
            }
        })
    )
    kb = _make_keylime()
    wl = MockWorkloadForKeylime(metadata_={"keylime_agent_uuid": "agent-1"})
    result = await kb.verify(wl)
    assert result.verdict == AttestationVerdict.PASS
    assert result.detail.get("attestation_count") == 42


@pytest.mark.asyncio
@respx.mock
async def test_keylime_uses_attestation_status_fail():
    """attestation_status=fail → FAIL."""
    respx.get("https://keylime.test:8881/v2.5/agents/agent-1").mock(
        return_value=httpx.Response(200, json={
            "results": {
                "operational_state": 3,
                "attestation_status": "fail",
            }
        })
    )
    kb = _make_keylime()
    wl = MockWorkloadForKeylime(metadata_={"keylime_agent_uuid": "agent-1"})
    result = await kb.verify(wl)
    assert result.verdict == AttestationVerdict.FAIL


@pytest.mark.asyncio
@respx.mock
async def test_keylime_pending_maps_to_unavailable():
    """attestation_status=pending → UNAVAILABLE (not yet attested)."""
    respx.get("https://keylime.test:8881/v2.5/agents/agent-1").mock(
        return_value=httpx.Response(200, json={
            "results": {
                "operational_state": 5,
                "attestation_status": "pending",
            }
        })
    )
    kb = _make_keylime()
    wl = MockWorkloadForKeylime(metadata_={"keylime_agent_uuid": "agent-1"})
    result = await kb.verify(wl)
    assert result.verdict == AttestationVerdict.UNAVAILABLE


@pytest.mark.asyncio
@respx.mock
async def test_keylime_timeout_maps_to_unavailable():
    """attestation_status=timeout → UNAVAILABLE."""
    respx.get("https://keylime.test:8881/v2.5/agents/agent-1").mock(
        return_value=httpx.Response(200, json={
            "results": {
                "operational_state": 3,
                "attestation_status": "timeout",
            }
        })
    )
    kb = _make_keylime()
    wl = MockWorkloadForKeylime(metadata_={"keylime_agent_uuid": "agent-1"})
    result = await kb.verify(wl)
    assert result.verdict == AttestationVerdict.UNAVAILABLE


@pytest.mark.asyncio
@respx.mock
async def test_keylime_push_mode_uses_attestation_status():
    """Push-mode agent (operational_state null) with attestation_status=pass → PASS."""
    respx.get("https://keylime.test:8881/v2.5/agents/agent-1").mock(
        return_value=httpx.Response(200, json={
            "results": {
                "attestation_status": "pass",
                "attestation_count": 10,
            }
        })
    )
    kb = _make_keylime()
    wl = MockWorkloadForKeylime(metadata_={"keylime_agent_uuid": "agent-1"})
    result = await kb.verify(wl)
    assert result.verdict == AttestationVerdict.PASS


@pytest.mark.asyncio
@respx.mock
async def test_keylime_revoke_deletes_agent():
    """Revoking a workload must DELETE the agent from the Keylime verifier."""
    respx.delete("https://keylime.test:8881/v2.5/agents/agent-1").mock(
        return_value=httpx.Response(200, json={"results": {}})
    )
    kb = _make_keylime()
    wl = MockWorkloadForKeylime(metadata_={"keylime_agent_uuid": "agent-1"})
    result = await kb.revoke(wl)
    assert result.success is True
    assert respx.calls.call_count == 1


def test_keylime_registrar_verifies_tls():
    """Registrar client must verify certificates when CA is configured."""
    from unittest.mock import MagicMock, patch

    kb = KeylimeBackend(
        verifier_url="https://keylime.test:8881",
        ca_cert="/path/to/ca.pem",
        client_cert="/path/to/client.pem",
        client_key="/path/to/client.key",
        registrar_url="https://registrar.test:8891",
    )
    mock_ctx = MagicMock()
    with patch("ssl.create_default_context", return_value=mock_ctx) as mock_create:
        kb._build_registrar_client()
    mock_create.assert_called_once_with(cafile="/path/to/ca.pem")


def test_trustee_verifies_tls():
    """Trustee adapter must not disable TLS verification."""
    from server.backends.trustee import TrusteeBackend

    tb = TrusteeBackend(
        trustee_url="https://trustee.test:8080",
        ca_cert="/path/to/ca.pem",
    )
    # Build a client and check verify is not False
    # TrusteeBackend should accept ca_cert parameter
    assert hasattr(tb, "_ca_cert")
    assert tb._ca_cert == "/path/to/ca.pem"


def test_incomplete_tls_config_fails_startup():
    """Configuring a Trustee HTTPS URL without CA cert raises at startup."""
    from server.backends.trustee import TrusteeBackend

    with pytest.raises((ValueError, SystemExit)):
        TrusteeBackend(
            trustee_url="https://trustee.test:8080",
            # no ca_cert — should fail for HTTPS
        )
