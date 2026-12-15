"""Contrato da porta VectorIndex, igual para o índice em memória e para o Chroma.

O Chroma real só roda com AURORA_TEST_CHROMA_URL definida (marcador `integration`):
    AURORA_TEST_CHROMA_URL=http://localhost:18000 uv run python -m pytest -m integration
"""

import asyncio
import math
import os
import uuid
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import chromadb
import pytest

from aurora_backend.shared.persistence.vector_index import (
    CollectionNotFoundError,
    InMemoryVectorIndex,
    VectorIndex,
    VectorIndexError,
    VectorIndexUnavailableError,
    VectorRecord,
)
from aurora_backend.shared.persistence.vector_index.chroma import (
    ChromaConfigurationError,
    chroma_url_from_env,
    connect_chroma,
)

CHROMA_URL = os.environ.get("AURORA_TEST_CHROMA_URL", "")


def run(awaitable: Awaitable[Any]) -> Any:
    return asyncio.run(awaitable)


def unit(*values: float) -> tuple[float, ...]:
    norm = math.sqrt(sum(value * value for value in values))
    return tuple(value / norm for value in values)


@pytest.fixture(
    params=[
        "memory",
        pytest.param(
            "chroma",
            marks=[
                pytest.mark.integration,
                pytest.mark.skipif(not CHROMA_URL, reason="AURORA_TEST_CHROMA_URL não definida"),
            ],
        ),
    ]
)
def index_factory(request: pytest.FixtureRequest) -> Iterator[Callable[[], Awaitable[Any]]]:
    async def memory() -> InMemoryVectorIndex:
        return InMemoryVectorIndex()

    async def chroma() -> VectorIndex:
        return await connect_chroma({"AURORA_CHROMA_URL": CHROMA_URL})

    yield memory if request.param == "memory" else chroma


@pytest.fixture
def name() -> str:
    # Nome único: os testes do Chroma real não colidem nem dependem de limpeza anterior.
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


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("http://chroma:8000", ("chroma", 8000, False)),
        ("http://localhost:18000/", ("localhost", 18000, False)),
        ("https://vetores.exemplo", ("vetores.exemplo", 443, True)),
    ],
)
def test_chroma_url_parsing(value: str, expected: tuple[str, int, bool]) -> None:
    assert chroma_url_from_env({"AURORA_CHROMA_URL": value}) == expected


@pytest.mark.parametrize("value", ["", "chroma:8000", "ftp://chroma"])
def test_invalid_chroma_url_prevents_startup(value: str) -> None:
    with pytest.raises(ChromaConfigurationError):
        chroma_url_from_env({"AURORA_CHROMA_URL": value})


def test_unreachable_chroma_is_fail_closed() -> None:
    with pytest.raises(VectorIndexUnavailableError):
        run(connect_chroma({"AURORA_CHROMA_URL": "http://127.0.0.1:9"}, attempts=1))


def test_connect_retries_while_chroma_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class Client:
        async def heartbeat(self) -> int:
            return 1

    async def fake_client(**_: Any) -> Client:
        calls.append("tentativa")
        if len(calls) < 3:
            raise ConnectionRefusedError("ainda subindo")
        return Client()

    monkeypatch.setattr(chromadb, "AsyncHttpClient", fake_client)

    index = run(connect_chroma({"AURORA_CHROMA_URL": "http://chroma:8000"}, delay_seconds=0))

    assert len(calls) == 3
    assert index is not None
