"""Carga inicial do acesso (G2/T2): perfis padrão e o primeiro admin pendente."""

import asyncio
import logging
import os
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aurora_backend.contexts.access.services.access import (
    BUILTIN_PROFILES,
    AccessRepository,
    Flag,
    InMemoryAccessRepository,
    PermissionStatus,
    Profile,
)
from aurora_backend.contexts.access.services.access.bootstrap import (
    BOOTSTRAP_ADMIN_LOGIN,
    bootstrap_access,
)
from aurora_backend.contexts.access.services.access.mongo_repository import (
    MongoAccessRepository,
)
from aurora_backend.lifespan import infrastructure_lifespan
from aurora_backend.main import create_app
from aurora_backend.shared.persistence.mongo import MongoSettings, connect_mongo, ensure_indexes
from aurora_backend.shared.security.passwords import verify_password

MONGODB_URI = os.environ.get("AURORA_TEST_MONGODB_URI", "")
NOW = datetime(2026, 12, 15, 19, 0, tzinfo=UTC)


def run(repository: AccessRepository, env: dict[str, str] | None = None) -> Any:
    return asyncio.run(bootstrap_access(repository, env=env or {}, clock=lambda: NOW))


def test_first_run_creates_profiles_and_pending_admin_with_default_password() -> None:
    repository = InMemoryAccessRepository()

    result = run(repository)

    assert result.created_profiles == ("admin", "curator", "reviewer", "reporter")
    assert result.admin_created and result.admin_permission_created and result.default_password
    admin = asyncio.run(repository.get_user_by_login(BOOTSTRAP_ADMIN_LOGIN))
    assert admin is not None
    assert admin.must_change_password
    assert verify_password("admin", admin.password_salt, admin.password_hash)
    permission = asyncio.run(repository.get_permission(admin.id))
    assert permission is not None
    assert permission.status is PermissionStatus.PENDING
    assert permission.profile == "admin"
    assert permission.flags == frozenset(Flag) - {Flag.REPORT}
    assert not permission.allows(Flag.MANAGE_ACCESS)  # pendente até trocar a senha


def test_configured_password_replaces_the_default() -> None:
    repository = InMemoryAccessRepository()

    result = run(repository, {"AURORA_BOOTSTRAP_ADMIN_PASSWORD": "senhaDaEc2Forte99"})

    admin = asyncio.run(repository.get_user_by_login(BOOTSTRAP_ADMIN_LOGIN))
    assert admin is not None
    assert not result.default_password
    assert verify_password("senhaDaEc2Forte99", admin.password_salt, admin.password_hash)
    assert not verify_password("admin", admin.password_salt, admin.password_hash)


def test_running_again_never_undoes_what_the_admin_changed() -> None:
    repository = InMemoryAccessRepository()
    run(repository)

    async def admin_changes_things() -> None:
        admin = await repository.get_user_by_login(BOOTSTRAP_ADMIN_LOGIN)
        assert admin is not None
        await repository.update_user(
            admin.with_changes(password_hash=b"nova", must_change_password=False)
        )
        permission = await repository.get_permission(admin.id)
        assert permission is not None
        await repository.save_permission(
            permission.with_changes(status=PermissionStatus.ACTIVE, activated_at=NOW)
        )
        await repository.save_profile(Profile("curator", "Curadoria editada", frozenset()))

    asyncio.run(admin_changes_things())
    result = run(repository)

    assert result.created_profiles == ()
    assert not result.admin_created and not result.admin_permission_created
    admin = asyncio.run(repository.get_user_by_login(BOOTSTRAP_ADMIN_LOGIN))
    assert admin is not None and admin.password_hash == b"nova"
    assert not admin.must_change_password
    permission = asyncio.run(repository.get_permission(admin.id))
    assert permission is not None and permission.status is PermissionStatus.ACTIVE
    curator = asyncio.run(repository.get_profile("curator"))
    assert curator == Profile("curator", "Curadoria editada", frozenset())
    assert len(asyncio.run(repository.list_users())) == 1


def test_missing_admin_permission_is_recreated_as_pending() -> None:
    repository = InMemoryAccessRepository()
    run(repository)
    admin = asyncio.run(repository.get_user_by_login(BOOTSTRAP_ADMIN_LOGIN))
    assert admin is not None
    repository._permissions.clear()  # simula uma subida interrompida

    result = run(repository)

    assert result.admin_permission_created and not result.admin_created
    permission = asyncio.run(repository.get_permission(admin.id))
    assert permission is not None and permission.status is PermissionStatus.PENDING


def test_app_without_mongo_seeds_access_in_memory(caplog: pytest.LogCaptureFixture) -> None:
    async def no_vector_search(_: object) -> None:
        return None

    app = create_app(
        lifespan=infrastructure_lifespan(lambda: None, load_vector_search=no_vector_search)
    )
    with caplog.at_level(logging.INFO, logger="uvicorn.error.aurora"), TestClient(app):
        repository = app.state.access_repository
        assert isinstance(repository, InMemoryAccessRepository)
        profiles = asyncio.run(repository.list_profiles())
        assert {profile.id for profile in profiles} == {p.id for p in BUILTIN_PROFILES}

    assert app.state.access_repository is None
    assert f"admin inicial {BOOTSTRAP_ADMIN_LOGIN} criado como pendente" in caplog.text
    assert "senha padrão" in caplog.text
    assert "'admin'" not in caplog.text and "senha admin" not in caplog.text


@pytest.mark.integration
@pytest.mark.skipif(not MONGODB_URI, reason="AURORA_TEST_MONGODB_URI não definida")
def test_real_mongo_bootstrap_is_idempotent() -> None:
    async def body() -> tuple[int, int, int]:
        name = f"aurora_test_{uuid.uuid4().hex[:12]}"
        connection = await connect_mongo(MongoSettings(MONGODB_URI, name))
        try:
            await ensure_indexes(connection.database)
            repository = MongoAccessRepository(connection.database)
            await bootstrap_access(repository, env={})
            await bootstrap_access(repository, env={})
            database = connection.database
            return (
                await database.users.count_documents({}),
                await database.permissions.count_documents({"status": "pending"}),
                await database.profiles.count_documents({"builtin": True}),
            )
        finally:
            await connection.client.drop_database(name)
            await connection.close()

    assert asyncio.run(body()) == (1, 1, 4)
