"""Gestão da base (G3/T7): importação inicial da v0.03 e reconstrução do índice vetorial."""

import asyncio
import json
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aurora_backend.contexts.access.services.audit import AuditRecorder, InMemoryAuditLog
from aurora_backend.contexts.conversation.services.embedding_model import (
    EmbeddingModelUnavailableError,
)
from aurora_backend.contexts.conversation.services.knowledge_base.models import (
    ReviewStatus as ChunkStatus,
)
from aurora_backend.contexts.conversation.services.knowledge_base.repository import (
    SOURCES_PATH,
    KnowledgeBaseRepository,
)
from aurora_backend.contexts.knowledge_admin.services.documents.management import Actor
from aurora_backend.contexts.knowledge_admin.services.documents.memory_repository import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
)
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    DocumentState,
    ReviewStatus,
)
from aurora_backend.contexts.knowledge_admin.services.processing.service import (
    DocumentProcessor,
    passage_texts,
)
from aurora_backend.contexts.knowledge_admin.services.versions.rebuild import (
    rebuild_missing_vectors,
    rebuild_vector_index,
)
from aurora_backend.contexts.knowledge_admin.services.versions.seed import (
    SeedError,
    _year,
    import_base_once,
)
from aurora_backend.contexts.knowledge_admin.services.versions.service import (
    PublishBlockedError,
    VersionPublisher,
)
from aurora_backend.lifespan import VectorSearch, infrastructure_lifespan
from aurora_backend.main import create_app
from aurora_backend.shared.persistence.vector_index.memory import InMemoryVectorIndex
from knowledge_fakes import FakeEmbedding, extract_here

SNAPSHOT = KnowledgeBaseRepository.from_file().snapshot
ACTOR = Actor("u1", "publicacao@aurora.test")


class Setup:
    def __init__(self) -> None:
        self.repository = InMemoryDocumentRepository()
        self.files = InMemoryDocumentFiles()
        self.embedding = FakeEmbedding()
        self.index = InMemoryVectorIndex()
        self.audit = AuditRecorder(InMemoryAuditLog())
        self.processor = DocumentProcessor(
            self.repository, self.files, self.embedding, self.index, extract=extract_here
        )
        self.publisher = VersionPublisher(self.repository, self.index, self.embedding, self.audit)

    async def seed(self) -> str | None:
        return await import_base_once(self.processor, self.publisher)


def test_first_start_imports_the_packaged_base_as_an_active_demo_version() -> None:
    setup = Setup()

    async def body() -> Any:
        version_id = await setup.seed()
        return (
            version_id,
            await setup.repository.list_documents(),
            await setup.repository.get_version("v0.03"),
            await setup.repository.get_active(),
            await setup.repository.list_chunks("v0.03"),
            await setup.index.count("kb_v0_03"),
        )

    version_id, documents, version, active, chunks, vectors = asyncio.run(body())

    assert version_id == "v0.03" == SNAPSHOT.kb_version
    assert len(documents) == 29
    assert {d.state for d in documents} == {DocumentState.DRAFT}
    assert {d.review_status for d in documents} == {ReviewStatus.PENDING}
    assert {d.created_by for d in documents} == {None}
    assert version.demo and version.chunk_count == 81 and active.version_id == "v0.03"
    assert active.activated_by is None
    # Os trechos publicados são os mesmos do snapshot que o chat usa hoje, ainda pendentes.
    assert {s.chunk.id: s.chunk for s in chunks} == {c.id: c for c in SNAPSHOT.chunks}
    assert {s.chunk.status for s in chunks} == {ChunkStatus.PENDING}
    assert vectors == sum(len(passage_texts(c)) for c in SNAPSHOT.chunks)


def test_imported_documents_keep_the_original_markdown_and_metadata() -> None:
    setup = Setup()
    asyncio.run(setup.seed())
    sources = {
        item["path"].rsplit("/", 1)[-1]: item["text"]
        for item in json.loads(SOURCES_PATH.read_text(encoding="utf-8"))["files"]
    }

    async def body() -> Any:
        document = await setup.repository.get_document_by_source_id("lei-14188-2021")
        return document, await setup.files.get(document.file_id)

    document, stored = asyncio.run(body())

    assert document.file_name == "lei-14188-2021-sinal-vermelho.md"
    assert stored.content.decode() == sources[document.file_name]
    assert document.metadata.document_type.value == "legislacao"
    assert document.metadata.year == 2021
    assert document.metadata.url.startswith("https://www.planalto.gov.br/")


