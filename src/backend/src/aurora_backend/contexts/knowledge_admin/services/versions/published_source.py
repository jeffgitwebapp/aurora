"""A versão ativa da base, lida do Mongo, como fonte do chat (G4/T1).

Implementa a porta KnowledgeBaseSource do contexto de conversa. O ponteiro da versão
ativa é lido a cada mensagem (uma leitura de um documento); os trechos só são
carregados de novo quando a versão muda. Com o banco fora do ar, o chat
recebe KnowledgeUnavailableError (503). Sem nenhuma versão publicada, recebe
NoPublishedBaseError e responde que não encontrou fonte (GU-12).
"""

import asyncio
import logging

from aurora_backend.contexts.conversation.services.knowledge.port import (
    KnowledgeUnavailableError,
)
from aurora_backend.contexts.conversation.services.knowledge_base.models import (
    KnowledgeBaseSnapshot,
)
from aurora_backend.contexts.conversation.services.knowledge_base.repository import (
    KnowledgeBaseRepository,
)
from aurora_backend.contexts.conversation.services.knowledge_base.source import (
    NoPublishedBaseError,
)
from aurora_backend.contexts.knowledge_admin.services.documents.port import DocumentRepository

# Filho do logger do uvicorn: aparece no log do container em nível INFO.
LOGGER = logging.getLogger("uvicorn.error.aurora.knowledge")

NO_ACTIVE_VERSION = "Nenhuma versão da base está ativa."
UNREADABLE_VERSION = "Não foi possível ler a versão ativa da base."


class PublishedVersionSource:
    def __init__(self, repository: DocumentRepository):
        self._repository = repository
        self._loaded: KnowledgeBaseRepository | None = None
        self._lock = asyncio.Lock()

    async def current(self) -> KnowledgeBaseRepository:
        try:
            pointer = await self._repository.get_active()
        except Exception as exc:  # banco fora do ar: falha fechada, detalhe só no log
            LOGGER.warning("aurora.knowledge: ponteiro da versão ativa ilegível: %s", exc)
            raise KnowledgeUnavailableError(UNREADABLE_VERSION) from exc
        if pointer is None:
            raise NoPublishedBaseError(NO_ACTIVE_VERSION)
        loaded = self._loaded
        if loaded is not None and loaded.kb_version == pointer.version_id:
            return loaded
        async with self._lock:
            loaded = self._loaded
            if loaded is None or loaded.kb_version != pointer.version_id:
                loaded = await self._load(pointer.version_id)
                self._loaded = loaded
        return loaded

    async def _load(self, version_id: str) -> KnowledgeBaseRepository:
        try:
            version = await self._repository.get_version(version_id)
            stored = await self._repository.list_chunks(version_id)
        except Exception as exc:
            LOGGER.warning("aurora.knowledge: versão %s ilegível: %s", version_id, exc)
            raise KnowledgeUnavailableError(UNREADABLE_VERSION) from exc
        if version is None or len(stored) != version.chunk_count:
            LOGGER.warning(
                "aurora.knowledge: versão %s incompleta (%d de %s trechos)",
                version_id,
                len(stored),
                version.chunk_count if version is not None else "?",
            )
            raise KnowledgeUnavailableError(UNREADABLE_VERSION)
        chunks = tuple(sorted((item.chunk for item in stored), key=lambda chunk: chunk.id))
        LOGGER.info(
            "aurora.knowledge: chat usando a versão %s (%d trechos)", version_id, len(chunks)
        )
        return KnowledgeBaseRepository(
            KnowledgeBaseSnapshot(
                kb_version=version_id, source_hash=version.source_hash, chunks=chunks
            ),
            vector_collection=version.vector_collection,
            embedding_model=version.embedding_model,
        )
