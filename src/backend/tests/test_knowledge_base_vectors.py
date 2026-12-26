"""Busca por vetores na versão ativa, com o BM25 de reserva."""

import asyncio
from dataclasses import replace
from typing import Any

import pytest

from aurora_backend.contexts.conversation.services.embedding_model.port import (
    EmbeddingModelUnavailableError,
    Vector,
)
from aurora_backend.contexts.conversation.services.knowledge.models import KnowledgeStatus
from aurora_backend.contexts.conversation.services.knowledge_base.agentic_selector import (
    SelectionDecision,
)
from aurora_backend.contexts.conversation.services.knowledge_base.models import (
    KnowledgeChunk,
    ReviewStatus,
)
from aurora_backend.contexts.conversation.services.knowledge_base.service import (
    KnowledgeBaseService,
)
from aurora_backend.contexts.conversation.services.knowledge_base.vector_search import (
    VectorChunkSearch,
)
from aurora_backend.contexts.knowledge_admin.services.documents.memory_repository import (
    InMemoryDocumentRepository,
)
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    vector_collection_for,
)
from aurora_backend.contexts.knowledge_admin.services.versions.published_source import (
    PublishedVersionSource,
)
from aurora_backend.shared.persistence.vector_index.memory import InMemoryVectorIndex
from aurora_backend.shared.persistence.vector_index.port import VectorRecord
from test_knowledge_source import SNAPSHOT, V1, activate, new_chunk, publish

# Sem nenhuma palavra em comum com a base: o BM25 não acha nada, só os vetores.
ONLY_VECTORS = "zzqx wwyk"
NEW = new_chunk()
TARGET: Vector = (1.0, 0.0, 0.0)
ELSEWHERE: Vector = (0.0, 1.0, 0.0)


class QueryModel:
    """Modelo falso: a mensagem `ONLY_VECTORS` aponta para o trecho novo."""

    model = "gemini-embedding-2"
    revision = "r1"
    dimensions = 3

    def __init__(self) -> None:
        self.fail = False
        self.queries: list[str] = []

    async def embed_query(self, text: str) -> Vector:
        if self.fail:
            raise EmbeddingModelUnavailableError("fora do ar")
        self.queries.append(text)
        return TARGET if ONLY_VECTORS in text else ELSEWHERE

    async def embed_passages(self, texts: tuple[str, ...]) -> tuple[Vector, ...]:
        raise AssertionError("o chat só vetoriza a mensagem")


def record(chunk: KnowledgeChunk, number: int, vector: Vector) -> VectorRecord:
    return VectorRecord(
        f"{chunk.id}::{number}",
        vector,
        {"chunk_id": chunk.id, "passage": number, "internal": chunk.internal},
    )


async def published(
    chunks: tuple[KnowledgeChunk, ...], vectors: list[VectorRecord]
) -> tuple[InMemoryDocumentRepository, InMemoryVectorIndex]:
    repository = InMemoryDocumentRepository()
    await publish(repository, "v0.02", chunks)
    await activate(repository, "v0.02")
    index = InMemoryVectorIndex()
    await index.ensure_collection(vector_collection_for("v0.02"), 3)
    await index.upsert(vector_collection_for("v0.02"), tuple(vectors))
    return repository, index


def base_vectors() -> list[VectorRecord]:
    return [
        record(NEW, 0, TARGET),
        record(NEW, 1, TARGET),  # duas partes do mesmo trecho contam uma vez
        *(record(chunk, 0, ELSEWHERE) for chunk in V1),
    ]


def service(repository: Any, index: Any, model: Any = None, **options: Any) -> KnowledgeBaseService:
    return KnowledgeBaseService(
        PublishedVersionSource(repository),
        vector_search=VectorChunkSearch(model or QueryModel(), index),
        **options,
    )


def test_a_chunk_found_only_by_vectors_becomes_a_source() -> None:
    async def go() -> None:
        repository, index = await published((*V1, NEW), base_vectors())
        search = service(repository, index)
        result = await search.retrieve(ONLY_VECTORS)
        assert result.status is KnowledgeStatus.FOUND
        assert [p.source.id for p in result.passages] == [NEW.id]
        assert result.passages[0].kb_version == "v0.02"

        candidates = await search.candidates(ONLY_VECTORS)
        assert [c.chunk.id for c in candidates].count(NEW.id) == 1
        assert candidates[0].similarity == pytest.approx(1.0) and candidates[0].bm25 is None

        strict = service(repository, index, min_similarity=1.01)
        assert (await strict.retrieve(ONLY_VECTORS)).status is KnowledgeStatus.NO_SOURCE
        bm25_only = KnowledgeBaseService(PublishedVersionSource(repository))
        assert (await bm25_only.retrieve(ONLY_VECTORS)).status is KnowledgeStatus.NO_SOURCE

    asyncio.run(go())


