"""Gestão da base (G3/T3): extração e vetores em segundo plano, com reaproveitamento.

Em memória com um modelo falso; com AURORA_TEST_MONGODB_URI, também com o Mongo real.
"""

import asyncio
import hashlib
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pymongo import AsyncMongoClient

from aurora_backend.contexts.conversation.services.embedding_model.port import (
    EmbeddingQuotaExhaustedError,
)
from aurora_backend.contexts.conversation.services.knowledge_base.models import KnowledgeChunk
from aurora_backend.contexts.knowledge_admin.services.documents.memory_repository import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
)
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    DRAFT_SCOPE,
    Document,
    DocumentFormat,
    DocumentMetadata,
    DocumentState,
    DocumentType,
    ReviewStatus,
    StoredFile,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.chunking import extract_chunks
from aurora_backend.contexts.knowledge_admin.services.processing.queue import ProcessingQueue
from aurora_backend.contexts.knowledge_admin.services.processing.service import (
    QUOTA_REASON,
    UNAVAILABLE_REASON,
    DocumentProcessor,
    passage_id,
    passage_texts,
)
from aurora_backend.shared.persistence.vector_index.memory import InMemoryVectorIndex
from knowledge_fakes import FakeEmbedding, extract_here

NOW = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
BASE = Path(__file__).resolve().parents[3] / "docs" / "aurora-base-rag" / "v0.03"
MONGODB_URI = os.environ.get("AURORA_TEST_MONGODB_URI", "")
METADATA = DocumentMetadata(
    title="Guia de atendimento",
    document_type=DocumentType.OFFICIAL_GUIDE,
    publisher="Ministério das Mulheres",
    year=2025,
    url="https://www.gov.br/mulheres/guia.pdf",
    document_version="Edição 2025",
)
PARAGRAPH = (
    "A violência psicológica é crime no Brasil desde 2021. Ela inclui ameaça, humilhação, "
    "manipulação, isolamento e controle. Quem passa por isso pode pedir medida protetiva. "
)


def markdown(*sections: tuple[str, str]) -> bytes:
    return "\n\n".join(f"## {title}\n\n{text}" for title, text in sections).encode()


THREE_SECTIONS = markdown(
    ("Medidas protetivas", PARAGRAPH * 2),
    ("Onde buscar ajuda", "Ligue 180, a Central de Atendimento à Mulher. " * 6),
    ("Registro de ocorrência", "A ocorrência pode ser registrada em qualquer delegacia. " * 6),
)


class Harness:
    def __init__(self, *, batch_size: int = 32, extract: Any = extract_here) -> None:
        self.repository = InMemoryDocumentRepository()
        self.files = InMemoryDocumentFiles()
        self.embedding = FakeEmbedding()
        self.index = InMemoryVectorIndex()
        self.processor = DocumentProcessor(
            self.repository,
            self.files,
            self.embedding,
            self.index,
            extract=extract,
            batch_size=batch_size,
        )

    async def upload(
        self,
        content: bytes,
        file_format: DocumentFormat = DocumentFormat.MD,
        source_id: str = "guia-atendimento",
    ) -> Document:
        document = Document(
            id=uuid.uuid4().hex,
            source_id=source_id,
            metadata=METADATA,
            format=file_format,
            file_id=uuid.uuid4().hex,
            file_name=f"guia.{file_format.value}",
            file_size=len(content),
            file_sha256=hashlib.sha256(content).hexdigest(),
            state=DocumentState.PROCESSING,
            review_status=ReviewStatus.PENDING,
            created_by="u1",
            created_at=NOW,
            updated_by="u1",
            updated_at=NOW,
        )
        await self.files.put(StoredFile(document.file_id, content, document.file_name, "x"))
        await self.repository.insert_document(document)
        return document

    async def replace_file(self, document: Document, content: bytes) -> Document:
        """Como a edição com arquivo novo (T4): novo arquivo, `processing`, revisão + 1."""
        current = await self.repository.get_document(document.id)
        assert current is not None
        updated = current.with_changes(
            file_id=uuid.uuid4().hex, state=DocumentState.PROCESSING, revision=current.revision + 1
        )
        await self.files.put(StoredFile(updated.file_id, content, updated.file_name, "x"))
        await self.repository.update_document(updated)
        return updated

    async def vector_ids(self) -> set[str]:
        if await self.index.list_collections() == ():
            return set()
        chunk_ids = [s.chunk for s in await self.repository.list_chunks(DRAFT_SCOPE)]
        candidates = tuple(
            passage_id(chunk.id, number) for chunk in chunk_ids for number in range(20)
        )
        return {record.id for record in await self.index.get("kb_draft", candidates)}


