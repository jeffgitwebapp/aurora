"""Busca híbrida (G4/T2): BM25 + vetores da versão ativa, juntados por RRF."""

import asyncio
import os
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from pymongo import AsyncMongoClient

from aurora_backend.contexts.conversation.services.embedding_model.port import (
    EmbeddingModelUnavailableError,
    Vector,
)
from aurora_backend.contexts.conversation.services.knowledge.models import KnowledgeStatus
from aurora_backend.contexts.conversation.services.knowledge.port import (
    KnowledgeUnavailableError,
)
from aurora_backend.contexts.conversation.services.knowledge_base.agentic_selector import (
    SelectionDecision,
)
from aurora_backend.contexts.conversation.services.knowledge_base.models import (
    KnowledgeChunk,
    ReviewStatus,
)
from aurora_backend.contexts.conversation.services.knowledge_base.service import (
    KnowledgeBaseService,
    fuse,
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

    model = "intfloat/multilingual-e5-small"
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


def test_rrf_sums_positions_and_keeps_chunks_from_either_list() -> None:
    a, b, c, d = V1[:4]
    fused = fuse([(a, 9.0), (b, 5.0), (c, 1.0)], [(c, 0.9), (d, 0.8), (a, 0.7)])
    assert [item.chunk.id for item in fused] == [a.id, c.id, b.id, d.id]
    assert (fused[0].bm25, fused[0].similarity) == (9.0, 0.7)
    assert fused[2].similarity is None and fused[3].bm25 is None
    assert fused[0].fused == pytest.approx(1 / 61 + 1 / 63)


def test_a_chunk_found_only_by_vectors_becomes_a_source() -> None:
    async def go() -> None:
        repository, index = await published((*V1, NEW), base_vectors())
        hybrid = service(repository, index)
        result = await hybrid.retrieve(ONLY_VECTORS)
        assert result.status is KnowledgeStatus.FOUND
        assert [p.source.id for p in result.passages] == [NEW.id]
        assert result.passages[0].kb_version == "v0.02"

        candidates = await hybrid.candidates(ONLY_VECTORS)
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


def test_vector_failures_fail_closed() -> None:
    async def go() -> None:
        repository, index = await published((*V1, NEW), base_vectors())
        model = QueryModel()
        model.fail = True
        with pytest.raises(KnowledgeUnavailableError):
            await service(repository, index, model).retrieve(ONLY_VECTORS)

        with pytest.raises(KnowledgeUnavailableError):
            await service(repository, InMemoryVectorIndex()).retrieve(ONLY_VECTORS)

        other = QueryModel()
        other.model = "outro-modelo"
        with pytest.raises(KnowledgeUnavailableError, match="outro modelo"):
            await service(repository, index, other).retrieve(ONLY_VECTORS)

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


def test_extra_searches_of_the_agent_are_hybrid_too() -> None:
    async def go() -> None:
        repository, index = await published((*V1, NEW), base_vectors())
        agent = SearchingAgent()
        model = QueryModel()
        hybrid = service(repository, index, model, selector=agent)
        result = await hybrid.retrieve("medida protetiva")
        assert [p.source.id for p in result.passages] == [NEW.id]
        assert model.queries == ["medida protetiva", ONLY_VECTORS]  # a busca extra usa vetores
        assert len(agent.seen) == 2

    asyncio.run(go())


MONGODB_URI = os.environ.get("AURORA_TEST_MONGODB_URI", "")
MODEL_DIR = os.environ.get("AURORA_TEST_EMBEDDING_MODEL_DIR", "")


@pytest.mark.integration
@pytest.mark.skipif(
    not (MONGODB_URI and MODEL_DIR),
    reason="AURORA_TEST_MONGODB_URI e AURORA_TEST_EMBEDDING_MODEL_DIR não definidas",
)
def test_real_e5_and_mongo_find_a_paraphrase_without_common_words() -> None:
    from aurora_backend.contexts.conversation.services.embedding_model.factory import (
        EmbeddingSettings,
        create_embedding_model,
    )
    from aurora_backend.contexts.knowledge_admin.services.processing.service import (
        passage_texts,
    )
    from aurora_backend.shared.persistence.vector_index.mongo import MongoVectorIndex

    database = f"aurora_test_{uuid.uuid4().hex[:12]}"
    version_id = "v9.10"
    collection = vector_collection_for(version_id)
    chunks = (*V1, NEW)
    question = "ele fica olhando meu whatsapp escondido"

    async def body() -> Any:
        client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(MONGODB_URI)
        index = MongoVectorIndex(client[database])
        model = create_embedding_model(EmbeddingSettings(Path(MODEL_DIR)))
        repository = InMemoryDocumentRepository()
        await publish(repository, version_id, chunks)  # mesmo modelo: e5-small
        await activate(repository, version_id)
        await index.ensure_collection(collection, model.dimensions)
        try:
            for chunk in chunks:
                texts = tuple(passage_texts(chunk))
                vectors = await model.embed_passages(texts)
                await index.upsert(
                    collection,
                    tuple(record(chunk, n, v) for n, v in enumerate(vectors)),
                )
            hybrid = service(repository, index, model)
            bm25_only = KnowledgeBaseService(PublishedVersionSource(repository))
            return await hybrid.candidates(question), await bm25_only.candidates(question)
        finally:
            await client.drop_database(database)
            await client.close()

    hybrid, bm25_only = asyncio.run(body())
    assert NEW.id in [c.chunk.id for c in hybrid[:3]]
    assert NEW.id not in [c.chunk.id for c in bm25_only[:3]]
