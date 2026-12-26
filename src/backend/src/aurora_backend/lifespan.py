"""Abre e fecha a infraestrutura junto com o app (lifespan do FastAPI).

- **Mongo:** ligado por AURORA_MONGODB_URI. Conecta e confere os índices.
- **Contas da relatora (G2/T7):** o `AccountService` do app passa a usar o mesmo
  repositório de acesso e `reporter_records` (Mongo ou memória).
- **Acesso (G2):** sempre. Repositório no Mongo, se ligado, ou em memória; roda a carga
  inicial (perfis padrão e o primeiro admin pendente); o serviço de sessão da equipe
  fica em `app.state.access_service`.
- **Busca vetorial:** ligada junto com o Mongo, que guarda os vetores. Eles são
  gerados pela API do Gemini (GEMINI_API_KEY).
- **Gestão da base (G3):** só com a busca vetorial ligada. Documentos no Mongo (ou em
  memória, sem Mongo), fila de processamento iniciada (retoma o que ficou em
  `processing`), `app.state.document_management` e `app.state.version_publisher`. Sem
  busca vetorial, as rotas de documentos e versões respondem 503.
- **Importação inicial (G3/T7):** com a gestão ligada e nenhuma versão no banco, a base
  empacotada (v0.03) é importada e publicada como demonstração, uma vez só.
  AURORA_KB_SEED=0 desliga.
- **Vetores que faltam:** gerados na subida a partir dos trechos (banco ou backup sem
  vetores, ou troca do modelo). Com o modelo fora do ar, o app sobe assim mesmo e o chat
  busca só por palavras.

Sem AURORA_MONGODB_URI, Mongo e busca vetorial não são abertos e o app sobe como antes.
Com ela, configuração inválida ou Mongo fora do ar impede a subida (fail-fast).
"""

import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI

from aurora_backend.contexts.access.services.access import (
    AccessRepository,
    InMemoryAccessRepository,
)
from aurora_backend.contexts.access.services.access.bootstrap import bootstrap_access
from aurora_backend.contexts.access.services.access.mongo_repository import (
    MongoAccessRepository,
)
from aurora_backend.contexts.access.services.access.service import AccessService
from aurora_backend.contexts.access.services.audit import AuditLog, AuditRecorder, InMemoryAuditLog
from aurora_backend.contexts.access.services.audit.mongo import MongoAuditLog
from aurora_backend.contexts.accounts.services.accounts.mongo_records import (
    MongoReporterRecords,
)
from aurora_backend.contexts.accounts.services.accounts.records import (
    InMemoryReporterRecords,
    ReporterRecords,
)
from aurora_backend.contexts.accounts.services.accounts.service import AccountService
from aurora_backend.contexts.conversation.services.embedding_model import (
    EmbeddingModel,
    EmbeddingModelUnavailableError,
    create_embedding_model,
)
from aurora_backend.contexts.conversation.services.knowledge_base.vector_search import (
    VectorChunkSearch,
)
from aurora_backend.contexts.knowledge_admin.services.documents.management import (
    DocumentManagement,
)
from aurora_backend.contexts.knowledge_admin.services.documents.memory_repository import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
)
from aurora_backend.contexts.knowledge_admin.services.documents.mongo_repository import (
    MongoDocumentFiles,
    MongoDocumentRepository,
)
from aurora_backend.contexts.knowledge_admin.services.processing.queue import ProcessingQueue
from aurora_backend.contexts.knowledge_admin.services.processing.service import (
    DocumentProcessor,
    Extract,
    extract_in_child,
)
from aurora_backend.contexts.knowledge_admin.services.versions.published_source import (
    PublishedVersionSource,
)
from aurora_backend.contexts.knowledge_admin.services.versions.rebuild import (
    rebuild_missing_vectors,
)
from aurora_backend.contexts.knowledge_admin.services.versions.seed import import_base_once
from aurora_backend.contexts.knowledge_admin.services.versions.service import VersionPublisher
from aurora_backend.shared.persistence.mongo import (
    MongoConnection,
    MongoSettings,
    connect_mongo,
    ensure_indexes,
)
from aurora_backend.shared.persistence.vector_index import VectorIndex
from aurora_backend.shared.persistence.vector_index.mongo import MongoVectorIndex

logger = logging.getLogger("uvicorn.error.aurora")

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


@dataclass(frozen=True)
class VectorSearch:
    embedding_model: EmbeddingModel
    index: VectorIndex


async def open_vector_search(
    connection: MongoConnection | None, env: Mapping[str, str] = os.environ
) -> VectorSearch | None:
    if connection is None:
        return None
    return VectorSearch(create_embedding_model(env), index=MongoVectorIndex(connection.database))


async def open_access_repository(connection: MongoConnection | None) -> AccessRepository:
    repository: AccessRepository = (
        MongoAccessRepository(connection.database)
        if connection is not None
        else InMemoryAccessRepository()
    )
    await bootstrap_access(repository)
    return repository


