"""Armazenamento em memória da gestão da base: sem Mongo e nos testes."""

from collections.abc import Iterable
from dataclasses import replace

from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    ActivePointer,
    Document,
    DocumentNotFoundError,
    DocumentState,
    KbVersion,
    SourceIdTakenError,
    StoredChunk,
    StoredFile,
    VersionExistsError,
    parse_version,
)


class InMemoryDocumentRepository:
    def __init__(self) -> None:
        self._documents: dict[str, Document] = {}
        self._chunks: dict[tuple[str, str], StoredChunk] = {}  # (escopo, id do trecho)
        self._versions: dict[str, KbVersion] = {}
        self._active: ActivePointer | None = None

    async def insert_document(self, document: Document) -> None:
        if document.id in self._documents or any(
            item.source_id == document.source_id for item in self._documents.values()
        ):
            raise SourceIdTakenError("Já existe um documento com este identificador.")
        self._documents[document.id] = document

    async def update_document(self, document: Document) -> None:
        if document.id not in self._documents:
            raise DocumentNotFoundError(document.id)
        self._documents[document.id] = document

    async def get_document(self, document_id: str) -> Document | None:
        return self._documents.get(document_id)

    async def get_document_by_source_id(self, source_id: str) -> Document | None:
        return next((d for d in self._documents.values() if d.source_id == source_id), None)

    async def list_documents(
        self, states: Iterable[DocumentState] | None = None
    ) -> tuple[Document, ...]:
        wanted = set(states) if states is not None else None
        return tuple(
            sorted(
                (d for d in self._documents.values() if wanted is None or d.state in wanted),
                key=lambda document: document.source_id,
            )
        )

    async def replace_chunks(
        self, scope: str, document_id: str, chunks: Iterable[StoredChunk]
    ) -> None:
        await self.delete_chunks(scope, document_id)
        for stored in chunks:
            self._chunks[(scope, stored.chunk.id)] = stored

    async def list_chunks(
        self, scope: str, document_id: str | None = None
    ) -> tuple[StoredChunk, ...]:
        return tuple(
            stored
            for (chunk_scope, chunk_id), stored in sorted(self._chunks.items())
            if chunk_scope == scope and (document_id is None or stored.document_id == document_id)
        )

    async def delete_chunks(self, scope: str, document_id: str | None = None) -> int:
        keys = [
            key
            for key, stored in self._chunks.items()
            if key[0] == scope and (document_id is None or stored.document_id == document_id)
        ]
        for key in keys:
            del self._chunks[key]
        return len(keys)

    async def insert_version(self, version: KbVersion) -> None:
        if version.id in self._versions:
            raise VersionExistsError(f"A versão {version.id} já existe.")
        self._versions[version.id] = version

    async def get_version(self, version_id: str) -> KbVersion | None:
        return self._versions.get(version_id)

    async def list_versions(self) -> tuple[KbVersion, ...]:
        return tuple(
            sorted(self._versions.values(), key=lambda v: parse_version(v.id), reverse=True)
        )

    async def set_version_embedding(
        self, version_id: str, *, model: str, revision: str, dimensions: int
    ) -> None:
        self._versions[version_id] = replace(
            self._versions[version_id],
            embedding_model=model,
            embedding_revision=revision,
            embedding_dimensions=dimensions,
        )

    async def delete_version(self, version_id: str) -> None:
        self._versions.pop(version_id, None)
        await self.delete_chunks(version_id)

    async def get_active(self) -> ActivePointer | None:
        return self._active

    async def set_active(self, pointer: ActivePointer) -> None:
        self._active = pointer


class InMemoryDocumentFiles:
    def __init__(self) -> None:
        self.files: dict[str, StoredFile] = {}

    async def put(self, stored: StoredFile) -> None:
        self.files[stored.id] = stored

    async def get(self, file_id: str) -> StoredFile | None:
        return self.files.get(file_id)

    async def delete(self, file_id: str) -> None:
        self.files.pop(file_id, None)
