"""Dependências FastAPI da gestão da base."""

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from aurora_backend.contexts.knowledge_admin.services.documents.management import (
    DocumentManagement,
)
from aurora_backend.contexts.knowledge_admin.services.versions.service import VersionPublisher

UNAVAILABLE_MESSAGE = (
    "A gestão da base está indisponível: ela precisa do Mongo e da busca vetorial ligados."
)


def document_management(request: Request) -> DocumentManagement:
    management = getattr(request.app.state, "document_management", None)
    if management is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE_MESSAGE)
    return management


DocumentManagementDep = Annotated[DocumentManagement, Depends(document_management)]


def version_publisher(request: Request) -> VersionPublisher:
    publisher = getattr(request.app.state, "version_publisher", None)
    if publisher is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE_MESSAGE)
    return publisher


VersionPublisherDep = Annotated[VersionPublisher, Depends(version_publisher)]