def run(body: Any) -> Any:
    return asyncio.run(body())


def test_upload_becomes_a_draft_with_chunks_and_vectors() -> None:
    harness = Harness()

    async def body() -> Any:
        document = await harness.upload(THREE_SECTIONS)
        outcome = await harness.processor.process(document.id)
        return (
            outcome,
            await harness.repository.get_document(document.id),
            await harness.repository.list_chunks(DRAFT_SCOPE, document.id),
            await harness.index.count("kb_draft"),
            await harness.index.get(
                "kb_draft", (passage_id("guia-atendimento#onde-buscar-ajuda", 0),)
            ),
        )

    outcome, document, chunks, vectors, (record,) = run(body)

    assert outcome.state is DocumentState.DRAFT and outcome.chunk_count == 3
    assert (outcome.embedded, outcome.reused) == (3, 0)
    assert document.state is DocumentState.DRAFT and document.failure_reason is None
    assert [stored.chunk.section for stored in chunks] == [
        "Medidas protetivas",
        "Onde buscar ajuda",
        "Registro de ocorrência",
    ]
    assert vectors == 3
    assert record.metadata == {
        "chunk_id": "guia-atendimento#onde-buscar-ajuda",
        "document_id": document.id,
        "doc_id": "guia-atendimento",
        "passage": 0,
        "content_hash": chunks[1].content_hash,
        "internal": False,
    }
    # O texto do vetor leva título e seção como contexto.
    assert harness.embedding.calls[0][0].startswith("Guia de atendimento. Medidas protetivas\n\n")


def test_reprocessing_reuses_unchanged_vectors_and_drops_leftovers() -> None:
    harness = Harness()
    changed = markdown(
        ("Medidas protetivas", PARAGRAPH * 2),
        ("Onde buscar ajuda", "Ligue 180 ou 190 em caso de emergência. " * 6),
    )

    async def body() -> Any:
        document = await harness.upload(THREE_SECTIONS)
        await harness.processor.process(document.id)
        same = await harness.processor.process(
            (await harness.replace_file(document, THREE_SECTIONS)).id
        )
        edited = await harness.processor.process((await harness.replace_file(document, changed)).id)
        return same, edited, await harness.index.count("kb_draft"), await harness.vector_ids()

    same, edited, count, ids = run(body)

    assert (same.embedded, same.reused) == (0, 3)  # mesmo conteúdo: nenhum vetor novo
    assert (edited.embedded, edited.reused) == (1, 1)  # só a seção que mudou
    assert count == 2  # o vetor da seção que saiu foi apagado
    assert ids == {
        "guia-atendimento#medidas-protetivas::0",
        "guia-atendimento#onde-buscar-ajuda::0",
    }


def test_vectors_are_generated_in_batches() -> None:
    harness = Harness(batch_size=2)
    content = markdown(*[(f"Seção {n}", PARAGRAPH) for n in range(5)])

    async def body() -> Any:
        document = await harness.upload(content)
        return await harness.processor.process(document.id)

    outcome = run(body)

    assert outcome.embedded == 5
    assert [len(call) for call in harness.embedding.calls] == [2, 2, 1]


