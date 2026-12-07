import logging
from datetime import UTC, datetime

import httpx

from server.backends.base import (
    AttestationResult,
    BackendHealth,
    EnrollResult,
    RevokeResult,
)
from server.models.db import AttestationVerdict, Workload

log = logging.getLogger(__name__)


class MockAttestationBackend:
    def __init__(self, trustee_url: str, ca_cert: str = "", timeout: float = 10.0):
        self._url = trustee_url.rstrip("/")
        self._ca_cert = ca_cert
        self._timeout = timeout
        if trustee_url.startswith("https://") and not ca_cert:
            raise ValueError(
                f"ARBITER_TRUSTEE_CA_CERT required for HTTPS trustee URL: {trustee_url}"
            )

    def _build_client(self) -> httpx.AsyncClient:
        verify: bool | str = self._ca_cert if self._ca_cert else True
        return httpx.AsyncClient(timeout=self._timeout, verify=verify)

    async def verify(self, workload: Workload) -> AttestationResult:
        tee_type = workload.metadata_.get("tee_type", "sample")
        evidence = workload.metadata_.get("tee_evidence", "")
        if not evidence:
            return AttestationResult(
                verdict=AttestationVerdict.ERROR,
                backend="mock_attestation",
                evidence_hash="",
                detail={"error": "no tee_evidence in workload metadata"},
            )
        try:
            async with self._build_client() as client:
                resp = await client.post(
                    f"{self._url}/kbs/v0/attest",
                    json={"tee_type": tee_type, "evidence": evidence},
                )
                resp.raise_for_status()
                data = resp.json()
                import hashlib

                eh = hashlib.sha256(evidence.encode()).hexdigest()
                if data.get("attestation_pass", False):
                    return AttestationResult(
                        verdict=AttestationVerdict.PASS,
                        backend="mock_attestation",
                        evidence_hash=eh,
                        detail=data,
                    )
                else:
                    return AttestationResult(
                        verdict=AttestationVerdict.FAIL,
                        backend="mock_attestation",
                        evidence_hash=eh,
                        detail=data,
                    )
        except httpx.HTTPError as e:
            return AttestationResult(
                verdict=AttestationVerdict.UNAVAILABLE,
                backend="mock_attestation",
                evidence_hash="",
                detail={"error": str(e)},
            )

    async def enroll(self, workload: Workload, policy: dict) -> EnrollResult:
        try:
            async with self._build_client() as client:
                resp = await client.post(
                    f"{self._url}/kbs/v0/register",
                    json={
                        "workload_id": str(workload.id),
                        "expected_measurements": policy.get("expected_measurements", {}),
                    },
                )
                resp.raise_for_status()
                return EnrollResult(success=True, backend="mock_attestation", detail=resp.json())
        except httpx.HTTPError as e:
            return EnrollResult(success=False, backend="mock_attestation", detail={"error": str(e)})

    async def revoke(self, workload: Workload) -> RevokeResult:
        return RevokeResult(
            success=True,
            backend="mock_attestation",
            detail={"note": "trustee has no revocation API"},
        )

    async def health(self) -> BackendHealth:
        try:
            async with self._build_client() as client:
                resp = await client.get(f"{self._url}/kbs/v0/health")
                resp.raise_for_status()
                return BackendHealth(
                    healthy=True,
                    backend="mock_attestation",
                    last_check=datetime.now(UTC),
                    detail="reachable",
                )
        except Exception as e:
            return BackendHealth(
                healthy=False,
                backend="mock_attestation",
                last_check=datetime.now(UTC),
                detail=str(e),
            )
