"""Persistência no Mongo: configuração, índices, subida/desligamento e falha fechada.

O Mongo real só roda com AURORA_TEST_MONGODB_URI definida (marcador `integration`):
    AURORA_TEST_MONGODB_URI=mongodb://root:senha@localhost:27018/?authSource=admin \
        uv run python -m pytest -m integration
Cada teste usa um banco próprio (`aurora_test_<id>`), apagado no fim.
"""

import asyncio
import logging
import os
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import DuplicateKeyError

from aurora_backend.contexts.access.services.access import InMemoryAccessRepository
from aurora_backend.lifespan import infrastructure_lifespan
from aurora_backend.main import create_app
from aurora_backend.shared.persistence.mongo import (
    DEFAULT_DATABASE,
    INDEXES,
    MongoConfigurationError,
    MongoConnection,
    MongoSettings,
    MongoUnavailableError,
    connect_mongo,
    ensure_indexes,
)

MONGODB_URI = os.environ.get("AURORA_TEST_MONGODB_URI", "")


# --- configuração -------------------------------------------------------------------


def test_without_uri_persistence_is_off() -> None:
    assert MongoSettings.from_env({}) is None
    assert MongoSettings.from_env({"AURORA_MONGODB_URI": "  "}) is None


def test_settings_default_database_and_override() -> None:
    uri = "mongodb://app:segredo@mongo:27017/aurora?authSource=aurora"

    assert MongoSettings.from_env({"AURORA_MONGODB_URI": uri}) == MongoSettings(uri, "aurora")
    assert MongoSettings.from_env(
        {"AURORA_MONGODB_URI": uri, "AURORA_MONGODB_DATABASE": "aurora_dev"}
    ) == MongoSettings(uri, "aurora_dev")
    assert DEFAULT_DATABASE == "aurora"


def test_settings_never_show_the_uri() -> None:
    settings = MongoSettings("mongodb://app:segredo@mongo:27017", "aurora")

    assert "segredo" not in repr(settings)


@pytest.mark.parametrize(
    "env",
    [
        {"AURORA_MONGODB_URI": "http://mongo:27017"},
        {"AURORA_MONGODB_URI": "mongodb://mongo", "AURORA_MONGODB_DATABASE": "Aurora"},
        {"AURORA_MONGODB_URI": "mongodb://mongo", "AURORA_MONGODB_DATABASE": "aurora-dev"},
    ],
)
def test_invalid_settings_prevent_startup(env: dict[str, str]) -> None:
    with pytest.raises(MongoConfigurationError):
        MongoSettings.from_env(env)


def test_unreachable_mongo_is_fail_closed_without_leaking_the_uri() -> None:
    settings = MongoSettings("mongodb://app:segredo@127.0.0.1:9/?serverSelectionTimeoutMS=300")

    with pytest.raises(MongoUnavailableError) as error:
        asyncio.run(connect_mongo(settings))

    assert "segredo" not in str(error.value)
    assert error.value.__cause__ is None


# --- índices --------------------------------------------------------------------------


def test_index_plan_matches_the_collections_of_the_plan() -> None:
    by_name = {spec.name: spec for spec in INDEXES}

    assert len(by_name) == len(INDEXES)
    assert {spec.collection for spec in INDEXES} == {
        "users",
        "permissions",
        "reporter_records",
        "documents",
        "chunks",
        "kb_versions",
        "audit_log",
    }
    assert by_name["users_login_unique"].unique
    assert by_name["permissions_login_unique"].unique
    assert by_name["kb_versions_single_active"].unique
    assert by_name["kb_versions_single_active"].partial_filter == {"active": True}


class RecordingCollection:
    def __init__(self, calls: list[tuple[str, Any, dict[str, Any]]], name: str):
        self.calls = calls
        self.name = name

    async def create_index(self, keys: Any, **options: Any) -> str:
        self.calls.append((self.name, keys, options))
        return options["name"]


class RecordingDatabase:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any, dict[str, Any]]] = []

    def __getitem__(self, name: str) -> RecordingCollection:
        return RecordingCollection(self.calls, name)


