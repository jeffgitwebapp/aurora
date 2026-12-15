"""Seções → trechos (`KnowledgeChunk`) no mesmo formato do chat.

- PDF/Word/TXT/Markdown comum: trechos de até ~1.200 caracteres (máximo 1.500), por
  parágrafo e, se preciso, por frase. Id `<source_id>#<título>` (página no PDF), com
  sufixo `-2`, `-3`… quando a seção vira mais de um trecho ou o título se repete.
- Markdown no formato Aurora: os trechos e ids do arquivo (curadoria) são mantidos.
- `vector_passages`: divide um texto citável longo em partes só para gerar vetores; o id
  do trecho e o texto citado continuam inteiros (trechos curados chegam a ~5.200).
"""

import re
import unicodedata
from typing import Any

from aurora_backend.contexts.conversation.services.knowledge_base.ingestion import (
    KnowledgeIngestionError,
    is_aurora_markdown,
    parse_markdown_text,
)
from aurora_backend.contexts.conversation.services.knowledge_base.models import (
    KnowledgeChunk,
    ReviewStatus,
)
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    DocumentFormat,
    DocumentMetadata,
    InvalidDocumentError,
    citable_kind_for,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.extractors import (
    Section,
    extract_sections,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.files import decode_text

TARGET_CHARS = 1200
MAX_CHARS = 1500
MAX_CHUNKS = 5000
MAX_SLUG = 60
SENTENCE_END = re.compile(r"(?<=[.!?;:])\s+")


def extract_chunks(
    content: bytes,
    file_format: DocumentFormat,
    source_id: str,
    metadata: DocumentMetadata,
) -> list[KnowledgeChunk]:
    """Texto do arquivo em trechos prontos para revisão; arquivo ruim → InvalidDocumentError."""
    if file_format is DocumentFormat.MD:
        text = decode_text(content)
        if is_aurora_markdown(text):
            return _aurora_chunks(text, source_id)
    chunks = _chunks_from_sections(extract_sections(content, file_format), source_id, metadata)
    if len(chunks) > MAX_CHUNKS:
        raise InvalidDocumentError("O documento gera trechos demais (mais de 5.000).")
    return chunks


def aurora_front_matter(text: str) -> dict[str, Any]:
    """Cabeçalho de um Markdown Aurora, para sugerir os metadados no formulário."""
    try:
        front, _ = parse_markdown_text(text, "arquivo enviado")
    except KnowledgeIngestionError as exc:
        raise InvalidDocumentError(f"Markdown no formato Aurora inválido: {exc}") from exc
    return front


def vector_passages(text: str, max_chars: int = MAX_CHARS) -> list[str]:
    """Partes de até `max_chars` caracteres, cortadas em parágrafo, frase ou espaço."""
    return _split_text(text, target=max_chars, maximum=max_chars) or [text]


def _aurora_chunks(text: str, source_id: str) -> list[KnowledgeChunk]:
    try:
        front, chunks = parse_markdown_text(text, "arquivo enviado")
    except KnowledgeIngestionError as exc:
        raise InvalidDocumentError(f"Markdown no formato Aurora inválido: {exc}") from exc
    if str(front.get("id", "")).strip() != source_id:
        raise InvalidDocumentError(
            f"O id do cabeçalho ({front.get('id')}) é diferente do identificador informado "
            f"({source_id})."
        )
    seen: set[str] = set()
    for chunk in chunks:
        if not chunk.id.startswith(f"{source_id}#"):
            raise InvalidDocumentError(f"O trecho {chunk.id} precisa começar por {source_id}#.")
        if chunk.id in seen:
            raise InvalidDocumentError(f"O trecho {chunk.id} aparece mais de uma vez.")
        seen.add(chunk.id)
    return chunks


def _chunks_from_sections(
    sections: list[Section], source_id: str, metadata: DocumentMetadata
) -> list[KnowledgeChunk]:
    citable_kind = citable_kind_for(metadata.document_type)
    used: dict[str, int] = {}
    chunks: list[KnowledgeChunk] = []
    for section in sections:
        parts = _split_text(section.text, target=TARGET_CHARS, maximum=MAX_CHARS)
        base = _slug(section.locator if section.locator.startswith("p. ") else section.heading)
        for number, part in enumerate(parts, start=1):
            count = used.get(base, 0) + 1
            used[base] = count
            chunk_id = f"{source_id}#{base}" if count == 1 else f"{source_id}#{base}-{count}"
            locator = section.locator if len(parts) == 1 else f"{section.locator}, parte {number}"
            chunks.append(
                KnowledgeChunk(
                    id=chunk_id,
                    doc_id=source_id,
                    kind=metadata.document_type.value,
                    title=metadata.title,
                    section=section.heading,
                    locator=locator,
                    citable_text=part,
                    citable_kind=citable_kind,
                    plain_summary=None,
                    scope_notes=(),
                    topics=(),
                    test_questions=(),
                    url=metadata.url,
                    version=metadata.document_version,
                    publisher=metadata.publisher,
                    status=ReviewStatus.PENDING,
                    internal=metadata.internal,
                )
            )
    return chunks


def _split_text(text: str, *, target: int, maximum: int) -> list[str]:
    pieces: list[str] = []
    for paragraph in (p.strip() for p in text.split("\n\n")):
        if not paragraph:
            continue
        if len(paragraph) <= maximum:
            pieces.append(paragraph)
            continue
        for sentence in SENTENCE_END.split(paragraph):
            pieces.extend(_hard_split(sentence, maximum))
    parts: list[str] = []
    current = ""
    for piece in pieces:
        joined = f"{current}\n\n{piece}" if current else piece
        if current and len(joined) > target:
            parts.append(current)
            current = piece
        else:
            current = joined
        if len(current) > maximum:  # só acontece quando target > maximum
            parts.append(current)
            current = ""
    if current:
        parts.append(current)
    return parts


def _hard_split(text: str, maximum: int) -> list[str]:
    parts: list[str] = []
    while len(text) > maximum:
        cut = text.rfind(" ", 0, maximum)
        cut = cut if cut > maximum // 2 else maximum
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        parts.append(text)
    return parts


def _slug(text: str) -> str:
    ascii_text = (
        unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    )
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return slug[:MAX_SLUG].rstrip("-") or "trecho"