def test_long_curated_chunks_get_several_passages_under_one_chunk_id() -> None:
    harness = Harness()
    content = (BASE / "legislacao" / "lei-11340-2006-maria-da-penha.md").read_bytes()

    async def body() -> Any:
        document = await harness.upload(content, source_id="lei-11340-2006")
        outcome = await harness.processor.process(document.id)
        return outcome, await harness.repository.list_chunks(DRAFT_SCOPE, document.id)

    outcome, chunks = run(body)

    passages = sum(len(passage_texts(stored.chunk)) for stored in chunks)
    assert outcome.state is DocumentState.DRAFT
    assert outcome.embedded == passages > len(chunks)
    assert all(len(text) < 1800 for call in harness.embedding.calls for text in call)


def test_curated_summary_gets_its_own_passage() -> None:
    chunk = extract_chunks(
        (BASE / "legislacao" / "lei-14188-2021-sinal-vermelho.md").read_bytes(),
        DocumentFormat.MD,
        "lei-14188-2021",
        METADATA,
    )[0]

    texts = passage_texts(chunk)

    assert chunk.plain_summary and texts[-1].endswith(chunk.plain_summary)


@pytest.mark.parametrize(
    ("content", "reason"),
    [(b"curto demais", "texto de menos"), (b"\xff\xfe binario", "UTF-8")],
)
def test_bad_files_end_as_failed_with_the_reason(content: bytes, reason: str) -> None:
    harness = Harness()

    async def body() -> Any:
        document = await harness.upload(content, DocumentFormat.TXT)
        await harness.processor.process(document.id)
        return await harness.repository.get_document(document.id)

    document = run(body)

    assert document.state is DocumentState.FAILED
    assert reason in document.failure_reason
    assert harness.embedding.calls == []


def test_missing_original_file_fails() -> None:
    harness = Harness()

    async def body() -> Any:
        document = await harness.upload(THREE_SECTIONS)
        await harness.files.delete(document.file_id)
        await harness.processor.process(document.id)
        return await harness.repository.get_document(document.id)

    assert "não foi encontrado" in run(body).failure_reason


def test_unavailable_model_fails_closed_without_storing_chunks() -> None:
    harness = Harness()
    harness.embedding.fail = True

    async def body() -> Any:
        document = await harness.upload(THREE_SECTIONS)
        await harness.processor.process(document.id)
        return (
            await harness.repository.get_document(document.id),
            await harness.repository.list_chunks(DRAFT_SCOPE),
        )

    document, chunks = run(body)

    assert document.state is DocumentState.FAILED
    assert document.failure_reason == UNAVAILABLE_REASON
    assert chunks == ()


def test_exhausted_daily_quota_is_told_to_the_team_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    harness = Harness()

    async def exhausted(_: tuple[str, ...]) -> Any:
        raise EmbeddingQuotaExhaustedError("gemini: cota diária esgotada (HTTP 429)")

    harness.embedding.embed_passages = exhausted  # type: ignore[method-assign]

    async def body() -> Any:
        document = await harness.upload(THREE_SECTIONS)
        return await harness.processor.process(document.id)

    assert run(body).failure_reason == QUOTA_REASON
    assert "guia-atendimento sem vetores: gemini: cota diária esgotada" in caplog.text


def test_result_is_discarded_if_the_document_changed_meanwhile() -> None:
    harness: Harness

    async def extract_and_edit(*args: Any) -> list[KnowledgeChunk]:
        current = (await harness.repository.list_documents())[0]
        await harness.repository.update_document(
            current.with_changes(state=DocumentState.REMOVED, revision=current.revision + 1)
        )
        return await extract_here(*args)

    harness = Harness(extract=extract_and_edit)

    async def body() -> Any:
        document = await harness.upload(THREE_SECTIONS)
        outcome = await harness.processor.process(document.id)
        return (
            outcome,
            await harness.repository.get_document(document.id),
            await harness.repository.list_chunks(DRAFT_SCOPE),
        )

    outcome, document, chunks = run(body)

    assert outcome is None
    assert document.state is DocumentState.REMOVED  # a remoção não é desfeita
    assert chunks == ()


