"""Porta de embeddings, adaptador Gemini e fábrica por ambiente."""

from aurora_backend.contexts.conversation.services.embedding_model.factory import (
    EmbeddingModelConfigurationError,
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
    "Vector",
    "create_embedding_model",
]
