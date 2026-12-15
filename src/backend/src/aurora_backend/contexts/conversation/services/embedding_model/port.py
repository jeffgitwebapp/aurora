"""Porta para o modelo que transforma texto em vetores (embeddings).

Os serviços de domínio (busca vetorial, publicação da base) dependem só desta porta.
Só o adaptador importa a biblioteca do modelo. O modelo roda no próprio backend:
o texto da usuária não sai do servidor para ser vetorizado (GU-09).
"""

from typing import Protocol

Vector = tuple[float, ...]


class EmbeddingModelUnavailableError(RuntimeError):
    """Modelo não carregado ou falha ao gerar o vetor (falha fechada → 503)."""


class EmbeddingModel(Protocol):
    @property
    def model(self) -> str: ...

    @property
    def revision(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    async def embed_query(self, text: str) -> Vector:
        """Vetor normalizado da mensagem de busca."""
        ...

    async def embed_passages(self, texts: tuple[str, ...]) -> tuple[Vector, ...]:
        """Vetores normalizados dos trechos da base, na mesma ordem."""
        ...
