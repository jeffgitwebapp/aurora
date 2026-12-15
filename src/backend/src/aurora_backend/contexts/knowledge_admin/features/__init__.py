"""Features do contexto Gestão da base."""

from fastapi import APIRouter


def create_routers() -> list[APIRouter]:
    from aurora_backend.contexts.knowledge_admin.features.manage_documents.router import (
        router as documents_router,
    )
    from aurora_backend.contexts.knowledge_admin.features.manage_versions.router import (
        router as versions_router,
    )

    return [documents_router, versions_router]