def test_only_documents_in_processing_are_processed() -> None:
    harness = Harness()

    async def body() -> Any:
        document = await harness.upload(THREE_SECTIONS)
        await harness.processor.process(document.id)
        return await harness.processor.process(document.id), await harness.processor.process("x")

    assert run(body) == (None, None)
    assert harness.embedding.embedded == 3


def test_discard_draft_removes_chunks_and_vectors() -> None:
    harness = Harness()

    async def body() -> Any:
        kept = await harness.upload(THREE_SECTIONS, source_id="outro-guia")
        document = await harness.upload(THREE_SECTIONS)
        await harness.processor.process(kept.id)
        await harness.processor.process(document.id)
        await harness.processor.discard_draft(document.id)
        return (
            await harness.repository.list_chunks(DRAFT_SCOPE, document.id),
            await harness.repository.list_chunks(DRAFT_SCOPE, kept.id),
            await harness.index.count("kb_draft"),
        )

    removed, kept, vectors = run(body)

    assert removed == () and len(kept) == 3
    assert vectors == 3


def test_queue_resumes_pending_documents_and_survives_errors() -> None:
    harness = Harness()

    async def body() -> Any:
        first = await harness.upload(THREE_SECTIONS, source_id="guia-um")
        second = await harness.upload(THREE_SECTIONS, source_id="guia-dois")
        queue = ProcessingQueue(harness.processor)
        original = harness.processor.process
        calls: list[str] = []

        async def flaky(document_id: str) -> Any:
            calls.append(document_id)
            if document_id == "explode":
                raise RuntimeError("bug")
            return await original(document_id)

        harness.processor.process = flaky  # type: ignore[method-assign]
        queue.enqueue("explode")
        resumed = await queue.start()  # reinício: os dois em `processing` voltam à fila
        queue.enqueue(first.id)  # já na fila: não duplica
        await queue.join()
        await queue.stop()
        return (
            resumed,
            calls,
            [(await harness.repository.get_document(d.id)).state for d in (first, second)],
        )

    resumed, calls, states = run(body)

    assert resumed == 2
    assert calls[0] == "explode" and sorted(calls[1:]) == sorted(set(calls[1:]))
    assert len(calls) == 3
    assert states == [DocumentState.DRAFT, DocumentState.DRAFT]


@pytest.mark.integration
@pytest.mark.skipif(not MONGODB_URI, reason="AURORA_TEST_MONGODB_URI não definida")
def test_vectors_in_mongo_with_the_child_process_extraction() -> None:
    from aurora_backend.shared.persistence.vector_index.mongo import MongoVectorIndex

    database = f"aurora_test_{uuid.uuid4().hex[:12]}"
    collection = "kb_draft"

    async def body() -> Any:
        client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(MONGODB_URI)
        index = MongoVectorIndex(client[database])
        model = FakeEmbedding()
        repository, files = InMemoryDocumentRepository(), InMemoryDocumentFiles()
        processor = DocumentProcessor(repository, files, model, index, collection=collection)
        harness = Harness()
        harness.repository, harness.files = repository, files
        try:
            document = await harness.upload(THREE_SECTIONS)
            first = await processor.process(document.id)
            again = await processor.process(
                (await harness.replace_file(document, THREE_SECTIONS)).id
            )
            return first, again, await index.count(collection)
        finally:
            await client.drop_database(database)
            await client.close()

    first, again, stored = run(body)

    assert (first.state, first.embedded) == (DocumentState.DRAFT, 3)
    assert (again.embedded, again.reused) == (0, 3)
    assert stored == 3
