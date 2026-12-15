"""Dependências FastAPI do contexto Acesso: serviço e token Bearer."""

from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status

from aurora_backend.contexts.access.services.access.administration import (
    AccessAdministration,
)
from aurora_backend.contexts.access.services.access.service import (
    SESSION_ENDED_MESSAGE,
    AccessService,
)

_BEARER_PREFIX = "Bearer "


def access_service(request: Request) -> AccessService:
    service = getattr(request.app.state, "access_service", None)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Acesso indisponível no momento.",
        )
    return service


def access_administration(request: Request) -> AccessAdministration:
    repository = getattr(request.app.state, "access_repository", None)
    service = getattr(request.app.state, "access_service", None)
    if repository is None or service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Acesso indisponível no momento.",
        )
    return AccessAdministration(repository, audit=service.audit)


def staff_token(authorization: Annotated[str | None, Header()] = None) -> str:
    if not authorization or not authorization.startswith(_BEARER_PREFIX):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=SESSION_ENDED_MESSAGE)
    return authorization.removeprefix(_BEARER_PREFIX)


AccessServiceDep = Annotated[AccessService, Depends(access_service)]
StaffTokenDep = Annotated[str, Depends(staff_token)]
AccessAdministrationDep = Annotated[AccessAdministration, Depends(access_administration)]
