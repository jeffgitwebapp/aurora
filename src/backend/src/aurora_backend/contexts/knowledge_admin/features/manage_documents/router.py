"""Rotas dos documentos da base (seção 5.4).

- Leitura (lista, detalhe com os trechos do rascunho, download do original):
  `manage_documents`, `review_documents` ou `publish_documents`.
- Envio, edição, remoção e reprocessamento: `manage_documents`.
- Revisão (`POST /documents/{id}/review`): `review_documents`.

Envio e edição são `multipart/form-data` (arquivo + metadados). O arquivo é lido com
limite de 20 MB; o tipo é conferido pelo conteúdo no serviço.
"""

import unicodedata
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field

from aurora_backend.contexts.access.features.guards import require_flag
from aurora_backend.contexts.access.services.access.models import Flag
from aurora_backend.contexts.access.services.access.service import StaffIdentity
from aurora_backend.contexts.knowledge_admin.features.dependencies import DocumentManagementDep
from aurora_backend.contexts.knowledge_admin.services.documents.management import (
    Actor,
    DocumentRemovedError,
    NotFailedError,
    NotReviewableError,
    UploadedFile,
)
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    Document,
    DocumentMetadata,
    DocumentNotFoundError,
    DocumentType,
    InvalidDocumentError,
    ReviewStatus,
    SourceIdTakenError,
    StoredChunk,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.files import MAX_FILE_BYTES

router = APIRouter(prefix="/api/knowledge", tags=["gestao-da-base"])

ReaderDep = Annotated[
    StaffIdentity,
    Depends(require_flag(Flag.MANAGE_DOCUMENTS, Flag.REVIEW_DOCUMENTS, Flag.PUBLISH_DOCUMENTS)),
]
ManagerDep = Annotated[StaffIdentity, Depends(require_flag(Flag.MANAGE_DOCUMENTS))]
ReviewerDep = Annotated[StaffIdentity, Depends(require_flag(Flag.REVIEW_DOCUMENTS))]
NOT_FOUND_MESSAGE = "Documento não encontrado."
TOO_LARGE_MESSAGE = "O arquivo passa de 20 MB."


class DocumentResponse(BaseModel):
    id: str
    source_id: str
    title: str
    document_type: DocumentType
    publisher: str
    year: int
    url: str
    document_version: str
    internal: bool
    format: str
    file_name: str
    file_size: int
    file_sha256: str
    state: str
    failure_reason: str | None
    review_status: str
    review_note: str | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    revision: int
    created_by: str | None
    created_at: datetime
    updated_by: str | None
    updated_at: datetime

    @classmethod
    def of(cls, document: Document) -> "DocumentResponse":
        metadata = document.metadata
        return cls(
            id=document.id,
            source_id=document.source_id,
            title=metadata.title,
            document_type=metadata.document_type,
            publisher=metadata.publisher,
            year=metadata.year,
            url=metadata.url,
            document_version=metadata.document_version,
            internal=metadata.internal,
            format=document.format.value,
            file_name=document.file_name,
            file_size=document.file_size,
            file_sha256=document.file_sha256,
            state=document.state.value,
            failure_reason=document.failure_reason,
            review_status=document.review_status.value,
            review_note=document.review_note,
            reviewed_by=document.reviewed_by,
            reviewed_at=document.reviewed_at,
            revision=document.revision,
            created_by=document.created_by,
            created_at=document.created_at,
            updated_by=document.updated_by,
            updated_at=document.updated_at,
        )


class ChunkResponse(BaseModel):
    id: str
    section: str
    locator: str
    citable_kind: str
    citable_text: str
    plain_summary: str | None
    internal: bool

    @classmethod
    def of(cls, stored: StoredChunk) -> "ChunkResponse":
        chunk = stored.chunk
        return cls(
            id=chunk.id,
            section=chunk.section,
            locator=chunk.locator,
            citable_kind=chunk.citable_kind.value,
            citable_text=chunk.citable_text,
            plain_summary=chunk.plain_summary,
            internal=chunk.internal,
        )


class ReviewRequest(BaseModel):
    decision: Literal["approved", "changes_requested"]
    revision: int = Field(ge=1)
    note: str | None = Field(default=None, max_length=2000)


class DocumentDetailResponse(BaseModel):
    document: DocumentResponse
    chunks: list[ChunkResponse]


def _actor(identity: StaffIdentity) -> Actor:
    return Actor(identity.user_id, identity.login)


async def _read(file: UploadFile) -> UploadedFile:
    content = await file.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, TOO_LARGE_MESSAGE)
    return UploadedFile(file.filename or "", content)


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, DocumentNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND_MESSAGE)
    if isinstance(
        exc, SourceIdTakenError | DocumentRemovedError | NotFailedError | NotReviewableError
    ):
        return HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))


DOCUMENT_ERRORS = (
    DocumentNotFoundError,
    SourceIdTakenError,
    DocumentRemovedError,
    NotFailedError,
    NotReviewableError,
    InvalidDocumentError,
)


