"""Recuperação na versão vigente da base curada (porta KnowledgeRetriever).

BM25 traz até 30 candidatos; com um seletor (D-12), o Claude escolhe entre eles os
trechos que respondem à mensagem. Sem candidatos ou sem escolha, o resultado é
"sem fonte" e o LLM de resposta não é chamado. Falha do seletor é falha fechada.

Com um seletor agêntico (F4), o LLM pode pedir até `max_extra_searches` buscas com
termos técnicos; o serviço roda o BM25 com esses termos e soma os candidatos.

Com busca vetorial (G4/T2) e uma versão que tem coleção de vetores, a lista de
candidatos junta BM25 e vetores pela posição de cada trecho em cada lista (RRF, k=60);
as buscas extras do modo agêntico também são híbridas.

A base vem de uma fonte (G4/T1): o snapshot ou a versão publicada no Mongo. O índice
BM25 é refeito só quando a versão muda; cada mensagem usa uma versão do começo ao fim.
"""

from dataclasses import dataclass

from aurora_backend.contexts.conversation.services.decision_trace.service import (
    DecisionTraceService,
)
from aurora_backend.contexts.conversation.services.knowledge.models import (
    KnowledgePassage,
    KnowledgeResult,
    KnowledgeStatus,
    SourceReference,
)
from aurora_backend.contexts.conversation.services.knowledge.port import (
    KnowledgeUnavailableError,
)
from aurora_backend.contexts.conversation.services.knowledge_base.agentic_selector import (
    AgenticChunkSelector,
    SelectionDecision,
)
from aurora_backend.contexts.conversation.services.knowledge_base.models import (
    CitableKind,
    KnowledgeChunk,
    ReviewStatus,
)
from aurora_backend.contexts.conversation.services.knowledge_base.repository import (
    KnowledgeBaseRepository,
)
from aurora_backend.contexts.conversation.services.knowledge_base.search import (
    BM25Index,
    tokenize,
)
from aurora_backend.contexts.conversation.services.knowledge_base.selector import (
    ChunkSelectionUnavailableError,
    ChunkSelector,
)
from aurora_backend.contexts.conversation.services.knowledge_base.source import (
    KnowledgeBaseSource,
    SnapshotSource,
)
from aurora_backend.contexts.conversation.services.knowledge_base.vector_search import (
    VectorChunkSearch,
)

DEFAULT_TOP_K = 5
DEFAULT_CANDIDATES = 30
DEFAULT_MAX_EXTRA_SEARCHES = 2
# Por busca extra entram no máximo estes candidatos novos (o prompt cresce a cada passo).
EXTRA_SEARCH_CANDIDATES = 15
# Só para o modo sem seletor (BM25 puro); ver registro de execução da F1 no plano.
DEFAULT_SCORE_THRESHOLD = 2.0
# Só para o modo sem seletor com vetores (G4/T4, evals/v1_2/run_hybrid_eval.py): a maior
# similaridade de uma pergunta fora da base foi 0,8514 no e5-small; acima dela, os vetores
# sozinhos não dão fonte a pergunta fora da base.
DEFAULT_MIN_SIMILARITY = 0.86
# Constante do RRF: 60 é o valor usual; amortece a diferença entre as primeiras posições.
RRF_K = 60
CURATED_SUMMARY_LABEL = "resumo da curadoria Aurora, não é o texto da fonte"


def _index_text(chunk: KnowledgeChunk) -> str:
    """Texto indexado; as perguntas de teste ficam de fora (são gabarito)."""
    return " ".join(
        part
        for part in (
            chunk.title,
            chunk.section,
            chunk.locator,
            " ".join(chunk.topics).replace("-", " "),
            chunk.citable_text,
            chunk.plain_summary or "",
        )
        if part
    )


def _passage(chunk: KnowledgeChunk, kb_version: str) -> KnowledgePassage:
    locator = chunk.locator
    if chunk.citable_kind is CitableKind.CURATED_SUMMARY:
        locator = f"{locator} ({CURATED_SUMMARY_LABEL})"
    return KnowledgePassage(
        text=chunk.citable_text,
        source=SourceReference(
            id=chunk.id,
            title=chunk.title,
            locator=locator,
            publisher=chunk.publisher,
            url=chunk.url,
            version=chunk.version,
        ),
        summary=chunk.plain_summary,
        notes=chunk.scope_notes,
        kb_version=kb_version,
    )


@dataclass(frozen=True)
class Candidate:
    """Trecho candidato com as notas de cada busca (None: não veio daquela busca)."""

    chunk: KnowledgeChunk
    bm25: float | None
    similarity: float | None
    fused: float


