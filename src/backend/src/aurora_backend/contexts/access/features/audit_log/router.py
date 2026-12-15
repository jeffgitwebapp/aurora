"""Adaptador HTTP da feature ConsultarAuditoria: `GET /api/access/audit-log`."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from aurora_backend.contexts.access.features.dependencies import AccessServiceDep
from aurora_backend.contexts.access.features.guards import require_flag
from aurora_backend.contexts.access.services.access.models import Flag
from aurora_backend.contexts.access.services.access.service import StaffIdentity
from aurora_backend.contexts.access.services.audit import AuditAction, AuditEvent

AuditorDep = Annotated[StaffIdentity, Depends(require_flag(Flag.VIEW_AUDIT_LOG))]
MAX_PAGE = 200


class AuditEventResponse(BaseModel):
    id: str
    at: datetime
    action: AuditAction
    outcome: str
    actor_id: str | None
    actor_login: str | None
    target_type: str | None
    target_id: str | None
    details: dict[str, str | int | bool | None | list[str]]

    @classmethod
    def of(cls, event: AuditEvent) -> "AuditEventResponse":
        return cls(
            id=event.id,
            at=event.at,
            action=event.action,
            outcome=event.outcome.value,
            actor_id=event.actor_id,
            actor_login=event.actor_login,
            target_type=event.target_type,
            target_id=event.target_id,
            details={
                key: list(value) if isinstance(value, tuple) else value
                for key, value in event.details.items()
            },
        )


def create_audit_log_router() -> APIRouter:
    router = APIRouter(prefix="/api/access", tags=["acesso"])

    @router.get("/audit-log", response_model=list[AuditEventResponse])
    async def audit_log(
        _: AuditorDep,
        service: AccessServiceDep,
        limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 50,
        before: datetime | None = None,
        action: AuditAction | None = None,
        actor_id: Annotated[str | None, Query(max_length=64)] = None,
    ) -> list[AuditEventResponse]:
        events = await service.audit.log.list(
            limit=limit, before=before, action=action, actor_id=actor_id
        )
        return [AuditEventResponse.of(event) for event in events]

    return router
