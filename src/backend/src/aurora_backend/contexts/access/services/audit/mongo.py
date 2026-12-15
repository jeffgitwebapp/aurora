"""Auditoria no Mongo: coleção `audit_log`, só inserção (sem update nem delete aqui)."""

from datetime import datetime
from typing import Any

from pymongo import DESCENDING
from pymongo.asynchronous.database import AsyncDatabase

from aurora_backend.contexts.access.services.audit.models import (
    AuditAction,
    AuditEvent,
    Outcome,
)

Document = dict[str, Any]


class MongoAuditLog:
    def __init__(self, database: AsyncDatabase[Document]):
        self._events = database["audit_log"]

    async def append(self, event: AuditEvent) -> None:
        await self._events.insert_one(
            {
                "_id": event.id,
                "at": event.at,
                "action": event.action.value,
                "outcome": event.outcome.value,
                "actor_id": event.actor_id,
                "actor_login": event.actor_login,
                "target_type": event.target_type,
                "target_id": event.target_id,
                "details": {
                    key: list(value) if isinstance(value, tuple) else value
                    for key, value in event.details.items()
                },
            }
        )

    async def list(
        self,
        *,
        limit: int,
        before: datetime | None = None,
        action: AuditAction | None = None,
        actor_id: str | None = None,
    ) -> tuple[AuditEvent, ...]:
        query: Document = {}
        if before is not None:
            query["at"] = {"$lt": before}
        if action is not None:
            query["action"] = action.value
        if actor_id is not None:
            query["actor_id"] = actor_id
        cursor = self._events.find(query).sort("at", DESCENDING).limit(limit)
        return tuple([_event(document) async for document in cursor])


def _event(document: Document) -> AuditEvent:
    return AuditEvent(
        id=document["_id"],
        at=document["at"],
        action=AuditAction(document["action"]),
        outcome=Outcome(document["outcome"]),
        actor_id=document.get("actor_id"),
        actor_login=document.get("actor_login"),
        target_type=document.get("target_type"),
        target_id=document.get("target_id"),
        details={
            key: tuple(value) if isinstance(value, list) else value
            for key, value in (document.get("details") or {}).items()
        },
    )