def fuse(
    bm25: list[tuple[KnowledgeChunk, float]],
    vectors: list[tuple[KnowledgeChunk, float]],
    k: int = RRF_K,
) -> list[Candidate]:
    """RRF: soma 1/(k + posição) de cada lista; empate fica com a ordem do BM25."""
    scores: dict[str, float] = {}
    found: dict[str, KnowledgeChunk] = {}
    bm25_by_id = {chunk.id: score for chunk, score in bm25}
    similarity_by_id = {chunk.id: score for chunk, score in vectors}
    for ranking in (bm25, vectors):
        for position, (chunk, _) in enumerate(ranking, start=1):
            found.setdefault(chunk.id, chunk)
            scores[chunk.id] = scores.get(chunk.id, 0.0) + 1 / (k + position)
    order = sorted(found, key=lambda chunk_id: scores[chunk_id], reverse=True)
    return [
        Candidate(found[i], bm25_by_id.get(i), similarity_by_id.get(i), scores[i]) for i in order
    ]


@dataclass(frozen=True)
class _IndexedBase:
    """Uma versão da base com o índice BM25 dos trechos pesquisáveis."""

    repository: KnowledgeBaseRepository
    chunks: tuple[KnowledgeChunk, ...]
    index: BM25Index

    @classmethod
    def build(cls, repository: KnowledgeBaseRepository, *, allow_pending: bool) -> "_IndexedBase":
        chunks = repository.searchable_chunks(allow_pending=allow_pending)
        return cls(repository, chunks, BM25Index([tokenize(_index_text(c)) for c in chunks]))

    @property
    def kb_version(self) -> str:
        return self.repository.kb_version

    def rank(self, message: str) -> list[tuple[KnowledgeChunk, float]]:
        scores = self.index.scores(tokenize(message))
        ranked = sorted(zip(self.chunks, scores, strict=True), key=lambda i: i[1], reverse=True)
        return [(chunk, score) for chunk, score in ranked if score > 0]

    def by_id(self) -> dict[str, KnowledgeChunk]:
        return {chunk.id: chunk for chunk in self.chunks}


