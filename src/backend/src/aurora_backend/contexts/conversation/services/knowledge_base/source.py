"""De onde vem a base que o chat consulta: snapshot fixo ou versão publicada (G4/T1).

A versão ativa pode mudar com o app no ar (publicar ou ativar uma versão); por isso o
chat pede a base atual a cada mensagem, em vez de guardar uma só na subida.
"""

from typing import Protocol

from aurora_backend.contexts.conversation.services.knowledge.port import (
    KnowledgeUnavailableError,
)
from aurora_backend.contexts.conversation.services.knowledge_base.repository import (
    KnowledgeBaseRepository,
)


class NoPublishedBaseError(KnowledgeUnavailableError):
    """A equipe ainda não publicou nenhuma versão: não é falha, só não há fonte."""


class KnowledgeBaseSource(Protocol):
    async def current(self) -> KnowledgeBaseRepository:
        """Base vigente; KnowledgeUnavailableError quando não há base para responder."""
        ...


class PendingSource:
    """Fonte ainda não ligada: o Mongo só abre na subida (lifespan), depois do app."""

    async def current(self) -> KnowledgeBaseRepository:
        raise KnowledgeUnavailableError("A base de conhecimento ainda não está pronta.")


class SnapshotSource:
    """O snapshot do repositório (comportamento anterior à G4)."""

    def __init__(self, repository: KnowledgeBaseRepository):
        self._repository = repository

    async def current(self) -> KnowledgeBaseRepository:
        return self._repository
