"""Subida com busca vetorial (vetores no Mongo, gerados pela API do Gemini)."""

import asyncio
import logging
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from aurora_backend.contexts.conversation.services.embedding_model import (
    EmbeddingModelConfigurationError,
)
from aurora_backend.contexts.conversation.services.embedding_model.gemini import (
    MODEL_ID,
    MODEL_REVISION,
)
from aurora_backend.lifespan import VectorSearch, infrastructure_lifespan, open_vector_search
from aurora_backend.main import create_app
from aurora_backend.shared.persistence.mongo import MongoConnection
from aurora_backend.shared.persistence.vector_index import InMemoryVectorIndex


class LoadedModel:
    model = MODEL_ID
    revision = MODEL_REVISION
    dimensions = 768


def test_without_mongo_the_key_is_not_needed() -> None:
    assert asyncio.run(open_vector_search(None, {})) is None


def test_mongo_without_the_gemini_key_prevents_startup() -> None:
    connection = MongoConnection(MagicMock(), "aurora")

    with pytest.raises(EmbeddingModelConfigurationError):
        asyncio.run(open_vector_search(connection, {}))


def test_app_exposes_vector_search_while_running(caplog: pytest.LogCaptureFixture) -> None:
    search = VectorSearch(embedding_model=LoadedModel(), index=InMemoryVectorIndex())  # type: ignore[arg-type]

    async def load(_: object) -> VectorSearch:
        return search

    # O modelo aqui não vetoriza: a importação inicial (G3/T7) tem testes próprios.
    app = create_app(
        lifespan=infrastructure_lifespan(lambda: None, load_vector_search=load, seed_base=False)
    )
    with caplog.at_level(logging.INFO, logger="uvicorn.error.aurora"), TestClient(app):
        assert app.state.vector_search is search
        assert app.state.mongo is None

    assert app.state.vector_search is None
    assert f"vetores por {MODEL_ID} ({MODEL_REVISION})" in caplog.text


def test_failed_vector_search_prevents_startup() -> None:
    async def load(_: object) -> VectorSearch:
        raise EmbeddingModelConfigurationError("modelo incompleto")

    app = create_app(lifespan=infrastructure_lifespan(lambda: None, load_vector_search=load))

    with pytest.raises(EmbeddingModelConfigurationError), TestClient(app):
        pass
