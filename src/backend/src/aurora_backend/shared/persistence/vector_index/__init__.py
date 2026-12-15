"""Índice vetorial (porta) com adaptadores Chroma e em memória."""

from aurora_backend.shared.persistence.vector_index.memory import InMemoryVectorIndex
from aurora_backend.shared.persistence.vector_index.port import (
    CollectionNotFoundError,
    Metadata,
    Vector,
    VectorIndex,
    VectorIndexError,
    VectorIndexUnavailableError,
    VectorMatch,
    VectorRecord,
)

__all__ = [
    "CollectionNotFoundError",
    "InMemoryVectorIndex",
    "Metadata",
    "Vector",
    "VectorIndex",
    "VectorIndexError",
    "VectorIndexUnavailableError",
    "VectorMatch",
    "VectorRecord",
]
