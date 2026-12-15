"""Porta EmbeddingModel: prefixos do e5, formato do vetor, falha fechada e configuração.

Sem rede e sem o modelo real: o codificador ONNX é trocado por um falso determinístico.
"""

import asyncio
import math
import os
from pathlib import Path

import pytest

from aurora_backend.contexts.conversation.services.embedding_model import (
    EmbeddingModelConfigurationError,
    EmbeddingModelUnavailableError,
    EmbeddingSettings,
    create_embedding_model,
)
from aurora_backend.contexts.conversation.services.embedding_model.factory import (
    DEFAULT_MODEL_DIR,
    DEFAULT_THREADS,
)
from aurora_backend.contexts.conversation.services.embedding_model.local_e5 import (
    DIMENSIONS,
    MODEL_FILES,
    MODEL_ID,
    MODEL_REVISION,
    LocalE5EmbeddingModel,
)


def unit_vector(seed: int) -> list[float]:
    raw = [math.sin(seed + index) for index in range(DIMENSIONS)]
    norm = math.sqrt(sum(value * value for value in raw))
    return [value / norm for value in raw]


class RecordingEncoder:
    def __init__(self, vector: list[float] | None = None):
        self.calls: list[list[str]] = []
        self.vector = vector

    def embed(self, documents: list[str]) -> list[list[float]]:
        self.calls.append(documents)
        return [self.vector or unit_vector(len(text)) for text in documents]


class FailingEncoder:
    def embed(self, documents: list[str]) -> list[list[float]]:
        raise RuntimeError("onnxruntime caiu")


def test_query_and_passages_use_e5_prefixes() -> None:
    encoder = RecordingEncoder()
    model = LocalE5EmbeddingModel(encoder)

    query = asyncio.run(model.embed_query("o que é violência psicológica?"))
    passages = asyncio.run(model.embed_passages(("Art. 147-B.", "Sinal Vermelho")))

    assert encoder.calls == [
        ["query: o que é violência psicológica?"],
        ["passage: Art. 147-B.", "passage: Sinal Vermelho"],
    ]
    assert len(query) == DIMENSIONS
    assert len(passages) == 2
    assert all(isinstance(value, float) for value in query)


def test_empty_passages_do_not_call_the_model() -> None:
    encoder = RecordingEncoder()

    assert asyncio.run(LocalE5EmbeddingModel(encoder).embed_passages(())) == ()
    assert encoder.calls == []


def test_model_identity_is_pinned() -> None:
    model = LocalE5EmbeddingModel(RecordingEncoder())

    assert model.model == MODEL_ID == "intfloat/multilingual-e5-small"
    assert len(model.revision) == 40 and model.revision == MODEL_REVISION
    assert model.dimensions == 384


def test_encoder_failure_is_fail_closed() -> None:
    with pytest.raises(EmbeddingModelUnavailableError):
        asyncio.run(LocalE5EmbeddingModel(FailingEncoder()).embed_query("oi"))


@pytest.mark.parametrize(
    "vector",
    [
        [0.0] * DIMENSIONS,  # não normalizado
        unit_vector(1)[:10],  # dimensão errada
        [math.nan] + unit_vector(2)[1:],  # valor inválido
    ],
)
def test_malformed_vectors_are_rejected(vector: list[float]) -> None:
    with pytest.raises(EmbeddingModelUnavailableError):
        asyncio.run(LocalE5EmbeddingModel(RecordingEncoder(vector)).embed_query("oi"))


def test_warm_up_encodes_once() -> None:
    encoder = RecordingEncoder()

    LocalE5EmbeddingModel(encoder).warm_up()

    assert len(encoder.calls) == 1


def test_settings_defaults_and_overrides() -> None:
    assert EmbeddingSettings.from_env({}) == EmbeddingSettings(DEFAULT_MODEL_DIR, DEFAULT_THREADS)
    assert EmbeddingSettings.from_env(
        {"AURORA_EMBEDDING_MODEL_DIR": "/tmp/e5", "AURORA_EMBEDDING_THREADS": "4"}
    ) == EmbeddingSettings(Path("/tmp/e5"), 4)


@pytest.mark.parametrize("threads", ["zero", "0", "-1"])
def test_invalid_threads_prevent_startup(threads: str) -> None:
    with pytest.raises(EmbeddingModelConfigurationError):
        EmbeddingSettings.from_env({"AURORA_EMBEDDING_THREADS": threads})


def test_incomplete_model_dir_prevents_startup(tmp_path: Path) -> None:
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")

    with pytest.raises(EmbeddingModelConfigurationError, match="onnx/model.onnx"):
        create_embedding_model(EmbeddingSettings(tmp_path))


def test_complete_model_dir_loads_with_configured_threads(tmp_path: Path) -> None:
    for name in MODEL_FILES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"x")
    loaded: list[tuple[Path, int]] = []

    def load(model_dir: Path, threads: int) -> RecordingEncoder:
        loaded.append((model_dir, threads))
        return RecordingEncoder()

    model = create_embedding_model(EmbeddingSettings(tmp_path, 3), load_encoder=load)

    assert loaded == [(tmp_path, 3)]
    assert isinstance(model, LocalE5EmbeddingModel)


# --- modelo real ----------------------------------------------------------------------

MODEL_DIR = os.environ.get("AURORA_TEST_EMBEDDING_MODEL_DIR", "")


@pytest.mark.integration
@pytest.mark.skipif(not MODEL_DIR, reason="AURORA_TEST_EMBEDDING_MODEL_DIR não definida")
def test_real_model_offline_ranks_portuguese_passages() -> None:
    model = create_embedding_model(EmbeddingSettings(Path(MODEL_DIR), threads=2))
    model.warm_up()

    async def body() -> tuple[tuple[float, ...], tuple[tuple[float, ...], ...]]:
        query = await model.embed_query(
            "meu marido me humilha e controla o que eu faço, isso é crime?"
        )
        passages = await model.embed_passages(
            (
                "Art. 147-B. Causar dano emocional à mulher que a prejudique e perturbe "
                "seu pleno desenvolvimento ou que vise a degradar ou a controlar suas ações.",
                "Receita de pão de forno caseiro com farinha, fermento e água morna.",
            )
        )
        return query, passages

    query, (law, bread) = asyncio.run(body())

    assert len(query) == DIMENSIONS
    assert math.fsum(value * value for value in query) == pytest.approx(1.0, abs=1e-3)
    similarity = [math.fsum(a * b for a, b in zip(query, v, strict=True)) for v in (law, bread)]
    assert similarity[0] > similarity[1]
