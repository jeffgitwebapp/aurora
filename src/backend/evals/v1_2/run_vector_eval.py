"""Mede a busca da base: por palavras (BM25) e por vetores (gemini-embedding-2) no dataset.

Uso (em src/backend; envia só a base pública e as perguntas de teste ao Gemini):
  uv run --env-file .env python evals/v1_2/run_vector_eval.py

Gasta cerca de 430 textos da cota de embeddings; no plano gratuito (100 por minuto) leva
uns 5 minutos. Mede o recall@1/5/30 das perguntas de recuperação e das variantes e, para o
motor `base` (sem LLM), quantas recebem a fonte esperada e quantas fora da base recebem
fonte indevida em cada similaridade mínima: é daí que sai DEFAULT_MIN_SIMILARITY.
O resultado vai para evals/v1_2/results/vector_eval_<data>.json. As medições antigas, com o
e5 e a fusão com o BM25, são os arquivos hybrid_eval_*.json.
"""

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aurora_backend.contexts.conversation.services.embedding_model import (
    EmbeddingModel,
    EmbeddingModelUnavailableError,
    Vector,
    create_embedding_model,
)
from aurora_backend.contexts.conversation.services.knowledge_base.repository import (
    KnowledgeBaseRepository,
)
from aurora_backend.contexts.conversation.services.knowledge_base.service import (
    DEFAULT_SCORE_THRESHOLD,
    Candidate,
    KnowledgeBaseService,
)
from aurora_backend.contexts.conversation.services.knowledge_base.vector_search import (
    VectorChunkSearch,
)
from aurora_backend.contexts.knowledge_admin.services.processing.service import (
    passage_id,
    passage_texts,
)
from aurora_backend.shared.persistence.vector_index.memory import InMemoryVectorIndex
from aurora_backend.shared.persistence.vector_index.port import VectorRecord

HERE = Path(__file__).resolve().parent
DATASET = HERE / "dataset.jsonl"
COLLECTION = "kb_eval"
KS = (1, 5, 30)
TOP_K = 5
SIMILARITIES = tuple(round(0.56 + 0.02 * step, 2) for step in range(9))
QUOTA_WAIT_SECONDS = 61


class PatientModel:
    """O chat desiste na hora se a cota por minuto acabar; a avaliação pode esperar. Cada
    pergunta é vetorizada uma vez só."""

    def __init__(self, inner: EmbeddingModel):
        self._inner = inner
        self._queries: dict[str, Vector] = {}
        self.model, self.revision, self.dimensions = inner.model, inner.revision, inner.dimensions

    async def embed_query(self, text: str) -> Vector:
        if text not in self._queries:
            try:
                self._queries[text] = await self._inner.embed_query(text)
            except EmbeddingModelUnavailableError as exc:
                print(f"  {exc}; nova tentativa em {QUOTA_WAIT_SECONDS} s", flush=True)
                await asyncio.sleep(QUOTA_WAIT_SECONDS)
                self._queries[text] = await self._inner.embed_query(text)
        return self._queries[text]

    async def embed_passages(self, texts: tuple[str, ...]) -> tuple[Vector, ...]:
        return await self._inner.embed_passages(texts)


def load(categories: set[str]) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines()]
    return [row for row in rows if row["category"] in categories]


async def build() -> tuple[KnowledgeBaseService, KnowledgeBaseService, str]:
    snapshot = KnowledgeBaseRepository.from_file()
    model = PatientModel(create_embedding_model())
    index = InMemoryVectorIndex()
    await index.ensure_collection(COLLECTION, model.dimensions)
    started = time.perf_counter()
    for chunk in snapshot.snapshot.chunks:
        vectors = await model.embed_passages(tuple(passage_texts(chunk)))
        await index.upsert(
            COLLECTION,
            tuple(
                VectorRecord(
                    passage_id(chunk.id, n),
                    vector,
                    {"chunk_id": chunk.id, "passage": n, "internal": chunk.internal},
                )
                for n, vector in enumerate(vectors)
            ),
        )
    print(
        f"Base {snapshot.kb_version}: {await index.count(COLLECTION)} vetores "
        f"em {time.perf_counter() - started:.1f}s ({model.model})"
    )
    with_vectors = KnowledgeBaseRepository(
        snapshot.snapshot, vector_collection=COLLECTION, embedding_model=model.model
    )
    bm25 = KnowledgeBaseService(snapshot, score_threshold=0)
    vectors = KnowledgeBaseService(with_vectors, vector_search=VectorChunkSearch(model, index))
    return bm25, vectors, snapshot.kb_version


