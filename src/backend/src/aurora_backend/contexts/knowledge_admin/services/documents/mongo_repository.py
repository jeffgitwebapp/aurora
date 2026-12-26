"""Gestão da base no Mongo: `documents`, `chunks`, `kb_versions`, `kb_state` e o GridFS
`document_files` (seção 5.2). Índices criados na subida por `ensure_indexes`."""

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from gridfs import AsyncGridFSBucket
from gridfs.errors import NoFile
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from aurora_backend.contexts.conversation.services.knowledge_base.models import KnowledgeChunk
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    ActivePointer,
    Document,
    DocumentFormat,
    DocumentMetadata,
    DocumentNotFoundError,
    DocumentState,
    DocumentType,
    KbVersion,
    ReviewStatus,
    SourceIdTakenError,
    StoredChunk,
    StoredFile,
    VersionExistsError,
    parse_version,
)

Document_ = dict[str, Any]
ACTIVE_POINTER_ID = "active"
FILES_BUCKET = "document_files"


class MongoDocumentRepository:
    def __init__(self, database: AsyncDatabase[Document_]):
        self._documents = database["documents"]
        self._chunks = database["chunks"]
        self._versions = database["kb_versions"]
        self._state = database["kb_state"]

    async def insert_document(self, document: Document) -> None:
        try:
            await self._documents.insert_one(_document_doc(document))
        except DuplicateKeyError as exc:
            raise SourceIdTakenError("Já existe um documento com este identificador.") from exc

    async def update_document(self, document: Document) -> None:
        result = await self._documents.replace_one({"_id": document.id}, _document_doc(document))
        if result.matched_count == 0:
            raise DocumentNotFoundError(document.id)

    async def get_document(self, document_id: str) -> Document | None:
        found = await self._documents.find_one({"_id": document_id})
        return _document(found) if found else None

    async def get_document_by_source_id(self, source_id: str) -> Document | None:
        found = await self._documents.find_one({"source_id": source_id})
        return _document(found) if found else None

    async def list_documents(
        self, states: Iterable[DocumentState] | None = None
    ) -> tuple[Document, ...]:
        query: Document_ = {}
        if states is not None:
            query["state"] = {"$in": [state.value for state in states]}
        cursor = self._documents.find(query).sort("source_id")
        return tuple([_document(found) async for found in cursor])

    async def replace_chunks(
        self, scope: str, document_id: str, chunks: Iterable[StoredChunk]
    ) -> None:
        await self.delete_chunks(scope, document_id)
        documents = [_chunk_doc(stored) for stored in chunks]
        if documents:
            await self._chunks.insert_many(documents, ordered=True)

    async def list_chunks(
        self, scope: str, document_id: str | None = None
    ) -> tuple[StoredChunk, ...]:
        query: Document_ = {"kb_version": scope}
        if document_id is not None:
            query["document_id"] = document_id
        cursor = self._chunks.find(query).sort("_id")
        return tuple([_chunk(found) async for found in cursor])

    async def delete_chunks(self, scope: str, document_id: str | None = None) -> int:
        query: Document_ = {"kb_version": scope}
        if document_id is not None:
            query["document_id"] = document_id
        return (await self._chunks.delete_many(query)).deleted_count

    async def insert_version(self, version: KbVersion) -> None:
        try:
            await self._versions.insert_one(_version_doc(version))
        except DuplicateKeyError as exc:
            raise VersionExistsError(f"A versão {version.id} já existe.") from exc

    async def get_version(self, version_id: str) -> KbVersion | None:
        found = await self._versions.find_one({"_id": version_id})
        return _version(found) if found else None

    async def list_versions(self) -> tuple[KbVersion, ...]:
        versions = [_version(found) async for found in self._versions.find()]
        return tuple(sorted(versions, key=lambda v: parse_version(v.id), reverse=True))

    async def set_version_embedding(
        self, version_id: str, *, model: str, revision: str, dimensions: int
    ) -> None:
        await self._versions.update_one(
            {"_id": version_id},
            {
                "$set": {
                    "embedding_model": model,
                    "embedding_revision": revision,
                    "embedding_dimensions": dimensions,
                }
            },
        )

    async def delete_version(self, version_id: str) -> None:
        await self._versions.delete_one({"_id": version_id})
        await self.delete_chunks(version_id)

    async def get_active(self) -> ActivePointer | None:
        found = await self._state.find_one({"_id": ACTIVE_POINTER_ID})
        if not found:
            return None
        return ActivePointer(found["version_id"], found.get("activated_by"), found["activated_at"])

    async def set_active(self, pointer: ActivePointer) -> None:
        # Uma escrita só num documento: quem lê vê a versão anterior ou a nova (V-10).
        await self._state.replace_one(
            {"_id": ACTIVE_POINTER_ID},
            {
                "_id": ACTIVE_POINTER_ID,
                "version_id": pointer.version_id,
                "activated_by": pointer.activated_by,
                "activated_at": pointer.activated_at,
            },
            upsert=True,
        )


