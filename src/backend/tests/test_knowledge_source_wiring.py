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
from knowledge_fakes import FakeEmbedding, extract_here, register_base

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
                lambda: None, load_vector_search=vectors, extract=extract_here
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


def start(settings: MongoSettings, *, vectors: Any = fake_vectors) -> TestClient:
    return TestClient(
        create_app(
            lifespan=infrastructure_lifespan(
                lambda: settings,
                load_vector_search=vectors,
                extract=extract_here,
            )
        )
    )


def register(client: TestClient) -> None:
    state = client.app.state  # type: ignore[attr-defined]
    assert client.portal is not None
    client.portal.call(register_base, state.document_management.processor, state.version_publisher)


@pytest.mark.integration
@pytest.mark.skipif(not MONGODB_URI, reason="AURORA_TEST_MONGODB_URI não definida")
def test_chat_has_no_source_until_the_team_publishes_a_version(mongo_app: MongoSettings) -> None:
    with start(mongo_app) as client:
        before = client.post("/api/chat/messages", json=QUESTION)
        register(client)
        payload = client.post("/api/chat/messages", json=QUESTION).json()  # sem reiniciar

    assert before.status_code == 200
    assert (before.json()["knowledge_status"], before.json()["sources"]) == ("no_source", [])
    assert before.json()["reply"]
    assert payload["knowledge_status"] == "found"
    # Vetores falsos (aleatórios) mudam a ordem; os trechos são os da base cadastrada.
    snapshot = KnowledgeBaseRepository.from_file()
    assert payload["sources"]
    assert all(snapshot.get(source["id"]) is not None for source in payload["sources"])


@pytest.mark.integration
@pytest.mark.skipif(not MONGODB_URI, reason="AURORA_TEST_MONGODB_URI não definida")
def test_startup_only_warns_about_missing_vectors_and_the_chat_uses_words(
    mongo_app: MongoSettings, caplog: pytest.LogCaptureFixture
) -> None:
    model = FakeEmbedding()

    async def vectors(connection: MongoConnection | None) -> VectorSearch:
        assert connection is not None
        return VectorSearch(model, MongoVectorIndex(connection.database))  # type: ignore[arg-type]

    async def forget_vectors() -> None:
        connection = await connect_mongo(mongo_app)
        await connection.database["chunk_vectors"].drop()
        await connection.database["vector_collections"].drop()
        await connection.close()

    with start(mongo_app, vectors=vectors) as client:
        register(client)
    with start(mongo_app, vectors=vectors):
        assert "faltam vetores" not in caplog.text
    asyncio.run(forget_vectors())
    model.calls.clear()
    with start(mongo_app, vectors=vectors) as client:
        payload = client.post("/api/chat/messages", json=QUESTION).json()

    assert "faltam vetores de draft, v0.01" in caplog.text
    assert payload["knowledge_status"] == "found"
    assert model.calls == []  # nada foi vetorizado por conta própria
