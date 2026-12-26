"""Gestão da base (G3/T4): rotas de documentos pelo HTTP, com permissões e auditoria."""

import asyncio
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aurora_backend.contexts.access.services.access import (
    BUILTIN_PROFILES,
    Permission,
    PermissionStatus,
    User,
    UserKind,
)
from aurora_backend.lifespan import VectorSearch, infrastructure_lifespan
from aurora_backend.main import create_app
from aurora_backend.shared.persistence.vector_index.memory import InMemoryVectorIndex
from aurora_backend.shared.security.passwords import hash_password
from knowledge_fakes import FakeEmbedding, extract_here

PASSWORD = "senhaDaEquipe2026"
PROFILE_FLAGS = {profile.id: profile.flags for profile in BUILTIN_PROFILES}
PARAGRAPH = (
    "A violência psicológica é crime no Brasil desde 2021. Ela inclui ameaça, humilhação, "
    "manipulação, isolamento e controle. Quem passa por isso pode pedir medida protetiva. "
)
GUIDE = (
    f"## Medidas protetivas\n\n{PARAGRAPH * 2}\n\n## Onde buscar ajuda\n\n"
    + "Ligue 180, a Central de Atendimento à Mulher. " * 6
).encode()
FORM = {
    "source_id": "guia-atendimento",
    "title": "Guia de atendimento",
    "document_type": "guia-oficial",
    "publisher": "Ministério das Mulheres",
    "year": "2025",
    "url": "https://www.gov.br/mulheres/guia",
    "document_version": "Edição 2025",
}


@pytest.fixture
def client() -> Iterator[TestClient]:
    async def vector_search(_: object) -> VectorSearch:
        return VectorSearch(FakeEmbedding(), InMemoryVectorIndex())  # type: ignore[arg-type]

    app = create_app(
        lifespan=infrastructure_lifespan(
            lambda: None, load_vector_search=vector_search, extract=extract_here, seed_base=False
        )
    )
    with TestClient(app) as test_client:
        yield test_client


def headers_for(client: TestClient, profile: str) -> dict[str, str]:
    repository = client.app.state.access_repository  # type: ignore[attr-defined]
    salt, digest = hash_password(PASSWORD)
    user_id, login = uuid.uuid4().hex, f"{profile}-{uuid.uuid4().hex[:6]}@aurora.test"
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
    response = client.post("/api/access/login", json={"login": login, "password": PASSWORD})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['token']}"}


def upload(
    client: TestClient,
    headers: dict[str, str],
    content: bytes = GUIDE,
    file_name: str = "guia.md",
    **form: str,
) -> Any:
    return client.post(
        "/api/knowledge/documents",
        headers=headers,
        data={**FORM, **form},
        files={"file": (file_name, content, "application/octet-stream")},
    )


