"""Contrato da porta VectorIndex, igual para memória e Mongo.

O Mongo real só roda com AURORA_TEST_MONGODB_URI (marcador `integration`).
"""

import asyncio
import math
import os
import uuid
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest
from pymongo import AsyncMongoClient

from aurora_backend.shared.persistence.vector_index import (
    CollectionNotFoundError,
    InMemoryVectorIndex,
    VectorIndex,
    VectorIndexError,
    VectorIndexUnavailableError,
    VectorRecord,
)
from aurora_backend.shared.persistence.vector_index.mongo import (
    COLLECTIONS,
    VECTORS,
    MongoVectorIndex,
)

MONGODB_URI = os.environ.get("AURORA_TEST_MONGODB_URI", "")
needs_mongo = [
    pytest.mark.integration,
    pytest.mark.skipif(not MONGODB_URI, reason="AURORA_TEST_MONGODB_URI não definida"),
]


def run(awaitable: Awaitable[Any]) -> Any:
    return asyncio.run(awaitable)


def unit(*values: float) -> tuple[float, ...]:
    norm = math.sqrt(sum(value * value for value in values))
    return tuple(value / norm for value in values)


@pytest.fixture
def mongo_database() -> Iterator[str]:
    """Banco próprio de cada teste, apagado no fim; nunca o banco `aurora`."""
    database = f"aurora_test_{uuid.uuid4().hex[:12]}"
    yield database
    if MONGODB_URI:

        async def drop() -> None:
            async with AsyncMongoClient(MONGODB_URI) as client:
                await client.drop_database(database)

        run(drop())


@pytest.fixture(
    params=[
        "memory",
        pytest.param("mongo", marks=needs_mongo),
    ]
)
def index_factory(
    request: pytest.FixtureRequest, mongo_database: str
) -> Iterator[Callable[[], Awaitable[Any]]]:
    async def memory() -> InMemoryVectorIndex:
        return InMemoryVectorIndex()

    async def mongo() -> VectorIndex:
        return MongoVectorIndex(AsyncMongoClient(MONGODB_URI)[mongo_database])

    yield memory if request.param == "memory" else mongo


@pytest.fixture
def name() -> str:
    # Nome único: os testes não colidem nem dependem de limpeza anterior.
    return f"kb_test_{uuid.uuid4().hex[:12]}"


def scenario(
    index_factory: Callable[[], Awaitable[Any]],
    body: Callable[[VectorIndex], Awaitable[Any]],
    name: str,
) -> Any:
    async def go() -> Any:
        index = await index_factory()
        try:
            return await body(index)
        finally:
            if name in await index.list_collections():
                await index.delete_collection(name)

    return run(go())


RECORDS = (
    VectorRecord("lei#147b", unit(1, 0, 0), {"internal": False, "kind": "official_text"}),
    VectorRecord("lei#sinal", unit(0, 1, 0), {"internal": False, "kind": "official_text"}),
    VectorRecord("catalogo#x", unit(0.9, 0.1, 0), {"internal": True, "kind": "summary"}),
)


def test_query_orders_by_cosine_similarity(index_factory, name) -> None:
    async def body(index: VectorIndex) -> Any:
        await index.ensure_collection(name, 3)
        await index.upsert(name, RECORDS)
        return await index.query(name, unit(1, 0.05, 0), limit=3)

    matches = scenario(index_factory, body, name)

    assert [match.id for match in matches] == ["lei#147b", "catalogo#x", "lei#sinal"]
    assert matches[0].similarity == pytest.approx(0.9988, abs=1e-3)
    assert matches[0].metadata == {"internal": False, "kind": "official_text"}


def test_query_filters_by_metadata_and_limit(index_factory, name) -> None:
    async def body(index: VectorIndex) -> Any:
        await index.ensure_collection(name, 3)
        await index.upsert(name, RECORDS)
        single = await index.query(name, unit(1, 0, 0), limit=1, where={"internal": False})
        both = await index.query(
            name, unit(1, 0, 0), limit=5, where={"internal": False, "kind": "official_text"}
        )
        return single, both

    single, both = scenario(index_factory, body, name)

    assert [match.id for match in single] == ["lei#147b"]
    assert {match.id for match in both} == {"lei#147b", "lei#sinal"}


def test_upsert_replaces_and_get_returns_vectors_in_requested_order(index_factory, name) -> None:
    async def body(index: VectorIndex) -> Any:
        await index.ensure_collection(name, 3)
        await index.upsert(name, RECORDS)
        await index.upsert(name, (VectorRecord("lei#147b", unit(0, 0, 1), {"internal": False}),))
        return await index.get(name, ("lei#sinal", "nao-existe", "lei#147b")), await index.count(
            name
        )

    records, count = scenario(index_factory, body, name)

    assert count == 3
    assert [record.id for record in records] == ["lei#sinal", "lei#147b"]
    assert records[1].vector == pytest.approx(unit(0, 0, 1))
    assert records[1].metadata == {"internal": False}


def test_delete_records_and_collection(index_factory, name) -> None:
    async def body(index: VectorIndex) -> Any:
        await index.ensure_collection(name, 3)
        await index.upsert(name, RECORDS)
        await index.delete(name, ("lei#sinal",))
        remaining = await index.count(name)
        await index.delete_collection(name)
        with pytest.raises(CollectionNotFoundError):
            await index.count(name)
        return remaining, name in await index.list_collections()

    remaining, listed = scenario(index_factory, body, name)

    assert remaining == 2
    assert listed is False


