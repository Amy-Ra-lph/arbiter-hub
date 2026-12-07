import uuid
from datetime import datetime
from typing import Annotated, TypeVar

from pydantic import BaseModel, Field, StringConstraints, model_validator

from server.models.db import AttestationVerdict, BackendType, WorkloadState, WorkloadType

ConstrainedName = Annotated[str, StringConstraints(min_length=1, max_length=255)]
ConstrainedPrincipal = Annotated[str, StringConstraints(min_length=1, max_length=512)]
ConstrainedText = Annotated[str, StringConstraints(max_length=4096)]

T = TypeVar("T")


class PaginatedResponse[T](BaseModel):
    items: list[T]
    total: int
    start_index: int = 1
    count: int = 25


class ProblemDetail(BaseModel):
    type: str = "about:blank"
    title: str
    status: int
    detail: str
    instance: str | None = None


class WorkloadCreate(BaseModel):
    ipa_principal: ConstrainedPrincipal
    display_name: ConstrainedName
    workload_type: WorkloadType
    backend_types: list[BackendType] = Field(min_length=1, max_length=10)
    stale_ttl_seconds: int = Field(default=3600, ge=60, le=604800)
    artifact_ref: Annotated[str, StringConstraints(max_length=2048)] | None = None
    artifact_digest: Annotated[str, StringConstraints(max_length=128)] | None = None
    metadata: dict = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _compat_singular(cls, data):
        if isinstance(data, dict) and "backend_type" in data and "backend_types" not in data:
            data["backend_types"] = [data.pop("backend_type")]
        return data


class WorkloadUpdate(BaseModel):
    display_name: ConstrainedName | None = None
    stale_ttl_seconds: int | None = Field(default=None, ge=60, le=604800)
    metadata: dict | None = None


class WorkloadRead(BaseModel):
    id: uuid.UUID
    ipa_principal: str
    display_name: str
    workload_type: WorkloadType
    current_state: WorkloadState
    backend_types: list[str]
    stale_ttl_seconds: int
    registered_at: datetime
    last_attested_at: datetime | None
    artifact_ref: str | None = None
    artifact_digest: str | None = None
    previous_artifact_digest: str | None = None
    metadata: dict = Field(default_factory=dict, validation_alias="metadata_")

    model_config = {"from_attributes": True}


class WorkloadList(PaginatedResponse[WorkloadRead]):
    pass


class AttestationRecordRead(BaseModel):
    id: uuid.UUID
    workload_id: uuid.UUID
    backend: BackendType
    verdict: AttestationVerdict
    evidence_hash: str | None
    policy_hash: str | None
    detail: dict
    rekor_entry_uuid: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class StateTransitionRead(BaseModel):
    id: uuid.UUID
    workload_id: uuid.UUID
    from_state: WorkloadState
    to_state: WorkloadState
    triggered_by: str
    justification: str | None
    rekor_entry_uuid: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class PolicyCreate(BaseModel):
    name: ConstrainedName
    policy_type: ConstrainedName = "simple"
    policy_content: dict
    scope: ConstrainedName | None = None
    active: bool = True


class PolicyUpdate(BaseModel):
    active: bool | None = None
    policy_content: dict | None = None
    scope: ConstrainedName | None = None


class PolicyRead(BaseModel):
    id: uuid.UUID
    name: str
    policy_type: str
    policy_content: dict
    scope: str | None
    active: bool
    created_by: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class AuditLogRead(BaseModel):
    id: uuid.UUID
    actor: str
    actor_type: str
    action: str
    target_type: str | None
    target_id: uuid.UUID | None
    detail: dict
    created_at: datetime

    model_config = {"from_attributes": True}


class KBSSecretCreate(BaseModel):
    repo: ConstrainedName
    secret_type: ConstrainedName
    tag: ConstrainedName
    value: Annotated[str, StringConstraints(min_length=1, max_length=65536)]
    required_state: WorkloadState = WorkloadState.HEALTHY
    workload_scope: ConstrainedName | None = None


class KBSSecretRead(BaseModel):
    id: uuid.UUID
    repo: str
    secret_type: str
    tag: str
    required_state: WorkloadState
    workload_scope: str | None
    created_by: str
    created_at: datetime
    rotated_at: datetime | None

    model_config = {"from_attributes": True}


class ComplianceResult(BaseModel):
    workload_id: uuid.UUID
    compliant: bool
    checks: list[dict]
    evaluated_at: datetime


class ImageRotateRequest(BaseModel):
    artifact_ref: Annotated[str, StringConstraints(min_length=1, max_length=2048)]
    artifact_digest: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    auto_attest: bool = True


class ImageRotateResult(BaseModel):
    workload_id: uuid.UUID
    previous_digest: str | None
    new_digest: str
    new_ref: str
    state: WorkloadState
    attestation_triggered: bool


class GateCheckResult(BaseModel):
    workload_id: uuid.UUID
    gate_passed: bool
    state: WorkloadState
    compliance: ComplianceResult
    attestation_current: bool
    detail: dict


class EnrollRequest(BaseModel):
    tpm_policy: dict = Field(default_factory=lambda: {"mask": "0x0"})
    runtime_policy: Annotated[str, StringConstraints(max_length=1048576)] = ""
    runtime_policy_name: ConstrainedName = ""
    ak_tpm: Annotated[str, StringConstraints(max_length=16384)] = ""
    mtls_cert: Annotated[str, StringConstraints(max_length=16384)] = ""
    auto_attest: bool = True


class EnrollResult(BaseModel):
    workload_id: uuid.UUID
    success: bool
    backend: str
    state: WorkloadState
    attestation_triggered: bool = False
    detail: dict = Field(default_factory=dict)
