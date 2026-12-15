"""Abre e fecha a infraestrutura junto com o app (lifespan do FastAPI).

- **Mongo:** ligado por AURORA_MONGODB_URI. Conecta e confere os índices.
- **Busca vetorial:** ligada por AURORA_CHROMA_URL. Carrega o modelo de embeddings do
  disco, gera um vetor de aquecimento (O-08) e conecta ao Chroma.

Sem as variáveis, nada disso é aberto e o app sobe como antes (`app.state.* = None`).
Com elas, qualquer falha impede a subida (fail-fast): o `healthcheck` só passa depois
que o modelo está carregado, então a primeira mensagem não espera o carregamento.
"""

import asyncio
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI

from aurora_backend.contexts.conversation.services.embedding_model import (
    EmbeddingModel,
    EmbeddingSettings,
    create_embedding_model,
)
from aurora_backend.shared.persistence.mongo import (
    MongoConnection,
    MongoSettings,
    connect_mongo,
    ensure_indexes,
)
from aurora_backend.shared.persistence.vector_index import VectorIndex
from aurora_backend.shared.persistence.vector_index.chroma import connect_chroma

logger = logging.getLogger("uvicorn.error.aurora")

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


@dataclass(frozen=True)
class VectorSearch:
    embedding_model: EmbeddingModel
    index: VectorIndex


async def open_vector_search(env: Mapping[str, str] = os.environ) -> VectorSearch | None:
    if not env.get("AURORA_CHROMA_URL", "").strip():
        return None
    model = create_embedding_model(EmbeddingSettings.from_env(env))
    await asyncio.to_thread(model.warm_up)
    return VectorSearch(embedding_model=model, index=await connect_chroma(env))


def infrastructure_lifespan(
    load_mongo_settings: Callable[[], MongoSettings | None] = MongoSettings.from_env,
    connect: Callable[[MongoSettings], Awaitable[MongoConnection]] = connect_mongo,
    load_vector_search: Callable[[], Awaitable[VectorSearch | None]] = open_vector_search,
) -> Lifespan:
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.mongo = None
        application.state.vector_search = None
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

            vector_search = await load_vector_search()
            if vector_search is None:
                logger.info("aurora.vector_search: desligada (sem AURORA_CHROMA_URL)")
            else:
                application.state.vector_search = vector_search
                logger.info(
                    "aurora.vector_search: modelo %s@%s carregado, Chroma conectado",
                    vector_search.embedding_model.model,
                    vector_search.embedding_model.revision[:12],
                )
            yield

    return lifespan


def _clear_state(application: FastAPI) -> None:
    application.state.mongo = None
    application.state.vector_search = None
