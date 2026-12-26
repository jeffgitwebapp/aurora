"""Rotas da relatora exigem a flag `report` (G2/T8), lida a cada requisição."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from aurora_backend.contexts.access.services.access.bootstrap import BOOTSTRAP_ADMIN_LOGIN
from aurora_backend.lifespan import infrastructure_lifespan
from aurora_backend.main import create_app

PASSWORD = "senhaDaLua2026"
ADMIN_PASSWORD = "adminDefinitiva2026"
DENIED = "Esta conta não tem acesso à área logada no momento. Fale com a equipe do Aurora."

# Todas as rotas da relatora que usam a sessão (o contrato com o front não muda).
REPORTER_ROUTES = [
    ("get", "/api/sessions/current", None),
    ("get", "/api/account/conversations", None),
    ("post", "/api/account/conversations", {"messages": [{"role": "user", "text": "oi"}]}),
    ("get", "/api/account/conversations/x", None),
    ("delete", "/api/account/conversations/x", None),
    ("get", "/api/account/journal", None),
    ("post", "/api/account/journal", {"date": "2026-11-01", "description": "texto"}),
    ("put", "/api/account/journal/x", {"date": "2026-11-01", "description": "texto"}),
    ("delete", "/api/account/journal/x", None),
    ("get", "/api/account/safety-plan", None),
    ("put", "/api/account/safety-plan", {"contacts": [], "notes": ""}),
    ("get", "/api/account/module-progress", None),
    ("put", "/api/account/module-progress/modulo-1", {"section": 1, "completed": False}),
    ("delete", "/api/accounts/current", None),
]


@pytest.fixture
def client() -> Iterator[TestClient]:
    async def no_vector_search(_: object) -> None:
        return None

    app = create_app(
        lifespan=infrastructure_lifespan(lambda: None, load_vector_search=no_vector_search)
    )
    with TestClient(app) as test_client:
        yield test_client


def admin_headers(client: TestClient) -> dict[str, str]:
    """Entra como admin; no primeiro uso, troca a senha provisória."""
    response = client.post(
        "/api/access/login", json={"login": BOOTSTRAP_ADMIN_LOGIN, "password": ADMIN_PASSWORD}
    )
    if response.status_code == 200:
        return {"Authorization": f"Bearer {response.json()['token']}"}
    token = client.post(
        "/api/access/login", json={"login": BOOTSTRAP_ADMIN_LOGIN, "password": "admin"}
    ).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    changed = client.post(
        "/api/access/password",
        headers=headers,
        json={"current_password": "admin", "new_password": ADMIN_PASSWORD},
    )
    assert changed.status_code == 200, changed.text
    return headers


def reporter(client: TestClient) -> tuple[dict[str, str], str]:
    token = client.post(
        "/api/accounts", json={"nickname": "lua_azul", "password": PASSWORD}
    ).json()["token"]
    users = client.get("/api/access/users", headers=admin_headers(client)).json()
    user_id = next(user["id"] for user in users if user["login"] == "lua_azul")
    return {"Authorization": f"Bearer {token}"}, user_id


def call(client: TestClient, method: str, path: str, body: object, headers: dict[str, str]) -> int:
    kwargs: dict[str, object] = {"headers": headers}
    if body is not None:
        kwargs["json"] = body
    return getattr(client, method)(path, **kwargs).status_code


def test_active_reporter_uses_every_route(client: TestClient) -> None:
    headers, _ = reporter(client)

    for method, path, body in REPORTER_ROUTES[:-1]:  # a exclusão da conta fica por último
        assert call(client, method, path, body, headers) not in {401, 403}, (method, path)
    assert call(client, *REPORTER_ROUTES[-1][:2], None, headers) == 204


@pytest.mark.parametrize("change", [{"status": "disabled"}, {"flags": []}, {"profile": "curator"}])
def test_without_report_every_route_is_403_on_the_next_request(
    client: TestClient, change: dict[str, object]
) -> None:
    headers, user_id = reporter(client)
    admin = admin_headers(client)

    updated = client.patch(f"/api/access/users/{user_id}", headers=admin, json=change)
    assert updated.status_code == 200, updated.text

    for method, path, body in REPORTER_ROUTES:
        response_status = call(client, method, path, body, headers)
        assert response_status == 403, (change, method, path, response_status)
    current = client.get("/api/sessions/current", headers=headers)
    assert current.json() == {"detail": DENIED}

    login = client.post("/api/sessions", json={"nickname": "lua_azul", "password": PASSWORD})
    assert login.status_code == 403 and login.json()["detail"] == DENIED
    wrong = client.post("/api/sessions", json={"nickname": "lua_azul", "password": "errada12345"})
    assert wrong.status_code == 401  # senha errada continua sem revelar nada


def test_access_comes_back_when_the_admin_restores_it(client: TestClient) -> None:
    headers, user_id = reporter(client)
    admin = admin_headers(client)
    client.patch(f"/api/access/users/{user_id}", headers=admin, json={"status": "disabled"})
    assert client.get("/api/account/journal", headers=headers).status_code == 403

    restored = client.patch(
        f"/api/access/users/{user_id}", headers=admin, json={"status": "active"}
    )

    assert restored.json()["status"] == "active"
    assert client.get("/api/account/journal", headers=headers).status_code == 200
    login = client.post("/api/sessions", json={"nickname": "lua_azul", "password": PASSWORD})
    assert login.status_code == 200


def test_logout_still_works_without_report(client: TestClient) -> None:
    headers, user_id = reporter(client)
    client.patch(
        f"/api/access/users/{user_id}", headers=admin_headers(client), json={"status": "disabled"}
    )

    assert client.delete("/api/sessions/current", headers=headers).status_code == 204
    assert client.get("/api/sessions/current", headers=headers).status_code == 401


def test_routes_without_session_stay_401(client: TestClient) -> None:
    for method, path, body in REPORTER_ROUTES:
        assert call(client, method, path, body, {}) == 401, (method, path)