@router.get("/documents")
async def list_documents(
    _: ReaderDep, management: DocumentManagementDep, include_removed: bool = False
) -> list[DocumentResponse]:
    documents = await management.list(include_removed=include_removed)
    return [DocumentResponse.of(document) for document in documents]


@router.post("/documents", status_code=status.HTTP_201_CREATED)
async def upload_document(
    identity: ManagerDep,
    management: DocumentManagementDep,
    file: Annotated[UploadFile, File()],
    source_id: Annotated[str, Form(max_length=80)],
    title: Annotated[str, Form(max_length=300)],
    document_type: Annotated[DocumentType, Form()],
    publisher: Annotated[str, Form(max_length=300)],
    year: Annotated[int, Form()],
    url: Annotated[str, Form(max_length=1000)],
    document_version: Annotated[str, Form(max_length=300)],
    internal: Annotated[bool, Form()] = False,
) -> DocumentResponse:
    metadata = DocumentMetadata(
        title, document_type, publisher, year, url, document_version, internal
    )
    upload = await _read(file)
    try:
        document = await management.upload(_actor(identity), source_id, metadata, upload)
    except DOCUMENT_ERRORS as exc:
        raise _http_error(exc) from exc
    return DocumentResponse.of(document)


@router.get("/documents/{document_id}")
async def document_detail(
    document_id: str, _: ReaderDep, management: DocumentManagementDep
) -> DocumentDetailResponse:
    try:
        document = await management.get(document_id)
        chunks = await management.draft_chunks(document_id)
    except DOCUMENT_ERRORS as exc:
        raise _http_error(exc) from exc
    return DocumentDetailResponse(
        document=DocumentResponse.of(document), chunks=[ChunkResponse.of(c) for c in chunks]
    )


@router.patch("/documents/{document_id}")
async def update_document(
    document_id: str,
    identity: ManagerDep,
    management: DocumentManagementDep,
    file: Annotated[UploadFile | None, File()] = None,
    title: Annotated[str | None, Form(max_length=300)] = None,
    document_type: Annotated[DocumentType | None, Form()] = None,
    publisher: Annotated[str | None, Form(max_length=300)] = None,
    year: Annotated[int | None, Form()] = None,
    url: Annotated[str | None, Form(max_length=1000)] = None,
    document_version: Annotated[str | None, Form(max_length=300)] = None,
    internal: Annotated[bool | None, Form()] = None,
) -> DocumentResponse:
    try:
        current = (await management.get(document_id)).metadata
        given = {
            "title": title,
            "document_type": document_type,
            "publisher": publisher,
            "year": year,
            "url": url,
            "document_version": document_version,
            "internal": internal,
        }
        changes = {key: value for key, value in given.items() if value is not None}
        metadata = DocumentMetadata(**{**current.__dict__, **changes}) if changes else None
        upload = await _read(file) if file is not None else None
        document = await management.update(_actor(identity), document_id, metadata, upload)
    except DOCUMENT_ERRORS as exc:
        raise _http_error(exc) from exc
    return DocumentResponse.of(document)


@router.delete("/documents/{document_id}")
async def remove_document(
    document_id: str, identity: ManagerDep, management: DocumentManagementDep
) -> DocumentResponse:
    try:
        document = await management.remove(_actor(identity), document_id)
    except DOCUMENT_ERRORS as exc:
        raise _http_error(exc) from exc
    return DocumentResponse.of(document)


@router.post("/documents/{document_id}/reprocess")
async def reprocess_document(
    document_id: str, identity: ManagerDep, management: DocumentManagementDep
) -> DocumentResponse:
    try:
        document = await management.reprocess(_actor(identity), document_id)
    except DOCUMENT_ERRORS as exc:
        raise _http_error(exc) from exc
    return DocumentResponse.of(document)


@router.post("/documents/{document_id}/review")
async def review_document(
    document_id: str,
    body: ReviewRequest,
    identity: ReviewerDep,
    management: DocumentManagementDep,
) -> DocumentResponse:
    try:
        document = await management.review(
            _actor(identity), document_id, ReviewStatus(body.decision), body.revision, body.note
        )
    except DOCUMENT_ERRORS as exc:
        raise _http_error(exc) from exc
    return DocumentResponse.of(document)


@router.get("/documents/{document_id}/file")
async def download_original(
    document_id: str, identity: ReaderDep, management: DocumentManagementDep
) -> Response:
    try:
        stored = await management.download(_actor(identity), document_id)
    except DOCUMENT_ERRORS as exc:
        raise _http_error(exc) from exc
    ascii_name = (
        unicodedata.normalize("NFKD", stored.file_name)
        .encode("ascii", "ignore")
        .decode()
        .replace('"', "")
        or "arquivo"
    )
    disposition = (
        f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(stored.file_name)}"
    )
    return Response(
        content=stored.content,
        media_type=stored.content_type,
        headers={
            "Content-Disposition": disposition,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
