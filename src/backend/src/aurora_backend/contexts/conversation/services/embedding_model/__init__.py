"""Porta de embeddings com modelo local (GU-09) e fábrica por ambiente."""

from aurora_backend.contexts.conversation.services.embedding_model.factory import (
    EmbeddingModelConfigurationError,
    EmbeddingSettings,
    create_embedding_model,
)
from aurora_backend.contexts.conversation.services.embedding_model.port import (
    EmbeddingModel,
    EmbeddingModelUnavailableError,
    Vector,
)

__all__ = [
    "EmbeddingModel",
    "EmbeddingModelConfigurationError",
    "EmbeddingModelUnavailableError",
    "EmbeddingSettings",
    "Vector",
    "create_embedding_model",
]
