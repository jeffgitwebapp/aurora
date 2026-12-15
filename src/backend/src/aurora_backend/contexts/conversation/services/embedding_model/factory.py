"""Cria o modelo de embeddings a partir do ambiente.

AURORA_EMBEDDING_MODEL_DIR = pasta com os arquivos do modelo
                             (padrão: /app/models/multilingual-e5-small, posta no build)
AURORA_EMBEDDING_THREADS   = threads da inferência ONNX (padrão: 2), sem disputar a CPU
"""

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from aurora_backend.contexts.conversation.services.embedding_model.local_e5 import (
    MODEL_FILES,
    Encoder,
    LocalE5EmbeddingModel,
    load_fastembed_encoder,
)

DEFAULT_MODEL_DIR = Path("/app/models/multilingual-e5-small")
DEFAULT_THREADS = 2


class EmbeddingModelConfigurationError(ValueError):
    """Pasta do modelo incompleta ou configuração inválida; o app não deve subir assim."""


@dataclass(frozen=True)
class EmbeddingSettings:
    model_dir: Path
    threads: int = DEFAULT_THREADS

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "EmbeddingSettings":
        model_dir = env.get("AURORA_EMBEDDING_MODEL_DIR", "").strip() or str(DEFAULT_MODEL_DIR)
        raw_threads = env.get("AURORA_EMBEDDING_THREADS", "").strip() or str(DEFAULT_THREADS)
        try:
            threads = int(raw_threads)
        except ValueError as exc:
            raise EmbeddingModelConfigurationError(
                f"AURORA_EMBEDDING_THREADS inválido: {raw_threads!r}"
            ) from exc
        if threads < 1:
            raise EmbeddingModelConfigurationError("AURORA_EMBEDDING_THREADS deve ser ≥ 1")
        return cls(model_dir=Path(model_dir), threads=threads)


def create_embedding_model(
    settings: EmbeddingSettings,
    load_encoder: Callable[[Path, int], Encoder] = load_fastembed_encoder,
) -> LocalE5EmbeddingModel:
    missing = [name for name in MODEL_FILES if not (settings.model_dir / name).is_file()]
    if missing:
        raise EmbeddingModelConfigurationError(
            f"modelo de embeddings incompleto em {settings.model_dir}: faltam {missing}. "
            "Rode scripts/download_embedding_model.py"
        )
    return LocalE5EmbeddingModel(load_encoder(settings.model_dir, settings.threads))
