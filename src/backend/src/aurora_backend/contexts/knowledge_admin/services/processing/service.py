"""Extração e vetores de um documento, fora da requisição de envio (O-04 a O-07).

Fluxo de `process(document_id)` para um documento em `processing`:
1. lê o arquivo original e extrai os trechos num processo separado (T2);
2. gera os vetores em lotes, reaproveitando os do rascunho cujo `content_hash` não
   mudou (O-07); textos longos viram várias partes (`<id do trecho>::<n>`);
3. grava os vetores em `kb_draft` e os trechos no escopo `draft`, apaga os vetores
   que sobraram da versão anterior do documento e marca `draft`.

Arquivo ruim → `failed` com o motivo; modelo ou índice fora do ar → `failed` com
mensagem genérica (dá para reenviar). Se o documento foi editado ou removido durante o
processamento (mudou a `revision` ou o estado), o resultado é descartado.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from aurora_backend.contexts.conversation.services.embedding_model.port import (
    EmbeddingModel,
    EmbeddingModelUnavailableError,
    EmbeddingQuotaExhaustedError,
)
from aurora_backend.contexts.conversation.services.knowledge_base.models import KnowledgeChunk
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    DRAFT_SCOPE,
    Document,
    DocumentFormat,
    DocumentMetadata,
    DocumentState,
    InvalidDocumentError,
    StoredChunk,
    content_hash,
)
from aurora_backend.contexts.knowledge_admin.services.documents.port import (
    DocumentFiles,
    DocumentRepository,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.chunking import (
    vector_passages,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.runner import (
    ExtractionFailedError,
    run_extraction,
)
from aurora_backend.shared.persistence.vector_index.port import (
    VectorIndex,
    VectorIndexUnavailableError,
    VectorRecord,
)

# Filho do logger do uvicorn: aparece no log do container em nível INFO.
LOGGER = logging.getLogger("uvicorn.error.aurora.knowledge")
DRAFT_COLLECTION = "kb_draft"
BATCH_SIZE = 32
PASSAGE_SEPARATOR = "::"
UNAVAILABLE_REASON = (
    "Os vetores não puderam ser gerados agora (modelo ou índice indisponível). "
    "Tente processar de novo mais tarde."
)
QUOTA_REASON = (
    "A cota diária do serviço que gera os vetores acabou. Ela se renova todos os dias: "
    "tente processar de novo mais tarde."
)
UNEXPECTED_REASON = "O processamento falhou por um erro inesperado. Tente de novo."

Extract = Callable[[bytes, DocumentFormat, str, DocumentMetadata], Awaitable[list[KnowledgeChunk]]]


async def extract_in_child(
    content: bytes, file_format: DocumentFormat, source_id: str, metadata: DocumentMetadata
) -> list[KnowledgeChunk]:
    return await asyncio.to_thread(run_extraction, content, file_format, source_id, metadata)


def passage_texts(chunk: KnowledgeChunk) -> list[str]:
    """Texto de cada vetor: título e seção dão contexto a cada parte do texto citável."""
    heading = f"{chunk.title}. {chunk.section}".strip(". ")
    texts = [f"{heading}\n\n{part}" for part in vector_passages(chunk.citable_text)]
    if chunk.plain_summary and chunk.plain_summary != chunk.citable_text:
        texts.append(f"{heading}\n\n{chunk.plain_summary}")
    return texts


def passage_id(chunk_id: str, number: int) -> str:
    return f"{chunk_id}{PASSAGE_SEPARATOR}{number}"


def passage_metadata(
    chunk: KnowledgeChunk, document_id: str, number: int, chunk_hash: str
) -> dict[str, str | int | bool]:
    return {
        "chunk_id": chunk.id,
        "document_id": document_id,
        "doc_id": chunk.doc_id,
        "passage": number,
        "content_hash": chunk_hash,
        "internal": chunk.internal,
    }


@dataclass(frozen=True)
class ProcessingOutcome:
    state: DocumentState
    chunk_count: int = 0
    embedded: int = 0  # partes que precisaram de vetor novo
    reused: int = 0  # partes com vetor reaproveitado (O-07)
    failure_reason: str | None = None


class DocumentProcessor:
    def __init__(
        self,
        repository: DocumentRepository,
        files: DocumentFiles,
        embedding_model: EmbeddingModel,
        index: VectorIndex,
        *,
        extract: Extract = extract_in_child,
        batch_size: int = BATCH_SIZE,
        collection: str = DRAFT_COLLECTION,
    ):
        self.repository = repository
        self.files = files
        self.embedding_model = embedding_model
        self.index = index
        self._extract = extract
        self._batch_size = batch_size
        self.collection = collection

    async def process(self, document_id: str) -> ProcessingOutcome | None:
        """Processa o documento se ele estiver em `processing`; senão não faz nada."""
        document = await self.repository.get_document(document_id)
        if document is None or document.state is not DocumentState.PROCESSING:
            return None
        try:
            chunks = await self._chunks_of(document)
            embedded, reused = await self._store_vectors(document, chunks)
        except (InvalidDocumentError, ExtractionFailedError) as exc:
            return await self._fail(document, str(exc))
        except (EmbeddingModelUnavailableError, VectorIndexUnavailableError) as exc:
            LOGGER.warning("aurora.documents: %s sem vetores: %s", document.source_id, exc)
            exhausted = isinstance(exc, EmbeddingQuotaExhaustedError)
            return await self._fail(document, QUOTA_REASON if exhausted else UNAVAILABLE_REASON)
        except Exception:
            LOGGER.exception("aurora.documents: falha inesperada ao processar %s", document.id)
            return await self._fail(document, UNEXPECTED_REASON)

        if not await self._still_current(document):
            return None
        await self.repository.replace_chunks(
            DRAFT_SCOPE,
            document.id,
            [StoredChunk(DRAFT_SCOPE, document.id, content_hash(c), c) for c in chunks],
        )
        await self.repository.update_document(
            document.with_changes(state=DocumentState.DRAFT, failure_reason=None)
        )
        LOGGER.info(
            "aurora.documents: %s pronto: %d trechos, %d vetores novos, %d reaproveitados",
            document.source_id,
            len(chunks),
            embedded,
            reused,
        )
        return ProcessingOutcome(DocumentState.DRAFT, len(chunks), embedded, reused)

    async def discard_draft(self, document_id: str) -> None:
        """Tira o documento do rascunho: trechos e vetores (remoção, reprocessamento)."""
        stale = [
            passage_id(stored.chunk.id, number)
            for stored in await self.repository.list_chunks(DRAFT_SCOPE, document_id)
            for number in range(len(passage_texts(stored.chunk)))
        ]
        if stale:
            await self.index.ensure_collection(self.collection, self.embedding_model.dimensions)
            await self.index.delete(self.collection, tuple(stale))
        await self.repository.delete_chunks(DRAFT_SCOPE, document_id)

    async def _chunks_of(self, document: Document) -> list[KnowledgeChunk]:
        stored = await self.files.get(document.file_id)
        if stored is None:
            raise InvalidDocumentError("O arquivo original não foi encontrado.")
        return await self._extract(
            stored.content, document.format, document.source_id, document.metadata
        )

    async def _store_vectors(
        self, document: Document, chunks: list[KnowledgeChunk]
    ) -> tuple[int, int]:
        dimensions = self.embedding_model.dimensions
        await self.index.ensure_collection(self.collection, dimensions)
        previous = await self.repository.list_chunks(DRAFT_SCOPE, document.id)
        previous_ids = {
            passage_id(stored.chunk.id, number)
            for stored in previous
            for number in range(len(passage_texts(stored.chunk)))
        }

        wanted: list[tuple[str, str, KnowledgeChunk, int]] = []  # (id, texto, trecho, n)
        for chunk in chunks:
            for number, text in enumerate(passage_texts(chunk)):
                wanted.append((passage_id(chunk.id, number), text, chunk, number))

        # Mesmo id de parte e mesmo hash → o vetor já em `kb_draft` serve (O-07).
        wanted_hash = {record_id: content_hash(chunk) for record_id, _, chunk, _ in wanted}
        reusable = {
            record.id
            for record in await self._get_existing(tuple(wanted_hash))
            if record.metadata.get("content_hash") == wanted_hash[record.id]
        }
        missing = [item for item in wanted if item[0] not in reusable]
        for start in range(0, len(missing), self._batch_size):
            batch = missing[start : start + self._batch_size]
            vectors = await self.embedding_model.embed_passages(tuple(t for _, t, _, _ in batch))
            records = tuple(
                VectorRecord(
                    id=record_id,
                    vector=vector,
                    metadata=passage_metadata(chunk, document.id, number, wanted_hash[record_id]),
                )
                for (record_id, _, chunk, number), vector in zip(batch, vectors, strict=True)
            )
            await self.index.upsert(self.collection, records)

        leftovers = previous_ids - {item[0] for item in wanted}
        if leftovers:
            await self.index.delete(self.collection, tuple(sorted(leftovers)))
        return len(missing), len(reusable)

    async def _get_existing(self, ids: tuple[str, ...]) -> tuple[VectorRecord, ...]:
        found: list[VectorRecord] = []
        for start in range(0, len(ids), 500):
            found.extend(await self.index.get(self.collection, ids[start : start + 500]))
        return tuple(found)

    async def _still_current(self, document: Document) -> bool:
        current = await self.repository.get_document(document.id)
        return (
            current is not None
            and current.state is DocumentState.PROCESSING
            and current.revision == document.revision
        )

    async def _fail(self, document: Document, reason: str) -> ProcessingOutcome | None:
        if not await self._still_current(document):
            return None
        await self.repository.update_document(
            document.with_changes(state=DocumentState.FAILED, failure_reason=reason)
        )
        LOGGER.info("aurora.documents: %s falhou: %s", document.source_id, reason)
        return ProcessingOutcome(DocumentState.FAILED, failure_reason=reason)
