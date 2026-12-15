"""Registros cifrados da relatora (coleção `reporter_records`, seção 5.2 do plano).

Cada registro guarda só `nonce` + `ciphertext` (AES-GCM com a chave derivada da senha),
mais metadados sem conteúdo: tipo, id, `saved_at` e, nas conversas, `message_count`.
O banco nunca vê texto em claro: conversas, diário, plano de segurança e progresso nos
módulos são todos cifrados.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class RecordKind(StrEnum):
    CONVERSATION = "conversation"
    JOURNAL = "journal"
    SAFETY_PLAN = "safety_plan"
    MODULE_PROGRESS = "module_progress"


@dataclass(frozen=True)
class ReporterRecord:
    user_id: str
    kind: RecordKind
    record_id: str
    saved_at: float
    nonce: bytes
    ciphertext: bytes
    message_count: int = 0


class ReporterRecords(Protocol):
    async def get(
        self, user_id: str, kind: RecordKind, record_id: str
    ) -> ReporterRecord | None: ...

    async def list(self, user_id: str, kind: RecordKind) -> tuple[ReporterRecord, ...]: ...

    async def count(self, user_id: str, kind: RecordKind) -> int: ...

    async def put(self, record: ReporterRecord) -> None:
        """Cria ou substitui o registro de mesma chave (usuário, tipo, id)."""
        ...

    async def delete(self, user_id: str, kind: RecordKind, record_id: str) -> bool: ...

    async def delete_all(self, user_id: str) -> None: ...


class InMemoryReporterRecords:
    def __init__(self) -> None:
        self.records: dict[tuple[str, RecordKind, str], ReporterRecord] = {}

    async def get(self, user_id: str, kind: RecordKind, record_id: str) -> ReporterRecord | None:
        return self.records.get((user_id, kind, record_id))

    async def list(self, user_id: str, kind: RecordKind) -> tuple[ReporterRecord, ...]:
        return tuple(
            record
            for (owner, record_kind, _), record in self.records.items()
            if owner == user_id and record_kind is kind
        )

    async def count(self, user_id: str, kind: RecordKind) -> int:
        return len(await self.list(user_id, kind))

    async def put(self, record: ReporterRecord) -> None:
        self.records[(record.user_id, record.kind, record.record_id)] = record

    async def delete(self, user_id: str, kind: RecordKind, record_id: str) -> bool:
        return self.records.pop((user_id, kind, record_id), None) is not None

    async def delete_all(self, user_id: str) -> None:
        for key in [key for key in self.records if key[0] == user_id]:
            del self.records[key]