def test_ensure_collection_is_idempotent_and_checks_dimensions(index_factory, name) -> None:
    async def body(index: VectorIndex) -> Any:
        await index.ensure_collection(name, 3)
        await index.upsert(name, RECORDS)
        await index.ensure_collection(name, 3)
        count = await index.count(name)
        with pytest.raises(VectorIndexError):
            await index.ensure_collection(name, 4)
        with pytest.raises(VectorIndexError):
            await index.upsert(name, (VectorRecord("x", (1.0, 0.0)),))
        with pytest.raises(VectorIndexError):
            await index.query(name, (1.0, 0.0), limit=1)
        return count

    assert scenario(index_factory, body, name) == 3


@pytest.mark.parametrize("bad_name", ["", "KB", "kb-v0.04", "1kb", "kb v0"])
def test_invalid_collection_names_are_rejected(bad_name: str) -> None:
    with pytest.raises(VectorIndexError):
        run(InMemoryVectorIndex().ensure_collection(bad_name, 3))


def test_missing_collection_is_reported() -> None:
    with pytest.raises(CollectionNotFoundError):
        run(InMemoryVectorIndex().query("kb_none", (1.0,), limit=1))


def test_invalid_metadata_type_is_rejected() -> None:
    async def body() -> None:
        index = InMemoryVectorIndex()
        await index.ensure_collection("kb_meta", 1)
        await index.upsert("kb_meta", (VectorRecord("x", (1.0,), {"tags": ["a"]}),))  # type: ignore[dict-item]

    with pytest.raises(VectorIndexError):
        run(body())


# --- só do Mongo ----------------------------------------------------------------------


def mongo_scenario(database: str, body: Callable[[Any], Awaitable[Any]]) -> Any:
    async def go() -> Any:
        async with AsyncMongoClient(MONGODB_URI) as client:
            return await body(client[database])

    return run(go())


def _mongo_test(function: Callable[..., None]) -> Callable[..., None]:
    for mark in needs_mongo:
        function = mark(function)
    return function


@_mongo_test
def test_mongo_query_sees_every_write_even_from_another_process(mongo_database: str) -> None:
    async def body(database: Any) -> Any:
        chat, script = MongoVectorIndex(database), MongoVectorIndex(database)
        await chat.ensure_collection("kb_draft", 3)
        await chat.upsert("kb_draft", RECORDS)
        seen = [await chat.query("kb_draft", unit(1, 0, 0), limit=1)]
        await script.upsert("kb_draft", (VectorRecord("novo", unit(1, 0, 0)),))
        await script.delete("kb_draft", ("lei#147b",))
        seen.append(await chat.query("kb_draft", unit(1, 0, 0), limit=1))
        await script.delete_collection("kb_draft")
        await script.ensure_collection("kb_draft", 3)
        seen.append(await chat.query("kb_draft", unit(1, 0, 0), limit=1))
        return [[match.id for match in matches] for matches in seen]

    assert mongo_scenario(mongo_database, body) == [["lei#147b"], ["novo"], []]


@_mongo_test
def test_mongo_reads_vectors_again_only_after_a_write(
    mongo_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aurora_backend.shared.persistence.vector_index import mongo as adapter

    loads: list[int] = []
    build = adapter._build_matrix
    monkeypatch.setattr(
        adapter, "_build_matrix", lambda stamp, found: loads.append(1) or build(stamp, found)
    )

    async def body(database: Any) -> None:
        index = MongoVectorIndex(database)
        await index.ensure_collection("kb_draft", 3)
        await index.upsert("kb_draft", RECORDS)
        await asyncio.gather(*(index.query("kb_draft", unit(1, 0, 0), 1) for _ in range(5)))
        assert len(loads) == 1
        await index.upsert("kb_draft", RECORDS[:1])
        await index.query("kb_draft", unit(1, 0, 0), 1)
        assert len(loads) == 2

    mongo_scenario(mongo_database, body)


@_mongo_test
def test_mongo_collections_do_not_mix_and_leftovers_are_dropped(mongo_database: str) -> None:
    async def body(database: Any) -> Any:
        index = MongoVectorIndex(database)
        for name in ("kb_draft", "kb_v0_03"):
            await index.ensure_collection(name, 3)
            await index.upsert(name, RECORDS)
        await index.delete("kb_draft", ("lei#147b",))
        kept = await index.count("kb_v0_03")
        # Exclusão interrompida: o registro da coleção saiu, os vetores ficaram.
        await database[COLLECTIONS].delete_one({"_id": "kb_draft"})
        await index.ensure_collection("kb_draft", 3)
        return kept, await index.count("kb_draft"), await database[VECTORS].count_documents({})

    assert mongo_scenario(mongo_database, body) == (3, 0, 3)


def test_mongo_down_is_fail_closed_without_leaking_the_uri() -> None:
    async def body() -> None:
        uri = "mongodb://app:segredo@127.0.0.1:9/?serverSelectionTimeoutMS=300"
        async with AsyncMongoClient(uri) as client:
            await MongoVectorIndex(client["aurora"]).query("kb_draft", (1.0,), limit=1)

    with pytest.raises(VectorIndexUnavailableError) as error:
        run(body())
    assert "127.0.0.1" not in str(error.value)
    assert "segredo" not in str(error.value)
