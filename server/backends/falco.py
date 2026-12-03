import logging
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from server.backends.base import (
    AttestationResult,
    BackendHealth,
    EnrollResult,
    RevokeResult,
)
from server.models.db import AttestationRecord, AttestationVerdict, BackendType, Workload

log = logging.getLogger(__name__)


class FalcoBackend:
    def __init__(
        self,
        healthz_url: str,
        session_factory: Callable[[], AsyncSession] | None = None,
        timeout: float = 5.0,
    ):
        self._healthz_url = healthz_url
        self._session_factory = session_factory
        self._timeout = timeout

    async def verify(self, workload: Workload) -> AttestationResult:
        if not self._session_factory:
            return AttestationResult(
                verdict=AttestationVerdict.PASS,
                backend="falco",
                evidence_hash="",
                detail={"note": "no session factory — cannot query alert history"},
            )

        async with self._session_factory() as session:
            conditions = [
                AttestationRecord.workload_id == workload.id,
                AttestationRecord.backend == BackendType.FALCO,
                AttestationRecord.verdict == AttestationVerdict.FAIL,
            ]
            if workload.last_attested_at:
                conditions.append(AttestationRecord.created_at > workload.last_attested_at)

            stmt = (
                select(AttestationRecord)
                .where(and_(*conditions))
                .order_by(AttestationRecord.created_at.desc())
            )
            result = await session.execute(stmt)
            alerts = result.scalars().all()

        if alerts:
            latest = alerts[0]
            return AttestationResult(
                verdict=AttestationVerdict.FAIL,
                backend="falco",
                evidence_hash="",
                detail={
                    "alert_count": len(alerts),
                    "rule": latest.detail.get("rule", ""),
                    "priority": latest.detail.get("priority", ""),
                    "latest_alert_at": str(latest.created_at),
                },
            )

        return AttestationResult(
            verdict=AttestationVerdict.PASS,
            backend="falco",
            evidence_hash="",
            detail={"note": "no actionable alerts since last attestation"},
        )

    async def enroll(self, workload: Workload, policy: dict) -> EnrollResult:
        return EnrollResult(
            success=True,
            backend="falco",
            detail={"note": "falco enrollment is a no-op"},
        )

    async def revoke(self, workload: Workload) -> RevokeResult:
        return RevokeResult(
            success=True,
            backend="falco",
            detail={"note": "falco revocation is a no-op"},
        )

    async def health(self) -> BackendHealth:
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.get(self._healthz_url)
                return BackendHealth(
                    healthy=resp.status_code == 200,
                    backend="falco",
                    last_check=datetime.now(UTC),
                    detail=f"status={resp.status_code}",
                )
        except Exception as e:
            return BackendHealth(
                healthy=False,
                backend="falco",
                last_check=datetime.now(UTC),
                detail=str(e),
            )
