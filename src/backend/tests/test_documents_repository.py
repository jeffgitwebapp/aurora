"""Gestão da base (G3/T1): modelos de documento, trechos, versões e armazenamento.

O contrato roda em memória e, com AURORA_TEST_MONGODB_URI, no Mongo real (GridFS
incluído), num banco próprio apagado no fim.
"""

import asyncio
import os
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from aurora_backend.contexts.conversation.services.knowledge_base.models import (
    CitableKind,
    KnowledgeChunk,
)
from aurora_backend.contexts.conversation.services.knowledge_base.models import (
    ReviewStatus as ChunkReviewStatus,
)
from aurora_backend.contexts.knowledge_admin.services.documents.memory_repository import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
)
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    DRAFT_SCOPE,
    ActivePointer,
    Document,
    DocumentFormat,
    DocumentMetadata,
    DocumentNotFoundError,
    DocumentState,
    DocumentType,
    InvalidDocumentError,
    KbVersion,
    ReviewStatus,
    SourceIdTakenError,
    StoredChunk,
    StoredFile,
    VersionExistsError,
    citable_kind_for,
    content_hash,
    next_version,
    validate_metadata,
    validate_source_id,
    vector_collection_for,
)
from aurora_backend.contexts.knowledge_admin.services.documents.mongo_repository import (
    MongoDocumentFiles,
    MongoDocumentRepository,
)
from aurora_backend.shared.persistence.mongo import MongoSettings, connect_mongo, ensure_indexes

MONGODB_URI = os.environ.get("AURORA_TEST_MONGODB_URI", "")
NOW = datetime(2026, 12, 16, 10, 0, 0, 123000, tzinfo=UTC)
METADATA = DocumentMetadata(
    title="Lei do Sinal Vermelho",
    document_type=DocumentType.LEGISLATION,
    publisher="Presidência da República",
    year=2021,
    url="https://www.planalto.gov.br/ccivil_03/_ato2019-2022/2021/lei/l14188.htm",
    document_version="Texto compilado consultado em 16/12/2026",
)


# --- modelos --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "expected"),
    [
        (None, "v0.01"),
        ("v0.03", "v0.04"),
        ("v0.09", "v0.10"),
        ("v0.99", "v1.00"),
        ("v1.05", "v1.06"),
    ],
)
def test_next_version(current: str | None, expected: str) -> None:
    assert next_version(current) == expected


def test_vector_collection_name_follows_the_version() -> None:
    assert vector_collection_for("v0.04") == "kb_v0_04"
    assert vector_collection_for("v1.10") == "kb_v1_10"
    with pytest.raises(InvalidDocumentError):
        vector_collection_for("0.04")


@pytest.mark.parametrize("source_id", ["lei-14188-2021", "cp-art147b", "ab"])
def test_valid_source_ids(source_id: str) -> None:
    assert validate_source_id(source_id) == source_id


@pytest.mark.parametrize("source_id", ["a", "Lei", "lei_14188", "-lei", "lei 14188", "ação"])
def test_invalid_source_ids(source_id: str) -> None:
    with pytest.raises(InvalidDocumentError):
        validate_source_id(source_id)


def test_metadata_is_trimmed_and_required() -> None:
    padded = DocumentMetadata(
        title="  Título  ",
        document_type=DocumentType.DATA,
        publisher=" Órgão ",
        year=2026,
        url=" https://exemplo.gov.br ",
        document_version=" v1 ",
    )

    clean = validate_metadata(padded, current_year=2026)

    assert (clean.title, clean.publisher, clean.url, clean.document_version) == (
        "Título",
        "Órgão",
        "https://exemplo.gov.br",
        "v1",
    )
    for broken in (
        {"title": " "},
        {"publisher": ""},
        {"year": 1500},
        {"year": 2030},
        {"url": ""},
        {"document_version": ""},
        {"title": "x" * 301},
    ):
        with pytest.raises(InvalidDocumentError):
            validate_metadata(DocumentMetadata(**{**padded.__dict__, **broken}), current_year=2026)


def test_citable_kind_follows_the_document_type() -> None:
    assert citable_kind_for(DocumentType.LEGISLATION) is CitableKind.OFFICIAL_TEXT
    assert citable_kind_for(DocumentType.CASE_LAW) is CitableKind.OFFICIAL_TEXT
    assert citable_kind_for(DocumentType.DATA) is CitableKind.DATA
    assert citable_kind_for(DocumentType.OFFICIAL_GUIDE) is CitableKind.SOURCE_EXCERPT


