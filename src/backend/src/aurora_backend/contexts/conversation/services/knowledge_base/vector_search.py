"""Busca vetorial nos trechos da versão ativa (G4/T2).

Cada trecho vira um ou mais vetores na coleção da versão (`<trecho>::<n>`, G3/T3); aqui a
mensagem vira um vetor pelo mesmo modelo, e as partes são juntadas no trecho, com a
maior similaridade entre elas. Trechos internos ficam de fora. Modelo, coleção ou
índice indisponíveis levantam VectorSearchUnavailableError, e o serviço da base segue só
com a busca por palavras.
"""

from aurora_backend.contexts.conversation.services.embedding_model.port import (
    EmbeddingModel,
    EmbeddingModelUnavailableError,
)
from aurora_backend.shared.persistence.vector_index.port import (
    CollectionNotFoundError,
    VectorIndex,
    VectorIndexError,
    VectorIndexUnavailableError,
)

# Cada trecho tem em média ~2 vetores (texto em partes + resumo); 3 por trecho sobra.
PASSAGES_PER_CHUNK = 3


class VectorSearchUnavailableError(RuntimeError):
    """Sem vetores para esta busca. A mensagem nunca traz o texto da usuária."""


class VectorChunkSearch:
    def __init__(self, embedding_model: EmbeddingModel, index: VectorIndex):
        self._model = embedding_model
        self._index = index

    @property
    def model(self) -> str:
        return self._model.model

    async def search(self, message: str, collection: str, limit: int) -> list[tuple[str, float]]:
        """Até `limit` ids de trechos, do mais para o menos parecido, com a similaridade."""
        try:
            vector = await self._model.embed_query(message)
            matches = await self._index.query(
                collection, vector, limit * PASSAGES_PER_CHUNK, where={"internal": False}
            )
        except (
            EmbeddingModelUnavailableError,
            VectorIndexUnavailableError,
            VectorIndexError,
            CollectionNotFoundError,
        ) as exc:
            raise VectorSearchUnavailableError(f"{type(exc).__name__}: {exc}") from exc
        best: dict[str, float] = {}
        for match in matches:
            chunk_id = match.metadata.get("chunk_id")
            if isinstance(chunk_id, str) and chunk_id not in best:
                best[chunk_id] = match.similarity
        return list(best.items())[:limit]
