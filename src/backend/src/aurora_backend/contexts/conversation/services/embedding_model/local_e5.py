"""Adaptador local da porta EmbeddingModel: multilingual-e5-small em ONNX (fastembed).

O modelo é baixado no build da imagem (`scripts/download_embedding_model.py`), com a
revisão fixada, e lido do disco sem acesso à internet (O-02). O e5 foi treinado com os
prefixos `query: ` e `passage: ` (O-03). A inferência roda fora do laço assíncrono,
com número de threads limitado (O-05).
"""

import asyncio
import math
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Protocol

from aurora_backend.contexts.conversation.services.embedding_model.port import (
    EmbeddingModelUnavailableError,
    Vector,
)

MODEL_ID = "intfloat/multilingual-e5-small"
# Commit do repositório no Hugging Face; trocar exige revetorizar e publicar a base.
MODEL_REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
MODEL_FILE = "onnx/model.onnx"
MODEL_FILES = (
    MODEL_FILE,
    "config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
)
DIMENSIONS = 384
QUERY_PREFIX = "query: "
PASSAGE_PREFIX = "passage: "
# Mesmo nome registrado no fastembed; não é usado para baixar nada.
_FASTEMBED_NAME = MODEL_ID


class Encoder(Protocol):
    def embed(self, documents: list[str]) -> Iterable[Sequence[float]]: ...


def load_fastembed_encoder(model_dir: Path, threads: int) -> Encoder:
    """Carrega o ONNX do disco; falta de arquivo vira erro de configuração no chamador."""
    from fastembed import TextEmbedding
    from fastembed.common.model_description import ModelSource, PoolingType

    if not any(
        model["model"] == _FASTEMBED_NAME for model in TextEmbedding.list_supported_models()
    ):
        TextEmbedding.add_custom_model(
            model=_FASTEMBED_NAME,
            pooling=PoolingType.MEAN,
            normalization=True,
            sources=ModelSource(hf=MODEL_ID),
            dim=DIMENSIONS,
            model_file=MODEL_FILE,
        )
    return TextEmbedding(
        model_name=_FASTEMBED_NAME,
        specific_model_path=str(model_dir),
        threads=threads,
    )


class LocalE5EmbeddingModel:
    model = MODEL_ID
    revision = MODEL_REVISION
    dimensions = DIMENSIONS

    def __init__(self, encoder: Encoder):
        self._encoder = encoder

    async def embed_query(self, text: str) -> Vector:
        (vector,) = await self._embed((QUERY_PREFIX + text,))
        return vector

    async def embed_passages(self, texts: tuple[str, ...]) -> tuple[Vector, ...]:
        if not texts:
            return ()
        return await self._embed(tuple(PASSAGE_PREFIX + text for text in texts))

    def warm_up(self) -> None:
        """Gera um vetor de teste na subida, para a primeira mensagem não esperar (O-08)."""
        self._encode(("query: aquecimento",))

    async def _embed(self, texts: tuple[str, ...]) -> tuple[Vector, ...]:
        return await asyncio.to_thread(self._encode, texts)

    def _encode(self, texts: tuple[str, ...]) -> tuple[Vector, ...]:
        try:
            vectors = tuple(
                tuple(float(value) for value in vector)
                for vector in self._encoder.embed(list(texts))
            )
        except Exception as exc:  # falha da biblioteca do modelo: falha fechada
            raise EmbeddingModelUnavailableError("falha ao gerar o vetor") from exc
        if len(vectors) != len(texts) or any(_invalid(vector) for vector in vectors):
            raise EmbeddingModelUnavailableError("vetor fora do formato esperado")
        return vectors


def _invalid(vector: Vector) -> bool:
    if len(vector) != DIMENSIONS or not all(math.isfinite(value) for value in vector):
        return True
    return abs(math.fsum(value * value for value in vector) - 1.0) > 1e-3