def make_chunk(chunk_id: str = "lei-14188-2021#sinal", text: str = "Art. 1º …") -> KnowledgeChunk:
    return KnowledgeChunk(
        id=chunk_id,
        doc_id=chunk_id.split("#")[0],
        kind="legislacao",
        title="Lei 14.188/2021",
        section="Sinal vermelho",
        locator="art. 1º",
        citable_text=text,
        citable_kind=CitableKind.OFFICIAL_TEXT,
        plain_summary="Resumo",
        scope_notes=("nota",),
        topics=("sinal-vermelho",),
        test_questions=("O que é o sinal vermelho?",),
        url="https://www.planalto.gov.br",
        version="compilado",
        publisher="Presidência",
        status=ChunkReviewStatus.PENDING,
        internal=False,
    )


def test_content_hash_changes_only_with_the_text_that_becomes_a_vector() -> None:
    chunk = make_chunk()
    same_text = KnowledgeChunk(**{**chunk.__dict__, "topics": ("outro",), "locator": "x"})
    other_text = KnowledgeChunk(**{**chunk.__dict__, "citable_text": "Art. 2º …"})

    assert content_hash(chunk) == content_hash(same_text)
    assert content_hash(chunk) != content_hash(other_text)


# --- contrato do armazenamento --------------------------------------------------------


def make_document(source_id: str = "lei-14188-2021", **changes: Any) -> Document:
    document = Document(
        id=uuid.uuid4().hex,
        source_id=source_id,
        metadata=METADATA,
        format=DocumentFormat.PDF,
        file_id=uuid.uuid4().hex,
        file_name="lei.pdf",
        file_size=1234,
        file_sha256="ab" * 32,
        state=DocumentState.PROCESSING,
        review_status=ReviewStatus.PENDING,
        created_by="u1",
        created_at=NOW,
        updated_by="u1",
        updated_at=NOW,
    )
    return document.with_changes(**changes)


def make_version(version_id: str, document_ids: tuple[str, ...] = ("d1",)) -> KbVersion:
    return KbVersion(
        id=version_id,
        parent=None,
        document_ids=document_ids,
        chunk_count=2,
        embedding_model="gemini-embedding-2",
        embedding_revision="614241f6",
        embedding_dimensions=384,
        vector_collection=vector_collection_for(version_id),
        source_hash="hash",
        published_by="u1",
        published_at=NOW,
        demo=version_id == "v0.03",
    )


Storage = tuple[InMemoryDocumentRepository | MongoDocumentRepository, Any]
Runner = Callable[[Callable[[Storage], Awaitable[Any]]], Any]


@pytest.fixture(
    params=[
        "memory",
        pytest.param(
            "mongo",
            marks=[
                pytest.mark.integration,
                pytest.mark.skipif(not MONGODB_URI, reason="AURORA_TEST_MONGODB_URI não definida"),
            ],
        ),
    ]
)
def scenario(
    request: pytest.FixtureRequest,
) -> Callable[[Callable[[Storage], Awaitable[Any]]], Any]:
    def run(body: Callable[[Storage], Awaitable[Any]]) -> Any:
        async def go() -> Any:
            if request.param == "memory":
                return await body((InMemoryDocumentRepository(), InMemoryDocumentFiles()))
            name = f"aurora_test_{uuid.uuid4().hex[:12]}"
            connection = await connect_mongo(MongoSettings(MONGODB_URI, name))
            try:
                await ensure_indexes(connection.database)
                return await body(
                    (
                        MongoDocumentRepository(connection.database),
                        MongoDocumentFiles(connection.database),
                    )
                )
            finally:
                await connection.client.drop_database(name)
                await connection.close()

        return asyncio.run(go())

    return run


def test_documents_round_trip_and_unique_source_id(scenario: Any) -> None:
    document = make_document(
        review_status=ReviewStatus.CHANGES_REQUESTED,
        review_note="Falta a URL oficial",
        reviewed_by="u2",
        reviewed_at=NOW,
        failure_reason=None,
        revision=3,
    )

    async def body(storage: Storage) -> Any:
        repository, _ = storage
        await repository.insert_document(document)
        with pytest.raises(SourceIdTakenError):
            await repository.insert_document(make_document())
        updated = document.with_changes(state=DocumentState.DRAFT)
        await repository.update_document(updated)
        with pytest.raises(DocumentNotFoundError):
            await repository.update_document(make_document("outra-fonte"))
        await repository.insert_document(make_document("cp-art147b", state=DocumentState.REMOVED))
        return (
            await repository.get_document(document.id),
            await repository.get_document_by_source_id("lei-14188-2021"),
            await repository.get_document("nao-existe"),
            [d.source_id for d in await repository.list_documents()],
            [d.source_id for d in await repository.list_documents([DocumentState.DRAFT])],
        )

    stored, by_source, missing, every, drafts = scenario(body)

    assert stored == document.with_changes(state=DocumentState.DRAFT)
    assert by_source == stored and missing is None
    assert every == ["cp-art147b", "lei-14188-2021"]
    assert drafts == ["lei-14188-2021"]


