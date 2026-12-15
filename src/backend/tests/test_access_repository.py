"""Acesso (G2/T1): modelo de usuários, permissões por flag, perfis e repositórios.

O contrato do repositório roda em memória e, com AURORA_TEST_MONGODB_URI, no Mongo real
(marcador `integration`, banco próprio apagado no fim).
"""

import asyncio
import os
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import pytest

from aurora_backend.contexts.access.services.access import (
    BUILTIN_PROFILES,
    AccessRepository,
    Flag,
    InMemoryAccessRepository,
    InvalidAccessDataError,
    LoginTakenError,
    Permission,
    PermissionStatus,
    Profile,
    User,
    UserKind,
    UserNotFoundError,
)
from aurora_backend.contexts.access.services.access.models import (
    normalize_email,
    parse_flags,
    validate_profile,
)
from aurora_backend.contexts.access.services.access.mongo_repository import (
    MongoAccessRepository,
)
from aurora_backend.shared.persistence.mongo import MongoSettings, connect_mongo, ensure_indexes
from aurora_backend.shared.security.passwords import (
    WeakPasswordError,
    hash_password,
    validate_password_policy,
    verify_password,
)

MONGODB_URI = os.environ.get("AURORA_TEST_MONGODB_URI", "")
# O Mongo guarda datas com precisão de milissegundos.
NOW = datetime(2026, 12, 15, 18, 30, 0, 123000, tzinfo=UTC)


# --- senha ------------------------------------------------------------------------------


def test_password_hash_verifies_only_the_right_password() -> None:
    salt, digest = hash_password("senhaForte123")

    assert verify_password("senhaForte123", salt, digest)
    assert not verify_password("senhaforte123", salt, digest)
    assert hash_password("senhaForte123")[1] != digest  # sal novo a cada hash


@pytest.mark.parametrize("password", ["admin", "semnumeroaqui", "1234567890", "a1" * 65])
def test_password_policy_rejects_weak_passwords(password: str) -> None:
    with pytest.raises(WeakPasswordError):
        validate_password_policy(password)


def test_password_policy_accepts_letters_and_digits() -> None:
    validate_password_policy("trocaSegura2026")


# --- modelo ---------------------------------------------------------------------------


def test_email_is_normalized_and_validated() -> None:
    assert normalize_email("  JJS@Cesar.School ") == "jjs@cesar.school"
    for invalid in ("jjs", "jjs@", "@cesar.school", "jjs@cesar", "j js@cesar.school"):
        with pytest.raises(InvalidAccessDataError):
            normalize_email(invalid)


def test_builtin_profiles_follow_the_plan() -> None:
    profiles = {profile.id: profile.flags for profile in BUILTIN_PROFILES}

    assert profiles["admin"] == frozenset(Flag) - {Flag.REPORT}
    assert profiles["curator"] == {Flag.MANAGE_DOCUMENTS, Flag.PUBLISH_DOCUMENTS}
    assert profiles["reviewer"] == {Flag.REVIEW_DOCUMENTS}
    assert profiles["reporter"] == {Flag.REPORT}


def test_flags_are_parsed_strictly() -> None:
    assert parse_flags(["report", "manage_access"]) == {Flag.REPORT, Flag.MANAGE_ACCESS}
    with pytest.raises(InvalidAccessDataError):
        parse_flags(["superpoder"])
    with pytest.raises(InvalidAccessDataError):
        parse_flags("report")


def test_permission_allows_only_when_active() -> None:
    permission = Permission(
        "u1", "jjs@cesar.school", "admin", PermissionStatus.PENDING, frozenset(Flag), NOW, None
    )

    assert not permission.allows(Flag.MANAGE_ACCESS)
    assert permission.with_changes(status=PermissionStatus.ACTIVE).allows(Flag.MANAGE_ACCESS)
    assert not permission.with_changes(status=PermissionStatus.DISABLED).allows(Flag.REPORT)


@pytest.mark.parametrize(
    "profile",
    [Profile("A", "Maiúscula", frozenset()), Profile("x", "Curto", frozenset())],
)
def test_invalid_profile_ids_are_rejected(profile: Profile) -> None:
    with pytest.raises(InvalidAccessDataError):
        validate_profile(profile)


def test_custom_profile_is_valid() -> None:
    validate_profile(Profile("auditoria", "Auditoria", frozenset({Flag.VIEW_AUDIT_LOG})))


# --- contrato do repositório ----------------------------------------------------------


