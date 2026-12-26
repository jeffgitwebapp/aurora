"""Porta para o modelo que transforma texto em vetores (embeddings).

Os serviços de domínio (busca vetorial, publicação da base) dependem só desta porta.
Só o adaptador importa a biblioteca do modelo. Com o Gemini, o texto da usuária vai para
a API do Google para ser vetorizado (GU-11).
"""

from typing import Protocol

Vector = tuple[float, ...]


class EmbeddingModelUnavailableError(RuntimeError):
    """Modelo não carregado ou falha ao gerar o vetor (sem vetores, a busca é por palavras)."""


class EmbeddingQuotaExhaustedError(EmbeddingModelUnavailableError):
    """Cota diária do provedor esgotada: insistir antes da renovação não adianta."""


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
