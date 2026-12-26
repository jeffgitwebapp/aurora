"""Gestão de acessos (G2/T5): usuários, perfis, flags, senha provisória e último admin."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aurora_backend.contexts.access.services.access import (
    Flag,
    InMemoryAccessRepository,
    InvalidAccessDataError,
    LoginTakenError,
    Permission,
    PermissionStatus,
    Profile,
    ProfileNotFoundError,
    User,
    UserKind,
    UserNotFoundError,
)
from aurora_backend.contexts.access.services.access.administration import (
    AccessAdministration,
    LastAdminError,
    ProfileConflictError,
    UserChanges,
    generate_temporary_password,
)
from aurora_backend.contexts.access.services.access.bootstrap import (
    BOOTSTRAP_ADMIN_LOGIN,
    bootstrap_access,
)
from aurora_backend.contexts.access.services.access.service import AccessService
from aurora_backend.lifespan import infrastructure_lifespan
from aurora_backend.main import create_app
from aurora_backend.shared.security.passwords import hash_password, validate_password_policy

ADMIN_PASSWORD = "adminDefinitiva2026"
NEW_PASSWORD = "minhaSenha2026ok"


def run(coroutine: Any) -> Any:
    return asyncio.run(coroutine)


def activated_admin() -> tuple[AccessAdministration, AccessService, InMemoryAccessRepository, str]:
    repository = InMemoryAccessRepository()
    run(bootstrap_access(repository, env={}))
    service = AccessService(repository)
    token = run(service.login(BOOTSTRAP_ADMIN_LOGIN, "admin")).token
    identity = run(service.change_password(token, "admin", ADMIN_PASSWORD))
    return AccessAdministration(repository), service, repository, identity.user_id


# --- serviço --------------------------------------------------------------------------


def test_temporary_passwords_follow_the_policy_and_differ() -> None:
    passwords = {generate_temporary_password() for _ in range(50)}

    assert len(passwords) == 50
    for password in passwords:
        validate_password_policy(password)


def test_created_user_is_pending_until_first_password_change() -> None:
    admin, service, _, admin_id = activated_admin()

    created = run(admin.create_user(admin_id, " Ana@Cesar.School ", "curator"))

    assert created.user.login == "ana@cesar.school"
    assert created.user.status is PermissionStatus.PENDING
    assert created.user.flags == {Flag.MANAGE_DOCUMENTS, Flag.PUBLISH_DOCUMENTS}
    assert created.user.must_change_password
    session = run(service.login("ana@cesar.school", created.temporary_password))
    assert session.must_change_password
    identity = run(service.change_password(session.token, created.temporary_password, NEW_PASSWORD))
    assert identity.status is PermissionStatus.ACTIVE
    assert identity.screens == ("documents", "publication")


@pytest.mark.parametrize(
    ("login", "profile", "error"),
    [
        ("sem-arroba", "curator", InvalidAccessDataError),
        ("ana@cesar.school", "inexistente", ProfileNotFoundError),
        (BOOTSTRAP_ADMIN_LOGIN, "curator", LoginTakenError),
    ],
)
def test_create_user_validation(login: str, profile: str, error: type[Exception]) -> None:
    admin, _, _, admin_id = activated_admin()

    with pytest.raises(error):
        run(admin.create_user(admin_id, login, profile))


def test_profile_change_copies_flags_and_flags_can_be_tuned() -> None:
    admin, _, _, admin_id = activated_admin()
    user_id = run(admin.create_user(admin_id, "ana@cesar.school", "reviewer")).user.id

    as_admin = run(admin.update_user(admin_id, user_id, UserChanges(profile="admin")))
    assert as_admin.profile == "admin" and Flag.MANAGE_ACCESS in as_admin.flags

    tuned = run(
        admin.update_user(
            admin_id, user_id, UserChanges(profile="curator", flags=frozenset({Flag.REPORT}))
        )
    )
    assert tuned.profile == "curator" and tuned.flags == {Flag.REPORT}


def test_disable_and_reactivate_respects_pending_password() -> None:
    admin, service, _, admin_id = activated_admin()
    created = run(admin.create_user(admin_id, "ana@cesar.school", "curator"))
    user_id = created.user.id

    disabled = run(
        admin.update_user(admin_id, user_id, UserChanges(status=PermissionStatus.DISABLED))
    )
    assert disabled.status is PermissionStatus.DISABLED
    reactivated = run(
        admin.update_user(admin_id, user_id, UserChanges(status=PermissionStatus.ACTIVE))
    )
    assert reactivated.status is PermissionStatus.PENDING  # ainda não trocou a senha

    token = run(service.login("ana@cesar.school", created.temporary_password)).token
    run(service.change_password(token, created.temporary_password, NEW_PASSWORD))
    run(admin.update_user(admin_id, user_id, UserChanges(status=PermissionStatus.DISABLED)))
    again = run(admin.update_user(admin_id, user_id, UserChanges(status=PermissionStatus.ACTIVE)))
    assert again.status is PermissionStatus.ACTIVE

    with pytest.raises(InvalidAccessDataError):
        run(admin.update_user(admin_id, user_id, UserChanges(status=PermissionStatus.PENDING)))


def test_last_active_admin_is_protected() -> None:
    admin, service, _, admin_id = activated_admin()

    for changes in (
        UserChanges(status=PermissionStatus.DISABLED),
        UserChanges(profile="curator"),
        UserChanges(flags=frozenset({Flag.VIEW_AUDIT_LOG})),
    ):
        with pytest.raises(LastAdminError):
            run(admin.update_user(admin_id, admin_id, changes))

    # Um admin só pendente não conta: ainda não pode gerir acessos.
    other = run(admin.create_user(admin_id, "bia@cesar.school", "admin"))
    with pytest.raises(LastAdminError):
        run(admin.update_user(admin_id, admin_id, UserChanges(profile="curator")))

    token = run(service.login("bia@cesar.school", other.temporary_password)).token
    run(service.change_password(token, other.temporary_password, NEW_PASSWORD))
    demoted = run(admin.update_user(admin_id, admin_id, UserChanges(profile="curator")))
    assert Flag.MANAGE_ACCESS not in demoted.flags


def test_reset_password_forces_a_new_change_and_rejects_reporters() -> None:
    admin, service, repository, admin_id = activated_admin()
    created = run(admin.create_user(admin_id, "ana@cesar.school", "curator"))
    token = run(service.login("ana@cesar.school", created.temporary_password)).token
    run(service.change_password(token, created.temporary_password, NEW_PASSWORD))

    reset = run(admin.reset_password(admin_id, created.user.id))

    assert reset.user.must_change_password and reset.temporary_password != NEW_PASSWORD
    assert run(service.identify(token)).flags == frozenset()  # sessão antiga perde as flags
    assert run(service.login("ana@cesar.school", reset.temporary_password)).must_change_password

    salt, digest = hash_password("senhaDela2026")
    now = datetime.now(UTC)
    reporter = User("r1", "relatora_01", UserKind.REPORTER, salt, digest, False, now, None)
    run(repository.insert_user(reporter))
    run(
        repository.save_permission(
            Permission(
                "r1", "relatora_01", "reporter", PermissionStatus.ACTIVE, frozenset(), now, None
            )
        )
    )
    created_reporter = run(admin.create_user(admin_id, "c@cesar.school", "reporter"))
    with pytest.raises(InvalidAccessDataError):
        run(admin.reset_password(admin_id, "r1"))
    with pytest.raises(UserNotFoundError):
        run(admin.reset_password(admin_id, "nao-existe"))
    assert created_reporter.user.flags == {Flag.REPORT}


def test_custom_profiles() -> None:
    admin, _, _, admin_id = activated_admin()

    created = run(
        admin.create_profile(Profile("auditoria", " Auditoria ", frozenset({Flag.VIEW_AUDIT_LOG})))
    )
    assert created == Profile("auditoria", "Auditoria", frozenset({Flag.VIEW_AUDIT_LOG}))
    edited = run(admin.update_profile("auditoria", flags=frozenset({Flag.REVIEW_DOCUMENTS})))
    assert edited.name == "Auditoria" and edited.flags == {Flag.REVIEW_DOCUMENTS}

    user = run(admin.create_user(admin_id, "ana@cesar.school", "auditoria")).user
    assert user.flags == {Flag.REVIEW_DOCUMENTS}

    with pytest.raises(ProfileConflictError):
        run(admin.create_profile(Profile("auditoria", "De novo", frozenset())))
    with pytest.raises(ProfileConflictError):
        run(admin.update_profile("admin", name="Outro"))
    with pytest.raises(InvalidAccessDataError):
        run(admin.create_profile(Profile("X", "Inválido", frozenset())))
    with pytest.raises(ProfileNotFoundError):
        run(admin.update_profile("nao-existe", name="x"))


# --- HTTP -----------------------------------------------------------------------------


@pytest.fixture
def client() -> Iterator[TestClient]:
    async def no_vector_search(_: object) -> None:
        return None

    app = create_app(
        lifespan=infrastructure_lifespan(lambda: None, load_vector_search=no_vector_search)
    )
    with TestClient(app) as test_client:
        yield test_client


def login(client: TestClient, email: str, password: str) -> dict[str, str]:
    response = client.post("/api/access/login", json={"login": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def activate(client: TestClient, email: str, temporary: str, new: str) -> dict[str, str]:
    headers = login(client, email, temporary)
    response = client.post(
        "/api/access/password",
        headers=headers,
        json={"current_password": temporary, "new_password": new},
    )
    assert response.status_code == 200, response.text
    return headers


def test_http_admin_manages_access_end_to_end(client: TestClient) -> None:
    admin = activate(client, BOOTSTRAP_ADMIN_LOGIN, "admin", ADMIN_PASSWORD)

    created = client.post(
        "/api/access/users", headers=admin, json={"login": "ana@cesar.school", "profile": "curator"}
    )
    assert created.status_code == 201
    body = created.json()
    assert body["user"]["status"] == "pending"
    assert "aparece só agora" in body["notice"]
    ana_id = body["user"]["id"]

    users = client.get("/api/access/users", headers=admin).json()
    assert [user["login"] for user in users] == ["ana@cesar.school", BOOTSTRAP_ADMIN_LOGIN]
    secret_keys = {"password_hash", "password_salt", "temporary_password", "encryption_salt"}
    assert all(not secret_keys & user.keys() for user in users)

    ana = activate(client, "ana@cesar.school", body["temporary_password"], NEW_PASSWORD)
    assert client.get("/api/access/users", headers=ana).status_code == 403

    promoted = client.patch(f"/api/access/users/{ana_id}", headers=admin, json={"profile": "admin"})
    assert promoted.status_code == 200 and "manage_access" in promoted.json()["flags"]
    assert client.get("/api/access/users", headers=ana).status_code == 200

    profile = client.post(
        "/api/access/profiles",
        headers=admin,
        json={"id": "auditoria", "name": "Auditoria", "flags": ["view_audit_log"]},
    )
    assert profile.status_code == 201
    profiles = client.get("/api/access/profiles", headers=admin).json()
    assert {item["id"] for item in profiles} == {
        "admin",
        "auditoria",
        "curator",
        "reporter",
        "reviewer",
    }

    disabled = client.patch(
        f"/api/access/users/{ana_id}", headers=admin, json={"status": "disabled"}
    )
    assert disabled.json()["status"] == "disabled"
    assert client.get("/api/access/users", headers=ana).status_code == 401


def test_http_errors(client: TestClient) -> None:
    admin = activate(client, BOOTSTRAP_ADMIN_LOGIN, "admin", ADMIN_PASSWORD)
    me = client.get("/api/access/users", headers=admin).json()[0]

    cases = [
        ("post", "/api/access/users", {"login": "x", "profile": "curator"}, 422),
        ("post", "/api/access/users", {"login": "a@cesar.school", "profile": "nada"}, 404),
        ("post", "/api/access/users", {"login": BOOTSTRAP_ADMIN_LOGIN, "profile": "admin"}, 409),
        ("patch", f"/api/access/users/{me['id']}", {"status": "disabled"}, 409),
        ("patch", f"/api/access/users/{me['id']}", {"flags": ["superpoder"]}, 422),
        ("patch", f"/api/access/users/{me['id']}", {"status": "pending"}, 422),
        ("patch", "/api/access/users/nao-existe", {"profile": "admin"}, 404),
        ("patch", "/api/access/profiles/admin", {"name": "Outro"}, 409),
        ("post", "/api/access/profiles", {"id": "X", "name": "n", "flags": []}, 422),
    ]
    for method, path, payload, expected in cases:
        response = getattr(client, method)(path, headers=admin, json=payload)
        assert response.status_code == expected, (path, payload, response.text)
    last_admin = client.patch(
        f"/api/access/users/{me['id']}", headers=admin, json={"status": "disabled"}
    )
    assert "último acesso ativo" in last_admin.json()["detail"]


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/access/users"),
        ("post", "/api/access/users"),
        ("patch", "/api/access/users/x"),
        ("post", "/api/access/users/x/reset-password"),
        ("get", "/api/access/profiles"),
        ("post", "/api/access/profiles"),
        ("patch", "/api/access/profiles/x"),
    ],
)
def test_http_management_routes_need_a_session(client: TestClient, method: str, path: str) -> None:
    assert getattr(client, method)(path).status_code == 401
    provisional = login(client, BOOTSTRAP_ADMIN_LOGIN, "admin")
    assert getattr(client, method)(path, headers=provisional).status_code == 401
