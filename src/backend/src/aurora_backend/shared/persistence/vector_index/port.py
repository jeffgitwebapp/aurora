"""Porta do índice vetorial: coleções de vetores com busca por similaridade de cosseno.

O índice é **derivado**: o texto e os metadados completos dos trechos ficam em `chunks`,
e tudo aqui pode ser reconstruído a partir deles. Cada versão publicada da base tem a sua
coleção (`kb_v0_04`, …) e os rascunhos ficam em `kb_draft` (seção 5.2 do plano).
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol

Vector = tuple[float, ...]
MetadataValue = str | int | float | bool
Metadata = Mapping[str, MetadataValue]

COLLECTION_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,62}$")


class VectorIndexUnavailableError(RuntimeError):
    """Índice fora do ar ou resposta inesperada (falha fechada → 503)."""


class VectorIndexError(ValueError):
    """Uso inválido: nome de coleção, dimensão ou metadado fora das regras."""


class CollectionNotFoundError(LookupError):
    """Coleção inexistente."""


@dataclass(frozen=True)
class VectorRecord:
    id: str
    vector: Vector
    metadata: Metadata = field(default_factory=dict)


@dataclass(frozen=True)
class VectorMatch:
    id: str
    similarity: float
    metadata: Metadata


class VectorIndex(Protocol):
    async def ensure_collection(self, name: str, dimensions: int) -> None:
        """Cria a coleção (cosseno) se não existir; dimensão diferente → VectorIndexError."""
        ...

    async def upsert(self, name: str, records: tuple[VectorRecord, ...]) -> None: ...

    async def get(self, name: str, ids: tuple[str, ...]) -> tuple[VectorRecord, ...]:
        """Registros existentes entre `ids` (os ausentes são ignorados)."""
        ...

    async def query(
        self,
        name: str,
        vector: Vector,
        limit: int,
        where: Metadata | None = None,
    ) -> tuple[VectorMatch, ...]:
        """Até `limit` registros mais parecidos, do mais para o menos parecido."""
        ...

    async def count(self, name: str) -> int: ...

    async def delete(self, name: str, ids: tuple[str, ...]) -> None: ...

    async def delete_collection(self, name: str) -> None: ...

    async def list_collections(self) -> tuple[str, ...]: ...


def validate_collection_name(name: str) -> None:
    if not COLLECTION_NAME_PATTERN.fullmatch(name):
        raise VectorIndexError(f"nome de coleção inválido: {name!r}")


def validate_records(records: tuple[VectorRecord, ...], dimensions: int) -> None:
    for record in records:
        if not record.id:
            raise VectorIndexError("registro sem id")
        if len(record.vector) != dimensions:
            raise VectorIndexError(
                f"{record.id}: vetor com {len(record.vector)} dimensões, esperado {dimensions}"
            )
        for key, value in record.metadata.items():
            if not isinstance(value, MetadataValue):
                raise VectorIndexError(f"{record.id}: metadado {key!r} com tipo inválido")
