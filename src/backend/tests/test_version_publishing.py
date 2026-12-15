"""Gestão da base (G3/T6): publicação de versões imutáveis, troca atômica e retenção."""

# A fixture `client` vem de test_document_routes (mesmo app com modelo falso); os testes a
# recebem como parâmetro de mesmo nome, o que o ruff vê como redefinição.
# ruff: noqa: F811

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aurora_backend.contexts.conversation.services.knowledge_base.models import (
    ReviewStatus as ChunkStatus,
)
from aurora_backend.contexts.knowledge_admin.services.documents.management import Actor
from aurora_backend.contexts.knowledge_admin.services.documents.models import ActivePointer
from aurora_backend.contexts.knowledge_admin.services.versions.service import (
    PublishConflictError,
)
from aurora_backend.shared.persistence.vector_index.port import VectorIndexUnavailableError
from test_document_routes import (  # noqa: F401 - `client` é a fixture compartilhada
    audit_events,
    client,
    headers_for,
    ready_document,
    review,
    upload,
    wait_ready,
)

VERSIONS = "/api/knowledge/versions"


def state(client: TestClient) -> Any:
    return client.app.state  # type: ignore[attr-defined]


def approved_document(
    client: TestClient, curator: dict[str, str], reviewer: dict[str, str], **form: str
) -> dict[str, Any]:
    document = ready_document(client, curator, **form)
    assert review(client, reviewer, document).status_code == 200
    return document


@pytest.fixture
def team(client: TestClient) -> tuple[dict[str, str], dict[str, str]]:
    return headers_for(client, "curator"), headers_for(client, "reviewer")


def test_nothing_to_publish(client: TestClient, team: Any) -> None:
    curator, _ = team

    listing = client.get(VERSIONS, headers=curator).json()
    response = client.post(VERSIONS, headers=curator)

    assert listing == {
        "active": None,
        "activated_at": None,
        "versions": [],
        "draft": {"document_count": 0, "ready": False, "blockers": []},
    }
    assert response.status_code == 409
    assert "Não há documentos" in response.json()["detail"]["message"]


def test_publication_is_blocked_until_everything_is_approved(client: TestClient, team: Any) -> None:
    curator, reviewer = team
    approved_document(client, curator, reviewer, source_id="guia-aprovado")
    pending = ready_document(client, curator, source_id="guia-pendente")
    changes = ready_document(client, curator, source_id="guia-alterar")
    review(client, reviewer, changes, decision="changes_requested", note="Trocar a URL.")
    failed_id = upload(client, curator, b"curto", "x.txt", source_id="guia-falhou").json()["id"]
    wait_ready(client, curator, failed_id)

    listing = client.get(VERSIONS, headers=curator).json()
    response = client.post(VERSIONS, headers=curator)

    expected = {
        ("guia-alterar", "A revisão pediu alterações."),
        ("guia-falhou", "Falhou no processamento; corrija ou remova."),
        ("guia-pendente", "Aguardando revisão."),
    }
    assert listing["draft"]["ready"] is False
    assert {(b["source_id"], b["reason"]) for b in listing["draft"]["blockers"]} == expected
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert {(b["source_id"], b["reason"]) for b in detail["blockers"]} == expected
    assert pending["id"] in {b["document_id"] for b in detail["blockers"]}
    assert client.get(VERSIONS, headers=curator).json()["versions"] == []
    assert asyncio.run(state(client).vector_search.index.list_collections()) == ("kb_draft",)


def test_publish_copies_draft_into_an_active_immutable_version(
    client: TestClient, team: Any
) -> None:
    curator, reviewer = team
    first = approved_document(client, curator, reviewer, source_id="guia-um")
    approved_document(client, curator, reviewer, source_id="guia-dois")
    removed = approved_document(client, curator, reviewer, source_id="guia-removido")
    client.delete(f"/api/knowledge/documents/{removed['id']}", headers=curator)
    embedding = state(client).vector_search.embedding_model
    index = state(client).vector_search.index
    repository = state(client).document_management.repository
    embedded_before = embedding.embedded

    response = client.post(VERSIONS, headers=curator)

    assert response.status_code == 201
    version = response.json()
    assert (version["id"], version["active"], version["parent"]) == ("v0.01", True, None)
    assert (version["document_count"], version["chunk_count"]) == (2, 4)
    assert version["vector_collection"] == "kb_v0_01"
    assert embedding.embedded == embedded_before  # vetores copiados, nada vetorizado de novo
    assert asyncio.run(index.count("kb_v0_01")) == asyncio.run(index.count("kb_draft")) == 4
    published = asyncio.run(repository.list_chunks("v0.01"))
    assert {stored.chunk.status for stored in published} == {ChunkStatus.APPROVED}
    assert {stored.chunk.doc_id for stored in published} == {"guia-um", "guia-dois"}
    listing = client.get(VERSIONS, headers=curator).json()
    assert listing["active"] == "v0.01" and listing["draft"]["ready"] is True
    event = next(e for e in audit_events(client) if e.action == "version_published")
    assert (event.target_id, event.details["chunk_count"]) == ("v0.01", 4)

    # Editar o rascunho não muda a versão publicada.
    client.patch(
        f"/api/knowledge/documents/{first['id']}", headers=curator, data={"title": "Novo título"}
    )
    wait_ready(client, curator, first["id"])
    titles = {s.chunk.title for s in asyncio.run(repository.list_chunks("v0.01"))}
    assert titles == {"Guia de atendimento"}
    assert client.post(VERSIONS, headers=curator).status_code == 409  # o editado está pendente