def test_ensure_indexes_creates_every_index_with_fixed_names() -> None:
    database = RecordingDatabase()

    created = asyncio.run(ensure_indexes(database))  # type: ignore[arg-type]

    assert created == tuple(spec.name for spec in INDEXES)
    active = next(call for call in database.calls if call[2]["name"].endswith("single_active"))
    assert active[2]["partialFilterExpression"] == {"active": True}


# --- subida e desligamento do app ----------------------------------------------------


async def no_vector_search() -> None:
    return None


async def memory_access(_: object) -> InMemoryAccessRepository:
    return InMemoryAccessRepository()


def test_app_starts_without_mongo_as_before(caplog: pytest.LogCaptureFixture) -> None:
    app = create_app(
        lifespan=infrastructure_lifespan(lambda: None, load_vector_search=no_vector_search)
    )

    with caplog.at_level(logging.INFO, logger="uvicorn.error.aurora"), TestClient(app) as client:
        assert app.state.mongo is None
        assert client.get("/docs").status_code == 200

    assert "desligado" in caplog.text


class FakeConnection:
    def __init__(self) -> None:
        self.database = RecordingDatabase()
        self.closed = False

    async def close(self) -> None:
        self.closed = True


def test_app_opens_mongo_checks_indexes_and_closes_on_shutdown(
    caplog: pytest.LogCaptureFixture,
) -> None:
    connection = FakeConnection()
    settings = MongoSettings("mongodb://app:segredo@mongo:27017", "aurora")

    async def connect(_: MongoSettings) -> MongoConnection:
        return connection  # type: ignore[return-value]

    app = create_app(
        lifespan=infrastructure_lifespan(lambda: settings, connect, no_vector_search, memory_access)
    )
    with caplog.at_level(logging.INFO, logger="uvicorn.error.aurora"), TestClient(app):
        assert app.state.mongo is connection
        assert len(connection.database.calls) == len(INDEXES)

    assert connection.closed
    assert "banco aurora conectado" in caplog.text
    assert "segredo" not in caplog.text


def test_app_does_not_start_when_mongo_is_down() -> None:
    async def connect(_: MongoSettings) -> MongoConnection:
        raise MongoUnavailableError("Mongo indisponível")

    settings = MongoSettings("mongodb://mongo:27017")
    app = create_app(
        lifespan=infrastructure_lifespan(lambda: settings, connect, no_vector_search, memory_access)
    )

    with pytest.raises(MongoUnavailableError), TestClient(app):
        pass


# --- Mongo real -----------------------------------------------------------------------


async def _test_connection() -> AsyncIterator[MongoConnection]:
    database = f"aurora_test_{uuid.uuid4().hex[:12]}"
    connection = await connect_mongo(MongoSettings(MONGODB_URI, database))
    try:
        yield connection
    finally:
        await connection.client.drop_database(database)
        await connection.close()


@pytest.mark.integration
@pytest.mark.skipif(not MONGODB_URI, reason="AURORA_TEST_MONGODB_URI não definida")
def test_real_mongo_indexes_are_idempotent_and_enforce_rules() -> None:
    async def body() -> dict[str, Any]:
        async for connection in _test_connection():
            database = connection.database
            first = await ensure_indexes(database)
            second = await ensure_indexes(database)
            assert first == second

            await database.users.insert_one({"login": "jjs@cesar.school"})
            with pytest.raises(DuplicateKeyError):
                await database.users.insert_one({"login": "jjs@cesar.school"})

            await database.kb_versions.insert_one({"_id": "v0.03", "active": True})
            await database.kb_versions.insert_one({"_id": "v0.02", "active": False})
            await database.kb_versions.insert_one({"_id": "v0.01", "active": False})
            with pytest.raises(DuplicateKeyError):
                await database.kb_versions.insert_one({"_id": "v0.04", "active": True})

            return {
                name: await database[name].index_information()
                for name in {spec.collection for spec in INDEXES}
            }
        raise AssertionError("conexão não aberta")

    information = asyncio.run(body())

    for spec in INDEXES:
        assert spec.name in information[spec.collection]
