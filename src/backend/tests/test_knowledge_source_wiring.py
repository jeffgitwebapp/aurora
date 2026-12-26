"""Escolha da fonte da base pelo ambiente (G4/T3): AURORA_KB_SOURCE=snapshot|mongo.

A subida com o Mongo de verdade roda com AURORA_TEST_MONGODB_URI (vetores falsos).
"""

import asyncio
import os
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aurora_backend.contexts.conversation.engine import (
    ChatEngineConfigurationError,
    KnowledgeSource,
    build_conversation_engine,
    knowledge_source_from_env,
)
from aurora_backend.contexts.conversation.services.knowledge.port import (
    KnowledgeUnavailableError,
)
from aurora_backend.contexts.conversation.services.knowledge_base.repository import (
    KnowledgeBaseRepository,
)
from aurora_backend.lifespan import VectorSearch, infrastructure_lifespan
from aurora_backend.main import create_app
from aurora_backend.shared.persistence.mongo import (
    MongoConnection,
    MongoSettings,
    connect_mongo,
)
from aurora_backend.shared.persistence.vector_index.memory import InMemoryVectorIndex
from aurora_backend.shared.persistence.vector_index.mongo import MongoVectorIndex
from knowledge_fakes import FakeEmbedding, extract_here

MONGODB_URI = os.environ.get("AURORA_TEST_MONGODB_URI", "")
QUESTION = {"message": "violencia psicologica e crime"}


def test_the_source_comes_from_the_environment() -> None:
    assert knowledge_source_from_env({}) is KnowledgeSource.SNAPSHOT
    assert knowledge_source_from_env({"AURORA_KB_SOURCE": " Mongo "}) is KnowledgeSource.MONGO
    with pytest.raises(ChatEngineConfigurationError, match="snapshot, mongo"):
        knowledge_source_from_env({"AURORA_KB_SOURCE": "outra"})
    fixtures = build_conversation_engine({"AURORA_KB_SOURCE": "mongo"})
    assert fixtures.description == "fixtures do protótipo (AURORA_KB_SOURCE ignorada)"
    assert fixtures.knowledge_source is KnowledgeSource.SNAPSHOT  # nada a ligar na subida


def test_snapshot_stays_the_default_engine_behaviour() -> None:
    engine = build_conversation_engine({"AURORA_CHAT_ENGINE": "base"})
    assert engine.knowledge_source is KnowledgeSource.SNAPSHOT
    assert engine.description.endswith("(snapshot), BM25 sem LLM")


def test_mongo_source_is_unavailable_until_the_startup_connects_it() -> None:
    engine = build_conversation_engine({"AURORA_CHAT_ENGINE": "base", "AURORA_KB_SOURCE": "mongo"})
    assert engine.knowledge_source is KnowledgeSource.MONGO
    assert engine.knowledge_base is engine.knowledge_service
    assert "versão ativa no Mongo, busca por vetores (BM25 de reserva)" in engine.description
    with pytest.raises(KnowledgeUnavailableError):
        asyncio.run(engine.knowledge_service.retrieve("medida protetiva"))


async def fake_vectors(_: object) -> VectorSearch:
    return VectorSearch(FakeEmbedding(), InMemoryVectorIndex())  # type: ignore[arg-type]


def test_mongo_source_without_mongo_or_vectors_does_not_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AURORA_CHAT_ENGINE", "base")
    monkeypatch.setenv("AURORA_KB_SOURCE", "mongo")

    async def no_vectors(_: object) -> None:
        return None

    for vectors in (fake_vectors, no_vectors):
        app = create_app(
            lifespan=infrastructure_lifespan(
                lambda: None, load_vector_search=vectors, extract=extract_here, seed_base=False
            )
        )
        error = pytest.raises(RuntimeError, match="exige AURORA_MONGODB_URI")
        with error, TestClient(app):
            pass


