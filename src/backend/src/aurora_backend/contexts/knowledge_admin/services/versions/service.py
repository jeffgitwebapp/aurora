"""Publicação e troca da versão ativa da base (G3/T6, seção 5.5 e V-10).

Publicar (GD-04): todos os documentos do rascunho (fora os removidos) precisam estar
processados e aprovados; senão, nada muda e a resposta lista o que falta.

1. id novo depois da maior versão existente (`v0.03` → `v0.04`), nunca reaproveitado;
2. coleção nova de vetores (`kb_v0_04`) com os vetores **copiados** do rascunho (nada é
   vetorizado de novo, O-07); a contagem é conferida;
3. trechos copiados para o escopo da versão, com status `aprovado`;
4. registro imutável em `kb_versions` e, por último, a troca do ponteiro `kb_state`
   (uma escrita só): quem lê vê a versão anterior ou a nova, nunca uma mistura.

Se algo falha antes da troca, a coleção e os trechos novos são apagados e a versão
ativa continua a mesma. Se um documento muda durante a cópia, a publicação é desfeita.
Depois da troca, ficam a ativa e as 3 versões mais recentes; as demais são apagadas
(O-09). Ativar uma versão anterior só troca o ponteiro, se o modelo de vetores bate.

`publish_demo` (importação inicial, T7) publica sem exigir aprovação: a versão fica
marcada `demo` e os trechos mantêm o status `pendente` (GD-04).
"""

import asyncio
import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from aurora_backend.contexts.access.services.audit import AuditAction, AuditRecorder, Outcome
from aurora_backend.contexts.conversation.services.embedding_model.port import EmbeddingModel
from aurora_backend.contexts.conversation.services.knowledge_base.models import (
    ReviewStatus as ChunkStatus,
)
from aurora_backend.contexts.knowledge_admin.services.documents.management import Actor
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    DRAFT_SCOPE,
    ActivePointer,
    Document,
    DocumentState,
    KbVersion,
    ReviewStatus,
    StoredChunk,
    VersionNotFoundError,
    next_version,
    parse_version,
    vector_collection_for,
)
from aurora_backend.contexts.knowledge_admin.services.documents.port import DocumentRepository
from aurora_backend.contexts.knowledge_admin.services.processing.service import (
    DRAFT_COLLECTION,
    passage_id,
    passage_texts,
)
from aurora_backend.shared.persistence.vector_index.port import VectorIndex

# Filho do logger do uvicorn: aparece no log do container em nível INFO.
LOGGER = logging.getLogger("uvicorn.error.aurora.knowledge")
KEEP_PREVIOUS = 3
COPY_BATCH = 500
TARGET_TYPE = "kb_version"
Clock = Callable[[], datetime]

BLOCKER_REASONS = {
    "processing": "Ainda em processamento.",
    "failed": "Falhou no processamento; corrija ou remova.",
    ReviewStatus.PENDING: "Aguardando revisão.",
    ReviewStatus.CHANGES_REQUESTED: "A revisão pediu alterações.",
}


_NOT_READY_REASONS = {BLOCKER_REASONS["processing"], BLOCKER_REASONS["failed"]}


@dataclass(frozen=True)
class Blocker:
    document_id: str
    source_id: str
    title: str
    reason: str


class PublishBlockedError(ValueError):
    """Há documentos que impedem a publicação (lista em `blockers`)."""

    def __init__(self, message: str, blockers: tuple[Blocker, ...] = ()):
        super().__init__(message)
        self.blockers = blockers


class PublishConflictError(ValueError):
    """O rascunho mudou durante a publicação, ou já há uma publicação em andamento."""


class IncompatibleVersionError(ValueError):
    """Versão feita com outro modelo de vetores, ou sem a coleção no índice."""


@dataclass(frozen=True)
class DraftStatus:
    document_count: int
    blockers: tuple[Blocker, ...]

    @property
    def ready(self) -> bool:
        return self.document_count > 0 and not self.blockers


@dataclass(frozen=True)
class VersionList:
    active: ActivePointer | None
    versions: tuple[KbVersion, ...]
    draft: DraftStatus


