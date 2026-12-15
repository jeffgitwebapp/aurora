"""Rotas das versões da base (seção 5.4), todas atrás de `publish_documents`.

- `GET /api/knowledge/versions`: versões, a ativa e se o rascunho pode ser publicado
  (com a lista do que falta).
- `POST /api/knowledge/versions`: publica o rascunho como versão nova e a ativa.
  Bloqueada → `409` com `{message, blockers}`.
- `POST /api/knowledge/versions/{id}/activate`: volta para uma versão guardada.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from aurora_backend.contexts.access.features.guards import require_flag
from aurora_backend.contexts.access.services.access.models import Flag
from aurora_backend.contexts.access.services.access.service import StaffIdentity
from aurora_backend.contexts.knowledge_admin.features.dependencies import VersionPublisherDep
from aurora_backend.contexts.knowledge_admin.services.documents.management import Actor
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    InvalidDocumentError,
    KbVersion,
    VersionNotFoundError,
)
from aurora_backend.contexts.knowledge_admin.services.versions.service import (
    Blocker,
    DraftStatus,
    IncompatibleVersionError,
    PublishBlockedError,
    PublishConflictError,
)
from aurora_backend.shared.persistence.vector_index.port import VectorIndexUnavailableError

UNAVAILABLE_MESSAGE = "O índice de vetores está indisponível. Nada mudou; tente de novo."
router = APIRouter(prefix="/api/knowledge", tags=["gestao-da-base"])
PublisherDep = Annotated[StaffIdentity, Depends(require_flag(Flag.PUBLISH_DOCUMENTS))]


class BlockerResponse(BaseModel):
    document_id: str
    source_id: str
    title: str
    reason: str

    @classmethod
    def of(cls, blocker: Blocker) -> "BlockerResponse":
        return cls(**blocker.__dict__)


class DraftResponse(BaseModel):
    document_count: int
    ready: bool
    blockers: list[BlockerResponse]

    @classmethod
    def of(cls, draft: DraftStatus) -> "DraftResponse":
        return cls(
            document_count=draft.document_count,
            ready=draft.ready,
            blockers=[BlockerResponse.of(b) for b in draft.blockers],
        )


class VersionResponse(BaseModel):
    id: str
    parent: str | None
    active: bool
    demo: bool
    document_count: int
    chunk_count: int
    embedding_model: str
    vector_collection: str
    published_by: str | None
    published_at: datetime

    @classmethod
    def of(cls, version: KbVersion, active_id: str | None) -> "VersionResponse":
        return cls(
            id=version.id,
            parent=version.parent,
            active=version.id == active_id,
            demo=version.demo,
            document_count=len(version.document_ids),
            chunk_count=version.chunk_count,
            embedding_model=version.embedding_model,
            vector_collection=version.vector_collection,
            published_by=version.published_by,
            published_at=version.published_at,
        )


class VersionsResponse(BaseModel):
    active: str | None
    activated_at: datetime | None
    versions: list[VersionResponse]
    draft: DraftResponse


def _actor(identity: StaffIdentity) -> Actor:
    return Actor(identity.user_id, identity.login)


@router.get("/versions")
async def list_versions(_: PublisherDep, publisher: VersionPublisherDep) -> VersionsResponse:
    listing = await publisher.overview()
    active_id = listing.active.version_id if listing.active else None
    return VersionsResponse(
        active=active_id,
        activated_at=listing.active.activated_at if listing.active else None,
        versions=[VersionResponse.of(v, active_id) for v in listing.versions],
        draft=DraftResponse.of(listing.draft),
    )


@router.post("/versions", status_code=status.HTTP_201_CREATED)
async def publish_version(
    identity: PublisherDep, publisher: VersionPublisherDep
) -> VersionResponse:
    try:
        version = await publisher.publish(_actor(identity))
    except PublishBlockedError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {
                "message": str(exc),
                "blockers": [BlockerResponse.of(b).model_dump() for b in exc.blockers],
            },
        ) from exc
    except PublishConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except VectorIndexUnavailableError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE_MESSAGE) from exc
    return VersionResponse.of(version, version.id)


@router.post("/versions/{version_id}/activate")
async def activate_version(
    version_id: str, identity: PublisherDep, publisher: VersionPublisherDep
) -> VersionResponse:
    try:
        pointer = await publisher.activate(_actor(identity), version_id)
        version = await publisher.repository.get_version(pointer.version_id)
    except (VersionNotFoundError, InvalidDocumentError) as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Versão não encontrada.") from exc
    except IncompatibleVersionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except VectorIndexUnavailableError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE_MESSAGE) from exc
    assert version is not None
    return VersionResponse.of(version, pointer.version_id)