def infrastructure_lifespan(
    load_mongo_settings: Callable[[], MongoSettings | None] = MongoSettings.from_env,
    connect: Callable[[MongoSettings], Awaitable[MongoConnection]] = connect_mongo,
    load_vector_search: Callable[
        [MongoConnection | None], Awaitable[VectorSearch | None]
    ] = open_vector_search,
    open_access: Callable[
        [MongoConnection | None], Awaitable[AccessRepository]
    ] = open_access_repository,
    extract: Extract = extract_in_child,
    seed_base: bool | None = None,
) -> Lifespan:
    """`seed_base=None` lê AURORA_KB_SEED (padrão: ligada)."""
    if seed_base is None:
        seed_base = os.environ.get("AURORA_KB_SEED", "1").strip().lower() not in {
            "0",
            "false",
            "no",
            "off",
        }

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        _clear_state(application)
        async with AsyncExitStack() as stack:
            stack.callback(_clear_state, application)

            settings = load_mongo_settings()
            if settings is None:
                logger.info("aurora.mongo: desligado (sem AURORA_MONGODB_URI)")
            else:
                connection = await connect(settings)
                stack.push_async_callback(connection.close)
                await ensure_indexes(connection.database)
                application.state.mongo = connection
                # Só o nome do banco: a URI tem a senha.
                logger.info(
                    "aurora.mongo: banco %s conectado, índices conferidos", settings.database
                )

            repository = await open_access(application.state.mongo)
            application.state.access_repository = repository
            mongo = application.state.mongo
            audit_log: AuditLog = (
                MongoAuditLog(mongo.database) if mongo is not None else InMemoryAuditLog()
            )
            application.state.access_service = AccessService(
                repository, audit=AuditRecorder(audit_log)
            )
            account_service = getattr(application.state, "account_service", None)
            if isinstance(account_service, AccountService):
                records: ReporterRecords = (
                    MongoReporterRecords(mongo.database)
                    if mongo is not None
                    else InMemoryReporterRecords()
                )
                account_service.use_storage(repository, records)
            if application.state.mongo is None:
                logger.info("aurora.access: em memória (sem Mongo, perdido ao reiniciar)")

            vector_search = await load_vector_search(mongo)
            if vector_search is None:
                logger.info("aurora.vector_search: desligada (sem Mongo)")
            else:
                application.state.vector_search = vector_search
                logger.info(
                    "aurora.vector_search: ligada, vetores por %s (%s)",
                    vector_search.embedding_model.model,
                    vector_search.embedding_model.revision,
                )
                management = _document_management(
                    mongo, vector_search, application.state.access_service, extract
                )
                publisher = VersionPublisher(
                    management.repository,
                    vector_search.index,
                    vector_search.embedding_model,
                    application.state.access_service.audit,
                )
                if seed_base:
                    await import_base_once(management.processor, publisher)
                try:
                    await rebuild_missing_vectors(
                        management.repository, vector_search.index, vector_search.embedding_model
                    )
                except EmbeddingModelUnavailableError as exc:
                    logger.warning(
                        "aurora.rebuild: vetores não gerados (%s); o chat busca só por palavras "
                        "até a próxima subida",
                        exc,
                    )
                resumed = await management.queue.start()
                stack.push_async_callback(management.queue.stop)
                application.state.document_management = management
                application.state.version_publisher = publisher
                logger.info("aurora.documents: gestão da base ligada (%d retomados)", resumed)
            await _connect_published_knowledge(application)
            yield

    return lifespan


def _document_management(
    mongo: MongoConnection | None,
    vector_search: VectorSearch,
    access_service: AccessService,
    extract: Extract,
) -> DocumentManagement:
    if mongo is not None:
        repository: MongoDocumentRepository | InMemoryDocumentRepository = MongoDocumentRepository(
            mongo.database
        )
        files: MongoDocumentFiles | InMemoryDocumentFiles = MongoDocumentFiles(mongo.database)
    else:
        repository, files = InMemoryDocumentRepository(), InMemoryDocumentFiles()
    processor = DocumentProcessor(
        repository, files, vector_search.embedding_model, vector_search.index, extract=extract
    )
    return DocumentManagement(
        repository, files, processor, ProcessingQueue(processor), access_service.audit
    )


async def _connect_published_knowledge(application: FastAPI) -> None:
    """AURORA_KB_SOURCE=mongo: o chat passa a ler a versão ativa (G4/T3); sem Mongo ou
    sem busca vetorial o app não sobe, para nunca cair calado no snapshot."""
    knowledge = getattr(application.state, "published_knowledge", None)
    if knowledge is None:
        return
    vector_search = application.state.vector_search
    management = application.state.document_management
    if application.state.mongo is None or vector_search is None or management is None:
        raise RuntimeError("AURORA_KB_SOURCE=mongo exige AURORA_MONGODB_URI")
    source = PublishedVersionSource(management.repository)
    knowledge.use_source(
        source, VectorChunkSearch(vector_search.embedding_model, vector_search.index)
    )
    active = await management.repository.get_active()
    if active is None:
        logger.warning("aurora.knowledge: chat no Mongo, mas nenhuma versão ativa (503)")
    else:
        logger.info("aurora.knowledge: chat na versão ativa %s (Mongo)", active.version_id)


def _clear_state(application: FastAPI) -> None:
    application.state.mongo = None
    application.state.access_repository = None
    application.state.access_service = None
    application.state.vector_search = None
    application.state.document_management = None
    application.state.version_publisher = None
