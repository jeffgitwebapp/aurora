"""Sessão da equipe (G2/T3): login, me, logout, troca obrigatória de senha e bloqueio."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aurora_backend.contexts.access.services.access import (
    Flag,
    InMemoryAccessRepository,
    Permission,
    PermissionStatus,
    User,
    UserKind,
)
from aurora_backend.contexts.access.services.access.bootstrap import (
    BOOTSTRAP_ADMIN_LOGIN,
    bootstrap_access,
)
from aurora_backend.contexts.access.services.access.service import (
    AccessDisabledError,
    AccessService,
    InvalidLoginError,
    InvalidStaffSessionError,
    LoginLockedError,
    WrongCurrentPasswordError,
)
from aurora_backend.lifespan import infrastructure_lifespan
from aurora_backend.main import create_app
from aurora_backend.shared.security.passwords import WeakPasswordError, hash_password

NEW_PASSWORD = "senhaNova2026x"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 15, 20, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


def make_service() -> tuple[AccessService, InMemoryAccessRepository, Clock]:
    repository = InMemoryAccessRepository()
    asyncio.run(bootstrap_access(repository, env={}))
    clock = Clock()
    return AccessService(repository, clock=clock), repository, clock


def admin(repository: InMemoryAccessRepository) -> User:
    user = asyncio.run(repository.get_user_by_login(BOOTSTRAP_ADMIN_LOGIN))
    assert user is not None
    return user


def run(coroutine: Any) -> Any:
    return asyncio.run(coroutine)


# --- serviço --------------------------------------------------------------------------


def test_first_access_only_allows_password_change_then_activates() -> None:
    service, repository, _ = make_service()

    session = run(service.login(" JJS@cesar.school ", "admin"))
    provisional = run(service.identify(session.token))

    assert session.must_change_password
    assert provisional.status is PermissionStatus.PENDING
    assert provisional.flags == frozenset() and provisional.screens == ()
    assert provisional.notice == "Troque a senha provisória para continuar."

    identity = run(service.change_password(session.token, "admin", NEW_PASSWORD))

    assert identity.status is PermissionStatus.ACTIVE
    assert identity.flags == frozenset(Flag) - {Flag.REPORT}
    assert identity.screens == ("documents", "publication", "access", "audit")
    assert identity.notice is None and not identity.must_change_password
    permission = run(repository.get_permission(admin(repository).id))
    assert permission.activated_at is not None
    assert run(service.identify(session.token)).status is PermissionStatus.ACTIVE  # segue logada
    with pytest.raises(InvalidLoginError):
        run(service.login(BOOTSTRAP_ADMIN_LOGIN, "admin"))
    assert run(service.login(BOOTSTRAP_ADMIN_LOGIN, NEW_PASSWORD)).must_change_password is False


@pytest.mark.parametrize(
    ("current", "new", "error"),
    [
        ("errada", NEW_PASSWORD, WrongCurrentPasswordError),
        ("admin", "admin", WeakPasswordError),
        ("admin", "curta1", WeakPasswordError),
        ("admin", "semnumeroalgum", WeakPasswordError),
    ],
)
def test_password_change_is_validated(current: str, new: str, error: type[Exception]) -> None:
    service, repository, _ = make_service()
    token = run(service.login(BOOTSTRAP_ADMIN_LOGIN, "admin")).token

    with pytest.raises(error):
        run(service.change_password(token, current, new))
    assert admin(repository).must_change_password


def test_new_password_equal_to_current_is_rejected() -> None:
    service, _, _ = make_service()
    token = run(service.login(BOOTSTRAP_ADMIN_LOGIN, "admin")).token
    run(service.change_password(token, "admin", NEW_PASSWORD))

    with pytest.raises(WeakPasswordError, match="diferente"):
        run(service.change_password(token, NEW_PASSWORD, NEW_PASSWORD))


def test_password_change_ends_other_sessions() -> None:
    service, _, _ = make_service()
    first = run(service.login(BOOTSTRAP_ADMIN_LOGIN, "admin")).token
    second = run(service.login(BOOTSTRAP_ADMIN_LOGIN, "admin")).token

    run(service.change_password(second, "admin", NEW_PASSWORD))

    with pytest.raises(InvalidStaffSessionError):
        run(service.identify(first))
    run(service.identify(second))


@pytest.mark.parametrize("login", ["ninguem@cesar.school", "não é e-mail", "relatora_01"])
def test_unknown_logins_get_the_generic_error(login: str) -> None:
    service, repository, _ = make_service()
    salt, digest = hash_password("senhaDela2026")
    run(
        repository.insert_user(
            User(
                "r1", "relatora_01", UserKind.REPORTER, salt, digest, False, datetime.now(UTC), None
            )
        )
    )

    with pytest.raises(InvalidLoginError, match="E-mail ou senha incorretos"):
        run(service.login(login, "senhaDela2026"))


def test_five_wrong_passwords_lock_for_a_minute_and_survive_restart() -> None:
    service, repository, clock = make_service()
    for _ in range(5):
        with pytest.raises(InvalidLoginError):
            run(service.login(BOOTSTRAP_ADMIN_LOGIN, "errada"))

    restarted = AccessService(repository, clock=clock)  # contador fica no usuário
    with pytest.raises(LoginLockedError):
        run(restarted.login(BOOTSTRAP_ADMIN_LOGIN, "admin"))

    clock.advance(seconds=61)
    run(restarted.login(BOOTSTRAP_ADMIN_LOGIN, "admin"))
    assert admin(repository).failed_attempts == 0
    assert admin(repository).locked_until is None


def test_successful_login_resets_the_error_count() -> None:
    service, repository, _ = make_service()
    for _ in range(4):
        with pytest.raises(InvalidLoginError):
            run(service.login(BOOTSTRAP_ADMIN_LOGIN, "errada"))
    run(service.login(BOOTSTRAP_ADMIN_LOGIN, "admin"))

    assert admin(repository).failed_attempts == 0


def test_session_expires_after_30_idle_minutes_and_slides_with_use() -> None:
    service, _, clock = make_service()
    token = run(service.login(BOOTSTRAP_ADMIN_LOGIN, "admin")).token

    clock.advance(minutes=29)
    run(service.identify(token))
    clock.advance(minutes=29)
    run(service.identify(token))
    clock.advance(minutes=31)

    with pytest.raises(InvalidStaffSessionError):
        run(service.identify(token))


def test_logout_ends_the_session() -> None:
    service, _, _ = make_service()
    token = run(service.login(BOOTSTRAP_ADMIN_LOGIN, "admin")).token

    run(service.logout(token))

    with pytest.raises(InvalidStaffSessionError):
        run(service.identify(token))


def test_disabling_and_flag_changes_apply_on_the_next_call() -> None:
    service, repository, _ = make_service()
    token = run(service.login(BOOTSTRAP_ADMIN_LOGIN, "admin")).token
    run(service.change_password(token, "admin", NEW_PASSWORD))
    user_id = admin(repository).id
    permission: Permission = run(repository.get_permission(user_id))

    run(
        repository.save_permission(
            permission.with_changes(flags=frozenset({Flag.REVIEW_DOCUMENTS}))
        )
    )
    assert run(service.identify(token)).screens == ("documents",)

    run(repository.save_permission(permission.with_changes(flags=frozenset())))
    assert run(service.identify(token)).notice.startswith("Seu acesso ainda não tem")

    run(repository.save_permission(permission.with_changes(status=PermissionStatus.DISABLED)))
    with pytest.raises(InvalidStaffSessionError):
        run(service.identify(token))
    with pytest.raises(AccessDisabledError):
        run(service.login(BOOTSTRAP_ADMIN_LOGIN, NEW_PASSWORD))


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


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_http_first_access_flow(client: TestClient) -> None:
    login = client.post(
        "/api/access/login", json={"login": BOOTSTRAP_ADMIN_LOGIN, "password": "admin"}
    )
    assert login.status_code == 200
    body = login.json()
    assert body["must_change_password"] is True and body["login"] == BOOTSTRAP_ADMIN_LOGIN
    token = body["token"]

    me = client.get("/api/access/me", headers=bearer(token)).json()
    assert me["status"] == "pending" and me["flags"] == [] and me["screens"] == []
    assert me["profile"] == "admin" and me["profile_name"] == "Administração"

    weak = client.post(
        "/api/access/password",
        headers=bearer(token),
        json={"current_password": "admin", "new_password": "fraca"},
    )
    assert weak.status_code == 422 and "10 caracteres" in weak.json()["detail"]

    wrong = client.post(
        "/api/access/password",
        headers=bearer(token),
        json={"current_password": "errada", "new_password": NEW_PASSWORD},
    )
    assert wrong.status_code == 403

    changed = client.post(
        "/api/access/password",
        headers=bearer(token),
        json={"current_password": "admin", "new_password": NEW_PASSWORD},
    )
    assert changed.status_code == 200
    assert changed.json()["status"] == "active"
    assert changed.json()["screens"] == ["documents", "publication", "access", "audit"]

    assert client.post("/api/access/logout", headers=bearer(token)).status_code == 204
    assert client.get("/api/access/me", headers=bearer(token)).status_code == 401


def test_http_errors(client: TestClient) -> None:
    assert client.get("/api/access/me").status_code == 401
    assert client.get("/api/access/me", headers=bearer("inventado")).status_code == 401
    for _ in range(5):
        response = client.post(
            "/api/access/login", json={"login": BOOTSTRAP_ADMIN_LOGIN, "password": "errada"}
        )
        assert response.status_code == 401
        assert response.json()["detail"] == "E-mail ou senha incorretos."
    locked = client.post(
        "/api/access/login", json={"login": BOOTSTRAP_ADMIN_LOGIN, "password": "admin"}
    )
    assert locked.status_code == 429
    too_long = client.post("/api/access/login", json={"login": "a" * 300, "password": "x"})
    assert too_long.status_code == 422


def test_http_access_unavailable_without_lifespan_state() -> None:
    app = create_app(lifespan=_no_infra())
    with TestClient(app) as test_client:
        response = test_client.post("/api/access/login", json={"login": "a@b.co", "password": "x"})
    assert response.status_code == 503


def _no_infra() -> Any:
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(_: Any) -> Any:
        yield

    return lifespan
