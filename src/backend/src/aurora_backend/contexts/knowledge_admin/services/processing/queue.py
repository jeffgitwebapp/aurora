"""Fila de processamento em segundo plano, no próprio backend (O-06).

Um trabalhador só, um documento por vez: limita memória e CPU numa EC2 pequena. Na
subida, `start()` recoloca na fila os documentos que ficaram em `processing` (o backend
pode ter reiniciado no meio). A fila não persiste nada além do estado do documento.
"""

import asyncio
import logging
from contextlib import suppress

from aurora_backend.contexts.knowledge_admin.services.documents.models import DocumentState
from aurora_backend.contexts.knowledge_admin.services.processing.service import (
    DocumentProcessor,
)

# Filho do logger do uvicorn: aparece no log do container em nível INFO.
LOGGER = logging.getLogger("uvicorn.error.aurora.knowledge")


class ProcessingQueue:
    def __init__(self, processor: DocumentProcessor):
        self.processor = processor
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._queued: set[str] = set()
        self._worker: asyncio.Task[None] | None = None

    async def start(self) -> int:
        """Inicia o trabalhador e retoma os documentos pendentes; devolve quantos."""
        if self._worker is None:
            self._worker = asyncio.create_task(self._run(), name="aurora-document-processing")
        pending = await self.processor.repository.list_documents([DocumentState.PROCESSING])
        for document in pending:
            self.enqueue(document.id)
        if pending:
            LOGGER.info("aurora.documents: %d documentos retomados na fila", len(pending))
        return len(pending)

    def enqueue(self, document_id: str) -> None:
        if document_id not in self._queued:
            self._queued.add(document_id)
            self._queue.put_nowait(document_id)

    async def join(self) -> None:
        """Espera a fila esvaziar (testes e encerramento ordenado)."""
        await self._queue.join()

    async def stop(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            with suppress(asyncio.CancelledError):
                await self._worker
            self._worker = None

    async def _run(self) -> None:
        while True:
            document_id = await self._queue.get()
            self._queued.discard(document_id)
            try:
                await self.processor.process(document_id)
            except Exception:  # o trabalhador nunca morre por um documento
                LOGGER.exception("aurora.documents: erro ao processar %s", document_id)
            finally:
                self._queue.task_done()