def wait_ready(client: TestClient, headers: dict[str, str], document_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while True:
        detail = client.get(f"/api/knowledge/documents/{document_id}", headers=headers).json()
        if detail["document"]["state"] != "processing" or time.monotonic() > deadline:
            return detail
        time.sleep(0.05)


def audit_events(client: TestClient) -> list[Any]:
    log = client.app.state.access_service.audit.log  # type: ignore[attr-defined]
    return asyncio.run(log.list(limit=200))


def test_upload_is_processed_into_a_reviewable_draft(client: TestClient) -> None:
    curator = headers_for(client, "curator")

    response = upload(client, curator)
    created = response.json()
    detail = wait_ready(client, curator, created["id"])

    assert response.status_code == 201
    assert (created["state"], created["review_status"], created["revision"]) == (
        "processing",
        "pending",
        1,
    )
    assert created["format"] == "md" and created["file_name"] == "guia.md"
    assert detail["document"]["state"] == "draft"
    assert [chunk["id"] for chunk in detail["chunks"]] == [
        "guia-atendimento#medidas-protetivas",
        "guia-atendimento#onde-buscar-ajuda",
    ]
    assert detail["chunks"][1]["citable_kind"] == "source_excerpt"
    listed = client.get("/api/knowledge/documents", headers=curator).json()
    assert [document["source_id"] for document in listed] == ["guia-atendimento"]


def test_permissions_per_route(client: TestClient) -> None:
    curator = headers_for(client, "curator")
    reviewer = headers_for(client, "reviewer")
    reporter = headers_for(client, "reporter")
    document_id = upload(client, curator).json()["id"]
    wait_ready(client, curator, document_id)
    base = f"/api/knowledge/documents/{document_id}"

    assert client.get("/api/knowledge/documents").status_code == 401
    # Revisão lê lista, detalhe e original, mas não envia, edita nem remove.
    assert client.get("/api/knowledge/documents", headers=reviewer).status_code == 200
    assert client.get(base, headers=reviewer).status_code == 200
    assert client.get(f"{base}/file", headers=reviewer).status_code == 200
    assert upload(client, reviewer, source_id="outro-guia").status_code == 403
    assert client.patch(base, headers=reviewer, data={"title": "X"}).status_code == 403
    assert client.delete(base, headers=reviewer).status_code == 403
    assert client.post(f"{base}/reprocess", headers=reviewer).status_code == 403
    # A relatora não vê nada da gestão (a flag dela é só `report`).
    assert client.get("/api/knowledge/documents", headers=reporter).status_code in {401, 403}
    denied = [e for e in audit_events(client) if e.action == "access_denied"]
    assert len(denied) >= 4


@pytest.mark.parametrize(
    ("form", "content", "file_name", "expected", "message"),
    [
        ({"source_id": "Guia Atendimento"}, GUIDE, "guia.md", 422, "identificador"),
        ({"document_type": "romance"}, GUIDE, "guia.md", 422, None),
        ({"year": "1500"}, GUIDE, "guia.md", 422, "ano"),
        ({"url": "  "}, GUIDE, "guia.md", 422, "URL"),
        ({}, b"MZ\x90 programa", "guia.pdf", 422, "PDF"),
        ({}, GUIDE, "guia.exe", 422, "Envie um arquivo"),
        ({}, b"%PDF-" + b"0" * (20 * 1024 * 1024), "grande.pdf", 413, "20 MB"),
    ],
    ids=["source-id", "tipo", "ano", "url", "pdf-falso", "extensao", "grande"],
)
def test_upload_validation(
    client: TestClient,
    form: dict[str, str],
    content: bytes,
    file_name: str,
    expected: int,
    message: str | None,
) -> None:
    curator = headers_for(client, "curator")

    response = upload(client, curator, content, file_name, **form)

    assert response.status_code == expected
    if message:
        assert message in response.json()["detail"]
    assert client.get("/api/knowledge/documents", headers=curator).json() == []


def test_duplicate_source_id_is_409_and_keeps_no_orphan_file(client: TestClient) -> None:
    curator = headers_for(client, "curator")
    upload(client, curator)
    files = client.app.state.document_management.files  # type: ignore[attr-defined]

    response = upload(client, curator)

    assert response.status_code == 409
    assert len(files.files) == 1


def test_editing_resets_review_and_reprocesses(client: TestClient) -> None:
    curator = headers_for(client, "curator")
    document_id = upload(client, curator).json()["id"]
    wait_ready(client, curator, document_id)
    base = f"/api/knowledge/documents/{document_id}"

    same = client.patch(base, headers=curator, data={"title": "Guia de atendimento"}).json()
    edited = client.patch(base, headers=curator, data={"title": "Guia revisado"}).json()
    detail = wait_ready(client, curator, document_id)

    assert same["revision"] == 1  # nada mudou: nada é reprocessado
    assert (edited["revision"], edited["state"], edited["review_status"]) == (
        2,
        "processing",
        "pending",
    )
    assert detail["document"]["title"] == "Guia revisado"
    assert detail["document"]["publisher"] == "Ministério das Mulheres"  # o resto fica
    updated = [e for e in audit_events(client) if e.action == "document_updated"]
    assert [e.details["changed_fields"] for e in updated] == [("title",)]


def test_replacing_the_file_keeps_the_old_one_for_audit(client: TestClient) -> None:
    curator = headers_for(client, "curator")
    document_id = upload(client, curator).json()["id"]
    wait_ready(client, curator, document_id)
    new_text = b"## Rede de atendimento\n\n" + PARAGRAPH.encode() * 3

    response = client.patch(
        f"/api/knowledge/documents/{document_id}",
        headers=curator,
        files={"file": ("guia-2025.md", new_text, "text/markdown")},
    )
    detail = wait_ready(client, curator, document_id)
    files = client.app.state.document_management.files  # type: ignore[attr-defined]

    assert response.status_code == 200
    assert response.json()["file_name"] == "guia-2025.md"
    assert [chunk["id"] for chunk in detail["chunks"]] == ["guia-atendimento#rede-de-atendimento"]
    assert len(files.files) == 2


def test_removal_takes_the_document_out_of_the_draft(client: TestClient) -> None:
    curator = headers_for(client, "curator")
    document_id = upload(client, curator).json()["id"]
    wait_ready(client, curator, document_id)
    base = f"/api/knowledge/documents/{document_id}"
    index = client.app.state.vector_search.index  # type: ignore[attr-defined]

    removed = client.delete(base, headers=curator)
    again = client.delete(base, headers=curator)

    assert removed.status_code == 200 and removed.json()["state"] == "removed"
    assert again.status_code == 200 and again.json()["revision"] == removed.json()["revision"]
    assert client.get("/api/knowledge/documents", headers=curator).json() == []
    every = client.get("/api/knowledge/documents?include_removed=true", headers=curator).json()
    assert [document["state"] for document in every] == ["removed"]
    assert client.get(base, headers=curator).json()["chunks"] == []
    assert asyncio.run(index.count("kb_draft")) == 0
    assert client.patch(base, headers=curator, data={"title": "Y"}).status_code == 409
    assert client.get(f"{base}/file", headers=curator).status_code == 200  # o original fica
    assert client.get("/api/knowledge/documents/nao-existe", headers=curator).status_code == 404


def test_failed_documents_show_the_reason_and_can_be_reprocessed(client: TestClient) -> None:
    curator = headers_for(client, "curator")
    document_id = upload(client, curator, b"curto demais", "notas.txt").json()["id"]
    failed = wait_ready(client, curator, document_id)["document"]
    base = f"/api/knowledge/documents/{document_id}"

    retried = client.post(f"{base}/reprocess", headers=curator).json()
    failed_again = wait_ready(client, curator, document_id)["document"]
    good = upload(client, curator, source_id="outro-guia").json()["id"]
    wait_ready(client, curator, good)

    assert failed["state"] == "failed" and "texto de menos" in failed["failure_reason"]
    assert retried["state"] == "processing" and retried["failure_reason"] is None
    assert failed_again["state"] == "failed"
    not_failed = client.post(f"/api/knowledge/documents/{good}/reprocess", headers=curator)
    assert not_failed.status_code == 409


def test_download_returns_the_original_as_attachment(client: TestClient) -> None:
    curator = headers_for(client, "curator")
    document_id = upload(client, curator, file_name="guia de atenção.md").json()["id"]

    response = client.get(f"/api/knowledge/documents/{document_id}/file", headers=curator)

    assert response.status_code == 200
    assert response.content == GUIDE
    assert response.headers["content-type"].startswith("text/markdown")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == (
        'attachment; filename="guia de atencao.md"; '
        "filename*=UTF-8''guia%20de%20aten%C3%A7%C3%A3o.md"
    )


def test_audit_has_metadata_only(client: TestClient) -> None:
    curator = headers_for(client, "curator")
    document_id = upload(client, curator).json()["id"]
    wait_ready(client, curator, document_id)
    client.get(f"/api/knowledge/documents/{document_id}/file", headers=curator)
    client.delete(f"/api/knowledge/documents/{document_id}", headers=curator)

    events = [e for e in audit_events(client) if e.target_type == "document"]

    assert sorted(e.action for e in events) == [
        "document_downloaded",
        "document_removed",
        "document_uploaded",
    ]
    assert all(e.target_id == document_id for e in events)
    assert all(e.details["source_id"] == "guia-atendimento" for e in events)
    flat = repr([e.details for e in events])
    assert "violência" not in flat and "Guia de atendimento" not in flat


def test_routes_are_503_without_vector_search() -> None:
    async def none(_: object) -> None:
        return None

    app = create_app(lifespan=infrastructure_lifespan(lambda: None, load_vector_search=none))
    with TestClient(app) as test_client:
        admin = headers_for(test_client, "admin")
        response = test_client.get("/api/knowledge/documents", headers=admin)

    assert response.status_code == 503
    assert "busca vetorial" in response.json()["detail"]


# --- revisão (T5) ---------------------------------------------------------------------


def ready_document(client: TestClient, curator: dict[str, str], **form: str) -> dict[str, Any]:
    document_id = upload(client, curator, **form).json()["id"]
    return wait_ready(client, curator, document_id)["document"]


def review(
    client: TestClient, headers: dict[str, str], document: dict[str, Any], **body: Any
) -> Any:
    payload = {"decision": "approved", "revision": document["revision"], **body}
    return client.post(
        f"/api/knowledge/documents/{document['id']}/review", headers=headers, json=payload
    )


def test_reviewer_approves_and_editing_resets_to_pending(client: TestClient) -> None:
    curator = headers_for(client, "curator")
    reviewer = headers_for(client, "reviewer")
    document = ready_document(client, curator)

    approved = review(client, reviewer, document)
    edited = client.patch(
        f"/api/knowledge/documents/{document['id']}", headers=curator, data={"year": "2024"}
    ).json()

    assert approved.status_code == 200
    body = approved.json()
    assert (body["review_status"], body["review_note"]) == ("approved", None)
    assert body["reviewed_by"] and body["reviewed_at"]
    assert (edited["review_status"], edited["reviewed_by"], edited["revision"]) == (
        "pending",
        None,
        2,
    )
    reviewed = [e for e in audit_events(client) if e.action == "document_reviewed"]
    assert len(reviewed) == 1
    assert reviewed[0].details["decision"] == "approved"
    assert reviewed[0].details["self_review"] is False


def test_changes_requested_needs_a_note_that_stays_out_of_the_audit(client: TestClient) -> None:
    curator = headers_for(client, "curator")
    reviewer = headers_for(client, "reviewer")
    document = ready_document(client, curator)
    note = "Trocar a URL pela página oficial do Planalto."

    without_note = review(client, reviewer, document, decision="changes_requested")
    blank_note = review(client, reviewer, document, decision="changes_requested", note="  ")
    with_note = review(client, reviewer, document, decision="changes_requested", note=note)

    assert without_note.status_code == blank_note.status_code == 422
    assert "Explique" in without_note.json()["detail"]
    assert with_note.status_code == 200
    assert with_note.json()["review_status"] == "changes_requested"
    assert with_note.json()["review_note"] == note
    event = next(e for e in audit_events(client) if e.action == "document_reviewed")
    assert event.details["has_note"] is True
    assert "Planalto" not in repr(event.details)


def test_admin_can_review_own_upload_and_it_is_marked(client: TestClient) -> None:
    admin = headers_for(client, "admin")  # tem manage_documents e review_documents
    document = ready_document(client, admin)

    response = review(client, admin, document)

    assert response.status_code == 200
    event = next(e for e in audit_events(client) if e.action == "document_reviewed")
    assert event.details["self_review"] is True


def test_review_is_refused_out_of_turn(client: TestClient) -> None:
    curator = headers_for(client, "curator")
    reviewer = headers_for(client, "reviewer")
    document = ready_document(client, curator)
    failed = ready_document(client, curator, source_id="notas")  # mesmo arquivo, outro id
    broken_id = upload(client, curator, b"curto", "x.txt", source_id="curto").json()["id"]
    broken = wait_ready(client, curator, broken_id)["document"]

    stale = review(client, reviewer, document, revision=document["revision"] + 1)
    not_ready = review(client, reviewer, broken)
    curator_try = review(client, curator, failed)
    bad_decision = review(client, reviewer, document, decision="pending")
    client.delete(f"/api/knowledge/documents/{document['id']}", headers=curator)
    removed = review(client, reviewer, document)

    assert stale.status_code == 409 and "mudou desde" in stale.json()["detail"]
    assert not_ready.status_code == 409 and "já processado" in not_ready.json()["detail"]
    assert curator_try.status_code == 403  # curadoria não revisa
    assert bad_decision.status_code == 422
    assert removed.status_code == 409
