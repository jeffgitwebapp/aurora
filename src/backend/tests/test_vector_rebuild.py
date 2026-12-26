"""Vetores refeitos só a pedido (GU-12): o que falta, a reconstrução e a subida sem modelo."""

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aurora_backend.contexts.access.services.audit import AuditRecorder, InMemoryAuditLog
from aurora_backend.contexts.conversation.services.embedding_model import (
    EmbeddingModelUnavailableError,
)
from aurora_backend.contexts.conversation.services.knowledge_base.repository import (
    KnowledgeBaseRepository,
)
from aurora_backend.contexts.knowledge_admin.services.documents.memory_repository import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
)
from aurora_backend.contexts.knowledge_admin.services.processing.service import (
    DocumentProcessor,
)
from aurora_backend.contexts.knowledge_admin.services.versions.rebuild import (
    rebuild_vector_index,
    stale_scopes,
)
from aurora_backend.contexts.knowledge_admin.services.versions.service import VersionPublisher
from aurora_backend.lifespan import VectorSearch, infrastructure_lifespan
from aurora_backend.main import create_app
from aurora_backend.shared.persistence.vector_index.memory import InMemoryVectorIndex
from knowledge_fakes import ACTOR, FakeEmbedding, extract_here, register_base


class Setup:
    def __init__(self) -> None:
        self.repository = InMemoryDocumentRepository()
        self.embedding = FakeEmbedding()
        self.index = InMemoryVectorIndex()
        self.processor = DocumentProcessor(
            self.repository,
            InMemoryDocumentFiles(),
            self.embedding,
            self.index,
            extract=extract_here,
        )
        self.publisher = VersionPublisher(
            self.repository, self.index, self.embedding, AuditRecorder(InMemoryAuditLog())
        )

    async def register(self) -> None:
        await register_base(self.processor, self.publisher)

    async def stale(self) -> set[str]:
        calls = len(self.embedding.calls)
        found = await stale_scopes(self.repository, self.index, self.embedding)
        assert len(self.embedding.calls) == calls  # conferir não gasta cota
        return found

    async def rebuild(self, scopes: set[str] | None = None) -> list[tuple[str, int]]:
        results = await rebuild_vector_index(
            self.repository, self.index, self.embedding, scopes=scopes
        )
        return [(r.scope, r.vectors) for r in results]


def test_the_curated_base_registered_by_the_team_is_the_one_in_the_snapshot() -> None:
    setup = Setup()

    async def body() -> Any:
        await setup.register()
        return await setup.repository.list_chunks("v0.01"), await setup.index.count("kb_v0_01")

    chunks, vectors = asyncio.run(body())
    expected = {c.id: c.citable_text for c in KnowledgeBaseRepository.from_file().snapshot.chunks}
    assert {s.chunk.id: s.chunk.citable_text for s in chunks} == expected
    assert (len(chunks), vectors) == (81, 165)


def test_rebuild_recreates_every_collection_from_mongo() -> None:
    setup = Setup()

    async def body() -> Any:
        await setup.register()
        before = {
            name: await setup.index.count(name) for name in await setup.index.list_collections()
        }
        sample = await setup.index.get("kb_v0_01", ("lei-14188-2021#sinal-vermelho::0",))
        for name in await setup.index.list_collections():
            await setup.index.delete_collection(name)
        results = await rebuild_vector_index(setup.repository, setup.index, setup.embedding)
        after = {
            name: await setup.index.count(name) for name in await setup.index.list_collections()
        }
        rebuilt = await setup.index.get("kb_v0_01", ("lei-14188-2021#sinal-vermelho::0",))
        return before, after, sample, rebuilt, results

    before, after, sample, rebuilt, results = asyncio.run(body())

    assert before == after == {"kb_draft": after["kb_draft"], "kb_v0_01": after["kb_v0_01"]}
    assert rebuilt == sample  # mesmo vetor e mesmos metadados
    assert [r.scope for r in results] == ["draft", "v0.01"]


def test_missing_or_incomplete_vectors_are_found_and_remade() -> None:
    setup = Setup()

    async def body() -> None:
        assert await setup.stale() == set()  # banco vazio
        await setup.register()
        assert await setup.stale() == set()
        assert await setup.rebuild(set()) == []  # nada falta: nada é refeito
        await setup.index.delete("kb_v0_01", ("lei-14188-2021#sinal-vermelho::0",))
        assert await setup.stale() == {"v0.01"}
        assert await setup.rebuild(await setup.stale()) == [("v0.01", 165)]
        for name in await setup.index.list_collections():
            await setup.index.delete_collection(name)
        assert await setup.stale() == {"draft", "v0.01"}
        assert await setup.rebuild(await setup.stale()) == [("draft", 165), ("v0.01", 165)]
        assert await setup.stale() == set()

    asyncio.run(body())


def test_changing_the_model_remakes_the_draft_and_the_versions() -> None:
    setup = Setup()

    async def body() -> None:
        await setup.register()
        before = await setup.repository.get_version("v0.01")
        chunks = await setup.repository.list_chunks("v0.01")
        assert before is not None
        setup.embedding.model, setup.embedding.revision = "outro-modelo", "r2"
        assert await setup.stale() == {"draft", "v0.01"}
        setup.embedding.calls.clear()
        await setup.rebuild(await setup.stale())
        assert setup.embedding.embedded == 165  # a versão reaproveita os textos iguais
        assert await setup.stale() == set()
        assert chunks == await setup.repository.list_chunks("v0.01")
        await setup.publisher.activate(ACTOR, "v0.01")  # volta a ser aceita
        assert await setup.repository.get_version("v0.01") == replace(
            before, embedding_model="outro-modelo", embedding_revision="r2"
        )

    asyncio.run(body())


def test_rebuild_interrupted_halfway_never_leaves_a_partial_collection() -> None:
    setup = Setup()

    class FailsLater(FakeEmbedding):
        async def embed_passages(self, texts: tuple[str, ...]) -> Any:
            self.fail = len(self.calls) == 2
            return await super().embed_passages(texts)

    async def body() -> None:
        await setup.register()
        with pytest.raises(EmbeddingModelUnavailableError):
            await rebuild_vector_index(
                setup.repository, setup.index, FailsLater(), scopes={"v0.01"}
            )
        assert await setup.index.list_collections() == ("kb_draft",)
        await setup.rebuild(await setup.stale())
        assert await setup.index.count("kb_v0_01") == 165

    asyncio.run(body())


def test_first_startup_registers_nothing_and_never_calls_the_model() -> None:
    model, index = FakeEmbedding(), InMemoryVectorIndex()
    model.fail = True  # qualquer chamada na subida derrubaria o app

    async def vector_search(_: object) -> VectorSearch:
        return VectorSearch(model, index)  # type: ignore[arg-type]

    lifespan = infrastructure_lifespan(
        lambda: None, load_vector_search=vector_search, extract=extract_here
    )
    with TestClient(create_app(lifespan=lifespan)) as client:
        repository = client.app.state.document_management.repository  # type: ignore[attr-defined]
        assert asyncio.run(repository.list_documents()) == ()
        assert asyncio.run(repository.list_versions()) == ()
    assert model.calls == [] and asyncio.run(index.list_collections()) == ()
