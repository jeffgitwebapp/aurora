"""Relatora no banco (G2/T7): conta no acesso, registros cifrados, sobrevive ao reinício.

Com AURORA_TEST_MONGODB_URI, os mesmos cenários rodam no Mongo real (banco próprio,
apagado no fim) e conferem que nenhum texto da relatora aparece em claro no banco.
"""

import asyncio
import os
import uuid
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest
from bson import json_util
from cryptography.exceptions import InvalidTag
from fastapi.testclient import TestClient

from aurora_backend.contexts.access.services.access import (
    AccessRepository,
    Flag,
    InMemoryAccessRepository,
    PermissionStatus,
    UserKind,
)
from aurora_backend.contexts.access.services.access.bootstrap import BOOTSTRAP_ADMIN_LOGIN
from aurora_backend.contexts.access.services.access.mongo_repository import (
    MongoAccessRepository,
)
from aurora_backend.contexts.accounts.services.accounts.models import (
    InvalidCredentialsError,
    InvalidSessionError,
    NicknameTakenError,
    SavedMessage,
    TrustedContact,
)
from aurora_backend.contexts.accounts.services.accounts.mongo_records import (
    MongoReporterRecords,
)
from aurora_backend.contexts.accounts.services.accounts.records import (
    InMemoryReporterRecords,
    RecordKind,
    ReporterRecord,
    ReporterRecords,
)
from aurora_backend.contexts.accounts.services.accounts.service import AccountService
from aurora_backend.lifespan import infrastructure_lifespan
from aurora_backend.main import create_app
from aurora_backend.shared.persistence.mongo import MongoSettings, connect_mongo, ensure_indexes

MONGODB_URI = os.environ.get("AURORA_TEST_MONGODB_URI", "")
PASSWORD = "senhaDaLua2026"
SECRETS = ("Relato confidencial", "Diário secreto", "Anotação sigilosa", "Ana Prima", "81988887777")
MESSAGES = (
    SavedMessage("user", "Relato confidencial sobre a casa"),
    SavedMessage("assistant", "Estou aqui com você."),
)

Storage = tuple[AccessRepository, ReporterRecords, Callable[[], Awaitable[str]]]
Runner = Callable[[Callable[[Storage], Awaitable[Any]]], Any]


@pytest.fixture(
    params=[
        "memory",
        pytest.param(
            "mongo",
            marks=[
                pytest.mark.integration,
                pytest.mark.skipif(not MONGODB_URI, reason="AURORA_TEST_MONGODB_URI não definida"),
            ],
        ),
    ]
)
def scenario(
    request: pytest.FixtureRequest,
) -> Callable[[Callable[[Storage], Awaitable[Any]]], Any]:
    """Roda o corpo com (acesso, registros, dump do banco em texto)."""

    def run(body: Callable[[Storage], Awaitable[Any]]) -> Any:
        async def go() -> Any:
            if request.param == "memory":
                access = InMemoryAccessRepository()
                records = InMemoryReporterRecords()

                async def dump_memory() -> str:
                    return repr((access._users, access._permissions, records.records))

                return await body((access, records, dump_memory))
            name = f"aurora_test_{uuid.uuid4().hex[:12]}"
            connection = await connect_mongo(MongoSettings(MONGODB_URI, name))
            try:
                await ensure_indexes(connection.database)
                database = connection.database

                async def dump_mongo() -> str:
                    documents = []
                    for collection in await database.list_collection_names():
                        documents += [doc async for doc in database[collection].find()]
                    return json_util.dumps(documents)

                return await body(
                    (MongoAccessRepository(database), MongoReporterRecords(database), dump_mongo)
                )
            finally:
                await connection.client.drop_database(name)
                await connection.close()

        return asyncio.run(go())

    return run


