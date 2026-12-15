"""Índice vetorial em memória: mesma semântica do Chroma, para testes e desenvolvimento."""

import math
from dataclasses import dataclass, field

from aurora_backend.shared.persistence.vector_index.port import (
    CollectionNotFoundError,
    Metadata,
    Vector,
    VectorIndexError,
    VectorMatch,
    VectorRecord,
    validate_collection_name,
    validate_records,
)


@dataclass
class _Collection:
    dimensions: int
    records: dict[str, VectorRecord] = field(default_factory=dict)


class InMemoryVectorIndex:
    def __init__(self) -> None:
        self._collections: dict[str, _Collection] = {}

    async def ensure_collection(self, name: str, dimensions: int) -> None:
        validate_collection_name(name)
        existing = self._collections.get(name)
        if existing is None:
            self._collections[name] = _Collection(dimensions)
        elif existing.dimensions != dimensions:
            raise VectorIndexError(
                f"{name}: coleção com {existing.dimensions} dimensões, pedido {dimensions}"
            )

    async def upsert(self, name: str, records: tuple[VectorRecord, ...]) -> None:
        collection = self._collection(name)
        validate_records(records, collection.dimensions)
        for record in records:
            collection.records[record.id] = record

    async def get(self, name: str, ids: tuple[str, ...]) -> tuple[VectorRecord, ...]:
        records = self._collection(name).records
        return tuple(records[record_id] for record_id in ids if record_id in records)

    async def query(
        self,
        name: str,
        vector: Vector,
        limit: int,
        where: Metadata | None = None,
    ) -> tuple[VectorMatch, ...]:
        collection = self._collection(name)
        if len(vector) != collection.dimensions:
            raise VectorIndexError(f"consulta com {len(vector)} dimensões")
        matches = [
            VectorMatch(record.id, _cosine(vector, record.vector), record.metadata)
            for record in collection.records.values()
            if all(record.metadata.get(key) == value for key, value in (where or {}).items())
        ]
        matches.sort(key=lambda match: match.similarity, reverse=True)
        return tuple(matches[: max(limit, 0)])

    async def count(self, name: str) -> int:
        return len(self._collection(name).records)

    async def delete(self, name: str, ids: tuple[str, ...]) -> None:
        records = self._collection(name).records
        for record_id in ids:
            records.pop(record_id, None)

    async def delete_collection(self, name: str) -> None:
        if self._collections.pop(name, None) is None:
            raise CollectionNotFoundError(name)

    async def list_collections(self) -> tuple[str, ...]:
        return tuple(sorted(self._collections))

    def _collection(self, name: str) -> _Collection:
        collection = self._collections.get(name)
        if collection is None:
            raise CollectionNotFoundError(name)
        return collection


def _cosine(left: Vector, right: Vector) -> float:
    norm = math.sqrt(math.fsum(a * a for a in left)) * math.sqrt(math.fsum(b * b for b in right))
    if norm == 0:
        return 0.0
    return math.fsum(a * b for a, b in zip(left, right, strict=True)) / norm