def test_chunks_are_scoped_and_replaced_per_document(scenario: Any) -> None:
    first = make_chunk("lei-14188-2021#a", "Texto A")
    second = make_chunk("lei-14188-2021#b", "Texto B")
    other = make_chunk("cp-art147b#c", "Texto C")

    def stored(chunk: KnowledgeChunk, document_id: str, scope: str = DRAFT_SCOPE) -> StoredChunk:
        return StoredChunk(scope, document_id, content_hash(chunk), chunk)

    async def body(storage: Storage) -> Any:
        repository, _ = storage
        await repository.replace_chunks(
            DRAFT_SCOPE, "d1", [stored(first, "d1"), stored(second, "d1")]
        )
        await repository.replace_chunks(DRAFT_SCOPE, "d2", [stored(other, "d2")])
        await repository.replace_chunks("v0.04", "d1", [stored(first, "d1", "v0.04")])
        await repository.replace_chunks(DRAFT_SCOPE, "d1", [stored(second, "d1")])
        snapshot = (
            await repository.list_chunks(DRAFT_SCOPE),
            await repository.list_chunks(DRAFT_SCOPE, "d1"),
            await repository.list_chunks("v0.04"),
        )
        deleted = await repository.delete_chunks(DRAFT_SCOPE, "d2")
        return snapshot, deleted, await repository.list_chunks(DRAFT_SCOPE)

    (draft, draft_d1, published), deleted, after = scenario(body)

    assert [s.chunk.id for s in draft] == ["cp-art147b#c", "lei-14188-2021#b"]
    assert [s.chunk.id for s in draft_d1] == ["lei-14188-2021#b"]
    assert published == (stored(first, "d1", "v0.04"),)  # o mesmo trecho em outro escopo
    assert draft_d1[0].chunk == second  # todos os campos do KnowledgeChunk voltam
    assert deleted == 1
    assert [s.chunk.id for s in after] == ["lei-14188-2021#b"]


def test_versions_are_immutable_ordered_and_the_pointer_switches(scenario: Any) -> None:
    async def body(storage: Storage) -> Any:
        repository, _ = storage
        for version_id in ("v0.03", "v0.10", "v0.04"):
            await repository.insert_version(make_version(version_id))
        with pytest.raises(VersionExistsError):
            await repository.insert_version(make_version("v0.04"))
        before = await repository.get_active()
        await repository.set_active(ActivePointer("v0.03", None, NOW))
        await repository.set_active(ActivePointer("v0.10", "u1", NOW))
        await repository.replace_chunks(
            "v0.04", "d1", [StoredChunk("v0.04", "d1", "h", make_chunk())]
        )
        await repository.delete_version("v0.04")
        return (
            before,
            await repository.get_active(),
            [v.id for v in await repository.list_versions()],
            await repository.get_version("v0.03"),
            await repository.get_version("v0.04"),
            await repository.list_chunks("v0.04"),
        )

    before, active, ordered, v003, removed, orphan_chunks = scenario(body)

    assert before is None
    assert active == ActivePointer("v0.10", "u1", NOW)
    assert ordered == ["v0.10", "v0.03"]
    assert v003 == make_version("v0.03") and v003.demo
    assert removed is None and orphan_chunks == ()


def test_new_vectors_change_only_the_model_of_the_version(scenario: Any) -> None:
    async def body(storage: Storage) -> Any:
        repository, _ = storage
        await repository.insert_version(make_version("v0.03"))
        await repository.set_version_embedding(
            "v0.03", model="outro", revision="r2", dimensions=768
        )
        return await repository.get_version("v0.03")

    assert scenario(body) == replace(
        make_version("v0.03"),
        embedding_model="outro",
        embedding_revision="r2",
        embedding_dimensions=768,
    )


def test_original_files_round_trip(scenario: Any) -> None:
    content = b"%PDF-1.7\n" + bytes(range(256)) * 100
    stored = StoredFile("f1", content, "lei.pdf", "application/pdf", {"sha256": "x"})

    async def body(storage: Storage) -> Any:
        _, files = storage
        await files.put(stored)
        found = await files.get("f1")
        await files.delete("f1")
        await files.delete("f1")  # apagar de novo não falha
        return found, await files.get("f1")

    found, after = scenario(body)

    assert found == stored
    assert after is None