def test_activating_an_older_version_and_errors(client: TestClient, team: Any) -> None:
    curator, reviewer = team
    approved_document(client, curator, reviewer)
    client.post(VERSIONS, headers=curator)
    client.post(VERSIONS, headers=curator)

    back = client.post(f"{VERSIONS}/v0.01/activate", headers=curator)
    listing = client.get(VERSIONS, headers=curator).json()

    assert back.status_code == 200 and back.json()["active"] is True
    assert listing["active"] == "v0.01"
    assert [(v["id"], v["active"], v["parent"]) for v in listing["versions"]] == [
        ("v0.02", False, "v0.01"),
        ("v0.01", True, None),
    ]
    assert client.post(f"{VERSIONS}/v0.09/activate", headers=curator).status_code == 404
    assert client.post(f"{VERSIONS}/xx/activate", headers=curator).status_code == 404
    # A próxima publicação continua depois da maior versão, mesmo com a v0.01 ativa.
    assert client.post(VERSIONS, headers=curator).json()["id"] == "v0.03"
    activated = [e for e in audit_events(client) if e.action == "version_activated"]
    assert activated[0].details["previous_version"] == "v0.02"


def test_retention_keeps_the_active_and_three_previous(client: TestClient, team: Any) -> None:
    curator, reviewer = team
    approved_document(client, curator, reviewer)
    index = state(client).vector_search.index

    ids = [client.post(VERSIONS, headers=curator).json()["id"] for _ in range(6)]
    listing = client.get(VERSIONS, headers=curator).json()

    assert ids == ["v0.01", "v0.02", "v0.03", "v0.04", "v0.05", "v0.06"]
    assert [v["id"] for v in listing["versions"]] == ["v0.06", "v0.05", "v0.04", "v0.03"]
    assert asyncio.run(index.list_collections()) == (
        "kb_draft",
        "kb_v0_03",
        "kb_v0_04",
        "kb_v0_05",
        "kb_v0_06",
    )
    repository = state(client).document_management.repository
    assert asyncio.run(repository.list_chunks("v0.01")) == ()
    deleted = [e.target_id for e in audit_events(client) if e.action == "version_deleted"]
    assert sorted(deleted) == ["v0.01", "v0.02"]


def test_incompatible_version_cannot_be_activated(client: TestClient, team: Any) -> None:
    curator, reviewer = team
    approved_document(client, curator, reviewer)
    client.post(VERSIONS, headers=curator)
    state(client).vector_search.embedding_model.model = "outro-modelo"

    response = client.post(f"{VERSIONS}/v0.01/activate", headers=curator)

    assert response.status_code == 409
    assert "outro modelo" in response.json()["detail"]


def test_only_publishers_see_and_publish_versions(client: TestClient, team: Any) -> None:
    _, reviewer = team

    assert client.get(VERSIONS).status_code == 401
    assert client.get(VERSIONS, headers=reviewer).status_code == 403
    assert client.post(VERSIONS, headers=reviewer).status_code == 403
    assert client.post(f"{VERSIONS}/v0.01/activate", headers=reviewer).status_code == 403


def test_index_failure_rolls_back_and_keeps_the_active_version(
    client: TestClient, team: Any
) -> None:
    curator, reviewer = team
    approved_document(client, curator, reviewer)
    client.post(VERSIONS, headers=curator)
    index = state(client).vector_search.index
    original = index.upsert

    async def broken(name: str, records: Any) -> None:
        if name.startswith("kb_v"):
            raise VectorIndexUnavailableError("fora do ar")
        await original(name, records)

    index.upsert = broken
    response = client.post(VERSIONS, headers=curator)
    index.upsert = original

    assert response.status_code == 503 and "Nada mudou" in response.json()["detail"]
    listing = client.get(VERSIONS, headers=curator).json()
    assert listing["active"] == "v0.01"
    assert [v["id"] for v in listing["versions"]] == ["v0.01"]
    assert "kb_v0_02" not in asyncio.run(index.list_collections())
    repository = state(client).document_management.repository
    assert asyncio.run(repository.list_chunks("v0.02")) == ()
    assert client.post(VERSIONS, headers=curator).json()["id"] == "v0.02"  # o id fica livre


def test_draft_changed_during_publication_is_undone(client: TestClient, team: Any) -> None:
    curator, reviewer = team
    document = approved_document(client, curator, reviewer)
    publisher = state(client).version_publisher
    repository = publisher.repository
    index = state(client).vector_search.index
    original = index.get

    async def edit_while_copying(name: str, ids: Any) -> Any:
        current = await repository.get_document(document["id"])
        await repository.update_document(current.with_changes(revision=current.revision + 1))
        return await original(name, ids)

    index.get = edit_while_copying

    async def body() -> Any:
        with pytest.raises(PublishConflictError, match="mudou durante"):
            await publisher.publish(Actor("u1", "curadoria@aurora.test"))
        return await repository.list_versions(), await repository.get_active()

    versions, active = asyncio.run(body())
    index.get = original

    assert versions == () and active is None
    assert "kb_v0_01" not in asyncio.run(index.list_collections())


def test_active_pointer_is_a_single_document(client: TestClient, team: Any) -> None:
    curator, reviewer = team
    approved_document(client, curator, reviewer)
    client.post(VERSIONS, headers=curator)
    repository = state(client).document_management.repository

    active = asyncio.run(repository.get_active())

    assert isinstance(active, ActivePointer)
    assert active.version_id == "v0.01" and active.activated_by