def recall(rankings: list[list[str]], rows: list[dict[str, Any]], k: int) -> float:
    hits = sum(
        bool(set(ranking[:k]) & set(row["expected"]["chunk_ids"]))
        for ranking, row in zip(rankings, rows, strict=True)
    )
    return hits / len(rows)


def selected(candidates: list[Candidate], min_similarity: float) -> list[str]:
    """Mesma regra do motor `base` (KnowledgeBaseService._passes_threshold)."""
    chosen = [
        c.chunk.id
        for c in candidates
        if c.similarity is not None and c.similarity >= min_similarity
    ]
    return chosen[:TOP_K]


async def evaluate() -> dict[str, Any]:
    bm25, vectors, kb_version = await build()
    groups = {
        "retrieval": load({"retrieval"}),
        "variantes": load({"retrieval_variant"}),
    }
    out_of_base = load({"out_of_base"})
    report: dict[str, Any] = {"kb_version": kb_version, "recall": {}, "base_engine": {}}

    async def rankings(rows: list[dict[str, Any]]) -> dict[str, list[list[str]]]:
        result: dict[str, list[list[str]]] = {"bm25": [], "vetores": []}
        for row in rows:
            question = row["question"]
            result["bm25"].append([c.id for c, _ in bm25.rank(question)])
            result["vetores"].append([c.chunk.id for c in await vectors.candidates(question)])
        return result

    for name, rows in groups.items():
        ranked = await rankings(rows)
        report["recall"][name] = {
            method: {f"@{k}": round(recall(lists, rows, k), 4) for k in KS}
            for method, lists in ranked.items()
        }

    # Motor `base`: fonte esperada entre as escolhidas x fonte indevida fora da base.
    retrieval = groups["retrieval"] + groups["variantes"]
    retrieval_candidates = [await vectors.candidates(row["question"]) for row in retrieval]
    outside_candidates = [await vectors.candidates(row["question"]) for row in out_of_base]
    top_outside = [
        max((c.similarity or 0.0 for c in cands), default=0.0) for cands in outside_candidates
    ]
    report["base_engine"]["maior_similaridade_fora_da_base"] = sorted(
        round(value, 4) for value in top_outside
    )

    def current_engine(question: str) -> list[str]:
        """Motor `base` sem vetores (snapshot ou reserva): BM25 puro, nota mínima 2,0."""
        ranked = bm25.rank(question)
        return [c.id for c, score in ranked if score >= DEFAULT_SCORE_THRESHOLD][:TOP_K]

    found = sum(
        bool(set(current_engine(row["question"])) & set(row["expected"]["chunk_ids"]))
        for row in retrieval
    )
    leaked = sum(bool(current_engine(row["question"])) for row in out_of_base)
    report["base_engine"]["bm25"] = {
        "fonte_esperada": round(found / len(retrieval), 4),
        "fora_da_base_com_fonte": f"{leaked}/{len(out_of_base)}",
    }
    for label, threshold in ((f"{s:.2f}", s) for s in SIMILARITIES):
        found = sum(
            bool(set(selected(cands, threshold)) & set(row["expected"]["chunk_ids"]))
            for cands, row in zip(retrieval_candidates, retrieval, strict=True)
        )
        leaked = sum(bool(selected(cands, threshold)) for cands in outside_candidates)
        report["base_engine"][label] = {
            "fonte_esperada": round(found / len(retrieval), 4),
            "fora_da_base_com_fonte": f"{leaked}/{len(out_of_base)}",
        }
    return report


def main() -> None:
    report = asyncio.run(evaluate())
    for name, methods in report["recall"].items():
        for method, values in methods.items():
            cells = "  ".join(f"recall{k} {v:.1%}" for k, v in values.items())
            print(f"{name:10} {method:8} {cells}")
    print("\nMotor base (sem LLM): fonte esperada nas 5 escolhidas / fora da base com fonte")
    for label, values in report["base_engine"].items():
        if isinstance(values, dict):
            print(
                f"  {label:12} {values['fonte_esperada']:.1%}  {values['fora_da_base_com_fonte']}"
            )
    print(
        "Maior similaridade nas perguntas fora da base:",
        report["base_engine"]["maior_similaridade_fora_da_base"][-5:],
    )
    results = HERE / "results"
    results.mkdir(exist_ok=True)
    path = results / f"vector_eval_{datetime.now(UTC):%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nResultado em {path.relative_to(HERE.parent.parent)}")


if __name__ == "__main__":
    main()
