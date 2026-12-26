"""Adaptador MongoDB da porta VectorIndex: vetores no Mongo, semelhança no backend.

O MongoDB Community sozinho não busca por semelhança (o `$vectorSearch` exige o processo
`mongot`). A base é pequena, então o backend lê os vetores da coleção, guarda-os em
memória numa matriz e compara a consulta com todos (cosseno exato).

- `vector_collections`: um registro por coleção (`kb_draft`, `kb_v0_03`, …), com a
  dimensão e o `stamp`, trocado depois de cada escrita;
- `chunk_vectors`: um registro por vetor, em binário `float32` (BSON Vector).

Cada consulta lê o `stamp` e só recarrega a matriz se ele mudou, também quando quem
escreveu foi outro processo (`scripts/rebuild_vector_index.py`).
"""

import asyncio
import uuid
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Any

import numpy as np
from bson.binary import Binary, BinaryVectorDtype
from numpy.typing import NDArray
from pymongo import ReplaceOne
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError, PyMongoError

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

Document = dict[str, Any]
VECTORS = "chunk_vectors"
COLLECTIONS = "vector_collections"
# O chat consulta só a versão ativa; a segunda vaga cobre a troca de versão.
CACHED_COLLECTIONS = 2


@dataclass(frozen=True)
class _Matrix:
    stamp: str
    ids: tuple[str, ...]
    metadata: tuple[Metadata, ...]
    vectors: NDArray[np.float32]  # uma linha por vetor, com norma 1


