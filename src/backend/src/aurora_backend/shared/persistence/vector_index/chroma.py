"""Adaptador ChromaDB (servidor HTTP, `chromadb-client`) da porta VectorIndex.

AURORA_CHROMA_URL = http://chroma:8000 no compose (sem porta exposta; seção 5.7).

O servidor Chroma 1.x não tem autenticação própria: o isolamento vem da rede interna
do compose, onde só o backend o alcança. As coleções usam distância de cosseno; a
similaridade devolvida é `1 - distância`.
"""

import asyncio
import os
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import chromadb
import httpx
from chromadb.api.async_api import AsyncClientAPI, AsyncCollection
from chromadb.errors import ChromaError, NotFoundError

from aurora_backend.shared.persistence.vector_index.port import (
    CollectionNotFoundError,
    Metadata,
    Vector,
    VectorIndexError,
    VectorIndexUnavailableError,
    VectorMatch,
    VectorRecord,
    validate_collection_name,
    validate_records,
)

DIMENSIONS_KEY = "dimensions"
# Erros do servidor Chroma e de transporte do seu cliente HTTP (httpx, dependência do
# chromadb-client): servidor fora do ar vira httpx.RemoteProtocolError/ConnectError.
_TRANSPORT_ERRORS = (ChromaError, httpx.HTTPError, OSError, TimeoutError)


class ChromaConfigurationError(ValueError):
    """URL do Chroma ausente ou inválida; o app não deve subir assim."""


def chroma_url_from_env(env: Mapping[str, str] = os.environ) -> tuple[str, int, bool]:
    raw = env.get("AURORA_CHROMA_URL", "").strip()
    if not raw:
        raise ChromaConfigurationError("AURORA_CHROMA_URL não definida")
    parts = urlsplit(raw)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ChromaConfigurationError(f"AURORA_CHROMA_URL inválida: {raw!r}")
    return (
        parts.hostname,
        parts.port or (443 if parts.scheme == "https" else 8000),
        (parts.scheme == "https"),
    )


async def connect_chroma(
    env: Mapping[str, str] = os.environ,
    *,
    attempts: int = 15,
    delay_seconds: float = 2.0,
) -> "ChromaVectorIndex":
    """Conecta e confere o servidor; tenta de novo por até ~30 s enquanto ele sobe.

    A imagem do Chroma não tem ferramenta para `healthcheck` no compose, então o
    backend espera aqui; depois disso, a subida falha (fail-fast).
    """
    host, port, ssl = chroma_url_from_env(env)
    for attempt in range(1, max(attempts, 1) + 1):
        try:
            client = await chromadb.AsyncHttpClient(host=host, port=port, ssl=ssl)
            await client.heartbeat()
            return ChromaVectorIndex(client)
        except _TRANSPORT_ERRORS as exc:
            if attempt >= attempts:
                raise VectorIndexUnavailableError(f"Chroma indisponível em {host}:{port}") from exc
            await asyncio.sleep(delay_seconds)
    raise AssertionError("inalcançável")


class ChromaVectorIndex:
    def __init__(self, client: AsyncClientAPI):
        self._client = client

    async def ensure_collection(self, name: str, dimensions: int) -> None:
        validate_collection_name(name)
        collection = await self._call(
            self._client.get_or_create_collection(
                name,
                configuration={"hnsw": {"space": "cosine"}},
                metadata={DIMENSIONS_KEY: dimensions},
                embedding_function=None,
            )
        )
        existing = (collection.metadata or {}).get(DIMENSIONS_KEY)
        if existing != dimensions:
            raise VectorIndexError(f"{name}: coleção com {existing} dimensões, pedido {dimensions}")

    async def upsert(self, name: str, records: tuple[VectorRecord, ...]) -> None:
        if not records:
            return
        collection = await self._collection(name)
        validate_records(records, self._dimensions(collection))
        # O upsert do Chroma mescla metadados antigos; a porta substitui o registro inteiro.
        await self._call(collection.delete(ids=[record.id for record in records]))
        await self._call(
            collection.add(
                ids=[record.id for record in records],
                embeddings=[list(record.vector) for record in records],
                metadatas=[dict(record.metadata) or None for record in records],
            )
        )

    async def get(self, name: str, ids: tuple[str, ...]) -> tuple[VectorRecord, ...]:
        if not ids:
            return ()
        collection = await self._collection(name)
        result = await self._call(
            collection.get(ids=list(ids), include=["embeddings", "metadatas"])
        )
        by_id = {
            record_id: VectorRecord(
                record_id, tuple(float(value) for value in vector), dict(metadata or {})
            )
            for record_id, vector, metadata in zip(
                result["ids"], result["embeddings"], result["metadatas"], strict=True
            )
        }
        return tuple(by_id[record_id] for record_id in ids if record_id in by_id)

    async def query(
        self,
        name: str,
        vector: Vector,
        limit: int,
        where: Metadata | None = None,
    ) -> tuple[VectorMatch, ...]:
        collection = await self._collection(name)
        if len(vector) != self._dimensions(collection):
            raise VectorIndexError(f"consulta com {len(vector)} dimensões")
        if limit <= 0:
            return ()
        result = await self._call(
            collection.query(
                query_embeddings=[list(vector)],
                n_results=limit,
                where=_where(where),
                include=["distances", "metadatas"],
            )
        )
        return tuple(
            VectorMatch(record_id, 1.0 - float(distance), dict(metadata or {}))
            for record_id, distance, metadata in zip(
                result["ids"][0], result["distances"][0], result["metadatas"][0], strict=True
            )
        )

    async def count(self, name: str) -> int:
        return await self._call((await self._collection(name)).count())

    async def delete(self, name: str, ids: tuple[str, ...]) -> None:
        if ids:
            await self._call((await self._collection(name)).delete(ids=list(ids)))

    async def delete_collection(self, name: str) -> None:
        await self._call(self._client.delete_collection(name))

    async def list_collections(self) -> tuple[str, ...]:
        collections = await self._call(self._client.list_collections())
        return tuple(sorted(collection.name for collection in collections))

    async def _collection(self, name: str) -> AsyncCollection:
        return await self._call(self._client.get_collection(name, embedding_function=None))

    @staticmethod
    def _dimensions(collection: AsyncCollection) -> int:
        dimensions = (collection.metadata or {}).get(DIMENSIONS_KEY)
        if not isinstance(dimensions, int):
            raise VectorIndexUnavailableError(f"{collection.name}: coleção sem dimensão registrada")
        return dimensions

    @staticmethod
    async def _call(awaitable: Any) -> Any:
        try:
            return await awaitable
        except NotFoundError as exc:
            raise CollectionNotFoundError(str(exc)) from exc
        except _TRANSPORT_ERRORS as exc:
            raise VectorIndexUnavailableError("falha no Chroma") from exc


def _where(where: Metadata | None) -> dict[str, Any] | None:
    if not where:
        return None
    clauses = [{key: value} for key, value in where.items()]
    return clauses[0] if len(clauses) == 1 else {"$and": clauses}
