"""Reconstrução do índice vetorial a partir dos trechos (G3/T7, seção 5.2).

Os vetores são derivados: se faltarem, os trechos de cada versão e do rascunho bastam
para refazê-los. Isto recria cada coleção do zero, com o modelo atual, e registra na
versão o modelo usado; os trechos publicados não mudam.

`rebuild_missing_vectors` roda na subida e refaz só o que precisa: coleções ausentes,
incompletas ou feitas com outro modelo (troca de provedor).
"""

import logging
from dataclasses import dataclass

from aurora_backend.contexts.conversation.services.embedding_model.port import (
    EmbeddingModel,
    EmbeddingModelUnavailableError,
)
from aurora_backend.contexts.knowledge_admin.services.documents.models import DRAFT_SCOPE
from aurora_backend.contexts.knowledge_admin.services.documents.port import DocumentRepository
from aurora_backend.contexts.knowledge_admin.services.processing.service import (
    BATCH_SIZE,
    DRAFT_COLLECTION,
    passage_id,
    passage_metadata,
    passage_texts,
)
from aurora_backend.shared.persistence.vector_index.port import VectorIndex, VectorRecord

# Filho do logger do uvicorn: aparece no log do container em nível INFO.
LOGGER = logging.getLogger("uvicorn.error.aurora.knowledge")


@dataclass(frozen=True)
class RebuildResult:
    scope: str
    collection: str
    vectors: int


async def rebuild_vector_index(
    repository: DocumentRepository,
    index: VectorIndex,
    model: EmbeddingModel,
    *,
    scopes: set[str] | None = None,
    batch_size: int = BATCH_SIZE,
) -> list[RebuildResult]:
    versions = await repository.list_versions()
    targets = [(DRAFT_SCOPE, DRAFT_COLLECTION), *((v.id, v.vector_collection) for v in versions)]
    results: list[RebuildResult] = []
    for scope, collection in targets:
        if scopes is not None and scope not in scopes:
            continue
        if collection in await index.list_collections():
            await index.delete_collection(collection)
        try:
            # O rascunho vem antes: refeito agora, empresta os vetores de textos iguais.
            count = await _embed_scope(
                repository,
                index,
                model,
                scope,
                collection,
                batch_size,
                reuse_draft=any(done.scope == DRAFT_SCOPE for done in results),
            )
        except EmbeddingModelUnavailableError:
            # Pela metade, a busca por vetores esconderia trechos: sem coleção, o chat usa
            # as palavras e a próxima subida refaz.
            await index.delete_collection(collection)
            raise
        if scope != DRAFT_SCOPE:
            await repository.set_version_embedding(
                scope, model=model.model, revision=model.revision, dimensions=model.dimensions
            )
        LOGGER.info("aurora.rebuild: %s → %s com %d vetores", scope, collection, count)
        results.append(RebuildResult(scope, collection, count))
    return results


async def _embed_scope(
    repository: DocumentRepository,
    index: VectorIndex,
    model: EmbeddingModel,
    scope: str,
    collection: str,
    batch_size: int,
    *,
    reuse_draft: bool,
) -> int:
    await index.ensure_collection(collection, model.dimensions)
    pending = [
        (passage_id(stored.chunk.id, number), text, stored, number)
        for stored in await repository.list_chunks(scope)
        for number, text in enumerate(passage_texts(stored.chunk))
    ]
    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        if reuse_draft:
            hashes = {record_id: stored.content_hash for record_id, _, stored, _ in batch}
            equal = tuple(
                record
                for record in await index.get(DRAFT_COLLECTION, tuple(hashes))
                if record.metadata.get("content_hash") == hashes[record.id]
            )
            await index.upsert(collection, equal)
            ready = {record.id for record in equal}
            batch = [item for item in batch if item[0] not in ready]
        if not batch:
            continue
        vectors = await model.embed_passages(tuple(text for _, text, _, _ in batch))
        await index.upsert(
            collection,
            tuple(
                VectorRecord(
                    record_id,
                    vector,
                    passage_metadata(stored.chunk, stored.document_id, number, stored.content_hash),
                )
                for (record_id, _, stored, number), vector in zip(batch, vectors, strict=True)
            ),
        )
    return len(pending)


async def rebuild_missing_vectors(
    repository: DocumentRepository, index: VectorIndex, model: EmbeddingModel
) -> list[RebuildResult]:
    """Refaz as coleções ausentes, incompletas ou feitas com outro modelo.

    Com o modelo fora do ar, levanta EmbeddingModelUnavailableError sem mexer em nada.
    """
    existing = set(await index.list_collections())
    versions = await repository.list_versions()
    current = (model.model, model.revision, model.dimensions)
    stale = {
        v.id
        for v in versions
        if (v.embedding_model, v.embedding_revision, v.embedding_dimensions) != current
    }
    if stale:
        # O rascunho não registra o modelo: numa troca, é refeito junto com as versões.
        stale.add(DRAFT_SCOPE)
    for scope, collection in (
        (DRAFT_SCOPE, DRAFT_COLLECTION),
        *((v.id, v.vector_collection) for v in versions),
    ):
        expected = sum(
            len(passage_texts(stored.chunk)) for stored in await repository.list_chunks(scope)
        )
        stored_vectors = await index.count(collection) if collection in existing else 0
        if stored_vectors < expected:
            stale.add(scope)
    if not stale:
        return []
    # Prova rápida: uma pergunta desiste em segundos; os trechos esperariam minutos.
    await model.embed_query("aquecimento")
    LOGGER.info("aurora.rebuild: gerando vetores de %s", ", ".join(sorted(stale)))
    return await rebuild_vector_index(repository, index, model, scopes=stale)