class MongoVectorIndex:
    def __init__(self, database: AsyncDatabase[Document]):
        self._vectors = database[VECTORS]
        self._collections = database[COLLECTIONS]
        self._cache: dict[str, _Matrix] = {}
        self._load_lock = asyncio.Lock()

    async def ensure_collection(self, name: str, dimensions: int) -> None:
        validate_collection_name(name)
        found = await _call(self._collections.find_one({"_id": name}))
        if found is None:
            # Sobras de uma exclusão interrompida não podem entrar na coleção nova.
            await _call(self._vectors.delete_many({"collection": name}))
            try:
                await _call(
                    self._collections.insert_one(
                        {"_id": name, "dimensions": dimensions, "stamp": _new_stamp()}
                    )
                )
                return
            except DuplicateKeyError:  # criada por outra chamada neste intervalo
                found = await self._collection(name)
        if found["dimensions"] != dimensions:
            raise VectorIndexError(
                f"{name}: coleção com {found['dimensions']} dimensões, pedido {dimensions}"
            )

    async def upsert(self, name: str, records: tuple[VectorRecord, ...]) -> None:
        collection = await self._collection(name)
        validate_records(records, collection["dimensions"])
        if not records:
            return
        operations = [
            ReplaceOne({"_id": _key(name, record.id)}, _vector_doc(name, record), upsert=True)
            for record in records
        ]
        try:
            await _call(self._vectors.bulk_write(operations, ordered=True))
        finally:
            await self._touch(name)

    async def get(self, name: str, ids: tuple[str, ...]) -> tuple[VectorRecord, ...]:
        await self._collection(name)
        if not ids:
            return ()
        keys = [_key(name, record_id) for record_id in ids]
        found = await _call(self._vectors.find({"_id": {"$in": keys}}).to_list())
        by_id = {
            item["record_id"]: VectorRecord(
                item["record_id"],
                tuple(float(value) for value in _array(item["vector"])),
                item["metadata"],
            )
            for item in found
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
        if len(vector) != collection["dimensions"]:
            raise VectorIndexError(f"consulta com {len(vector)} dimensões")
        if limit <= 0:
            return ()
        matrix = await self._matrix(name, collection["stamp"])
        rows = [
            row
            for row, metadata in enumerate(matrix.metadata)
            if all(metadata.get(key) == value for key, value in (where or {}).items())
        ]
        if not rows:
            return ()
        similarities = matrix.vectors[rows] @ _normalized(np.asarray([vector], np.float32))[0]
        best = np.argsort(-similarities, kind="stable")[:limit]
        return tuple(
            VectorMatch(
                matrix.ids[rows[position]],
                float(similarities[position]),
                matrix.metadata[rows[position]],
            )
            for position in best
        )

    async def count(self, name: str) -> int:
        await self._collection(name)
        return await _call(self._vectors.count_documents({"collection": name}))

    async def delete(self, name: str, ids: tuple[str, ...]) -> None:
        await self._collection(name)
        if not ids:
            return
        keys = [_key(name, record_id) for record_id in ids]
        try:
            await _call(self._vectors.delete_many({"_id": {"$in": keys}}))
        finally:
            await self._touch(name)

    async def delete_collection(self, name: str) -> None:
        # O registro sai primeiro: ninguém vê uma coleção pela metade.
        result = await _call(self._collections.delete_one({"_id": name}))
        self._cache.pop(name, None)
        if result.deleted_count == 0:
            raise CollectionNotFoundError(name)
        await _call(self._vectors.delete_many({"collection": name}))

    async def list_collections(self) -> tuple[str, ...]:
        found = await _call(self._collections.find({}, {"_id": 1}).to_list())
        return tuple(sorted(item["_id"] for item in found))

    async def _collection(self, name: str) -> Document:
        found = await _call(self._collections.find_one({"_id": name}))
        if found is None:
            raise CollectionNotFoundError(name)
        return found

    async def _touch(self, name: str) -> None:
        await _call(self._collections.update_one({"_id": name}, {"$set": {"stamp": _new_stamp()}}))

    async def _matrix(self, name: str, stamp: str) -> _Matrix:
        """Matriz da coleção. O `stamp` é lido antes dos vetores: se alguém escrever
        durante a leitura, ele muda e a próxima consulta recarrega."""
        cached = self._cache.get(name)
        if cached is not None and cached.stamp == stamp:
            return cached
        async with self._load_lock:
            cached = self._cache.get(name)
            if cached is not None and cached.stamp == stamp:
                return cached
            found = await _call(
                self._vectors.find({"collection": name}).sort("record_id", 1).to_list()
            )
            matrix = await asyncio.to_thread(_build_matrix, stamp, found)
            self._cache.pop(name, None)
            self._cache[name] = matrix
            while len(self._cache) > CACHED_COLLECTIONS:
                self._cache.pop(next(iter(self._cache)))
            return matrix


async def _call[T](awaitable: Awaitable[T]) -> T:
    try:
        return await awaitable
    except DuplicateKeyError:
        raise
    except PyMongoError as exc:
        # Só o tipo do erro: a mensagem do pymongo pode citar o endereço do banco.
        raise VectorIndexUnavailableError(f"falha no Mongo ({type(exc).__name__})") from None


def _new_stamp() -> str:
    return uuid.uuid4().hex


def _key(name: str, record_id: str) -> str:
    return f"{name}:{record_id}"


def _vector_doc(name: str, record: VectorRecord) -> Document:
    return {
        "_id": _key(name, record.id),
        "collection": name,
        "record_id": record.id,
        "vector": Binary.from_vector(list(record.vector), BinaryVectorDtype.FLOAT32),
        "metadata": dict(record.metadata),
    }


def _array(vector: Binary) -> NDArray[np.float32]:
    return np.asarray(vector.as_vector().data, dtype=np.float32)


def _build_matrix(stamp: str, found: list[Document]) -> _Matrix:
    vectors = (
        _normalized(np.stack([_array(item["vector"]) for item in found]))
        if found
        else np.empty((0, 0), dtype=np.float32)
    )
    return _Matrix(
        stamp,
        tuple(item["record_id"] for item in found),
        tuple(item["metadata"] for item in found),
        vectors,
    )


def _normalized(vectors: NDArray[np.float32]) -> NDArray[np.float32]:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.where(norms == 0, 1, norms)
