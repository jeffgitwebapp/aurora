"""Porta do registro de auditoria (coleção `audit_log`, índice por `at`)."""

from datetime import datetime
from typing import Protocol

from aurora_backend.contexts.access.services.audit.models import AuditAction, AuditEvent


class AuditLog(Protocol):
    async def append(self, event: AuditEvent) -> None: ...

    async def list(
        self,
        *,
        limit: int,
        before: datetime | None = None,
        action: AuditAction | None = None,
        actor_id: str | None = None,
    ) -> tuple[AuditEvent, ...]:
        """Mais recentes primeiro; `before` pagina pelo `at`."""
        ...
