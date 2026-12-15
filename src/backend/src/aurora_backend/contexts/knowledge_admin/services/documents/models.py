"""Documentos da base, trechos e versões publicadas (G3, seções 5.2 e 5.5 do plano).

- `Document`: um arquivo enviado (PDF, Word, TXT ou Markdown) com metadados
  obrigatórios (RNF04), estado do processamento e estado da revisão. Editar volta a
  revisão para `pending`; remover marca `removed` (as versões publicadas não mudam).
- `StoredChunk`: um trecho no mesmo formato do chat (`KnowledgeChunk`), mais o documento
  de origem, o escopo (`draft` ou o id da versão) e o `content_hash` usado para
  reaproveitar vetores (O-07).
- `KbVersion`: versão publicada, imutável. A versão ativa é um ponteiro único
  (`ActivePointer`), trocado com uma escrita só (V-10).
"""

import hashlib
import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum

from aurora_backend.contexts.conversation.services.knowledge_base.models import (
    CitableKind,
    KnowledgeChunk,
)

DRAFT_SCOPE = "draft"
SOURCE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,79}$")
VERSION_PATTERN = re.compile(r"^v(\d+)\.(\d{2})$")
MAX_TITLE = 300
MAX_PUBLISHER = 300
MAX_URL = 1000
MAX_DOCUMENT_VERSION = 300
MAX_NOTE = 2000


