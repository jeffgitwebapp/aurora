"""Texto de PDF, Word, TXT e Markdown comum, em seções com título e localizador.

Funções síncronas e puras: rodam num processo separado, com tempo limite (`runner.py`).
"""

import io
import re
from dataclasses import dataclass

from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    DocumentFormat,
    InvalidDocumentError,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.files import decode_text

MAX_PDF_PAGES = 2000
MIN_TEXT_CHARS = 200
MARKDOWN_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
DOCX_HEADING_STYLES = ("heading", "título", "titulo", "title")
SCANNED_MESSAGE = (
    "Não foi possível ler texto neste PDF. Ele parece ser escaneado (imagem); PDFs sem "
    "texto não são aceitos, porque não há reconhecimento de texto (OCR)."
)


@dataclass(frozen=True)
class Section:
    heading: str
    locator: str
    text: str


def extract_sections(content: bytes, file_format: DocumentFormat) -> list[Section]:
    if file_format is DocumentFormat.PDF:
        sections = _pdf(content)
    elif file_format is DocumentFormat.DOCX:
        sections = _docx(content)
    elif file_format is DocumentFormat.MD:
        sections = _markdown(decode_text(content))
    else:
        sections = _plain_text(decode_text(content))
    sections = [section for section in sections if _letters(section.text) > 0]
    if sum(_letters(section.text) for section in sections) < MIN_TEXT_CHARS:
        if file_format is DocumentFormat.PDF:
            raise InvalidDocumentError(SCANNED_MESSAGE)
        raise InvalidDocumentError("O arquivo tem texto de menos para virar fonte da base.")
    return sections


def normalize(text: str) -> str:
    """Espaços repetidos viram um; parágrafos (linha em branco) são mantidos."""
    paragraphs = re.split(r"\n\s*\n", text.replace("\r\n", "\n"))
    cleaned = (" ".join(paragraph.split()) for paragraph in paragraphs)
    return "\n\n".join(paragraph for paragraph in cleaned if paragraph)


def _letters(text: str) -> int:
    return sum(1 for char in text if char.isalnum())


def _pdf(content: bytes) -> list[Section]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted and not reader.decrypt(""):
            raise InvalidDocumentError("PDFs protegidos por senha não são aceitos.")
        pages = reader.pages
        if len(pages) > MAX_PDF_PAGES:
            raise InvalidDocumentError("O PDF passa de 2.000 páginas.")
        sections = []
        for number, page in enumerate(pages, start=1):
            text = normalize((page.extract_text() or "").replace("\n", "\n\n"))
            sections.append(Section(f"Página {number}", f"p. {number}", text))
    except InvalidDocumentError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise InvalidDocumentError("Não foi possível ler este PDF.") from exc
    return sections


def _docx(content: bytes) -> list[Section]:
    from docx import Document as WordDocument
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = WordDocument(io.BytesIO(content))
        sections: list[Section] = []
        heading = "Início"
        buffer: list[str] = []

        def flush() -> None:
            if buffer:
                sections.append(Section(heading, heading, normalize("\n\n".join(buffer))))
                buffer.clear()

        for block in document.iter_inner_content():
            if isinstance(block, Paragraph):
                text = block.text.strip()
                style = (block.style.name if block.style is not None else "").lower()
                if text and style.startswith(DOCX_HEADING_STYLES):
                    flush()
                    heading = " ".join(text.split())[:200]
                elif text:
                    buffer.append(text)
            elif isinstance(block, Table):
                for row in block.rows:
                    cells = [" ".join(cell.text.split()) for cell in row.cells]
                    line = " | ".join(cell for cell in cells if cell)
                    if line:
                        buffer.append(line)
        flush()
    except (ValueError, KeyError, TypeError) as exc:
        raise InvalidDocumentError("Não foi possível ler este Word (.docx).") from exc
    except Exception as exc:  # lxml e zipfile levantam erros próprios para XML inválido
        raise InvalidDocumentError("Não foi possível ler este Word (.docx).") from exc
    return sections


def _markdown(text: str) -> list[Section]:
    sections: list[Section] = []
    heading = "Início"
    buffer: list[str] = []
    in_code = False
    for line in text.split("\n"):
        if line.strip().startswith("```"):
            in_code = not in_code
        match = None if in_code else MARKDOWN_HEADING.match(line)
        if match:
            if buffer:
                sections.append(Section(heading, heading, normalize("\n".join(buffer))))
                buffer = []
            heading = match.group(2).strip()[:200]
        else:
            buffer.append(line)
    if buffer:
        sections.append(Section(heading, heading, normalize("\n".join(buffer))))
    return sections


def _plain_text(text: str) -> list[Section]:
    return [Section("Texto", "texto", normalize(text))]
