"""Importação inicial da base atual (G3/T7, decisão 2 da G3).

Na primeira subida com a gestão da base ligada e o banco sem nenhuma versão, os
Markdown curados da versão empacotada (`knowledge_base_sources.json`, hoje v0.03) viram
documentos do rascunho, com o arquivo original no GridFS, trechos e vetores; depois, a
versão `v0.03` é publicada como **demonstração** e fica ativa. Os documentos ficam com
revisão `pending` e os trechos com status `pendente` (GD-04): a equipe revisa e publica
a próxima versão.

Roda uma vez só: com qualquer versão no banco, não faz nada. Se a subida cair no meio,
a próxima continua de onde parou (documentos já importados não são duplicados). Os
arquivos vêm do próprio pacote do backend, então a extração roda no mesmo processo.
Documento importado tem `created_by` vazio: não foi enviado por ninguém da equipe.
"""

import hashlib
import json
import logging
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aurora_backend.contexts.conversation.services.knowledge_base.models import KnowledgeChunk
from aurora_backend.contexts.conversation.services.knowledge_base.repository import (
    SOURCES_PATH,
)
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    Document,
    DocumentFormat,
    DocumentMetadata,
    DocumentState,
    DocumentType,
    ReviewStatus,
    StoredFile,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.chunking import (
    aurora_front_matter,
    extract_chunks,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.files import CONTENT_TYPES
from aurora_backend.contexts.knowledge_admin.services.processing.service import (
    DocumentProcessor,
)
from aurora_backend.contexts.knowledge_admin.services.versions.service import VersionPublisher

# Filho do logger do uvicorn: aparece no log do container em nível INFO.
LOGGER = logging.getLogger("uvicorn.error.aurora.knowledge")
YEAR = re.compile(r"\b(1[89]\d\d|20\d\d)\b")
Clock = Callable[[], datetime]


class SeedError(RuntimeError):
    """A importação inicial não terminou (documento com falha no pacote)."""


async def extract_in_process(
    content: bytes, file_format: DocumentFormat, source_id: str, metadata: DocumentMetadata
) -> list[KnowledgeChunk]:
    return extract_chunks(content, file_format, source_id, metadata)


async def import_base_once(
    processor: DocumentProcessor,
    publisher: VersionPublisher,
    *,
    sources_path: Path = SOURCES_PATH,
    clock: Clock = lambda: datetime.now(UTC),
) -> str | None:
    """Importa e publica a base empacotada; devolve o id da versão, ou None se já havia."""
    repository = processor.repository
    if await repository.list_versions() or await repository.get_active() is not None:
        return None
    if any(document.created_by is not None for document in await repository.list_documents()):
        LOGGER.info("aurora.seed: há documentos enviados pela equipe; importação pulada")
        return None
    bundle: dict[str, Any] = json.loads(sources_path.read_text(encoding="utf-8"))
    version_id = str(bundle["kb_version"])
    seeder = DocumentProcessor(
        repository,
        processor.files,
        processor.embedding_model,
        processor.index,
        extract=extract_in_process,
        collection=processor.collection,
    )
    for item in bundle["files"]:
        document = await _document_for(seeder, item, version_id, clock)
        if document.state is not DocumentState.DRAFT:
            outcome = await seeder.process(document.id)
            if outcome is None or outcome.state is not DocumentState.DRAFT:
                reason = outcome.failure_reason if outcome else "estado inesperado"
                raise SeedError(f"{document.source_id}: {reason}")
    version = await publisher.publish_demo(version_id)
    LOGGER.info(
        "aurora.seed: base %s importada (%d documentos, %d trechos) e ativa como demonstração",
        version.id,
        len(version.document_ids),
        version.chunk_count,
    )
    return version.id


async def _document_for(
    seeder: DocumentProcessor, item: dict[str, str], version_id: str, clock: Clock
) -> Document:
    text = item["text"]
    front = aurora_front_matter(text)
    source_id = str(front["id"]).strip()
    existing = await seeder.repository.get_document_by_source_id(source_id)
    if existing is not None:
        if existing.state is not DocumentState.DRAFT:
            existing = existing.with_changes(state=DocumentState.PROCESSING, failure_reason=None)
            await seeder.repository.update_document(existing)
        return existing
    content = text.encode("utf-8")
    first = extract_chunks(content, DocumentFormat.MD, source_id, _placeholder(version_id))[0]
    metadata = DocumentMetadata(
        title=first.title,
        document_type=DocumentType(first.kind),
        publisher=first.publisher,
        year=_year(front, clock().year),
        url=first.url,
        document_version=first.version or version_id,
        internal=first.internal,
    )
    file_name = Path(item["path"]).name
    sha256 = hashlib.sha256(content).hexdigest()
    stored = StoredFile(
        id=uuid.uuid4().hex,
        content=content,
        file_name=file_name,
        content_type=CONTENT_TYPES[DocumentFormat.MD],
        metadata={"source_id": source_id, "sha256": sha256, "imported_from": version_id},
    )
    await seeder.files.put(stored)
    now = clock()
    document = Document(
        id=uuid.uuid4().hex,
        source_id=source_id,
        metadata=metadata,
        format=DocumentFormat.MD,
        file_id=stored.id,
        file_name=file_name,
        file_size=len(content),
        file_sha256=sha256,
        state=DocumentState.PROCESSING,
        review_status=ReviewStatus.PENDING,
        created_by=None,
        created_at=now,
        updated_by=None,
        updated_at=now,
    )
    await seeder.repository.insert_document(document)
    return document


def _year(front: dict[str, Any], current_year: int) -> int:
    for key in ("data", "verificado_em"):
        match = YEAR.search(str(front.get(key) or ""))
        if match and 1800 <= int(match.group(1)) <= current_year + 1:
            return int(match.group(1))
    return current_year


def _placeholder(version_id: str) -> DocumentMetadata:
    """Metadados do formulário não são usados no Markdown Aurora (o cabeçalho manda)."""
    return DocumentMetadata("-", DocumentType.LEGISLATION, "-", 2000, "-", version_id)
