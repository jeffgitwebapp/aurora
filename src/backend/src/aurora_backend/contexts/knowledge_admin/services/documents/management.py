"""Casos de uso dos documentos da base (G3/T4): enviar, listar, editar, remover,
reprocessar e baixar o original. As permissões ficam nas rotas; aqui ficam as regras.

- Enviar: confere metadados e arquivo, guarda o original, cria o documento em
  `processing` (revisão `pending`) e põe na fila.
- Editar (metadados e/ou arquivo novo): `revision + 1`, revisão volta a `pending` e o
  documento é reprocessado (os metadados entram nos trechos). O arquivo antigo fica
  guardado para auditoria.
- Remover: `removed` e fora do rascunho (trechos e vetores); as versões publicadas não
  mudam. Documento removido não pode ser editado.
- Revisar (T5): só documento em `draft` e na revisão que a pessoa viu (`revision`), para
  não aprovar conteúdo que mudou depois. `approved` ou `changes_requested` (com
  observação). Quem enviou também pode aprovar (decisão 4 da G3); a auditoria marca
  `self_review`. Editar depois volta a revisão para `pending`.
- Toda ação vai para a auditoria, só com ids, nomes de campos e estados.
"""

import hashlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass, fields, replace
from datetime import UTC, datetime

from aurora_backend.contexts.access.services.audit import AuditAction, AuditRecorder, Outcome
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    DRAFT_SCOPE,
    MAX_NOTE,
    Document,
    DocumentFormat,
    DocumentMetadata,
    DocumentNotFoundError,
    DocumentState,
    InvalidDocumentError,
    ReviewStatus,
    SourceIdTakenError,
    StoredChunk,
    StoredFile,
    validate_metadata,
    validate_source_id,
)
from aurora_backend.contexts.knowledge_admin.services.documents.port import (
    DocumentFiles,
    DocumentRepository,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.files import (
    CONTENT_TYPES,
    detect_format,
    safe_display_name,
)
from aurora_backend.contexts.knowledge_admin.services.processing.queue import ProcessingQueue
from aurora_backend.contexts.knowledge_admin.services.processing.service import (
    DocumentProcessor,
)

TARGET_TYPE = "document"
Clock = Callable[[], datetime]


class DocumentRemovedError(ValueError):
    """Documento removido não pode ser editado nem reprocessado."""


class NotFailedError(ValueError):
    """Só documento com falha pode ser reprocessado."""


class NotReviewableError(ValueError):
    """Revisão fora de hora: documento não está pronto ou mudou desde que foi aberto."""


@dataclass(frozen=True)
class Actor:
    user_id: str
    login: str


@dataclass(frozen=True)
class UploadedFile:
    file_name: str
    content: bytes


class DocumentManagement:
    def __init__(
        self,
        repository: DocumentRepository,
        files: DocumentFiles,
        processor: DocumentProcessor,
        queue: ProcessingQueue,
        audit: AuditRecorder,
        *,
        clock: Clock = lambda: datetime.now(UTC),
    ):
        self.repository = repository
        self.files = files
        self.processor = processor
        self.queue = queue
        self.audit = audit
        self._clock = clock

    async def upload(
        self, actor: Actor, source_id: str, metadata: DocumentMetadata, upload: UploadedFile
    ) -> Document:
        source_id = validate_source_id(source_id.strip())
        metadata = validate_metadata(metadata, current_year=self._clock().year)
        if await self.repository.get_document_by_source_id(source_id) is not None:
            raise SourceIdTakenError("Já existe um documento com este identificador.")
        stored = await self._store_file(upload, source_id)
        now = self._clock()
        document = Document(
            id=uuid.uuid4().hex,
            source_id=source_id,
            metadata=metadata,
            format=stored.format,
            file_id=stored.file.id,
            file_name=stored.file.file_name,
            file_size=len(upload.content),
            file_sha256=stored.sha256,
            state=DocumentState.PROCESSING,
            review_status=ReviewStatus.PENDING,
            created_by=actor.user_id,
            created_at=now,
            updated_by=actor.user_id,
            updated_at=now,
        )
        try:
            await self.repository.insert_document(document)
        except SourceIdTakenError:
            await self.files.delete(stored.file.id)
            raise
        await self._record(
            AuditAction.DOCUMENT_UPLOADED,
            actor,
            document,
            format=document.format.value,
            file_size=document.file_size,
        )
        self.queue.enqueue(document.id)
        return document

    async def list(self, *, include_removed: bool = False) -> tuple[Document, ...]:
        states = (
            None
            if include_removed
            else [state for state in DocumentState if state is not DocumentState.REMOVED]
        )
        return await self.repository.list_documents(states)

    async def get(self, document_id: str) -> Document:
        document = await self.repository.get_document(document_id)
        if document is None:
            raise DocumentNotFoundError(document_id)
        return document

    async def draft_chunks(self, document_id: str) -> tuple[StoredChunk, ...]:
        await self.get(document_id)
        return await self.repository.list_chunks(DRAFT_SCOPE, document_id)

    async def update(
        self,
        actor: Actor,
        document_id: str,
        metadata: DocumentMetadata | None = None,
        upload: UploadedFile | None = None,
    ) -> Document:
        document = await self._editable(document_id)
        changed: list[str] = []
        updated = document
        if metadata is not None:
            metadata = validate_metadata(metadata, current_year=self._clock().year)
            changed = [
                item.name
                for item in fields(DocumentMetadata)
                if getattr(metadata, item.name) != getattr(document.metadata, item.name)
            ]
            updated = replace(updated, metadata=metadata)
        if upload is not None:
            stored = await self._store_file(upload, document.source_id)
            if stored.sha256 != document.file_sha256 or stored.format is not document.format:
                changed.append("file")
                updated = replace(
                    updated,
                    format=stored.format,
                    file_id=stored.file.id,
                    file_name=stored.file.file_name,
                    file_size=len(upload.content),
                    file_sha256=stored.sha256,
                )
            else:
                await self.files.delete(stored.file.id)  # mesmo arquivo: nada muda
        if not changed:
            return document
        updated = replace(
            updated,
            state=DocumentState.PROCESSING,
            failure_reason=None,
            review_status=ReviewStatus.PENDING,
            review_note=None,
            reviewed_by=None,
            reviewed_at=None,
            revision=document.revision + 1,
            updated_by=actor.user_id,
            updated_at=self._clock(),
        )
        await self.repository.update_document(updated)
        await self._record(
            AuditAction.DOCUMENT_UPDATED,
            actor,
            updated,
            changed_fields=tuple(changed),
            previous_review_status=document.review_status.value,
            revision=updated.revision,
        )
        self.queue.enqueue(updated.id)
        return updated

    async def remove(self, actor: Actor, document_id: str) -> Document:
        document = await self.get(document_id)
        if document.state is DocumentState.REMOVED:
            return document
        removed = replace(
            document,
            state=DocumentState.REMOVED,
            revision=document.revision + 1,
            updated_by=actor.user_id,
            updated_at=self._clock(),
        )
        await self.repository.update_document(removed)
        await self.processor.discard_draft(document.id)
        await self._record(
            AuditAction.DOCUMENT_REMOVED, actor, removed, previous_state=document.state.value
        )
        return removed

    async def reprocess(self, actor: Actor, document_id: str) -> Document:
        document = await self._editable(document_id)
        if document.state is not DocumentState.FAILED:
            raise NotFailedError("Só um documento com falha pode ser processado de novo.")
        retried = replace(
            document,
            state=DocumentState.PROCESSING,
            failure_reason=None,
            revision=document.revision + 1,
            updated_by=actor.user_id,
            updated_at=self._clock(),
        )
        await self.repository.update_document(retried)
        await self._record(AuditAction.DOCUMENT_REPROCESSED, actor, retried)
        self.queue.enqueue(retried.id)
        return retried

    async def review(
        self,
        actor: Actor,
        document_id: str,
        decision: ReviewStatus,
        revision: int,
        note: str | None = None,
    ) -> Document:
        document = await self._editable(document_id)
        if decision is ReviewStatus.PENDING:
            raise InvalidDocumentError("Escolha aprovar ou pedir alterações.")
        if document.state is not DocumentState.DRAFT:
            raise NotReviewableError("Só um documento já processado, sem falha, pode ser revisado.")
        if document.revision != revision:
            raise NotReviewableError(
                "O documento mudou desde que você o abriu. Abra de novo e revise a versão atual."
            )
        note = (note or "").strip() or None
        if note is not None and len(note) > MAX_NOTE:
            raise InvalidDocumentError("A observação pode ter até 2.000 caracteres.")
        if decision is ReviewStatus.CHANGES_REQUESTED and note is None:
            raise InvalidDocumentError("Explique o que precisa mudar.")
        reviewed = replace(
            document,
            review_status=decision,
            review_note=note,
            reviewed_by=actor.user_id,
            reviewed_at=self._clock(),
        )
        await self.repository.update_document(reviewed)
        await self._record(
            AuditAction.DOCUMENT_REVIEWED,
            actor,
            reviewed,
            decision=decision.value,
            previous_review_status=document.review_status.value,
            revision=document.revision,
            self_review=actor.user_id in {document.created_by, document.updated_by},
            has_note=note is not None,
        )
        return reviewed

    async def download(self, actor: Actor, document_id: str) -> StoredFile:
        document = await self.get(document_id)
        stored = await self.files.get(document.file_id)
        if stored is None:
            raise DocumentNotFoundError(document_id)
        await self._record(AuditAction.DOCUMENT_DOWNLOADED, actor, document)
        return stored

    async def _editable(self, document_id: str) -> Document:
        document = await self.get(document_id)
        if document.state is DocumentState.REMOVED:
            raise DocumentRemovedError("Este documento foi removido e não pode ser alterado.")
        return document

    async def _store_file(self, upload: UploadedFile, source_id: str) -> "_Stored":
        file_name = safe_display_name(upload.file_name)
        file_format = detect_format(upload.content, file_name)
        sha256 = hashlib.sha256(upload.content).hexdigest()
        stored = StoredFile(
            id=uuid.uuid4().hex,
            content=upload.content,
            file_name=file_name,
            content_type=CONTENT_TYPES[file_format],
            metadata={"source_id": source_id, "sha256": sha256},
        )
        await self.files.put(stored)
        return _Stored(stored, file_format, sha256)

    async def _record(
        self, action: AuditAction, actor: Actor, document: Document, **details: object
    ) -> None:
        await self.audit.record(
            action,
            Outcome.SUCCESS,
            actor_id=actor.user_id,
            actor_login=actor.login,
            target_type=TARGET_TYPE,
            target_id=document.id,
            source_id=document.source_id,
            **details,  # type: ignore[arg-type]
        )


@dataclass(frozen=True)
class _Stored:
    file: StoredFile
    format: DocumentFormat
    sha256: str
