"""Apoio dos testes da gestão da base: modelo de vetores falso e extração no mesmo processo."""

import hashlib

from aurora_backend.contexts.conversation.services.embedding_model.port import (
    EmbeddingModelUnavailableError,
    Vector,
)
from aurora_backend.contexts.conversation.services.knowledge_base.models import KnowledgeChunk
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    DocumentFormat,
    DocumentMetadata,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.chunking import extract_chunks


class FakeEmbedding:
    """Vetores determinísticos pelo texto; conta chamadas e pode simular falha."""

    model = "fake"
    revision = "r1"
    dimensions = 8

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.fail = False

    async def embed_query(self, text: str) -> Vector:
        if self.fail:
            raise EmbeddingModelUnavailableError("fora do ar")
        return self._vector(text)

    async def embed_passages(self, texts: tuple[str, ...]) -> tuple[Vector, ...]:
        if self.fail:
            raise EmbeddingModelUnavailableError("fora do ar")
        self.calls.append(texts)
        return tuple(self._vector(text) for text in texts)

    @staticmethod
    def _vector(text: str) -> Vector:
        digest = hashlib.sha256(text.encode()).digest()
        return tuple(byte / 255 + 0.01 for byte in digest[:8])

    @property
    def embedded(self) -> int:
        return sum(len(call) for call in self.calls)


async def extract_here(
    content: bytes, file_format: DocumentFormat, source_id: str, metadata: DocumentMetadata
) -> list[KnowledgeChunk]:
    return extract_chunks(content, file_format, source_id, metadata)
