"""Reconstrução do índice vetorial a partir dos trechos (G3/T7, seção 5.2).

Os vetores são derivados: se faltarem, os trechos de cada versão e do rascunho bastam
para refazê-los. Isto recria cada coleção do zero, com o modelo atual: versão feita com
outro modelo é pulada (os vetores não seriam comparáveis).

`rebuild_missing_vectors` roda na subida e refaz só as coleções ausentes ou incompletas.
"""

import logging
from dataclasses import dataclass

from aurora_backend.contexts.conversation.services.embedding_model.port import EmbeddingModel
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
    skipped_reason: str | None = None


async def rebuild_vector_index(
    repository: DocumentRepository,
    index: VectorIndex,
    model: EmbeddingModel,
    *,
    scopes: set[str] | None = None,
    batch_size: int = BATCH_SIZE,
) -> list[RebuildResult]:
    targets: list[tuple[str, str, str | None]] = [(DRAFT_SCOPE, DRAFT_COLLECTION, None)]
    for version in await repository.list_versions():
        skip = None
        if (version.embedding_model, version.embedding_dimensions) != (
            model.model,
            model.dimensions,
        ):
            skip = f"feita com {version.embedding_model}; o modelo atual é {model.model}"
        targets.append((version.id, version.vector_collection, skip))

    results = []
    existing = set(await index.list_collections())
    for scope, collection, skip in targets:
        if scopes is not None and scope not in scopes:
            continue
        if skip:
            results.append(RebuildResult(scope, collection, 0, skip))
            continue
        if collection in existing:
            await index.delete_collection(collection)
        await index.ensure_collection(collection, model.dimensions)
        pending = [
            (passage_id(stored.chunk.id, number), text, stored, number)
            for stored in await repository.list_chunks(scope)
            for number, text in enumerate(passage_texts(stored.chunk))
        ]
        for start in range(0, len(pending), batch_size):
            batch = pending[start : start + batch_size]
            vectors = await model.embed_passages(tuple(text for _, text, _, _ in batch))
            await index.upsert(
                collection,
                tuple(
                    VectorRecord(
                        record_id,
                        vector,
                        passage_metadata(
                            stored.chunk, stored.document_id, number, stored.content_hash
                        ),
                    )
                    for (record_id, _, stored, number), vector in zip(batch, vectors, strict=True)
                ),
            )
        LOGGER.info("aurora.rebuild: %s → %s com %d vetores", scope, collection, len(pending))
        results.append(RebuildResult(scope, collection, len(pending)))
    return results


async def rebuild_missing_vectors(
    repository: DocumentRepository, index: VectorIndex, model: EmbeddingModel
) -> list[RebuildResult]:
    """Refaz as coleções ausentes ou com menos vetores do que os trechos pedem."""
    existing = set(await index.list_collections())
    targets = [(DRAFT_SCOPE, DRAFT_COLLECTION)]
    targets += [(v.id, v.vector_collection) for v in await repository.list_versions()]
    missing = set()
    for scope, collection in targets:
        expected = sum(
            len(passage_texts(stored.chunk)) for stored in await repository.list_chunks(scope)
        )
        stored_vectors = await index.count(collection) if collection in existing else 0
        if stored_vectors < expected:
            missing.add(scope)
    if not missing:
        return []
    LOGGER.info("aurora.rebuild: faltam vetores em %s; gerando", ", ".join(sorted(missing)))
    results = await rebuild_vector_index(repository, index, model, scopes=missing)
    for result in results:
        if result.skipped_reason:
            LOGGER.warning("aurora.rebuild: %s pulada (%s)", result.scope, result.skipped_reason)
    return results