class VersionPublisher:
    def __init__(
        self,
        repository: DocumentRepository,
        index: VectorIndex,
        embedding_model: EmbeddingModel,
        audit: AuditRecorder,
        *,
        draft_collection: str = DRAFT_COLLECTION,
        keep_previous: int = KEEP_PREVIOUS,
        clock: Clock = lambda: datetime.now(UTC),
    ):
        self.repository = repository
        self.index = index
        self.embedding_model = embedding_model
        self.audit = audit
        self._draft_collection = draft_collection
        self._keep_previous = keep_previous
        self._clock = clock
        self._lock = asyncio.Lock()

    async def overview(self) -> VersionList:
        return VersionList(
            await self.repository.get_active(),
            await self.repository.list_versions(),
            await self.draft_status(),
        )

    async def draft_status(self) -> DraftStatus:
        documents = await self._draft_documents()
        return DraftStatus(len(documents), tuple(_blockers(documents)))

    async def publish(self, actor: Actor) -> KbVersion:
        if self._lock.locked():
            raise PublishConflictError("Já há uma publicação em andamento.")
        async with self._lock:
            return await self._publish(actor)

    async def publish_demo(self, version_id: str) -> KbVersion:
        """Versão de demonstração com o rascunho como está (importação inicial, T7)."""
        async with self._lock:
            return await self._publish(None, version_id=version_id, demo=True)

    async def activate(self, actor: Actor, version_id: str) -> ActivePointer:
        version = await self.repository.get_version(version_id)
        if version is None:
            raise VersionNotFoundError(version_id)
        if (version.embedding_model, version.embedding_dimensions) != (
            self.embedding_model.model,
            self.embedding_model.dimensions,
        ):
            raise IncompatibleVersionError(
                "Esta versão foi feita com outro modelo de vetores e não pode ser ativada."
            )
        if version.vector_collection not in await self.index.list_collections():
            raise IncompatibleVersionError(
                "Os vetores desta versão não estão no índice. Reconstrua o índice antes."
            )
        previous = await self.repository.get_active()
        pointer = ActivePointer(version.id, actor.user_id, self._clock())
        await self.repository.set_active(pointer)
        await self._record(
            AuditAction.VERSION_ACTIVATED,
            actor,
            version.id,
            previous_version=previous.version_id if previous else None,
        )
        return pointer

    async def _publish(
        self, actor: Actor | None, *, version_id: str | None = None, demo: bool = False
    ) -> KbVersion:
        documents = await self._draft_documents()
        if not documents:
            raise PublishBlockedError("Não há documentos no rascunho para publicar.")
        blockers = tuple(
            b for b in _blockers(documents) if not demo or b.reason in _NOT_READY_REASONS
        )
        if blockers:
            raise PublishBlockedError(
                "A publicação precisa de todos os documentos processados e aprovados.",
                blockers,
            )
        versions = await self.repository.list_versions()
        version_id = version_id or next_version(versions[0].id if versions else None)
        collection = vector_collection_for(version_id)
        previous = await self.repository.get_active()
        try:
            chunks = await self._copy(documents, version_id, collection, approve=not demo)
            if await self._changed(documents, require_approval=not demo):
                raise PublishConflictError(
                    "Um documento mudou durante a publicação. Confira e publique de novo."
                )
            version = KbVersion(
                id=version_id,
                parent=previous.version_id if previous else None,
                document_ids=tuple(document.id for document in documents),
                chunk_count=len(chunks),
                embedding_model=self.embedding_model.model,
                embedding_revision=self.embedding_model.revision,
                embedding_dimensions=self.embedding_model.dimensions,
                vector_collection=collection,
                source_hash=_source_hash(chunks),
                published_by=actor.user_id if actor else None,
                published_at=self._clock(),
                demo=demo,
            )
            await self.repository.insert_version(version)
        except BaseException:
            await self._discard(version_id, collection)
            raise
        await self.repository.set_active(
            ActivePointer(version_id, actor.user_id if actor else None, self._clock())
        )
        await self._record(
            AuditAction.VERSION_PUBLISHED,
            actor,
            version_id,
            previous_version=version.parent,
            document_count=len(documents),
            chunk_count=len(chunks),
            demo=demo,
        )
        LOGGER.info(
            "aurora.versions: %s publicada e ativa (%d documentos, %d trechos)",
            version_id,
            len(documents),
            len(chunks),
        )
        await self._apply_retention(actor, version_id)
        return version

    async def _copy(
        self, documents: list[Document], version_id: str, collection: str, *, approve: bool
    ) -> list[StoredChunk]:
        await self.index.ensure_collection(collection, self.embedding_model.dimensions)
        copied: list[StoredChunk] = []
        for document in documents:
            drafts = await self.repository.list_chunks(DRAFT_SCOPE, document.id)
            if not drafts:
                raise PublishConflictError(
                    f"O documento {document.source_id} está sem trechos. Processe de novo."
                )
            published = [
                StoredChunk(
                    version_id,
                    document.id,
                    stored.content_hash,
                    replace(stored.chunk, status=ChunkStatus.APPROVED) if approve else stored.chunk,
                )
                for stored in drafts
            ]
            await self._copy_vectors(drafts, collection)
            await self.repository.replace_chunks(version_id, document.id, published)
            copied.extend(published)
        return copied

    async def _copy_vectors(self, drafts: tuple[StoredChunk, ...], collection: str) -> None:
        ids = tuple(
            passage_id(stored.chunk.id, number)
            for stored in drafts
            for number in range(len(passage_texts(stored.chunk)))
        )
        for start in range(0, len(ids), COPY_BATCH):
            batch = ids[start : start + COPY_BATCH]
            records = await self.index.get(self._draft_collection, batch)
            if len(records) != len(batch):
                raise PublishConflictError(
                    "Faltam vetores no rascunho. Processe de novo os documentos e publique."
                )
            await self.index.upsert(collection, records)

    async def _changed(self, documents: list[Document], *, require_approval: bool) -> bool:
        current = {document.id: document for document in await self._draft_documents()}
        return set(current) != {document.id for document in documents} or any(
            current[document.id].revision != document.revision
            or (
                require_approval and current[document.id].review_status is not ReviewStatus.APPROVED
            )
            for document in documents
        )

    async def _discard(self, version_id: str, collection: str) -> None:
        try:
            await self.repository.delete_version(version_id)
            if collection in await self.index.list_collections():
                await self.index.delete_collection(collection)
        except Exception:  # a limpeza não esconde o erro original
            LOGGER.exception("aurora.versions: falha ao desfazer a publicação de %s", version_id)

    async def _apply_retention(self, actor: Actor | None, active_id: str) -> None:
        others = [v for v in await self.repository.list_versions() if v.id != active_id]
        others.sort(key=lambda version: parse_version(version.id), reverse=True)
        collections = set(await self.index.list_collections())
        for version in others[self._keep_previous :]:
            await self.repository.delete_version(version.id)
            if version.vector_collection in collections:
                await self.index.delete_collection(version.vector_collection)
            await self._record(AuditAction.VERSION_DELETED, actor, version.id, reason="retention")

    async def _draft_documents(self) -> list[Document]:
        states = [state for state in DocumentState if state is not DocumentState.REMOVED]
        return list(await self.repository.list_documents(states))

    async def _record(
        self, action: AuditAction, actor: Actor | None, version_id: str, **details: object
    ) -> None:
        await self.audit.record(
            action,
            Outcome.SUCCESS,
            actor_id=actor.user_id if actor else None,
            actor_login=actor.login if actor else None,
            target_type=TARGET_TYPE,
            target_id=version_id,
            **details,  # type: ignore[arg-type]
        )


def _blockers(documents: list[Document]) -> list[Blocker]:
    blockers = []
    for document in documents:
        if document.state is DocumentState.PROCESSING:
            reason = BLOCKER_REASONS["processing"]
        elif document.state is DocumentState.FAILED:
            reason = BLOCKER_REASONS["failed"]
        elif document.review_status is not ReviewStatus.APPROVED:
            reason = BLOCKER_REASONS[document.review_status]
        else:
            continue
        blockers.append(Blocker(document.id, document.source_id, document.metadata.title, reason))
    return blockers


def _source_hash(chunks: list[StoredChunk]) -> str:
    payload = "\n".join(
        f"{stored.chunk.id}:{stored.content_hash}"
        for stored in sorted(chunks, key=lambda s: s.chunk.id)
    )
    return hashlib.sha256(payload.encode()).hexdigest()
