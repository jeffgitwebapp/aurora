"""Conferência do arquivo enviado pelo conteúdo, não pelo nome (V-12).

- Até 20 MB. A extensão diz o formato pretendido; a assinatura precisa bater.
- PDF: começa por `%PDF-`.
- Word: ZIP com `word/document.xml`; sem macros (`vbaProject.bin`), sem caminhos
  absolutos ou com `..`, até 2.000 entradas e 200 MB descompactados (bomba de ZIP).
  O `.doc` antigo e o `.docm` ficam fora.
- TXT e Markdown: UTF-8 válido, sem bytes nulos.
"""

import io
import zipfile
from pathlib import PurePosixPath

from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    DocumentFormat,
    InvalidDocumentError,
)

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_ZIP_ENTRIES = 2000
MAX_ZIP_UNCOMPRESSED = 200 * 1024 * 1024
MAX_FILE_NAME = 255
EXTENSIONS = {
    ".pdf": DocumentFormat.PDF,
    ".docx": DocumentFormat.DOCX,
    ".txt": DocumentFormat.TXT,
    ".md": DocumentFormat.MD,
    ".markdown": DocumentFormat.MD,
}
CONTENT_TYPES = {
    DocumentFormat.PDF: "application/pdf",
    DocumentFormat.DOCX: (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ),
    DocumentFormat.TXT: "text/plain; charset=utf-8",
    DocumentFormat.MD: "text/markdown; charset=utf-8",
}
ACCEPTED_MESSAGE = "Envie um arquivo PDF, Word (.docx), TXT ou Markdown (.md)."


def safe_display_name(file_name: str) -> str:
    """Só o nome final, para exibir; nunca vira caminho no servidor."""
    name = PurePosixPath(file_name.replace("\\", "/")).name.strip()
    cleaned = "".join(char for char in name if char.isprintable())
    return cleaned[:MAX_FILE_NAME] or "arquivo"


def detect_format(content: bytes, file_name: str) -> DocumentFormat:
    if not content:
        raise InvalidDocumentError("O arquivo está vazio.")
    if len(content) > MAX_FILE_BYTES:
        raise InvalidDocumentError("O arquivo passa de 20 MB.")
    suffix = PurePosixPath(safe_display_name(file_name).lower()).suffix
    declared = EXTENSIONS.get(suffix)
    if declared is None:
        raise InvalidDocumentError(ACCEPTED_MESSAGE)
    if declared is DocumentFormat.PDF:
        _check_pdf(content)
    elif declared is DocumentFormat.DOCX:
        _check_docx(content)
    else:
        decode_text(content)
    return declared


def decode_text(content: bytes) -> str:
    if b"\x00" in content:
        raise InvalidDocumentError("O arquivo de texto tem conteúdo binário.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidDocumentError("O arquivo de texto precisa estar em UTF-8.") from exc
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _check_pdf(content: bytes) -> None:
    if not content[:1024].lstrip().startswith(b"%PDF-"):
        raise InvalidDocumentError("O arquivo não é um PDF válido.")


def _check_docx(content: bytes) -> None:
    not_docx = "O arquivo não é um Word (.docx) válido. O formato .doc antigo não é aceito."
    if not content.startswith(b"PK\x03\x04"):
        raise InvalidDocumentError(not_docx)
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
    except zipfile.BadZipFile as exc:
        raise InvalidDocumentError(not_docx) from exc
    if len(entries) > MAX_ZIP_ENTRIES:
        raise InvalidDocumentError("O Word tem partes internas demais.")
    if sum(entry.file_size for entry in entries) > MAX_ZIP_UNCOMPRESSED:
        raise InvalidDocumentError("O Word descompactado passa do limite permitido.")
    names = {entry.filename for entry in entries}
    for name in names:
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts:
            raise InvalidDocumentError(not_docx)
    if "word/document.xml" not in names or "[Content_Types].xml" not in names:
        raise InvalidDocumentError(not_docx)
    if any(name.lower().endswith("vbaproject.bin") for name in names):
        raise InvalidDocumentError("Documentos do Word com macros não são aceitos.")
