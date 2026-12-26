"""Auditoria (G2/T6): só metadados, eventos do acesso e consulta com view_audit_log."""

import asyncio
import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aurora_backend.contexts.access.services.access.bootstrap import BOOTSTRAP_ADMIN_LOGIN
from aurora_backend.contexts.access.services.audit import (
    AuditAction,
    AuditEvent,
    AuditRecorder,
    InMemoryAuditLog,
    Outcome,
)
from aurora_backend.contexts.access.services.audit.models import validate_details
from aurora_backend.contexts.access.services.audit.mongo import MongoAuditLog
from aurora_backend.lifespan import infrastructure_lifespan
from aurora_backend.main import create_app
from aurora_backend.shared.persistence.mongo import MongoSettings, connect_mongo, ensure_indexes

MONGODB_URI = os.environ.get("AURORA_TEST_MONGODB_URI", "")
ADMIN_PASSWORD = "adminDefinitiva2026"
ANA_PASSWORD = "anaDefinitiva2026"
T0 = datetime(2026, 12, 15, 21, 0, tzinfo=UTC)


# --- modelo ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key", ["password", "new_password", "token", "password_hash", "encryption_salt", "api_key"]
)
def test_secret_keys_never_enter_the_audit(key: str) -> None:
    with pytest.raises(ValueError):
        validate_details({key: "x"})


def test_details_are_short_and_simple() -> None:
    clean = validate_details(
        {"must_change_password": True, "reason": "x" * 500, "flags": ("report",), "n": 3}
    )

    assert clean["must_change_password"] is True
    assert len(clean["reason"]) == 200  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        validate_details({"payload": {"texto": "relato"}})  # type: ignore[dict-item]
    with pytest.raises(ValueError):
        validate_details({f"k{i}": i for i in range(13)})


# --- contrato do registro (memória e Mongo real) ---------------------------------------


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
def with_log(request: pytest.FixtureRequest) -> Any:
    def run(body: Any) -> Any:
        async def go() -> Any:
            if request.param == "memory":
                return await body(InMemoryAuditLog())
            name = f"aurora_test_{uuid.uuid4().hex[:12]}"
            connection = await connect_mongo(MongoSettings(MONGODB_URI, name))
            try:
                await ensure_indexes(connection.database)
                return await body(MongoAuditLog(connection.database))
            finally:
                await connection.client.drop_database(name)
                await connection.close()

        return asyncio.run(go())

    return run


def test_log_lists_newest_first_with_filters_and_paging(with_log: Any) -> None:
    async def body(log: Any) -> Any:
        times = iter(T0 + timedelta(minutes=minute) for minute in range(10))
        recorder = AuditRecorder(log, clock=lambda: next(times))
        await recorder.record(
            AuditAction.LOGIN, Outcome.SUCCESS, actor_id="a", actor_login="a@x.co"
        )
        await recorder.record(
            AuditAction.USER_CREATED,
            Outcome.SUCCESS,
            actor_id="a",
            actor_login="a@x.co",
            target_type="user",
            target_id="b",
            flags=("report", "manage_access"),
        )
        await recorder.record(AuditAction.LOGIN, Outcome.FAILED, actor_id="b", actor_login="b@x.co")
        return (
            await log.list(limit=10),
            await log.list(limit=10, action=AuditAction.LOGIN),
            await log.list(limit=10, actor_id="a"),
            await log.list(limit=1, before=T0 + timedelta(minutes=2)),
        )

    everything, logins, by_a, page = with_log(body)

    assert [event.at.minute for event in everything] == [2, 1, 0]
    assert [event.outcome for event in logins] == [Outcome.FAILED, Outcome.SUCCESS]
    assert [event.action for event in by_a] == [AuditAction.USER_CREATED, AuditAction.LOGIN]
    assert len(page) == 1 and page[0].action is AuditAction.USER_CREATED
    assert page[0].details == {"flags": ("report", "manage_access")}
    assert isinstance(page[0], AuditEvent) and page[0].target_id == "b"


# --- eventos pelo app -------------------------------------------------------------------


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


def change(client: TestClient, headers: dict[str, str], old: str, new: str) -> None:
    response = client.post(
        "/api/access/password", headers=headers, json={"current_password": old, "new_password": new}
    )
    assert response.status_code == 200, response.text


def events(client: TestClient) -> list[AuditEvent]:
    return client.app.state.access_service.audit.log.events  # type: ignore[attr-defined]


