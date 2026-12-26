"""Guardas por sessão e flag (G2/T4): 401 sem sessão, 403 sem flag, mudança imediata."""

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient

from aurora_backend.contexts.access.features.guards import require_flag, require_session
from aurora_backend.contexts.access.services.access import (
    BUILTIN_PROFILES,
    Flag,
    Permission,
    PermissionStatus,
    User,
    UserKind,
)
from aurora_backend.contexts.access.services.access.bootstrap import BOOTSTRAP_ADMIN_LOGIN
from aurora_backend.contexts.access.services.access.service import StaffIdentity
from aurora_backend.lifespan import infrastructure_lifespan
from aurora_backend.main import create_app
from aurora_backend.shared.security.passwords import hash_password

PASSWORD = "senhaDaEquipe2026"
PROFILE_FLAGS = {profile.id: profile.flags for profile in BUILTIN_PROFILES}

SessionDep = Annotated[StaffIdentity, Depends(require_session)]
AccessDep = Annotated[StaffIdentity, Depends(require_flag(Flag.MANAGE_ACCESS))]
ReadDocumentsDep = Annotated[
    StaffIdentity,
    Depends(require_flag(Flag.MANAGE_DOCUMENTS, Flag.REVIEW_DOCUMENTS, Flag.PUBLISH_DOCUMENTS)),
]


def protected_router() -> APIRouter:
    router = APIRouter(prefix="/test-protected")

    @router.get("/session")
    async def session(identity: SessionDep) -> dict[str, str]:
        return {"login": identity.login}

    @router.get("/access")
    async def access(identity: AccessDep) -> dict[str, str]:
        return {"login": identity.login}

    @router.get("/documents")
    async def documents(identity: ReadDocumentsDep) -> dict[str, str]:
        return {"login": identity.login}

    return router


@pytest.fixture
def client() -> Iterator[TestClient]:
    async def no_vector_search(_: object) -> None:
        return None

    app = create_app(
        lifespan=infrastructure_lifespan(lambda: None, load_vector_search=no_vector_search)
    )
    app.include_router(protected_router())
    with TestClient(app) as test_client:
        yield test_client


def add_staff(client: TestClient, login: str, profile: str) -> str:
    repository = client.app.state.access_repository  # type: ignore[attr-defined]
    salt, digest = hash_password(PASSWORD)
    user_id = uuid.uuid4().hex
    now = datetime.now(UTC)
    asyncio.run(
        repository.insert_user(User(user_id, login, UserKind.STAFF, salt, digest, False, now, None))
    )
    asyncio.run(
        repository.save_permission(
            Permission(
                user_id, login, profile, PermissionStatus.ACTIVE, PROFILE_FLAGS[profile], now, None
            )
        )
    )
    return user_id


def token_for(client: TestClient, login: str, password: str = PASSWORD) -> dict[str, str]:
    response = client.post("/api/access/login", json={"login": login, "password": password})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['token']}"}


@pytest.mark.parametrize("path", ["session", "access", "documents"])
def test_without_session_is_401(client: TestClient, path: str) -> None:
    assert client.get(f"/test-protected/{path}").status_code == 401
    assert (
        client.get(
            f"/test-protected/{path}", headers={"Authorization": "Bearer inventado"}
        ).status_code
        == 401
    )


@pytest.mark.parametrize("path", ["session", "access", "documents"])
def test_provisional_password_session_is_401_with_notice(client: TestClient, path: str) -> None:
    headers = token_for(client, BOOTSTRAP_ADMIN_LOGIN, "admin")

    response = client.get(f"/test-protected/{path}", headers=headers)

    assert response.status_code == 401
    assert response.json()["detail"] == "Troque a senha provisória para continuar."


@pytest.mark.parametrize(
    ("profile", "expected"),
    [
        ("curator", {"session": 200, "access": 403, "documents": 200}),
        ("reviewer", {"session": 200, "access": 403, "documents": 200}),
        ("reporter", {"session": 200, "access": 403, "documents": 403}),
        ("admin", {"session": 200, "access": 200, "documents": 200}),
    ],
)
def test_flags_decide_each_route(client: TestClient, profile: str, expected: dict) -> None:
    login = f"{profile}@cesar.school"
    add_staff(client, login, profile)
    headers = token_for(client, login)

    for path, status_code in expected.items():
        response = client.get(f"/test-protected/{path}", headers=headers)
        assert response.status_code == status_code, (profile, path)
        if status_code == 403:
            assert "não permite" in response.json()["detail"]
        else:
            assert response.json() == {"login": login}


def test_flag_removed_or_user_disabled_applies_on_next_request(client: TestClient) -> None:
    user_id = add_staff(client, "ana@cesar.school", "admin")
    headers = token_for(client, "ana@cesar.school")
    repository = client.app.state.access_repository  # type: ignore[attr-defined]
    assert client.get("/test-protected/access", headers=headers).status_code == 200

    permission = asyncio.run(repository.get_permission(user_id))
    asyncio.run(
        repository.save_permission(
            permission.with_changes(flags=permission.flags - {Flag.MANAGE_ACCESS})
        )
    )
    assert client.get("/test-protected/access", headers=headers).status_code == 403
    assert client.get("/test-protected/documents", headers=headers).status_code == 200

    asyncio.run(
        repository.save_permission(permission.with_changes(status=PermissionStatus.PENDING))
    )
    assert client.get("/test-protected/session", headers=headers).status_code == 200
    assert client.get("/test-protected/documents", headers=headers).status_code == 403

    asyncio.run(
        repository.save_permission(permission.with_changes(status=PermissionStatus.DISABLED))
    )
    assert client.get("/test-protected/session", headers=headers).status_code == 401


def test_require_flag_needs_at_least_one_flag() -> None:
    with pytest.raises(ValueError):
        require_flag()


def test_open_routes_stay_open_without_login(client: TestClient) -> None:
    assert client.get("/docs").status_code == 200
    assert client.get("/api/learning/modules").status_code == 200
