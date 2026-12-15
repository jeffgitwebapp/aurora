"""Auditoria em memória: sem Mongo e nos testes."""

from datetime import datetime

from aurora_backend.contexts.access.services.audit.models import AuditAction, AuditEvent


class InMemoryAuditLog:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    async def append(self, event: AuditEvent) -> None:
        self.events.append(event)

    async def list(
        self,
        *,
        limit: int,
        before: datetime | None = None,
        action: AuditAction | None = None,
        actor_id: str | None = None,
    ) -> tuple[AuditEvent, ...]:
        selected = [
            event
            for event in self.events
            if (before is None or event.at < before)
            and (action is None or event.action is action)
            and (actor_id is None or event.actor_id == actor_id)
        ]
        selected.sort(key=lambda event: event.at, reverse=True)
        return tuple(selected[:limit])