def test_import_runs_once() -> None:
    setup = Setup()

    async def body() -> Any:
        first = await setup.seed()
        embedded = setup.embedding.embedded
        second = await setup.seed()
        return first, second, embedded, setup.embedding.embedded

    first, second, before, after = asyncio.run(body())

    assert (first, second) == ("v0.03", None)
    assert before == after
    assert len(asyncio.run(setup.repository.list_documents())) == 29


def test_interrupted_import_resumes_without_duplicates() -> None:
    setup = Setup()
    setup.embedding.fail = True

    with pytest.raises(SeedError, match="vetores"):
        asyncio.run(setup.seed())
    setup.embedding.fail = False
    version_id = asyncio.run(setup.seed())

    documents = asyncio.run(setup.repository.list_documents())
    assert version_id == "v0.03"
    assert len(documents) == 29 and {d.state for d in documents} == {DocumentState.DRAFT}


def test_import_is_skipped_when_the_team_already_uploaded_documents() -> None:
    setup = Setup()

    async def body() -> Any:
        await setup.seed()  # cria documentos importados…
        documents = await setup.repository.list_documents()
        await setup.repository.update_document(replace(documents[0], created_by="u1"))
        for version in await setup.repository.list_versions():
            await setup.repository.delete_version(version.id)
        setup.repository._active = None  # …e simula um banco sem versão, com envio da equipe
        return await setup.seed()

    assert asyncio.run(body()) is None


def test_next_publication_needs_the_review_and_becomes_v0_04() -> None:
    setup = Setup()

    async def body() -> Any:
        await setup.seed()
        with pytest.raises(PublishBlockedError) as blocked:
            await setup.publisher.publish(ACTOR)
        for document in await setup.repository.list_documents():
            await setup.repository.update_document(
                document.with_changes(review_status=ReviewStatus.APPROVED)
            )
        version = await setup.publisher.publish(ACTOR)
        chunks = await setup.repository.list_chunks("v0.04")
        return len(blocked.value.blockers), version, chunks

    blockers, version, chunks = asyncio.run(body())

    assert blockers == 29
    assert (version.id, version.parent, version.demo) == ("v0.04", "v0.03", False)
    assert {s.chunk.status for s in chunks} == {ChunkStatus.APPROVED}


def test_rebuild_recreates_every_collection_from_mongo() -> None:
    setup = Setup()

    async def body() -> Any:
        await setup.seed()
        before = {
            name: await setup.index.count(name) for name in await setup.index.list_collections()
        }
        sample = await setup.index.get("kb_v0_03", ("lei-14188-2021#sinal-vermelho::0",))
        for name in await setup.index.list_collections():
            await setup.index.delete_collection(name)
        results = await rebuild_vector_index(setup.repository, setup.index, setup.embedding)
        after = {
            name: await setup.index.count(name) for name in await setup.index.list_collections()
        }
        rebuilt = await setup.index.get("kb_v0_03", ("lei-14188-2021#sinal-vermelho::0",))
        return before, after, sample, rebuilt, results

    before, after, sample, rebuilt, results = asyncio.run(body())

    assert before == after == {"kb_draft": after["kb_draft"], "kb_v0_03": after["kb_v0_03"]}
    assert rebuilt == sample  # mesmo vetor e mesmos metadados
    assert [r.scope for r in results] == ["draft", "v0.03"]


def test_only_missing_or_incomplete_vectors_are_made_at_startup() -> None:
    setup = Setup()

    async def body() -> Any:
        await rebuild_missing_vectors(setup.repository, setup.index, setup.embedding)
        empty = await setup.index.list_collections()  # banco vazio: nada a fazer
        await setup.seed()
        complete = await rebuild_missing_vectors(setup.repository, setup.index, setup.embedding)
        await setup.index.delete("kb_v0_03", ("lei-14188-2021#sinal-vermelho::0",))
        partial = await rebuild_missing_vectors(setup.repository, setup.index, setup.embedding)
        for name in await setup.index.list_collections():
            await setup.index.delete_collection(name)
        absent = await rebuild_missing_vectors(setup.repository, setup.index, setup.embedding)
        return empty, complete, partial, absent

    empty, complete, partial, absent = asyncio.run(body())

    assert empty == () and complete == []
    assert [(r.scope, r.vectors) for r in partial] == [("v0.03", 165)]
    assert [(r.scope, r.vectors) for r in absent] == [("draft", 165), ("v0.03", 165)]