def test_records_contract(scenario: Any) -> None:
    async def body(storage: Storage) -> Any:
        _, records, _ = storage
        first = ReporterRecord("u1", RecordKind.JOURNAL, "a", 1.5, b"n" * 12, b"c1")
        await records.put(first)
        await records.put(ReporterRecord("u1", RecordKind.JOURNAL, "b", 2.0, b"n" * 12, b"c2"))
        await records.put(
            ReporterRecord("u1", RecordKind.CONVERSATION, "a", 3.0, b"n" * 12, b"c3", 4)
        )
        await records.put(ReporterRecord("u2", RecordKind.JOURNAL, "a", 4.0, b"n" * 12, b"c4"))
        replaced = ReporterRecord("u1", RecordKind.JOURNAL, "a", 5.0, b"m" * 12, b"c5")
        await records.put(replaced)
        snapshot = (
            await records.get("u1", RecordKind.JOURNAL, "a"),
            await records.count("u1", RecordKind.JOURNAL),
            sorted(r.record_id for r in await records.list("u1", RecordKind.JOURNAL)),
            (await records.get("u1", RecordKind.CONVERSATION, "a")).message_count,  # type: ignore[union-attr]
            await records.delete("u1", RecordKind.JOURNAL, "b"),
            await records.delete("u1", RecordKind.JOURNAL, "b"),
        )
        await records.delete_all("u1")
        return snapshot, (
            await records.count("u1", RecordKind.JOURNAL),
            await records.count("u1", RecordKind.CONVERSATION),
            await records.count("u2", RecordKind.JOURNAL),
        )

    (stored, count, ids, messages, deleted, deleted_again), after = scenario(body)

    assert stored == ReporterRecord("u1", RecordKind.JOURNAL, "a", 5.0, b"m" * 12, b"c5")
    assert (count, ids, messages, deleted, deleted_again) == (2, ["a", "b"], 4, True, False)
    assert after == (0, 0, 1)


def test_reporter_data_survives_restart_and_is_never_plain_text(scenario: Any) -> None:
    async def body(storage: Storage) -> Any:
        access, records, dump = storage
        first_process = AccountService(access=access, records=records)
        session = await first_process.register("Lua.Azul", PASSWORD)
        token = session.token
        await first_process.save_conversation(token, MESSAGES)
        await first_process.save_journal_entry(token, None, "2026-11-01", "21:30", SECRETS[1])
        await first_process.save_safety_plan(
            token, (TrustedContact(SECRETS[3], SECRETS[4]),), SECRETS[2]
        )
        await first_process.save_module_progress(token, "sinais-de-alerta", 3, True)

        restarted = AccountService(access=access, records=records)  # sessões não sobrevivem
        with pytest.raises(InvalidSessionError):
            await restarted.current(token)
        with pytest.raises(InvalidCredentialsError):
            await restarted.login("lua.azul", "senhaErrada2026")
        again = await restarted.login("LUA.AZUL", PASSWORD)
        user = await access.get_user_by_login("lua.azul")
        permission = await access.get_permission(user.id)  # type: ignore[union-attr]
        return (
            again.nickname,
            await restarted.list_conversations(again.token),
            await restarted.list_journal(again.token),
            await restarted.get_safety_plan(again.token),
            await restarted.list_module_progress(again.token),
            user,
            permission,
            await dump(),
        )

    nickname, conversations, journal, plan, progress, user, permission, dumped = scenario(body)

    assert nickname == "Lua.Azul"
    assert [c.message_count for c in conversations] == [2]
    assert conversations[0].excerpt == "Relato confidencial sobre a casa"
    assert [(e.entry_date, e.entry_time, e.description) for e in journal] == [
        ("2026-11-01", "21:30", SECRETS[1])
    ]
    assert plan.notes == SECRETS[2] and plan.contacts[0].phone == SECRETS[4]
    assert [(p.module_id, p.section, p.completed) for p in progress] == [
        ("sinais-de-alerta", 3, True)
    ]
    assert user.kind is UserKind.REPORTER and user.encryption_salt is not None
    assert permission.profile == "reporter" and permission.status is PermissionStatus.ACTIVE
    assert permission.flags == {Flag.REPORT}
    for secret in (*SECRETS, PASSWORD, "21:30", "2026-11-01", "Estou aqui"):
        assert secret not in dumped, secret