class MongoDocumentFiles:
    def __init__(self, database: AsyncDatabase[Document_]):
        self._bucket = AsyncGridFSBucket(database, bucket_name=FILES_BUCKET)

    async def put(self, stored: StoredFile) -> None:
        await self._bucket.upload_from_stream_with_id(
            stored.id,
            stored.file_name,
            stored.content,
            metadata={"content_type": stored.content_type, **stored.metadata},
        )

    async def get(self, file_id: str) -> StoredFile | None:
        try:
            stream = await self._bucket.open_download_stream(file_id)
        except NoFile:
            return None
        content = await stream.read()
        metadata = dict(stream.metadata or {})
        content_type = str(metadata.pop("content_type", "application/octet-stream"))
        return StoredFile(
            id=file_id,
            content=content,
            file_name=stream.filename or "",
            content_type=content_type,
            metadata={key: str(value) for key, value in metadata.items()},
        )

    async def delete(self, file_id: str) -> None:
        try:
            await self._bucket.delete(file_id)
        except NoFile:
            return


def _document_doc(document: Document) -> Document_:
    metadata = document.metadata
    return {
        "_id": document.id,
        "source_id": document.source_id,
        "title": metadata.title,
        "type": metadata.document_type.value,
        "publisher": metadata.publisher,
        "year": metadata.year,
        "url": metadata.url,
        "document_version": metadata.document_version,
        "internal": metadata.internal,
        "format": document.format.value,
        "file_id": document.file_id,
        "file_name": document.file_name,
        "file_size": document.file_size,
        "file_sha256": document.file_sha256,
        "state": document.state.value,
        "failure_reason": document.failure_reason,
        "review_status": document.review_status.value,
        "review_note": document.review_note,
        "reviewed_by": document.reviewed_by,
        "reviewed_at": document.reviewed_at,
        "revision": document.revision,
        "created_by": document.created_by,
        "created_at": document.created_at,
        "updated_by": document.updated_by,
        "updated_at": document.updated_at,
    }


def _document(found: Document_) -> Document:
    return Document(
        id=found["_id"],
        source_id=found["source_id"],
        metadata=DocumentMetadata(
            title=found["title"],
            document_type=DocumentType(found["type"]),
            publisher=found["publisher"],
            year=int(found["year"]),
            url=found["url"],
            document_version=found["document_version"],
            internal=bool(found.get("internal", False)),
        ),
        format=DocumentFormat(found["format"]),
        file_id=found["file_id"],
        file_name=found["file_name"],
        file_size=int(found["file_size"]),
        file_sha256=found["file_sha256"],
        state=DocumentState(found["state"]),
        failure_reason=found.get("failure_reason"),
        review_status=ReviewStatus(found["review_status"]),
        review_note=found.get("review_note"),
        reviewed_by=found.get("reviewed_by"),
        reviewed_at=_datetime(found.get("reviewed_at")),
        revision=int(found.get("revision", 1)),
        created_by=found.get("created_by"),
        created_at=found["created_at"],
        updated_by=found.get("updated_by"),
        updated_at=found["updated_at"],
    )


def _chunk_doc(stored: StoredChunk) -> Document_:
    data = stored.chunk.to_dict()
    data["chunk_id"] = data.pop("id")
    return {
        "_id": f"{stored.scope}:{stored.chunk.id}",
        "kb_version": stored.scope,
        "document_id": stored.document_id,
        "content_hash": stored.content_hash,
        **data,
    }


def _chunk(found: Document_) -> StoredChunk:
    data = {
        key: value
        for key, value in found.items()
        if key not in {"_id", "kb_version", "document_id", "content_hash", "chunk_id"}
    }
    data["id"] = found["chunk_id"]
    return StoredChunk(
        scope=found["kb_version"],
        document_id=found["document_id"],
        content_hash=found["content_hash"],
        chunk=KnowledgeChunk.from_dict(data),
    )


def _version_doc(version: KbVersion) -> Document_:
    return {
        "_id": version.id,
        "parent": version.parent,
        "document_ids": list(version.document_ids),
        "chunk_count": version.chunk_count,
        "embedding_model": version.embedding_model,
        "embedding_revision": version.embedding_revision,
        "embedding_dimensions": version.embedding_dimensions,
        "vector_collection": version.vector_collection,
        "source_hash": version.source_hash,
        "published_by": version.published_by,
        "published_at": version.published_at,
        "demo": version.demo,
    }


def _version(found: Document_) -> KbVersion:
    return KbVersion(
        id=found["_id"],
        parent=found.get("parent"),
        document_ids=tuple(found["document_ids"]),
        chunk_count=int(found["chunk_count"]),
        embedding_model=found["embedding_model"],
        embedding_revision=found["embedding_revision"],
        embedding_dimensions=int(found["embedding_dimensions"]),
        vector_collection=found["vector_collection"],
        source_hash=found["source_hash"],
        published_by=found.get("published_by"),
        published_at=found["published_at"],
        demo=bool(found.get("demo", False)),
    )


def _datetime(value: object) -> datetime | None:
    return value if isinstance(value, datetime) else None