def test_internal_and_not_allowed_chunks_never_come_from_vectors() -> None:
    async def go() -> None:
        internal = replace(NEW, id="guia-teste-g4#interno", internal=True)
        pending = replace(NEW, status=ReviewStatus.PENDING)
        repository, index = await published(
            (*V1, internal, pending),
            [record(internal, 0, TARGET), record(pending, 0, TARGET), *base_vectors()[2:]],
        )
        ids = {c.chunk.id for c in await service(repository, index).candidates(ONLY_VECTORS)}
        assert internal.id not in ids and pending.id in ids
        approved_only = service(repository, index, allow_pending=False)
        ids = {c.chunk.id for c in await approved_only.candidates(ONLY_VECTORS)}
        assert pending.id not in ids

    asyncio.run(go())


def test_the_snapshot_has_no_vectors_and_stays_bm25() -> None:
    model = QueryModel()
    snapshot = KnowledgeBaseService(
        SNAPSHOT, vector_search=VectorChunkSearch(model, InMemoryVectorIndex())
    )
    result = asyncio.run(snapshot.retrieve("Ele mexe no meu celular toda noite. Isso é violência?"))
    assert result.status is KnowledgeStatus.FOUND
    assert model.queries == []


WORDS = "Ele mexe no meu celular toda noite. Isso é violência?"


def test_without_vectors_the_chat_searches_by_words(caplog: pytest.LogCaptureFixture) -> None:
    async def go() -> None:
        repository, index = await published((*V1, NEW), base_vectors())
        words = KnowledgeBaseService(PublishedVersionSource(repository))
        expected = await words.retrieve(WORDS)
        assert expected.status is KnowledgeStatus.FOUND

        offline, other = QueryModel(), QueryModel()
        offline.fail = True
        other.model = "outro-modelo"  # troca de modelo ainda não concluída
        for search in (
            service(repository, index, offline),
            service(repository, InMemoryVectorIndex()),
            service(repository, index, other),
        ):
            caplog.clear()
            assert await search.retrieve(WORDS) == expected
            assert "busca só por palavras" in caplog.text
            assert WORDS not in caplog.text and "celular" not in caplog.text

    asyncio.run(go())


def test_vectors_decide_the_order_and_the_minimum_similarity() -> None:
    model = QueryModel()

    async def go() -> None:
        near: Vector = (0.67, (1 - 0.67**2) ** 0.5, 0.0)
        far: Vector = (0.65, 0.0, (1 - 0.65**2) ** 0.5)
        repository, index = await published(
            (*V1, NEW), [record(NEW, 0, near), *(record(chunk, 0, far) for chunk in V1)]
        )
        search = service(repository, index, model)
        # As palavras da pergunta estão em V1, mas quem decide é o vetor (NEW).
        found = await search.candidates(f"{WORDS} {ONLY_VECTORS}")
        assert found[0].chunk.id == NEW.id
        assert all(c.bm25 is None and c.similarity is not None for c in found)
        result = await search.retrieve(f"{WORDS} {ONLY_VECTORS}")
        assert [p.source.id for p in result.passages] == [NEW.id]  # 0,65 fica abaixo de 0,66

        model.fail = True
        assert (await search.retrieve(WORDS)).status is KnowledgeStatus.FOUND  # por palavras

    asyncio.run(go())


class SearchingAgent:
    """Pede uma busca extra e depois escolhe o que ela trouxe."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, ...]] = []

    async def decide(
        self,
        message: str,
        candidates: tuple[KnowledgeChunk, ...],
        *,
        can_search: bool,
        previous_queries: tuple[str, ...],
    ) -> SelectionDecision:
        self.seen.append(tuple(chunk.id for chunk in candidates))
        if not previous_queries:
            return SelectionDecision(search_query=ONLY_VECTORS)
        return SelectionDecision(relevant_ids=(NEW.id,))


def test_extra_searches_of_the_agent_use_vectors_too() -> None:
    async def go() -> None:
        repository, index = await published((*V1, NEW), base_vectors())
        agent = SearchingAgent()
        model = QueryModel()
        search = service(repository, index, model, selector=agent)
        result = await search.retrieve("medida protetiva")
        assert [p.source.id for p in result.passages] == [NEW.id]
        assert model.queries == ["medida protetiva", ONLY_VECTORS]  # a busca extra usa vetores
        assert len(agent.seen) == 2

    asyncio.run(go())
