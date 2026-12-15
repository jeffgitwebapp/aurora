"""Extração num processo separado, com tempo limite (V-12, O-06).

Um PDF ou Word malicioso pode travar ou esgotar memória no leitor: por isso o leitor roda
num processo filho, que é encerrado se passar do tempo. Falha inesperada no filho vira
`ExtractionFailedError` com mensagem genérica (o detalhe fica só no log do servidor).
"""

import logging
import multiprocessing
from collections.abc import Callable
from multiprocessing.connection import Connection
from typing import Any

from aurora_backend.contexts.conversation.services.knowledge_base.models import KnowledgeChunk
from aurora_backend.contexts.knowledge_admin.services.documents.models import (
    DocumentFormat,
    DocumentMetadata,
    InvalidDocumentError,
)
from aurora_backend.contexts.knowledge_admin.services.extraction.chunking import extract_chunks

# Filho do logger do uvicorn: aparece no log do container em nível INFO.
LOGGER = logging.getLogger("uvicorn.error.aurora.knowledge")
DEFAULT_TIMEOUT_SECONDS = 120.0
Extractor = Callable[[bytes, DocumentFormat, str, DocumentMetadata], list[KnowledgeChunk]]


class ExtractionFailedError(RuntimeError):
    """A extração passou do tempo ou quebrou de forma inesperada."""


def run_extraction(
    content: bytes,
    file_format: DocumentFormat,
    source_id: str,
    metadata: DocumentMetadata,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    extractor: Extractor = extract_chunks,
) -> list[KnowledgeChunk]:
    """Bloqueante: chame com `asyncio.to_thread` a partir do código assíncrono."""
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=_child,
        args=(sender, extractor, content, file_format, source_id, metadata),
        daemon=True,
    )
    process.start()
    sender.close()
    try:
        if not receiver.poll(timeout):
            raise ExtractionFailedError(
                "A leitura do arquivo passou do tempo limite. Tente um arquivo menor."
            )
        try:
            outcome, payload = receiver.recv()
        except EOFError as exc:
            raise ExtractionFailedError("Não foi possível ler o arquivo.") from exc
    finally:
        receiver.close()
        if process.is_alive():
            process.kill()
        process.join(5)
    if outcome == "ok":
        return payload
    if outcome == "invalid":
        raise InvalidDocumentError(payload)
    LOGGER.error("Extração falhou no processo filho: %s", payload)
    raise ExtractionFailedError("Não foi possível ler o arquivo.")


def _child(
    sender: Connection,
    extractor: Extractor,
    content: bytes,
    file_format: DocumentFormat,
    source_id: str,
    metadata: DocumentMetadata,
) -> None:
    result: tuple[str, Any]
    try:
        result = ("ok", extractor(content, file_format, source_id, metadata))
    except InvalidDocumentError as exc:
        result = ("invalid", str(exc))
    except Exception as exc:  # noqa: BLE001 - qualquer falha vira erro genérico no pai
        result = ("crash", f"{type(exc).__name__}: {exc}")
    sender.send(result)
    sender.close()