@pytest.fixture
def mongo_app(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, MongoSettings]]:
    monkeypatch.setenv("AURORA_CHAT_ENGINE", "base")
    monkeypatch.setenv("AURORA_KB_SOURCE", "mongo")
    settings = MongoSettings(MONGODB_URI, f"aurora_test_{uuid.uuid4().hex[:12]}")
    try:
        yield settings  # type: ignore[misc]
    finally:

        async def drop() -> None:
            connection = await connect_mongo(settings)
            await connection.client.drop_database(settings.database)
            await connection.close()

        asyncio.run(drop())


def start(settings: MongoSettings, *, seed: bool, vectors: Any = fake_vectors) -> TestClient:
    return TestClient(
        create_app(
            lifespan=infrastructure_lifespan(
                lambda: settings,
                load_vector_search=vectors,
                extract=extract_here,
                seed_base=seed,
            )
        )
    )


@pytest.mark.integration
@pytest.mark.skipif(not MONGODB_URI, reason="AURORA_TEST_MONGODB_URI não definida")
def test_chat_reads_the_active_version_in_mongo(mongo_app: MongoSettings) -> None:
    with start(mongo_app, seed=False) as client:
        assert client.post("/api/chat/messages", json=QUESTION).status_code == 503

    with start(mongo_app, seed=True) as client:  # importa a v0.03 e a deixa ativa
        payload = client.post("/api/chat/messages", json=QUESTION).json()

    assert payload["knowledge_status"] == "found"
    # Vetores falsos (aleatórios) mudam a ordem; os trechos vêm da v0.03 importada.
    snapshot = KnowledgeBaseRepository.from_file()
    assert payload["sources"]
    assert all(snapshot.get(source["id"]) is not None for source in payload["sources"])
    assert payload["demo"] is True


@pytest.mark.integration
@pytest.mark.skipif(not MONGODB_URI, reason="AURORA_TEST_MONGODB_URI não definida")
def test_startup_makes_the_vectors_missing_in_mongo(mongo_app: MongoSettings) -> None:
    async def mongo_vectors(connection: MongoConnection | None) -> VectorSearch:
        assert connection is not None
        return VectorSearch(FakeEmbedding(), MongoVectorIndex(connection.database))  # type: ignore[arg-type]

    async def forget_vectors() -> None:
        connection = await connect_mongo(mongo_app)
        await connection.database["chunk_vectors"].drop()
        await connection.database["vector_collections"].drop()
        await connection.close()

    async def vector_counts() -> dict[str, int]:
        connection = await connect_mongo(mongo_app)
        index = MongoVectorIndex(connection.database)
        counts = {name: await index.count(name) for name in await index.list_collections()}
        await connection.close()
        return counts

    with start(mongo_app, seed=True, vectors=mongo_vectors):
        pass
    seeded = asyncio.run(vector_counts())
    asyncio.run(forget_vectors())  # banco de antes dos vetores no Mongo
    with start(mongo_app, seed=True, vectors=mongo_vectors) as client:
        payload = client.post("/api/chat/messages", json=QUESTION).json()

    assert seeded == {"kb_draft": 165, "kb_v0_03": 165}
    assert asyncio.run(vector_counts()) == seeded
    assert payload["knowledge_status"] == "found"


@pytest.mark.integration
@pytest.mark.skipif(not MONGODB_URI, reason="AURORA_TEST_MONGODB_URI não definida")
def test_app_starts_and_answers_by_words_with_the_model_offline(
    mongo_app: MongoSettings, caplog: pytest.LogCaptureFixture
) -> None:
    model = FakeEmbedding()

    async def vectors(connection: MongoConnection | None) -> VectorSearch:
        assert connection is not None
        return VectorSearch(model, MongoVectorIndex(connection.database))  # type: ignore[arg-type]

    with start(mongo_app, seed=True, vectors=vectors):
        pass
    model.model, model.fail = "outro-modelo", True  # trocou o provedor e ele está fora
    with start(mongo_app, seed=True, vectors=vectors) as client:
        payload = client.post("/api/chat/messages", json=QUESTION).json()

    assert payload["knowledge_status"] == "found"
    assert "aurora.rebuild: vetores não gerados" in caplog.text