def test_delete_account_erases_everything(scenario: Any) -> None:
    async def body(storage: Storage) -> Any:
        access, records, _ = storage
        service = AccountService(access=access, records=records)
        token = (await service.register("lua_azul", PASSWORD)).token
        user_id = await service.current_user_id(token)
        await service.save_conversation(token, MESSAGES)
        await service.save_module_progress(token, "modulo-1", 1, False)
        await service.delete_account(token)
        return (
            await access.get_user(user_id),
            await access.get_permission(user_id),
            await records.count(user_id, RecordKind.CONVERSATION),
            await records.count(user_id, RecordKind.MODULE_PROGRESS),
        )

    assert scenario(body) == (None, None, 0, 0)


def test_nickname_unique_ignoring_case_in_storage(scenario: Any) -> None:
    async def body(storage: Storage) -> None:
        access, records, _ = storage
        await AccountService(access=access, records=records).register("Lua_Azul", PASSWORD)
        await AccountService(access=access, records=records).register("lua_azul", PASSWORD)

    with pytest.raises(NicknameTakenError):
        scenario(body)


def test_ciphertext_is_bound_to_its_owner_and_record(scenario: Any) -> None:
    async def body(storage: Storage) -> Any:
        access, records, _ = storage
        service = AccountService(access=access, records=records)
        owner = (await service.register("lua_azul", PASSWORD)).token
        other = (await service.register("sol_verde", PASSWORD)).token
        summary = await service.save_conversation(owner, MESSAGES)
        owner_id = await service.current_user_id(owner)
        other_id = await service.current_user_id(other)
        stolen = await records.get(owner_id, RecordKind.CONVERSATION, summary.id)
        # Copiado para a outra conta, o registro não abre (chave e AAD de outra pessoa).
        await records.put(
            ReporterRecord(
                other_id,
                RecordKind.CONVERSATION,
                summary.id,
                stolen.saved_at,  # type: ignore[union-attr]
                stolen.nonce,  # type: ignore[union-attr]
                stolen.ciphertext,  # type: ignore[union-attr]
                2,
            )
        )
        await service.get_conversation(other, summary.id)

    with pytest.raises(InvalidTag):
        scenario(body)


# --- app: relatora e equipe no mesmo repositório, logins separados ----------------------


@pytest.fixture
def client() -> Iterator[TestClient]:
    async def no_vector_search(_: object) -> None:
        return None

    app = create_app(
        lifespan=infrastructure_lifespan(lambda: None, load_vector_search=no_vector_search)
    )
    with TestClient(app) as test_client:
        yield test_client


def test_app_uses_the_shared_access_repository(client: TestClient) -> None:
    created = client.post("/api/accounts", json={"nickname": "lua_azul", "password": PASSWORD})
    assert created.status_code == 201

    repository = client.app.state.access_repository  # type: ignore[attr-defined]
    reporter = asyncio.run(repository.get_user_by_login("lua_azul"))
    assert reporter is not None and reporter.kind is UserKind.REPORTER

    # A relatora não entra pelo login da equipe, e a equipe não entra pelo da relatora.
    staff_login = client.post("/api/access/login", json={"login": "lua_azul", "password": PASSWORD})
    assert staff_login.status_code == 401
    reporter_login = client.post(
        "/api/sessions", json={"nickname": BOOTSTRAP_ADMIN_LOGIN, "password": "admin"}
    )
    assert reporter_login.status_code in {401, 422}

    # O admin vê a relatora na gestão de acessos (pode mudar o perfil dela, GU-02).
    admin_token = client.post(
        "/api/access/login", json={"login": BOOTSTRAP_ADMIN_LOGIN, "password": "admin"}
    ).json()["token"]
    headers = {"Authorization": f"Bearer {admin_token}"}
    client.post(
        "/api/access/password",
        headers=headers,
        json={"current_password": "admin", "new_password": "adminDefinitiva2026"},
    )
    users = client.get("/api/access/users", headers=headers).json()
    assert {(u["login"], u["kind"], u["profile"]) for u in users} == {
        (BOOTSTRAP_ADMIN_LOGIN, "staff", "admin"),
        ("lua_azul", "reporter", "reporter"),
    }