def test_access_actions_are_audited_without_secrets(client: TestClient) -> None:
    client.post("/api/access/login", json={"login": BOOTSTRAP_ADMIN_LOGIN, "password": "errada"})
    client.post("/api/access/login", json={"login": "ninguem@cesar.school", "password": "x"})
    admin = login(client, BOOTSTRAP_ADMIN_LOGIN, "admin")
    weak = client.post(
        "/api/access/password",
        headers=admin,
        json={"current_password": "admin", "new_password": "fraca"},
    )
    assert weak.status_code == 422
    change(client, admin, "admin", ADMIN_PASSWORD)
    created = client.post(
        "/api/access/users", headers=admin, json={"login": "ana@cesar.school", "profile": "curator"}
    ).json()
    temporary = created["temporary_password"]
    ana_id = created["user"]["id"]
    ana = login(client, "ana@cesar.school", temporary)
    change(client, ana, temporary, ANA_PASSWORD)
    assert client.get("/api/access/users", headers=ana).status_code == 403
    client.patch(f"/api/access/users/{ana_id}", headers=admin, json={"profile": "reviewer"})
    me = [u for u in client.get("/api/access/users", headers=admin).json() if u["id"] != ana_id]
    client.patch(f"/api/access/users/{me[0]['id']}", headers=admin, json={"status": "disabled"})
    client.post(f"/api/access/users/{ana_id}/reset-password", headers=admin)
    client.post(
        "/api/access/profiles",
        headers=admin,
        json={"id": "auditoria", "name": "Auditoria", "flags": ["view_audit_log"]},
    )
    client.post("/api/access/logout", headers=ana)

    summary = [(e.action.value, e.outcome.value, e.details.get("reason")) for e in events(client)]
    assert summary == [
        ("login", "failed", "wrong_password"),
        ("login", "failed", "unknown_login"),
        ("login", "success", None),
        ("password_changed", "failed", "weak_password"),
        ("password_changed", "success", None),
        ("user_created", "success", None),
        ("login", "success", None),
        ("password_changed", "success", None),
        ("access_denied", "denied", None),
        ("user_updated", "success", None),
        ("user_updated", "denied", "last_admin"),
        ("password_reset", "success", None),
        ("profile_created", "success", None),
        ("logout", "success", None),
    ]

    denied = events(client)[8]
    assert denied.actor_login == "ana@cesar.school"
    assert denied.details == {
        "method": "GET",
        "route": "/api/access/users",
        "required_flags": ("manage_access",),
    }
    promoted = events(client)[9]
    assert promoted.target_id == ana_id
    assert promoted.details["profile_before"] == "curator"
    assert promoted.details["profile_after"] == "reviewer"
    assert events(client)[4].details == {"activated": True}

    values: set[str] = set()
    for event in events(client):
        values.add(str(event.actor_login))
        for value in event.details.values():
            values.update(value if isinstance(value, tuple) else (str(value),))
    for secret in ("admin", ADMIN_PASSWORD, ANA_PASSWORD, temporary, "fraca", "errada"):
        assert secret not in values
    authorization = admin["Authorization"].removeprefix("Bearer ")
    assert all(authorization not in str(e) for e in events(client))


def test_audit_log_route_needs_view_audit_log(client: TestClient) -> None:
    assert client.get("/api/access/audit-log").status_code == 401
    admin = login(client, BOOTSTRAP_ADMIN_LOGIN, "admin")
    assert client.get("/api/access/audit-log", headers=admin).status_code == 401  # provisória
    change(client, admin, "admin", ADMIN_PASSWORD)
    created = client.post(
        "/api/access/users", headers=admin, json={"login": "ana@cesar.school", "profile": "curator"}
    ).json()
    ana = login(client, "ana@cesar.school", created["temporary_password"])
    change(client, ana, created["temporary_password"], ANA_PASSWORD)

    assert client.get("/api/access/audit-log", headers=ana).status_code == 403

    page = client.get("/api/access/audit-log", headers=admin, params={"limit": 3})
    assert page.status_code == 200
    body = page.json()
    assert [event["action"] for event in body] == ["access_denied", "password_changed", "login"]
    assert body[0]["details"]["required_flags"] == ["view_audit_log"]

    logins = client.get(
        "/api/access/audit-log", headers=admin, params={"action": "login", "limit": 50}
    ).json()
    assert {event["action"] for event in logins} == {"login"}
    older = client.get(
        "/api/access/audit-log", headers=admin, params={"before": body[-1]["at"], "limit": 200}
    ).json()
    assert all(event["at"] < body[-1]["at"] for event in older)
    assert (
        client.get("/api/access/audit-log", headers=admin, params={"limit": 201}).status_code == 422
    )
    assert (
        client.get("/api/access/audit-log", headers=admin, params={"action": "x"}).status_code
        == 422
    )


def test_recorder_never_repeats_a_timestamp() -> None:
    log = InMemoryAuditLog()
    recorder = AuditRecorder(log, clock=lambda: T0)

    async def body() -> None:
        for _ in range(3):
            await recorder.record(
                AuditAction.LOGIN, Outcome.SUCCESS, actor_id=None, actor_login=None
            )

    asyncio.run(body())

    assert [event.at - T0 for event in log.events] == [
        timedelta(0),
        timedelta(milliseconds=1),
        timedelta(milliseconds=2),
    ]
