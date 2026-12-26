"""Fonte da base do chat (G4/T1): snapshot fixo ou versão ativa publicada no Mongo.

Os cenários com a versão publicada rodam em memória e, com AURORA_TEST_MONGODB_URI,
no Mongo real (fixture `scenario` do contrato de armazenamento).
"""

# ruff: noqa: F811
import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from aurora_backend.contexts.conversation.services.answer_guardrail.service import (
    AnswerGuardrailService,
)
from aurora_backend.contexts.conversation.services.grounded_answer.service import (
    GroundedAnswerService,
)
from aurora_backend.contexts.conversation.services.knowledge.models import KnowledgeStatus
from aurora_backend.contexts.conversation.services.knowledge.port import (
    KnowledgeUnavailableError,
)
from aurora_backend.contexts.conversation.services.knowledge_base.models import KnowledgeChunk
from aurora_backend.contexts.conversation.services.knowledge_base.repository import (
    KnowledgeBaseRepository,
)
from aurora_backend.contexts.conversation.services.knowledge_base.service import (
    KnowledgeBaseService,
)
from aurora_backend.contexts.conversation.services.knowledge_base.source import (
    NoPublishedBaseError,
    SnapshotSource,
)
from aurora_backend.contexts.conversation.services.language_model.port import (
    LanguageModelResult,
)
from aurora_backend.contexts.knowledge_admin.services.documents.memory_repository import (
    InMemoryDocumentRepository,
)
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    ActivePointer,
    KbVersion,
    StoredChunk,
    content_hash,
    vector_collection_for,
)
from aurora_backend.contexts.knowledge_admin.services.versions.published_source import (
    NO_ACTIVE_VERSION,
    UNREADABLE_VERSION,
    PublishedVersionSource,
)
from test_documents_repository import scenario  # noqa: F401

SNAPSHOT = KnowledgeBaseRepository.from_file()
NOW = datetime(2026, 12, 15, tzinfo=UTC)
QUESTION = "Ele mexe no meu celular toda noite. Isso é violência?"
NEW_CHUNK_ID = "guia-teste-g4#senha-do-celular"


def snapshot_chunks(prefix: str) -> tuple[KnowledgeChunk, ...]:
    return tuple(chunk for chunk in SNAPSHOT.snapshot.chunks if chunk.id.startswith(prefix))


def new_chunk() -> KnowledgeChunk:
    base = snapshot_chunks("mmulheres-unfpa-2026-cartilha-lmp#")[0]
    return replace(
        base,
        id=NEW_CHUNK_ID,
        doc_id="guia-teste-g4",
        title="Guia de teste da G4",
        section="Pedir a senha do celular",
        citable_text=(
            "Exigir a senha do celular da companheira e ler suas conversas todos os dias "
            "é uma forma de controle citada como sinal de alerta."
        ),
        plain_summary="Pedir a senha do celular e ler as conversas é sinal de controle.",
        scope_notes=("Nota de teste da G4.",),
    )


async def publish(repository: Any, version_id: str, chunks: tuple[KnowledgeChunk, ...]) -> None:
    await repository.insert_version(
        KbVersion(
            id=version_id,
            parent=None,
            document_ids=("d1",),
            chunk_count=len(chunks),
            embedding_model="gemini-embedding-2",
            embedding_revision="614241f6",
            embedding_dimensions=384,
            vector_collection=vector_collection_for(version_id),
            source_hash=f"hash-{version_id}",
            published_by=None,
            published_at=NOW,
        )
    )
    await repository.replace_chunks(
        version_id,
        "d1",
        [StoredChunk(version_id, "d1", content_hash(chunk), chunk) for chunk in chunks],
    )


async def activate(repository: Any, version_id: str) -> None:
    await repository.set_active(ActivePointer(version_id, None, NOW))


V1 = snapshot_chunks("mmulheres-unfpa-2026-cartilha-lmp#")
V2 = (*V1, new_chunk())


def test_snapshot_source_is_the_previous_behaviour() -> None:
    assert asyncio.run(SnapshotSource(SNAPSHOT).current()) is SNAPSHOT
    service = KnowledgeBaseService(SNAPSHOT)
    assert service.kb_version == SNAPSHOT.kb_version
    result = asyncio.run(service.retrieve(QUESTION))
    assert result.status is KnowledgeStatus.FOUND
    passage = result.passages[0]
    chunk = SNAPSHOT.get(passage.source.id)
    assert chunk is not None
    assert passage.kb_version == SNAPSHOT.kb_version
    assert (passage.summary, passage.notes) == (chunk.plain_summary, chunk.scope_notes)