class KnowledgeBaseService:
    """Trechos relevantes da base vigente; sem trecho relevante, sem fonte."""

    def __init__(
        self,
        knowledge: KnowledgeBaseRepository | KnowledgeBaseSource,
        *,
        selector: ChunkSelector | AgenticChunkSelector | None = None,
        top_k: int = DEFAULT_TOP_K,
        candidates: int = DEFAULT_CANDIDATES,
        score_threshold: float = DEFAULT_SCORE_THRESHOLD,
        allow_pending: bool = True,
        max_extra_searches: int = DEFAULT_MAX_EXTRA_SEARCHES,
        trace: DecisionTraceService | None = None,
        vector_search: VectorChunkSearch | None = None,
        min_similarity: float = DEFAULT_MIN_SIMILARITY,
    ):
        self._allow_pending = allow_pending
        self._base: _IndexedBase | None = None
        if isinstance(knowledge, KnowledgeBaseRepository):
            self._base = _IndexedBase.build(knowledge, allow_pending=allow_pending)
            knowledge = SnapshotSource(knowledge)
        self._source = knowledge
        self._selector = selector
        self._top_k = top_k
        self._candidates = candidates
        self._threshold = score_threshold
        self._vector_search = vector_search
        self._min_similarity = min_similarity
        self._max_extra_searches = max_extra_searches
        self._trace = trace or DecisionTraceService()

    def use_source(
        self, source: KnowledgeBaseSource, vector_search: VectorChunkSearch | None = None
    ) -> None:
        """Liga a fonte na subida (AURORA_KB_SOURCE=mongo, G4/T3)."""
        self._source = source
        self._vector_search = vector_search
        self._base = None

    @property
    def kb_version(self) -> str | None:
        """Versão da última base carregada (None antes da primeira mensagem)."""
        return self._base.kb_version if self._base is not None else None

    def rank(self, message: str) -> list[tuple[KnowledgeChunk, float]]:
        """Ranking BM25 na última base carregada (avaliação e testes)."""
        if self._base is None:
            raise RuntimeError("Nenhuma versão da base carregada ainda.")
        return self._base.rank(message)

    async def _current(self) -> _IndexedBase:
        repository = await self._source.current()
        base = self._base
        if base is None or base.repository is not repository:
            base = _IndexedBase.build(repository, allow_pending=self._allow_pending)
            self._base = base
        return base

    async def candidates(self, message: str) -> list[Candidate]:
        """Candidatos da versão ativa: híbridos quando há vetores, senão só BM25."""
        return await self._search(await self._current(), message)

    async def _search(self, base: _IndexedBase, query: str) -> list[Candidate]:
        bm25 = base.rank(query)
        collection = base.repository.vector_collection
        if self._vector_search is None or collection is None:
            return [Candidate(chunk, score, None, score) for chunk, score in bm25]
        expected = base.repository.embedding_model
        if expected is not None and expected != self._vector_search.model:
            # A ativação já confere o modelo (G3/T6); aqui é a última barreira.
            raise KnowledgeUnavailableError(
                f"A versão {base.kb_version} usa outro modelo de vetores ({expected})."
            )
        by_id = base.by_id()  # só trechos pesquisáveis: internos e pendentes ficam fora
        hits = await self._vector_search.search(query, collection, self._candidates)
        vectors = [(by_id[i], similarity) for i, similarity in hits if i in by_id]
        return fuse(bm25, vectors)

    def _passes_threshold(self, candidate: Candidate) -> bool:
        if candidate.bm25 is not None and candidate.bm25 >= self._threshold:
            return True
        return candidate.similarity is not None and candidate.similarity >= self._min_similarity

    async def retrieve(self, message: str) -> KnowledgeResult:
        base = await self._current()
        found = await self._search(base, message)
        ranked = [candidate.chunk for candidate in found]
        if isinstance(self._selector, AgenticChunkSelector):
            selected = await self._select_with_search(message, self._selector, base, ranked)
        elif self._selector is None:
            selected = [c.chunk for c in found if self._passes_threshold(c)][: self._top_k]
        else:
            selected = await self._select(message, ranked)
        if not selected:
            return KnowledgeResult(status=KnowledgeStatus.NO_SOURCE)
        return KnowledgeResult(
            status=KnowledgeStatus.FOUND,
            passages=tuple(_passage(chunk, base.kb_version) for chunk in selected),
            demo=any(chunk.status is not ReviewStatus.APPROVED for chunk in selected),
        )

    async def _select(self, message: str, ranked: list[KnowledgeChunk]) -> list[KnowledgeChunk]:
        candidates = tuple(ranked[: self._candidates])
        if not candidates or self._selector is None:
            return []
        try:
            selected_ids = await self._selector.select(message, candidates)
        except ChunkSelectionUnavailableError as exc:
            raise KnowledgeUnavailableError("Seleção de trechos indisponível.") from exc
        by_id = {chunk.id: chunk for chunk in candidates}
        return [by_id[chunk_id] for chunk_id in selected_ids if chunk_id in by_id][: self._top_k]

    async def _select_with_search(
        self,
        message: str,
        selector: AgenticChunkSelector,
        base: _IndexedBase,
        ranked: list[KnowledgeChunk],
    ) -> list[KnowledgeChunk]:
        """Laço limitado: escolher ou pedir nova busca; sem escolha útil, sem fonte."""
        candidates = list(ranked[: self._candidates])
        queries: list[str] = []
        decision = SelectionDecision()
        try:
            while True:
                can_search = len(queries) < self._max_extra_searches
                if not candidates and not can_search:
                    break
                decision = await selector.decide(
                    message,
                    tuple(candidates),
                    can_search=can_search,
                    previous_queries=tuple(queries),
                )
                query = decision.search_query
                if query is None or not can_search or query in queries:
                    break
                queries.append(query)
                known = {chunk.id for chunk in candidates}
                found = await self._search(base, query)
                new = [c.chunk for c in found if c.chunk.id not in known]
                candidates.extend(new[:EXTRA_SEARCH_CANDIDATES])
        except ChunkSelectionUnavailableError as exc:
            raise KnowledgeUnavailableError("Seleção de trechos indisponível.") from exc
        by_id = {chunk.id: chunk for chunk in candidates}
        ids = decision.relevant_ids if decision.search_query is None else ()
        selected = [by_id[chunk_id] for chunk_id in ids if chunk_id in by_id][: self._top_k]
        # Só contagens e ids: a consulta reformulada deriva da mensagem e não vai ao trace.
        self._trace.record(
            "knowledge_retrieval",
            outcome=KnowledgeStatus.FOUND.value if selected else KnowledgeStatus.NO_SOURCE.value,
            kb_version=base.kb_version,
            extra_searches=len(queries),
            candidates=len(candidates),
            source_ids=[chunk.id for chunk in selected],
        )
        return selected