class DocumentFormat(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    TXT = "txt"
    MD = "md"


class DocumentState(StrEnum):
    PROCESSING = "processing"  # extração e vetores em andamento (O-06)
    DRAFT = "draft"  # pronto, no rascunho da próxima versão
    FAILED = "failed"  # extração ou vetores falharam; `failure_reason` diz o motivo
    REMOVED = "removed"  # fora do rascunho; continua nas versões já publicadas


class ReviewStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    CHANGES_REQUESTED = "changes_requested"


class DocumentType(StrEnum):
    """Tipo informado no formulário; define `kind` e `citable_kind` dos trechos (V-06)."""

    LEGISLATION = "legislacao"
    CASE_LAW = "jurisprudencia"
    OFFICIAL_GUIDE = "guia-oficial"
    CIVIL_SOCIETY_GUIDE = "guia-sociedade-civil"
    DATA = "dados"
    SCIENTIFIC_LITERATURE = "literatura-cientifica"
    PROFESSIONAL_REFERENCE = "referencia-tecnica-profissional"
    PROFESSIONAL_STANDARD = "norma-tecnica-profissional"


CITABLE_KIND_BY_TYPE: dict[DocumentType, CitableKind] = {
    DocumentType.LEGISLATION: CitableKind.OFFICIAL_TEXT,
    DocumentType.CASE_LAW: CitableKind.OFFICIAL_TEXT,
    DocumentType.DATA: CitableKind.DATA,
}


def citable_kind_for(document_type: DocumentType) -> CitableKind:
    """Texto de PDF/Word/TXT é citável como texto da fonte, salvo lei e dados (V-06)."""
    return CITABLE_KIND_BY_TYPE.get(document_type, CitableKind.SOURCE_EXCERPT)


class InvalidDocumentError(ValueError):
    """Metadados, arquivo ou transição fora das regras."""


class DocumentNotFoundError(LookupError):
    """Documento inexistente."""


class SourceIdTakenError(ValueError):
    """Já existe documento com este `source_id`."""


class VersionNotFoundError(LookupError):
    """Versão inexistente."""


class VersionExistsError(ValueError):
    """Já existe versão com este id."""


@dataclass(frozen=True)
class DocumentMetadata:
    title: str
    document_type: DocumentType
    publisher: str
    year: int
    url: str
    document_version: str
    internal: bool = False


@dataclass(frozen=True)
class Document:
    id: str
    source_id: str
    metadata: DocumentMetadata
    format: DocumentFormat
    file_id: str
    file_name: str  # só para exibição: nunca usado como caminho (V-12)
    file_size: int
    file_sha256: str
    state: DocumentState
    review_status: ReviewStatus
    created_by: str | None
    created_at: datetime
    updated_by: str | None
    updated_at: datetime
    revision: int = 1
    failure_reason: str | None = None
    review_note: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None

    def with_changes(self, **changes: object) -> "Document":
        return replace(self, **changes)  # type: ignore[arg-type]


@dataclass(frozen=True)
class StoredChunk:
    scope: str  # DRAFT_SCOPE ou o id da versão publicada
    document_id: str
    content_hash: str
    chunk: KnowledgeChunk


@dataclass(frozen=True)
class KbVersion:
    id: str
    parent: str | None
    document_ids: tuple[str, ...]
    chunk_count: int
    embedding_model: str
    embedding_revision: str
    embedding_dimensions: int
    vector_collection: str
    source_hash: str
    published_by: str | None
    published_at: datetime
    demo: bool = False  # versão importada com documentos ainda não aprovados (GD-04)


@dataclass(frozen=True)
class ActivePointer:
    version_id: str
    activated_by: str | None
    activated_at: datetime


@dataclass(frozen=True)
class StoredFile:
    id: str
    content: bytes
    file_name: str
    content_type: str
    metadata: dict[str, str] = field(default_factory=dict)


def validate_source_id(source_id: str) -> str:
    if not SOURCE_ID_PATTERN.fullmatch(source_id):
        raise InvalidDocumentError(
            "O identificador da fonte deve ter de 2 a 80 caracteres: letras minúsculas sem "
            "acento, números e hífen."
        )
    return source_id


def validate_metadata(metadata: DocumentMetadata, *, current_year: int) -> DocumentMetadata:
    title = metadata.title.strip()
    publisher = metadata.publisher.strip()
    url = metadata.url.strip()
    document_version = metadata.document_version.strip()
    if not title or len(title) > MAX_TITLE:
        raise InvalidDocumentError("Informe o título (até 300 caracteres).")
    if not publisher or len(publisher) > MAX_PUBLISHER:
        raise InvalidDocumentError("Informe o órgão ou a autoria (até 300 caracteres).")
    if not 1800 <= metadata.year <= current_year + 1:
        raise InvalidDocumentError("Informe um ano válido.")
    if not url or len(url) > MAX_URL:
        raise InvalidDocumentError("Informe a URL ou a referência da fonte (até 1000 caracteres).")
    if not document_version or len(document_version) > MAX_DOCUMENT_VERSION:
        raise InvalidDocumentError(
            "Informe a versão do documento, por exemplo a data da consulta (até 300 caracteres)."
        )
    return replace(
        metadata,
        title=title,
        publisher=publisher,
        url=url,
        document_version=document_version,
    )


def content_hash(chunk: KnowledgeChunk) -> str:
    """Hash do texto que vira vetor: igual → o vetor do rascunho é reaproveitado (O-07)."""
    payload = "\n".join((chunk.title, chunk.section, chunk.citable_text, chunk.plain_summary or ""))
    return hashlib.sha256(payload.encode()).hexdigest()


def parse_version(version_id: str) -> tuple[int, int]:
    match = VERSION_PATTERN.fullmatch(version_id)
    if not match:
        raise InvalidDocumentError(f"Versão inválida: {version_id}")
    return int(match.group(1)), int(match.group(2))


def next_version(current: str | None) -> str:
    """v0.03 → v0.04 → … → v0.99 → v1.00; sem versão → v0.01."""
    if current is None:
        return "v0.01"
    major, minor = parse_version(current)
    return f"v{major + 1}.00" if minor == 99 else f"v{major}.{minor + 1:02d}"


def vector_collection_for(version_id: str) -> str:
    major, minor = parse_version(version_id)
    return f"kb_v{major}_{minor:02d}"
