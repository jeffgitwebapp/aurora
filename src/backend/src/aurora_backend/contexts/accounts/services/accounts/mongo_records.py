"""Registros cifrados da relatora no Mongo (`reporter_records`, índice user_id + kind)."""

from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from aurora_backend.contexts.accounts.services.accounts.records import (
    RecordKind,
    ReporterRecord,
)

Document = dict[str, Any]


class MongoReporterRecords:
    def __init__(self, database: AsyncDatabase[Document]):
        self._records = database["reporter_records"]

    async def get(self, user_id: str, kind: RecordKind, record_id: str) -> ReporterRecord | None:
        document = await self._records.find_one({"_id": _key(user_id, kind, record_id)})
        return _record(document) if document else None

    async def list(self, user_id: str, kind: RecordKind) -> tuple[ReporterRecord, ...]:
        cursor = self._records.find({"user_id": user_id, "kind": kind.value})
        return tuple([_record(document) async for document in cursor])

    async def count(self, user_id: str, kind: RecordKind) -> int:
        return await self._records.count_documents({"user_id": user_id, "kind": kind.value})

    async def put(self, record: ReporterRecord) -> None:
        key = _key(record.user_id, record.kind, record.record_id)
        await self._records.replace_one(
            {"_id": key},
            {
                "_id": key,
                "user_id": record.user_id,
                "kind": record.kind.value,
                "record_id": record.record_id,
                "saved_at": record.saved_at,
                "nonce": record.nonce,
                "ciphertext": record.ciphertext,
                "message_count": record.message_count,
            },
            upsert=True,
        )

    async def delete(self, user_id: str, kind: RecordKind, record_id: str) -> bool:
        result = await self._records.delete_one({"_id": _key(user_id, kind, record_id)})
        return result.deleted_count == 1

    async def delete_all(self, user_id: str) -> None:
        await self._records.delete_many({"user_id": user_id})


def _key(user_id: str, kind: RecordKind, record_id: str) -> str:
    return f"{user_id}:{kind.value}:{record_id}"


def _record(document: Document) -> ReporterRecord:
    return ReporterRecord(
        user_id=document["user_id"],
        kind=RecordKind(document["kind"]),
        record_id=document["record_id"],
        saved_at=float(document["saved_at"]),
        nonce=bytes(document["nonce"]),
        ciphertext=bytes(document["ciphertext"]),
        message_count=int(document.get("message_count", 0)),
    )
