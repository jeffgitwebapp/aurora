"""Apoio dos testes da gestão da base: modelo de vetores falso, extração no mesmo processo
e cadastro da base pública, como a equipe faz pela tela.

Nenhum teste chama a API do Gemini: a cota é da equipe.
"""

import hashlib
import uuid
from datetime import UTC, datetime
from pathlib import Path

from aurora_backend.contexts.conversation.services.embedding_model.port import (
    EmbeddingModelUnavailableError,
    Vector,
)
from aurora_backend.contexts.conversation.services.knowledge_base.models import KnowledgeChunk
from aurora_backend.contexts.conversation.services.knowledge_base.versioning import (
    latest_base_dir,
)
from aurora_backend.contexts.knowledge_admin.services.documents.management import Actor
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    Document,
    DocumentFormat,
    DocumentMetadata,
    DocumentState,
    DocumentType,
    KbVersion,
    ReviewStatus,
    StoredFile,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.chunking import (
    aurora_front_matter,
    extract_chunks,
)
from aurora_backend.contexts.knowledge_admin.services.processing.service import DocumentProcessor
from aurora_backend.contexts.knowledge_admin.services.versions.service import VersionPublisher

BASE_ROOT = Path(__file__).resolve().parents[3] / "docs" / "aurora-base-rag"
ACTOR = Actor("u1", "publicacao@aurora.test")
METADATA = DocumentMetadata("-", DocumentType.LEGISLATION, "-", 2026, "-", "v1")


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


async def register_base(processor: DocumentProcessor, publisher: VersionPublisher) -> KbVersion:
    """Cadastra, aprova e publica os Markdown da base curada (29 documentos, 81 trechos)."""
    now = datetime(2026, 12, 26, tzinfo=UTC)
    for path in sorted(latest_base_dir(BASE_ROOT).rglob("*.md")):
        content = path.read_bytes().replace(b"\r\n", b"\n")
        if "catalogo" in path.parts or b"\nid:" not in content:
            continue
        source_id = str(aurora_front_matter(content.decode())["id"]).strip()
        document = Document(
            id=uuid.uuid4().hex,
            source_id=source_id,
            metadata=METADATA,
            format=DocumentFormat.MD,
            file_id=uuid.uuid4().hex,
            file_name=path.name,
            file_size=len(content),
            file_sha256=hashlib.sha256(content).hexdigest(),
            state=DocumentState.PROCESSING,
            review_status=ReviewStatus.PENDING,
            created_by=ACTOR.user_id,
            created_at=now,
            updated_by=ACTOR.user_id,
            updated_at=now,
        )
        await processor.files.put(StoredFile(document.file_id, content, path.name, "text/markdown"))
        await processor.repository.insert_document(document)
        await processor.process(document.id)
        ready = await processor.repository.get_document(document.id)
        assert ready is not None and ready.state is DocumentState.DRAFT, path
        await processor.repository.update_document(
            ready.with_changes(review_status=ReviewStatus.APPROVED)
        )
    return await publisher.publish(ACTOR)
