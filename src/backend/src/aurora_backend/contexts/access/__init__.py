"""Bounded context Acesso: equipe, permissões por flag e perfis (G2)."""

from fastapi import APIRouter

from aurora_backend.contexts.access.features.audit_log.router import create_audit_log_router
from aurora_backend.contexts.access.features.manage_access.router import (
    create_manage_access_router,
)
from aurora_backend.contexts.access.features.staff_session.router import (
    create_staff_session_router,
)


def create_routers() -> tuple[APIRouter, ...]:
    return (
        create_staff_session_router(),
        create_manage_access_router(),
        create_audit_log_router(),
    )
