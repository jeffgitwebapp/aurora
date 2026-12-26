"""Portas do armazenamento da gestão da base (Mongo e memória).

- `DocumentRepository`: `documents`, `chunks`, `kb_versions` e o ponteiro `kb_state`.
- `DocumentFiles`: arquivos originais (GridFS `document_files` no Mongo), guardados para
  auditoria e download por quem tem a flag (V-12).
"""

from collections.abc import Iterable
from typing import Protocol

from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    ActivePointer,
    Document,
    DocumentState,
    KbVersion,
    StoredChunk,
    StoredFile,
)


class DocumentRepository(Protocol):
    async def insert_document(self, document: Document) -> None:
        """Novo documento; `source_id` já usado → SourceIdTakenError."""
        ...

    async def update_document(self, document: Document) -> None:
        """Substitui o documento de mesmo id; inexistente → DocumentNotFoundError."""
        ...

    async def get_document(self, document_id: str) -> Document | None: ...

    async def get_document_by_source_id(self, source_id: str) -> Document | None: ...

    async def list_documents(
        self, states: Iterable[DocumentState] | None = None
    ) -> tuple[Document, ...]: ...

    async def replace_chunks(
        self, scope: str, document_id: str, chunks: Iterable[StoredChunk]
    ) -> None:
        """Troca todos os trechos do documento naquele escopo."""
        ...

    async def list_chunks(
        self, scope: str, document_id: str | None = None
    ) -> tuple[StoredChunk, ...]: ...

    async def delete_chunks(self, scope: str, document_id: str | None = None) -> int: ...

    async def insert_version(self, version: KbVersion) -> None:
        """Versão nova, imutável; id já usado → VersionExistsError."""
        ...

    async def get_version(self, version_id: str) -> KbVersion | None: ...

    async def list_versions(self) -> tuple[KbVersion, ...]:
        """Da mais recente para a mais antiga."""
        ...

    async def set_version_embedding(
        self, version_id: str, *, model: str, revision: str, dimensions: int
    ) -> None:
        """Registra o modelo que refez os vetores; o conteúdo da versão não muda."""
        ...

    async def delete_version(self, version_id: str) -> None:
        """Só para versões que não estão ativas (limpeza O-09 e falhas na publicação)."""
        ...

    async def get_active(self) -> ActivePointer | None: ...

    async def set_active(self, pointer: ActivePointer) -> None:
        """Troca a versão ativa com uma escrita só (atômica)."""
        ...


class DocumentFiles(Protocol):
    async def put(self, stored: StoredFile) -> None: ...

    async def get(self, file_id: str) -> StoredFile | None: ...

    async def delete(self, file_id: str) -> None: ...
