"""Gravação de auditoria com relógio e id; usada pelo acesso e, na G3, pelos documentos."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from aurora_backend.contexts.access.services.audit.memory import InMemoryAuditLog
from aurora_backend.contexts.access.services.audit.models import (
    AuditAction,
    AuditEvent,
    DetailValue,
    Outcome,
    validate_details,
)
from aurora_backend.contexts.access.services.audit.port import AuditLog

# O Mongo guarda datas em milissegundos; eventos seguidos nunca empatam no `at`, então a
# ordem "mais recentes primeiro" e a paginação por `before` são exatas.
_TICK = timedelta(milliseconds=1)


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class AuditRecorder:
    log: AuditLog = field(default_factory=InMemoryAuditLog)
    clock: Callable[[], datetime] = _now
    _last: datetime | None = field(default=None, init=False, repr=False)

    async def record(
        self,
        action: AuditAction,
        outcome: Outcome,
        *,
        actor_id: str | None,
        actor_login: str | None,
        target_type: str | None = None,
        target_id: str | None = None,
        **details: DetailValue,
    ) -> AuditEvent:
        at = self.clock()
        at = at.replace(microsecond=at.microsecond // 1000 * 1000)
        if self._last is not None and at <= self._last:
            at = self._last + _TICK
        self._last = at
        event = AuditEvent(
            id=uuid.uuid4().hex,
            at=at,
            action=action,
            outcome=outcome,
            actor_id=actor_id,
            actor_login=actor_login,
            target_type=target_type,
            target_id=target_id,
            details=validate_details(details),
        )
        await self.log.append(event)
        return event