def test_changing_the_model_remakes_the_draft_and_the_versions() -> None:
    setup = Setup()

    async def body() -> Any:
        await setup.seed()
        before = await setup.repository.get_version("v0.03")
        chunks = await setup.repository.list_chunks("v0.03")
        setup.embedding.model, setup.embedding.revision = "outro-modelo", "r2"
        setup.embedding.calls.clear()
        first = await rebuild_missing_vectors(setup.repository, setup.index, setup.embedding)
        assert setup.embedding.embedded == 165  # a versão reaproveita os textos iguais
        second = await rebuild_missing_vectors(setup.repository, setup.index, setup.embedding)
        same_chunks = chunks == await setup.repository.list_chunks("v0.03")
        await setup.publisher.activate(ACTOR, "v0.03")  # volta a ser aceita
        return before, first, second, same_chunks, await setup.repository.get_version("v0.03")

    before, first, second, same_chunks, after = asyncio.run(body())

    assert [(r.scope, r.vectors) for r in first] == [("draft", 165), ("v0.03", 165)]
    assert second == [] and same_chunks
    assert after == replace(before, embedding_model="outro-modelo", embedding_revision="r2")


def test_model_offline_at_startup_leaves_the_vectors_as_they_were() -> None:
    setup = Setup()

    async def body() -> Any:
        await setup.seed()
        setup.embedding.model, setup.embedding.fail = "outro-modelo", True
        with pytest.raises(EmbeddingModelUnavailableError):
            await rebuild_missing_vectors(setup.repository, setup.index, setup.embedding)
        return await setup.index.count("kb_v0_03"), await setup.repository.get_version("v0.03")

    count, version = asyncio.run(body())
    assert (count, version.embedding_model) == (165, "fake")


def test_rebuild_interrupted_halfway_never_leaves_a_partial_collection() -> None:
    setup = Setup()

    class FailsLater(FakeEmbedding):
        async def embed_passages(self, texts: tuple[str, ...]) -> Any:
            self.fail = len(self.calls) == 2
            return await super().embed_passages(texts)

    async def body() -> Any:
        await setup.seed()
        with pytest.raises(EmbeddingModelUnavailableError):
            await rebuild_vector_index(
                setup.repository, setup.index, FailsLater(), scopes={"v0.03"}
            )
        partial = await setup.index.list_collections()
        await rebuild_missing_vectors(setup.repository, setup.index, setup.embedding)
        return partial, await setup.index.count("kb_v0_03")

    assert asyncio.run(body()) == (("kb_draft",), 165)


@pytest.mark.parametrize(
    ("front", "expected"),
    [
        ({"data": "2021-07-28"}, 2021),
        ({"data": "2019-10  # online"}, 2019),
        ({"data": "sem data na página", "verificado_em": "2026-11-04"}, 2026),
        ({}, 2026),
    ],
)
def test_year_comes_from_the_front_matter(front: dict[str, str], expected: int) -> None:
    assert _year(front, 2026) == expected


def test_startup_imports_the_base_and_can_be_turned_off() -> None:
    def app(seed: bool) -> Any:
        async def vector_search(_: object) -> VectorSearch:
            return VectorSearch(FakeEmbedding(), InMemoryVectorIndex())  # type: ignore[arg-type]

        return create_app(
            lifespan=infrastructure_lifespan(
                lambda: None, load_vector_search=vector_search, extract=extract_here, seed_base=seed
            )
        )

    with TestClient(app(True)) as client:
        seeded = asyncio.run(client.app.state.document_management.repository.get_active())  # type: ignore[attr-defined]
    with TestClient(app(False)) as client:
        empty = asyncio.run(client.app.state.document_management.repository.get_active())  # type: ignore[attr-defined]

    assert seeded is not None and seeded.version_id == "v0.03"
    assert empty is None
