"""Bounded context Contas (área logada pseudonimizada)."""

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from aurora_backend.contexts.accounts.features.delete_account.router import (
    create_delete_account_router,
)
from aurora_backend.contexts.accounts.features.journal.router import create_journal_router
from aurora_backend.contexts.accounts.features.manage_session.router import (
    create_manage_session_router,
)
from aurora_backend.contexts.accounts.features.module_progress.router import (
    create_module_progress_router,
)
from aurora_backend.contexts.accounts.features.register_account.router import (
    create_register_account_router,
)
from aurora_backend.contexts.accounts.features.safety_plan.router import (
    create_safety_plan_router,
)
from aurora_backend.contexts.accounts.features.saved_conversations.router import (
    create_saved_conversations_router,
)
from aurora_backend.contexts.accounts.services.accounts.models import ReportAccessDeniedError
from aurora_backend.contexts.accounts.services.accounts.port import Accounts


def create_routers(*, account_service: Accounts) -> tuple[APIRouter, ...]:
    return (
        create_register_account_router(account_service=account_service),
        create_manage_session_router(account_service=account_service),
        create_saved_conversations_router(account_service=account_service),
        create_module_progress_router(account_service=account_service),
        create_journal_router(account_service=account_service),
        create_safety_plan_router(account_service=account_service),
        create_delete_account_router(account_service=account_service),
    )


async def report_access_denied_handler(_: Request, exc: Exception) -> JSONResponse:
    """Conta sem a flag `report` ativa → 403 em qualquer rota da relatora (GR-03)."""
    return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content={"detail": str(exc)})


EXCEPTION_HANDLERS = {ReportAccessDeniedError: report_access_denied_handler}

__all__ = ["EXCEPTION_HANDLERS", "create_routers"]
