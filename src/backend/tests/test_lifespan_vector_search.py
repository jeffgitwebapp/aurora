"""Subida com busca vetorial (modelo local + Chroma) e o modelo embutido na imagem."""

import asyncio
import logging
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aurora_backend.contexts.conversation.services.embedding_model import (
    EmbeddingModelConfigurationError,
)
from aurora_backend.contexts.conversation.services.embedding_model.local_e5 import (
    MODEL_FILES,
    MODEL_ID,
    MODEL_REVISION,
)
from aurora_backend.lifespan import VectorSearch, infrastructure_lifespan, open_vector_search
from aurora_backend.main import create_app
from aurora_backend.shared.persistence.vector_index import InMemoryVectorIndex

DOCKERFILE = Path(__file__).resolve().parents[1] / "Dockerfile"


class LoadedModel:
    model = MODEL_ID
    revision = MODEL_REVISION
    dimensions = 384


def test_without_chroma_url_the_model_is_not_loaded() -> None:
    assert asyncio.run(open_vector_search({"AURORA_EMBEDDING_MODEL_DIR": "/nao/existe"})) is None


def test_chroma_url_with_missing_model_prevents_startup(tmp_path: Path) -> None:
    env = {"AURORA_CHROMA_URL": "http://chroma:8000", "AURORA_EMBEDDING_MODEL_DIR": str(tmp_path)}

    with pytest.raises(EmbeddingModelConfigurationError):
        asyncio.run(open_vector_search(env))


def test_app_exposes_vector_search_while_running(caplog: pytest.LogCaptureFixture) -> None:
    search = VectorSearch(embedding_model=LoadedModel(), index=InMemoryVectorIndex())  # type: ignore[arg-type]

    async def load() -> VectorSearch:
        return search

    # O modelo aqui não vetoriza: a importação inicial (G3/T7) tem testes próprios.
    app = create_app(
        lifespan=infrastructure_lifespan(lambda: None, load_vector_search=load, seed_base=False)
    )
    with caplog.at_level(logging.INFO, logger="uvicorn.error.aurora"), TestClient(app):
        assert app.state.vector_search is search
        assert app.state.mongo is None

    assert app.state.vector_search is None
    assert f"modelo {MODEL_ID}@{MODEL_REVISION[:12]} carregado" in caplog.text


def test_failed_vector_search_prevents_startup() -> None:
    async def load() -> VectorSearch:
        raise EmbeddingModelConfigurationError("modelo incompleto")

    app = create_app(lifespan=infrastructure_lifespan(lambda: None, load_vector_search=load))

    with pytest.raises(EmbeddingModelConfigurationError), TestClient(app):
        pass


def test_dockerfile_embeds_the_pinned_model_and_runs_offline() -> None:
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    args = dict(re.findall(r"^ARG (EMBEDDING_\w+)=(\S+)$", dockerfile, flags=re.MULTILINE))

    assert args["EMBEDDING_MODEL"] == MODEL_ID
    assert args["EMBEDDING_REVISION"] == MODEL_REVISION
    for name in MODEL_FILES:
        assert name in dockerfile
    assert "HF_HUB_OFFLINE=1" in dockerfile
    assert "AURORA_EMBEDDING_MODEL_DIR=/app/models/multilingual-e5-small" in dockerfile