def make_user(login: str = "jjs@cesar.school", **changes: Any) -> User:
    salt, digest = hash_password("admin")
    user = User(
        id=uuid.uuid4().hex,
        login=login,
        kind=UserKind.STAFF,
        password_salt=salt,
        password_hash=digest,
        must_change_password=True,
        created_at=NOW,
        created_by=None,
    )
    return user.with_changes(**changes)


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
def scenario(request: pytest.FixtureRequest) -> Callable[[Callable[..., Awaitable[Any]]], Any]:
    def run(body: Callable[[AccessRepository], Awaitable[Any]]) -> Any:
        async def go() -> Any:
            if request.param == "memory":
                return await body(InMemoryAccessRepository())
            name = f"aurora_test_{uuid.uuid4().hex[:12]}"
            connection = await connect_mongo(MongoSettings(MONGODB_URI, name))
            try:
                await ensure_indexes(connection.database)
                return await body(MongoAccessRepository(connection.database))
            finally:
                await connection.client.drop_database(name)
                await connection.close()

        return asyncio.run(go())

    return run


def test_user_round_trip_and_lookup_by_login(scenario) -> None:
    user = make_user(locked_until=NOW, failed_attempts=2)

    async def body(repository: AccessRepository) -> Any:
        await repository.insert_user(user)
        return (
            await repository.get_user(user.id),
            await repository.get_user_by_login("jjs@cesar.school"),
            await repository.get_user_by_login("outra@cesar.school"),
            await repository.get_user("nao-existe"),
        )

    by_id, by_login, missing_login, missing_id = scenario(body)

    assert by_id == user
    assert by_login == user
    assert missing_login is None and missing_id is None


def test_login_is_unique(scenario) -> None:
    async def body(repository: AccessRepository) -> None:
        await repository.insert_user(make_user())
        await repository.insert_user(make_user())

    with pytest.raises(LoginTakenError):
        scenario(body)


def test_update_user_replaces_and_missing_user_fails(scenario) -> None:
    user = make_user()

    async def body(repository: AccessRepository) -> Any:
        await repository.insert_user(user)
        await repository.update_user(user.with_changes(must_change_password=False))
        with pytest.raises(UserNotFoundError):
            await repository.update_user(make_user("outra@cesar.school"))
        return await repository.get_user(user.id), await repository.list_users()

    updated, users = scenario(body)

    assert updated is not None and updated.must_change_password is False
    assert [item.login for item in users] == ["jjs@cesar.school"]


def test_reporter_keeps_encryption_salt(scenario) -> None:
    reporter = make_user("relatora_01", kind=UserKind.REPORTER, encryption_salt=b"s" * 16)

    async def body(repository: AccessRepository) -> Any:
        await repository.insert_user(reporter)
        return await repository.get_user(reporter.id)

    assert scenario(body) == reporter


def test_permission_save_replaces_and_lists(scenario) -> None:
    pending = Permission(
        "u1",
        "jjs@cesar.school",
        "admin",
        PermissionStatus.PENDING,
        frozenset(Flag) - {Flag.REPORT},
        NOW,
        None,
    )
    active = pending.with_changes(status=PermissionStatus.ACTIVE, activated_at=NOW)
    other = Permission(
        "u2", "ana@cesar.school", "curator", PermissionStatus.ACTIVE, frozenset(), NOW, "u1"
    )

    async def body(repository: AccessRepository) -> Any:
        await repository.save_permission(pending)
        await repository.save_permission(active)
        await repository.save_permission(other)
        return await repository.get_permission("u1"), await repository.list_permissions()

    stored, listed = scenario(body)

    assert stored == active
    assert [item.login for item in listed] == ["ana@cesar.school", "jjs@cesar.school"]


def test_profiles_round_trip(scenario) -> None:
    custom = Profile("auditoria", "Auditoria", frozenset({Flag.VIEW_AUDIT_LOG}))

    async def body(repository: AccessRepository) -> Any:
        for profile in (*BUILTIN_PROFILES, custom):
            await repository.save_profile(profile)
        await repository.save_profile(Profile(custom.id, "Auditoria interna", custom.flags))
        return await repository.get_profile("auditoria"), await repository.list_profiles()

    stored, profiles = scenario(body)

    assert stored == Profile("auditoria", "Auditoria interna", frozenset({Flag.VIEW_AUDIT_LOG}))
    assert [profile.id for profile in profiles] == [
        "admin",
        "auditoria",
        "curator",
        "reporter",
        "reviewer",
    ]
