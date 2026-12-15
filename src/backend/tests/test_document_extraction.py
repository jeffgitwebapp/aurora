"""Gestão da base (G3/T2): conferência do arquivo, extração e divisão em trechos."""

import io
import time
import zipfile
from pathlib import Path

import pytest
from docx import Document as WordDocument
from pypdf import PdfWriter

from aurora_backend.contexts.conversation.services.knowledge_base.models import (
    CitableKind,
    KnowledgeChunk,
    ReviewStatus,
)
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    DocumentFormat,
    DocumentMetadata,
    DocumentType,
    InvalidDocumentError,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.chunking import (
    MAX_CHARS,
    aurora_front_matter,
    extract_chunks,
    vector_passages,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.files import (
    MAX_FILE_BYTES,
    detect_format,
    safe_display_name,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.runner import (
    ExtractionFailedError,
    run_extraction,
)

BASE = Path(__file__).resolve().parents[3] / "docs" / "aurora-base-rag" / "v0.03"
AURORA_MD = BASE / "legislacao" / "lei-14188-2021-sinal-vermelho.md"
METADATA = DocumentMetadata(
    title="Guia de atendimento",
    document_type=DocumentType.OFFICIAL_GUIDE,
    publisher="Ministério das Mulheres",
    year=2025,
    url="https://www.gov.br/mulheres/guia.pdf",
    document_version="Edição 2025",
)
PARAGRAPH = (
    "A violência psicológica é crime no Brasil desde 2021. Ela inclui ameaça, humilhação, "
    "manipulação, isolamento e controle. Quem passa por isso pode pedir medida protetiva. "
)


def make_pdf(pages: list[list[str]]) -> bytes:
    """PDF mínimo com texto real (Helvetica, WinAnsi), uma lista de linhas por página."""
    objects: list[bytes] = []
    page_ids = [4 + 2 * index for index in range(len(pages))]
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids).encode()
    objects.append(b"<< /Type /Pages /Kids [" + kids + b"] /Count %d >>" % len(pages))
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    for page_id, lines in zip(page_ids, pages, strict=True):
        escaped = [
            line.encode("cp1252")
            .replace(b"\\", b"\\\\")
            .replace(b"(", b"\\(")
            .replace(b")", b"\\)")
            for line in lines
        ]
        stream = (
            b"BT /F1 10 Tf 14 TL 40 800 Td "
            + b" ".join(b"(" + line + b") Tj T*" for line in escaped)
            + b" ET"
        )
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % (page_id + 1)
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    output = io.BytesIO()
    output.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(output.tell())
        output.write(b"%d 0 obj\n" % number + body + b"\nendobj\n")
    xref = output.tell()
    output.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        output.write(b"%010d 00000 n \n" % offset)
    output.write(
        b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    )
    return output.getvalue()


def make_docx() -> bytes:
    document = WordDocument()
    document.add_heading("Guia de atendimento", level=0)
    document.add_paragraph(PARAGRAPH)
    document.add_heading("Medidas protetivas de urgência", level=1)
    document.add_paragraph(PARAGRAPH * 2)
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Canal"
    table.cell(0, 1).text = "Telefone"
    table.cell(1, 0).text = "Central de Atendimento à Mulher"
    table.cell(1, 1).text = "180"
    document.add_heading("Medidas protetivas de urgência", level=1)
    document.add_paragraph(PARAGRAPH)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def chunks_of(
    content: bytes, file_format: DocumentFormat, **metadata: object
) -> list[KnowledgeChunk]:
    data = METADATA if not metadata else DocumentMetadata(**{**METADATA.__dict__, **metadata})
    return extract_chunks(content, file_format, "guia-atendimento", data)


# --- conferência do arquivo -----------------------------------------------------------


def test_format_comes_from_the_content_not_only_the_name() -> None:
    assert detect_format(make_pdf([["Olá"]]), "guia.PDF") is DocumentFormat.PDF
    assert detect_format(make_docx(), "guia.docx") is DocumentFormat.DOCX
    assert detect_format(b"texto", "notas.txt") is DocumentFormat.TXT
    assert detect_format(b"# T\n", "base.markdown") is DocumentFormat.MD

    for content, name in (
        (b"MZ\x90\x00 executavel", "guia.pdf"),  # extensão de PDF, conteúdo não
        (make_pdf([["x"]]), "guia.docx"),
        (b"\xd0\xcf\x11\xe0 doc antigo", "guia.doc"),
        (b"texto", "guia.exe"),
        (b"texto", "sem-extensao"),
        ("acentuação".encode("latin-1"), "notas.txt"),  # não é UTF-8
        (b"abc\x00def", "notas.md"),
        (b"", "vazio.txt"),
        (b"%PDF-" + b"0" * MAX_FILE_BYTES, "grande.pdf"),
    ):
        with pytest.raises(InvalidDocumentError):
            detect_format(content, name)


def zip_with(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


@pytest.mark.parametrize(
    "entries",
    [
        {"[Content_Types].xml": b"x"},  # sem word/document.xml
        {"[Content_Types].xml": b"x", "word/document.xml": b"x", "word/vbaProject.bin": b"m"},
        {"[Content_Types].xml": b"x", "word/document.xml": b"x", "../fora.txt": b"x"},
    ],
)
def test_unsafe_or_fake_word_files_are_refused(entries: dict[str, bytes]) -> None:
    with pytest.raises(InvalidDocumentError):
        detect_format(zip_with(entries), "guia.docx")


def test_display_name_never_keeps_a_path() -> None:
    assert safe_display_name("../../etc/passwd") == "passwd"
    assert safe_display_name("C:\\Users\\x\\guia.pdf") == "guia.pdf"
    assert safe_display_name("a\nb.pdf") == "ab.pdf"
    assert safe_display_name("") == "arquivo"


# --- extração e trechos ---------------------------------------------------------------


def test_pdf_text_becomes_page_chunks_with_the_form_metadata() -> None:
    pdf = make_pdf([[PARAGRAPH[:90], PARAGRAPH[90:]], [], ["Ligue 180 para orientação. " * 4]])

    chunks = chunks_of(pdf, DocumentFormat.PDF)

    assert [chunk.id for chunk in chunks] == ["guia-atendimento#p-1", "guia-atendimento#p-3"]
    first = chunks[0]
    assert "violência psicológica é crime" in first.citable_text
    assert (first.locator, first.section) == ("p. 1", "Página 1")
    assert first.citable_kind is CitableKind.SOURCE_EXCERPT
    assert first.status is ReviewStatus.PENDING
    assert (first.doc_id, first.kind, first.title, first.url, first.version, first.publisher) == (
        "guia-atendimento",
        "guia-oficial",
        "Guia de atendimento",
        "https://www.gov.br/mulheres/guia.pdf",
        "Edição 2025",
        "Ministério das Mulheres",
    )


def test_scanned_pdf_without_text_is_refused_with_an_explanation() -> None:
    writer = PdfWriter()
    writer.add_blank_page(595, 842)
    buffer = io.BytesIO()
    writer.write(buffer)

    with pytest.raises(InvalidDocumentError, match="escaneado"):
        chunks_of(buffer.getvalue(), DocumentFormat.PDF)


def test_broken_pdf_is_refused() -> None:
    with pytest.raises(InvalidDocumentError):
        chunks_of(b"%PDF-1.4\nlixo sem estrutura " * 20, DocumentFormat.PDF)


def test_word_is_split_by_headings_and_keeps_tables() -> None:
    chunks = chunks_of(make_docx(), DocumentFormat.DOCX, document_type=DocumentType.LEGISLATION)

    assert [chunk.id for chunk in chunks] == [
        "guia-atendimento#guia-de-atendimento",
        "guia-atendimento#medidas-protetivas-de-urgencia",
        "guia-atendimento#medidas-protetivas-de-urgencia-2",
    ]
    assert chunks[1].section == "Medidas protetivas de urgência"
    assert "Central de Atendimento à Mulher | 180" in chunks[1].citable_text
    assert chunks[0].citable_kind is CitableKind.OFFICIAL_TEXT


def test_plain_markdown_is_split_by_headings() -> None:
    text = (
        f"# Guia\n\n{PARAGRAPH}\n\n## Onde buscar ajuda\n\n{PARAGRAPH}\n\n"
        "```\n# não é título\n```\n"
    )

    chunks = chunks_of(text.encode(), DocumentFormat.MD, document_type=DocumentType.DATA)

    assert [chunk.section for chunk in chunks] == ["Guia", "Onde buscar ajuda"]
    assert "# não é título" in chunks[1].citable_text
    assert chunks[0].citable_kind is CitableKind.DATA


def test_long_text_is_split_into_parts_under_the_limit() -> None:
    text = "\n\n".join([PARAGRAPH * 3] * 12) + "\n\n" + "palavra " * 600

    chunks = chunks_of(text.encode(), DocumentFormat.TXT)

    assert len(chunks) > 5
    assert all(len(chunk.citable_text) <= MAX_CHARS for chunk in chunks)
    assert chunks[0].id == "guia-atendimento#texto"
    assert chunks[1].id == "guia-atendimento#texto-2"
    assert chunks[1].locator == "texto, parte 2"
    joined = " ".join(" ".join(chunk.citable_text.split()) for chunk in chunks)
    assert joined.count("palavra") == 600  # nada se perde na divisão


def test_too_little_text_is_refused() -> None:
    with pytest.raises(InvalidDocumentError, match="texto de menos"):
        chunks_of("Só isto.".encode(), DocumentFormat.TXT)


def test_aurora_markdown_keeps_the_curated_chunks_and_ids() -> None:
    content = AURORA_MD.read_bytes()

    chunks = extract_chunks(content, DocumentFormat.MD, "lei-14188-2021", METADATA)
    front = aurora_front_matter(content.decode())

    assert chunks and all(chunk.id.startswith("lei-14188-2021#") for chunk in chunks)
    assert "lei-14188-2021#sinal-vermelho" in {chunk.id for chunk in chunks}
    assert chunks[0].kind == "legislacao"  # do cabeçalho curado, não do formulário
    assert front["id"] == "lei-14188-2021"
    with pytest.raises(InvalidDocumentError, match="diferente"):
        extract_chunks(content, DocumentFormat.MD, "outra-fonte", METADATA)


def test_broken_aurora_markdown_is_refused() -> None:
    broken = b"---\nid: x-y\ntitulo: T\n---\n<!-- chunk: x-y#a -->\nsem localizador\n"

    with pytest.raises(InvalidDocumentError, match="formato Aurora"):
        extract_chunks(broken, DocumentFormat.MD, "x-y", METADATA)


def test_vector_passages_split_long_curated_text() -> None:
    long_text = (PARAGRAPH * 8 + "\n\n") * 5

    passages = vector_passages(long_text)

    assert len(passages) > 1
    assert all(len(passage) <= MAX_CHARS for passage in passages)
    assert vector_passages("curto") == ["curto"]


# --- processo separado com tempo limite -----------------------------------------------


def slow_extractor(*_: object) -> list[KnowledgeChunk]:
    time.sleep(30)
    return []


def crashing_extractor(*_: object) -> list[KnowledgeChunk]:
    raise MemoryError("sem memória")


def test_runner_returns_chunks_from_a_child_process() -> None:
    chunks = run_extraction(make_docx(), DocumentFormat.DOCX, "guia-atendimento", METADATA)

    assert [chunk.id for chunk in chunks] == [
        chunk.id for chunk in chunks_of(make_docx(), DocumentFormat.DOCX)
    ]


def test_runner_passes_validation_errors_through() -> None:
    with pytest.raises(InvalidDocumentError, match="texto de menos"):
        run_extraction(b"curto", DocumentFormat.TXT, "guia-atendimento", METADATA)


def test_runner_kills_a_slow_extraction() -> None:
    started = time.monotonic()

    with pytest.raises(ExtractionFailedError, match="tempo limite"):
        run_extraction(
            b"x", DocumentFormat.TXT, "a-b", METADATA, timeout=3, extractor=slow_extractor
        )

    assert time.monotonic() - started < 20


def test_runner_hides_unexpected_failures() -> None:
    with pytest.raises(ExtractionFailedError, match="Não foi possível ler"):
        run_extraction(b"x", DocumentFormat.TXT, "a-b", METADATA, extractor=crashing_extractor)


def test_every_file_of_the_current_base_matches_the_chat_snapshot() -> None:
    """O envio de um `.md` Aurora gera os mesmos trechos que o snapshot usado hoje (v0.03)."""
    from aurora_backend.contexts.conversation.services.knowledge_base.repository import (
        KnowledgeBaseRepository,
    )

    snapshot = KnowledgeBaseRepository.from_file().snapshot
    expected: dict[str, KnowledgeChunk] = {chunk.id: chunk for chunk in snapshot.chunks}
    found: dict[str, KnowledgeChunk] = {}
    for path in sorted(BASE.rglob("*.md")):
        if "catalogo" in path.parts or path.name in {"README.md", "fontes-candidatas.md"}:
            continue
        source_id = str(aurora_front_matter(path.read_text(encoding="utf-8"))["id"])
        for chunk in extract_chunks(path.read_bytes(), DocumentFormat.MD, source_id, METADATA):
            found[chunk.id] = chunk

    assert found == expected
