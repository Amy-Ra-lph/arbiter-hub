from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from server.api.webhooks import dispatch_webhooks
from server.auth.dependencies import require_permission
from server.auth.models import CallerIdentity
from server.auth.rbac import check_scope
from server.backends.base import BackendRegistry
from server.models.db import (
    AttestationRecord,
    AuditLog,
    Policy,
    StateTransition,
    Workload,
    WorkloadState,
    WorkloadType,
    get_session,
)
from server.models.schemas import (
    AttestationRecordRead,
    ComplianceResult,
    PaginatedResponse,
    PolicyCreate,
    PolicyRead,
    PolicyUpdate,
    StateTransitionRead,
    WorkloadCreate,
    WorkloadList,
    WorkloadRead,
    WorkloadUpdate,
)
from server.ratelimit import limiter
from server.state.machine import InvalidTransitionError, transition

log = __import__("logging").getLogger(__name__)

router = APIRouter()


class RevokeRequest(BaseModel):
    justification: str = Field(max_length=4096)


class RemediateRequest(BaseModel):
    justification: str | None = Field(default=None, max_length=4096)


@router.get("/workloads", response_model=WorkloadList)
async def list_workloads(
    state: WorkloadState | None = None,
    workload_type: WorkloadType | None = None,
    start_index: int = Query(1, ge=1, alias="startIndex"),
    count: int = Query(25, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    caller: CallerIdentity = require_permission("read_workload"),
):
    stmt = select(Workload).where(Workload.deleted_at.is_(None))
    count_stmt = select(func.count(Workload.id)).where(Workload.deleted_at.is_(None))

    if state:
        stmt = stmt.where(Workload.current_state == state)
        count_stmt = count_stmt.where(Workload.current_state == state)
    if workload_type:
        stmt = stmt.where(Workload.workload_type == workload_type)
        count_stmt = count_stmt.where(Workload.workload_type == workload_type)

    # Scope filtering: agents see only their own workloads; admins see all
    from server.auth.models import Role

    is_admin = Role.ADMIN.value in caller.roles
    if not is_admin and "*" not in caller.scopes:
        scope_principals = []
        if "@" in caller.principal:
            realm = caller.principal.split("@")[-1]
            scope_principals = [f"{s}@{realm}" for s in caller.scopes]
        else:
            scope_principals = caller.scopes
        stmt = stmt.where(Workload.ipa_principal.in_(scope_principals))
        count_stmt = count_stmt.where(Workload.ipa_principal.in_(scope_principals))

    total = (await session.execute(count_stmt)).scalar_one()
    stmt = stmt.offset(start_index - 1).limit(count)
    result = await session.execute(stmt)
    items = [WorkloadRead.model_validate(w) for w in result.scalars()]
    return WorkloadList(items=items, total=total, start_index=start_index, count=count)


@router.get("/workloads/{workload_id}", response_model=WorkloadRead)
async def get_workload(
    workload_id: UUID,
    session: AsyncSession = Depends(get_session),
    caller: CallerIdentity = require_permission("read_workload"),
):
    stmt = select(Workload).where(Workload.id == workload_id)
    result = await session.execute(stmt)
    workload = result.scalar_one_or_none()
    if not workload:
        raise HTTPException(status_code=404, detail="workload not found")

    # Scope check: agents can only see workloads in their scope
    scope_key = (
        workload.ipa_principal.split("@")[0]
        if "@" in workload.ipa_principal
        else workload.ipa_principal
    )
    if not check_scope(caller, scope_key):
        raise HTTPException(status_code=404, detail="workload not found")

    return WorkloadRead.model_validate(workload)


@router.get("/workloads/{workload_id}/attestations")
async def get_attestations(
    workload_id: UUID,
    start_index: int = Query(1, ge=1, alias="startIndex"),
    count: int = Query(25, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    caller: CallerIdentity = require_permission("read_workload"),
):
    # Verify workload exists and caller has access
    stmt = select(Workload).where(Workload.id == workload_id)
    result = await session.execute(stmt)
    workload = result.scalar_one_or_none()
    if not workload:
        raise HTTPException(status_code=404, detail="workload not found")

    # Scope check
    scope_key = (
        workload.ipa_principal.split("@")[0]
        if "@" in workload.ipa_principal
        else workload.ipa_principal
    )
    if not check_scope(caller, scope_key):
        raise HTTPException(status_code=404, detail="workload not found")

    # Get attestation records
    att_stmt = (
        select(AttestationRecord)
        .where(AttestationRecord.workload_id == workload_id)
        .order_by(AttestationRecord.created_at.desc())
        .offset(start_index - 1)
        .limit(count)
    )
    att_count = (
        await session.execute(
            select(func.count(AttestationRecord.id)).where(
                AttestationRecord.workload_id == workload_id
            )
        )
    ).scalar_one()
    att_result = await session.execute(att_stmt)
    items = [AttestationRecordRead.model_validate(a) for a in att_result.scalars()]
    return PaginatedResponse[AttestationRecordRead](
        items=items, total=att_count, start_index=start_index, count=count
    )


@router.get("/workloads/{workload_id}/compliance", response_model=ComplianceResult)
async def check_compliance(
    workload_id: UUID,
    session: AsyncSession = Depends(get_session),
    caller: CallerIdentity = require_permission("read_workload"),
):
    stmt = select(Workload).where(Workload.id == workload_id)
    result = await session.execute(stmt)
    workload = result.scalar_one_or_none()
    if not workload:
        raise HTTPException(status_code=404, detail="workload not found")

    scope_key = (
        workload.ipa_principal.split("@")[0]
        if "@" in workload.ipa_principal
        else workload.ipa_principal
    )
    if not check_scope(caller, scope_key):
        raise HTTPException(status_code=404, detail="workload not found")

    checks = []
    checks.append(
        {
            "check": "state_healthy",
            "passed": workload.current_state == WorkloadState.HEALTHY,
            "detail": f"state={workload.current_state.value}",
        }
    )
    attestation_current = False
    if workload.last_attested_at:
        age = (datetime.now(UTC) - workload.last_attested_at).total_seconds()
        attestation_current = age <= workload.stale_ttl_seconds
    checks.append(
        {
            "check": "attestation_current",
            "passed": attestation_current,
            "detail": f"last_attested={workload.last_attested_at}",
        }
    )

    compliant = all(c["passed"] for c in checks)
    return ComplianceResult(
        workload_id=workload.id,
        compliant=compliant,
        checks=checks,
        evaluated_at=datetime.now(UTC),
    )


@router.delete("/workloads/{workload_id}")
async def delete_workload(
    workload_id: UUID,
    session: AsyncSession = Depends(get_session),
    caller: CallerIdentity = require_permission("register_workload"),
):
    from server.auth.models import Role

    stmt = select(Workload).where(Workload.id == workload_id)
    result = await session.execute(stmt)
    workload = result.scalar_one_or_none()
    if not workload:
        raise HTTPException(status_code=404, detail="workload not found")

    scope_key = (
        workload.ipa_principal.split("@")[0]
        if "@" in workload.ipa_principal
        else workload.ipa_principal
    )
    if not check_scope(caller, scope_key):
        raise HTTPException(status_code=404, detail="workload not found")

    if workload.current_state == WorkloadState.REVOKED:
        if Role.ADMIN.value not in caller.roles:
            raise HTTPException(
                status_code=403,
                detail="deleting a revoked workload requires attestation-admin role",
            )

    now = datetime.now(UTC)
    workload.deleted_at = now

    audit = AuditLog(
        actor=caller.principal,
        actor_type=caller.actor_type,
        action="delete_workload",
        target_type="workload",
        target_id=workload.id,
        detail={"principal": workload.ipa_principal, "soft_delete": True},
    )
    session.add(audit)
    await session.commit()
    return {"status": "deleted", "deleted_at": now.isoformat()}


@router.get("/workloads/{workload_id}/transitions")
async def get_transitions(
    workload_id: UUID,
    start_index: int = Query(1, ge=1, alias="startIndex"),
    count: int = Query(25, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    caller: CallerIdentity = require_permission("read_workload"),
):
    stmt = select(Workload).where(Workload.id == workload_id)
    result = await session.execute(stmt)
    workload = result.scalar_one_or_none()
    if not workload:
        raise HTTPException(status_code=404, detail="workload not found")

    scope_key = (
        workload.ipa_principal.split("@")[0]
        if "@" in workload.ipa_principal
        else workload.ipa_principal
    )
    if not check_scope(caller, scope_key):
        raise HTTPException(status_code=404, detail="workload not found")

    trans_stmt = (
        select(StateTransition)
        .where(StateTransition.workload_id == workload_id)
        .order_by(StateTransition.created_at.desc())
        .offset(start_index - 1)
        .limit(count)
    )
    trans_count = (
        await session.execute(
            select(func.count(StateTransition.id)).where(StateTransition.workload_id == workload_id)
        )
    ).scalar_one()
    trans_result = await session.execute(trans_stmt)
    items = [StateTransitionRead.model_validate(t) for t in trans_result.scalars()]
    return PaginatedResponse[StateTransitionRead](
        items=items, total=trans_count, start_index=start_index, count=count
    )


@router.get("/policies")
async def list_policies(
    start_index: int = Query(1, ge=1, alias="startIndex"),
    count: int = Query(25, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    caller: CallerIdentity = require_permission("read_workload"),
):
    stmt = select(Policy).offset(start_index - 1).limit(count)
    total = (await session.execute(select(func.count(Policy.id)))).scalar_one()
    result = await session.execute(stmt)
    items = [PolicyRead.model_validate(p) for p in result.scalars()]
    return PaginatedResponse[PolicyRead](
        items=items, total=total, start_index=start_index, count=count
    )


@router.post("/workloads", response_model=WorkloadRead, status_code=201)
@limiter.limit("30/minute")
async def register_workload(
    body: WorkloadCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    caller: CallerIdentity = require_permission("register_workload"),
):
    existing = await session.execute(
        select(Workload).where(Workload.ipa_principal == body.ipa_principal)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="workload with this principal already exists")

    workload = Workload(
        ipa_principal=body.ipa_principal,
        display_name=body.display_name,
        workload_type=body.workload_type,
        backend_types=[bt.value for bt in body.backend_types],
        stale_ttl_seconds=body.stale_ttl_seconds,
        artifact_ref=body.artifact_ref,
        artifact_digest=body.artifact_digest,
        metadata_=body.metadata,
    )
    session.add(workload)
    audit = AuditLog(
        actor=caller.principal,
        actor_type=caller.actor_type,
        action="register_workload",
        target_type="workload",
        target_id=workload.id,
        detail={"principal": body.ipa_principal},
    )
    session.add(audit)
    await session.commit()
    await session.refresh(workload)
    return WorkloadRead.model_validate(workload)


@router.patch("/workloads/{workload_id}", response_model=WorkloadRead)
async def update_workload(
    workload_id: UUID,
    body: WorkloadUpdate,
    session: AsyncSession = Depends(get_session),
    caller: CallerIdentity = require_permission("register_workload"),
):
    stmt = select(Workload).where(Workload.id == workload_id)
    result = await session.execute(stmt)
    workload = result.scalar_one_or_none()
    if not workload:
        raise HTTPException(status_code=404, detail="workload not found")

    scope_key = (
        workload.ipa_principal.split("@")[0]
        if "@" in workload.ipa_principal
        else workload.ipa_principal
    )
    if not check_scope(caller, scope_key):
        raise HTTPException(status_code=404, detail="workload not found")

    if body.display_name is not None:
        workload.display_name = body.display_name
    if body.stale_ttl_seconds is not None:
        workload.stale_ttl_seconds = body.stale_ttl_seconds
    if body.metadata is not None:
        merged = {**workload.metadata_, **body.metadata}
        workload.metadata_ = merged

    audit = AuditLog(
        actor=caller.principal,
        actor_type=caller.actor_type,
        action="update_workload",
        target_type="workload",
        target_id=workload.id,
        detail={"fields": sorted(body.model_fields_set)},
    )
    session.add(audit)
    await session.commit()
    await session.refresh(workload)
    return WorkloadRead.model_validate(workload)


@router.post("/workloads/{workload_id}/revoke")
async def revoke_workload(
    workload_id: UUID,
    body: RevokeRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
    caller: CallerIdentity = require_permission("revoke_workload"),
):
    stmt = select(Workload).where(Workload.id == workload_id)
    result = await session.execute(stmt)
    workload = result.scalar_one_or_none()
    if not workload:
        raise HTTPException(status_code=404, detail="workload not found")
    pre_state = workload.current_state
    try:
        record = await transition(
            session,
            workload,
            WorkloadState.REVOKED,
            triggered_by=caller.principal,
            justification=body.justification,
        )
    except InvalidTransitionError as e:
        raise HTTPException(status_code=409, detail=str(e))

    registry: BackendRegistry | None = getattr(request.app.state, "backend_registry", None)
    if registry:
        for bt in workload.backend_types:
            try:
                backend = registry.get(bt)
                await backend.revoke(workload)
            except Exception:
                log.warning("backend %s revoke failed for %s (best-effort)", bt, workload_id)

    await session.commit()

    await dispatch_webhooks(
        session,
        "workload.revoked",
        workload.id,
        pre_state.value,
        WorkloadState.REVOKED.value,
        {"justification": body.justification, "triggered_by": caller.principal},
    )

    return {"status": "revoked", "transition_id": str(record.id)}


@router.post("/workloads/{workload_id}/remediate")
async def remediate_workload(
    workload_id: UUID,
    body: RemediateRequest,
    session: AsyncSession = Depends(get_session),
    caller: CallerIdentity = require_permission("remediate_workload"),
):
    stmt = select(Workload).where(Workload.id == workload_id)
    result = await session.execute(stmt)
    workload = result.scalar_one_or_none()
    if not workload:
        raise HTTPException(status_code=404, detail="workload not found")
    try:
        record = await transition(
            session,
            workload,
            WorkloadState.UNDER_REMEDIATION,
            triggered_by=caller.principal,
            justification=body.justification,
        )
        await session.commit()
        return {"status": "under_remediation", "transition_id": str(record.id)}
    except InvalidTransitionError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/policies", status_code=201)
async def create_policy(
    body: PolicyCreate,
    session: AsyncSession = Depends(get_session),
    caller: CallerIdentity = require_permission("create_policy"),
):
    policy = Policy(
        name=body.name,
        policy_type=body.policy_type,
        policy_content=body.policy_content,
        scope=body.scope,
        active=body.active,
        created_by=caller.principal,
    )
    session.add(policy)
    await session.commit()
    await session.refresh(policy)
    return PolicyRead.model_validate(policy)


@router.patch("/policies/{policy_id}")
async def update_policy(
    policy_id: UUID,
    body: PolicyUpdate,
    session: AsyncSession = Depends(get_session),
    caller: CallerIdentity = require_permission("update_policy"),
):
    result = await session.execute(select(Policy).where(Policy.id == policy_id))
    policy = result.scalar_one_or_none()
    if not policy:
        raise HTTPException(status_code=404, detail="Policy not found")
    if body.active is not None:
        policy.active = body.active
    if body.policy_content is not None:
        policy.policy_content = body.policy_content
    if body.scope is not None:
        policy.scope = body.scope
    policy.updated_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(policy)
    return PolicyRead.model_validate(policy)