def test_without_a_published_version_the_chat_has_no_source(scenario: Any) -> None:
    async def body(storage: Any) -> None:
        repository, _ = storage
        source = PublishedVersionSource(repository)
        with pytest.raises(NoPublishedBaseError, match=NO_ACTIVE_VERSION):
            await source.current()
        await publish(repository, "v0.01", V1)
        with pytest.raises(NoPublishedBaseError, match=NO_ACTIVE_VERSION):
            await source.current()
        result = await KnowledgeBaseService(source).retrieve(QUESTION)
        assert result.status is KnowledgeStatus.NO_SOURCE and not result.passages

    scenario(body)


def test_the_active_version_is_loaded_once_and_follows_the_pointer(scenario: Any) -> None:
    async def body(storage: Any) -> None:
        repository, _ = storage
        await publish(repository, "v0.01", V1)
        await publish(repository, "v0.02", V2)
        await activate(repository, "v0.01")
        source = PublishedVersionSource(repository)

        first = await source.current()
        assert first.kb_version == "v0.01"
        assert first.snapshot.source_hash == "hash-v0.01"
        assert {c.id for c in first.snapshot.chunks} == {c.id for c in V1}
        assert await source.current() is first  # mesma versão: sem recarregar

        await activate(repository, "v0.02")
        second = await source.current()
        assert second.kb_version == "v0.02"
        assert second.get(NEW_CHUNK_ID) == new_chunk()

        await activate(repository, "v0.01")
        assert (await source.current()).kb_version == "v0.01"

    scenario(body)


def test_retrieval_and_answer_use_the_version_that_was_active(scenario: Any) -> None:
    async def body(storage: Any) -> None:
        repository, _ = storage
        await publish(repository, "v0.01", V1)
        await publish(repository, "v0.02", V2)
        await activate(repository, "v0.01")
        service = KnowledgeBaseService(PublishedVersionSource(repository), score_threshold=0)
        assert service.kb_version is None

        before = await service.retrieve("senha do celular conversas controle")
        assert before.status is KnowledgeStatus.FOUND
        assert NEW_CHUNK_ID not in {p.source.id for p in before.passages}
        assert {p.kb_version for p in before.passages} == {"v0.01"}
        index = service._base

        await service.retrieve("medida protetiva")
        assert service._base is index  # índice refeito só quando a versão muda

        await activate(repository, "v0.02")
        after = await service.retrieve("senha do celular conversas controle")
        assert after.passages[0].source.id == NEW_CHUNK_ID
        assert after.passages[0].kb_version == "v0.02"
        assert service.kb_version == "v0.02"

        # A redação usa resumo, avisos e versão dos trechos, não a base ativa agora.
        await activate(repository, "v0.01")
        model = RecordingModel(after.passages[0].source.id)
        trace = RecordingTrace()
        answer = GroundedAnswerService(model, AnswerGuardrailService(), trace=trace)
        await answer.generate_reply("senha do celular", after.passages[:1])
        assert "Nota de teste da G4." in model.prompt
        assert "sinal de controle" in model.prompt
        assert trace.events[-1]["kb_version"] == "v0.02"

    scenario(body)


def test_an_incomplete_or_unreadable_version_fails_closed() -> None:
    async def go() -> None:
        repository = InMemoryDocumentRepository()
        await publish(repository, "v0.01", V1)
        await repository.delete_chunks("v0.01", "d1")
        await activate(repository, "v0.01")
        with pytest.raises(KnowledgeUnavailableError, match=UNREADABLE_VERSION):
            await PublishedVersionSource(repository).current()

        class BrokenRepository(InMemoryDocumentRepository):
            async def get_active(self) -> ActivePointer | None:
                raise ConnectionError("mongo fora do ar")

        with pytest.raises(KnowledgeUnavailableError, match=UNREADABLE_VERSION):
            await PublishedVersionSource(BrokenRepository()).current()

    asyncio.run(go())


class RecordingModel:
    provider = "fake"
    model = "fake-model"

    def __init__(self, source_id: str):
        self._source_id = source_id
        self.prompt = ""

    async def generate_json(self, **kwargs: Any) -> LanguageModelResult:
        self.prompt = kwargs["prompt"]
        data = {
            "segments": [
                {"text": "Isso aparece como sinal de controle.", "source_ids": [self._source_id]}
            ]
        }
        return LanguageModelResult(data=data, provider=self.provider, model=self.model)


class RecordingTrace:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def record(self, event: str, **fields: Any) -> None:
        self.events.append({"event": event, **fields})
