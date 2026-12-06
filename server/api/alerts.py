import hmac
import logging
import os

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from server.api.webhooks import dispatch_webhooks
from server.auth.dependencies import get_caller
from server.config import settings
from server.ratelimit import limiter
from server.models.db import (
    AttestationRecord,
    AttestationVerdict,
    BackendType,
    Workload,
    WorkloadState,
    get_session,
)
from server.state.machine import InvalidTransitionError, transition

log = logging.getLogger(__name__)

router = APIRouter()

ACTIONABLE_PRIORITIES = {"Emergency", "Alert", "Critical", "Error", "Warning"}

_CONTAINER_ID_RE = __import__("re").compile(r"^[0-9a-f]{12,64}$")

_extra = os.environ.get("ARBITER_ALERT_TRUSTED_IPS", "")
_ALERT_TRUSTED_IPS: set[str] = set()
if _extra:
    _ALERT_TRUSTED_IPS.update(ip.strip() for ip in _extra.split(",") if ip.strip())


async def _handle_falco_alert(alert: dict, session: AsyncSession) -> dict:
    from fastapi import HTTPException

    output_fields = alert.get("output_fields", {})
    container_id = output_fields.get("container.id", "")
    container_name = output_fields.get("container.name", "")
    priority = alert.get("priority", "")

    if not container_id or container_id == "host":
        return {"transitioned": False, "detail": "no container.id in alert"}

    if not _CONTAINER_ID_RE.match(container_id):
        raise HTTPException(
            status_code=400,
            detail=f"invalid container.id: must be 12-64 hex characters",
        )

    # Falco sends 12-char short container IDs; metadata stores full 64-char IDs.
    stmt = select(Workload).where(
        Workload.metadata_["container_id"].astext.startswith(container_id)
    )
    result = await session.execute(stmt)
    workloads = result.scalars().all()

    if not workloads and container_name:
        stmt = select(Workload).where(Workload.metadata_["container_name"].astext == container_name)
        result = await session.execute(stmt)
        workloads = result.scalars().all()

    if not workloads:
        log.warning("falco alert for unknown container=%s/%s", container_id, container_name)
        return {"transitioned": False, "detail": f"no workload for container={container_id}"}

    if priority not in ACTIONABLE_PRIORITIES:
        log.info("falco alert priority=%s below threshold, skipping", priority)
        return {"transitioned": False, "detail": f"priority {priority} below threshold"}

    workload = workloads[0]
    if workload.current_state != WorkloadState.HEALTHY:
        return {
            "transitioned": False,
            "detail": f"workload not healthy (state={workload.current_state.value})",
        }

    try:
        await transition(
            session,
            workload,
            WorkloadState.FAILED,
            triggered_by="falco_alert",
            justification=alert.get("output", "")[:500],
        )
    except InvalidTransitionError as e:
        return {"transitioned": False, "detail": str(e)}

    record = AttestationRecord(
        workload_id=workload.id,
        backend=BackendType.FALCO,
        verdict=AttestationVerdict.FAIL,
        evidence_hash="",
        detail={
            "rule": alert.get("rule", ""),
            "priority": priority,
            "output": alert.get("output", "")[:500],
            "container_id": container_id,
        },
    )
    session.add(record)
    await session.commit()

    await dispatch_webhooks(
        session,
        "state_transition",
        workload.id,
        "healthy",
        "failed",
        {"rule": alert.get("rule", ""), "priority": priority},
    )

    return {
        "transitioned": True,
        "workload_id": str(workload.id),
        "from_state": "healthy",
        "to_state": "failed",
        "rule": alert.get("rule", ""),
    }


@router.post("/api/alerts/falco")
@limiter.limit("60/minute")
async def receive_falco_alert(
    alert: dict,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    from fastapi import HTTPException

    client = request.client
    trusted_ip = bool(_ALERT_TRUSTED_IPS and client and client.host in _ALERT_TRUSTED_IPS)

    configured_secret = ""
    webhook_secret = getattr(settings, "webhook_secret", None)
    if webhook_secret is not None:
        configured_secret = (
            webhook_secret.get_secret_value()
            if hasattr(webhook_secret, "get_secret_value")
            else str(webhook_secret)
        )

    if configured_secret:
        # Two layers: the sender must be on the trusted-IP list AND present
        # the shared webhook secret. IP-only trust is spoofable from any
        # process on the podman network.
        if not trusted_ip:
            raise HTTPException(status_code=403, detail="Alert source not in trusted IP list")
        provided = request.headers.get("X-Arbiter-Webhook-Secret", "")
        if not hmac.compare_digest(provided, configured_secret):
            raise HTTPException(status_code=401, detail="Invalid or missing webhook secret")
    elif not trusted_ip:
        # Legacy/dev fallback: no secret configured, so require caller auth.
        caller = await get_caller(request)
        from server.auth.rbac import check_permission

        if not check_permission(caller, "trigger_attestation"):
            raise HTTPException(status_code=403, detail="permission denied")
    return await _handle_falco_alert(alert, session)
