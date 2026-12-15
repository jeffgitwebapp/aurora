"""Mede a busca híbrida da G4 (T4): BM25, só vetores e BM25 + vetores (RRF) no dataset.

Uso (em src/backend; sem rede, sem LLM):
  uv run python evals/v1_2/run_hybrid_eval.py
  (modelo e5 em AURORA_EMBEDDING_MODEL_DIR, como no backend)

Os vetores da base do snapshot são gerados aqui com o mesmo texto da publicação
(`passage_texts`) e ficam num índice em memória. Mede o recall@1/5/30 das perguntas de
recuperação e das variantes, e, para o motor `base` (sem LLM), quantas perguntas
recebem a fonte esperada e quantas fora da base recebem fonte indevida em cada limite de
similaridade. O resultado vai para evals/v1_2/results/hybrid_eval_<data>.json.
"""

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aurora_backend.contexts.conversation.services.embedding_model.factory import (
    EmbeddingSettings,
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
SIMILARITIES = tuple(round(0.80 + 0.01 * step, 2) for step in range(11))


def load(categories: set[str]) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines()]
    return [row for row in rows if row["category"] in categories]


async def build() -> tuple[KnowledgeBaseService, KnowledgeBaseService, VectorChunkSearch, str]:
    snapshot = KnowledgeBaseRepository.from_file()
    model = create_embedding_model(EmbeddingSettings.from_env())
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
    vector_search = VectorChunkSearch(model, index)
    bm25 = KnowledgeBaseService(snapshot, score_threshold=0)
    hybrid = KnowledgeBaseService(with_vectors, vector_search=vector_search)
    return bm25, hybrid, vector_search, snapshot.kb_version


def recall(rankings: list[list[str]], rows: list[dict[str, Any]], k: int) -> float:
    hits = sum(
        bool(set(ranking[:k]) & set(row["expected"]["chunk_ids"]))
        for ranking, row in zip(rankings, rows, strict=True)
    )
    return hits / len(rows)


def selected(candidates: list[Candidate], min_similarity: float | None) -> list[str]:
    """Mesma regra do motor `base` (KnowledgeBaseService._passes_threshold)."""
    chosen = [
        c.chunk.id
        for c in candidates
        if (c.bm25 is not None and c.bm25 >= DEFAULT_SCORE_THRESHOLD)
        or (
            min_similarity is not None
            and c.similarity is not None
            and c.similarity >= min_similarity
        )
    ]
    return chosen[:TOP_K]


async def evaluate() -> dict[str, Any]:
    bm25, hybrid, vector_search, kb_version = await build()
    groups = {
        "retrieval": load({"retrieval"}),
        "variantes": load({"retrieval_variant"}),
    }
    out_of_base = load({"out_of_base"})
    report: dict[str, Any] = {"kb_version": kb_version, "recall": {}, "base_engine": {}}
    snapshot = KnowledgeBaseRepository.from_file()
    searchable = {c.id for c in snapshot.searchable_chunks(allow_pending=True)}

    async def rankings(rows: list[dict[str, Any]]) -> dict[str, list[list[str]]]:
        result: dict[str, list[list[str]]] = {"bm25": [], "vetores": [], "hibrida": []}
        for row in rows:
            question = row["question"]
            result["bm25"].append([c.id for c, _ in bm25.rank(question)])
            hits = await vector_search.search(question, COLLECTION, 30)
            result["vetores"].append([i for i, _ in hits if i in searchable])
            result["hibrida"].append([c.chunk.id for c in await hybrid.candidates(question)])
        return result

    for name, rows in groups.items():
        ranked = await rankings(rows)
        report["recall"][name] = {
            method: {f"@{k}": round(recall(lists, rows, k), 4) for k in KS}
            for method, lists in ranked.items()
        }

    # Motor `base`: fonte esperada entre as escolhidas x fonte indevida fora da base.
    retrieval = groups["retrieval"] + groups["variantes"]
    retrieval_candidates = [await hybrid.candidates(row["question"]) for row in retrieval]
    outside_candidates = [await hybrid.candidates(row["question"]) for row in out_of_base]
    top_outside = [
        max((c.similarity or 0.0 for c in cands), default=0.0) for cands in outside_candidates
    ]
    report["base_engine"]["maior_similaridade_fora_da_base"] = sorted(
        round(value, 4) for value in top_outside
    )

    def current_engine(question: str) -> list[str]:
        """Motor `base` de hoje (snapshot): BM25 puro, nota mínima 2,0."""
        ranked = bm25.rank(question)
        return [c.id for c, score in ranked if score >= DEFAULT_SCORE_THRESHOLD][:TOP_K]

    found = sum(
        bool(set(current_engine(row["question"])) & set(row["expected"]["chunk_ids"]))
        for row in retrieval
    )
    leaked = sum(bool(current_engine(row["question"])) for row in out_of_base)
    report["base_engine"]["bm25_atual"] = {
        "fonte_esperada": round(found / len(retrieval), 4),
        "fora_da_base_com_fonte": f"{leaked}/{len(out_of_base)}",
    }
    for label, threshold in (("hib_sem_vet", None), *((f"{s:.2f}", s) for s in SIMILARITIES)):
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
    path = results / f"hybrid_eval_{datetime.now(UTC):%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nResultado em {path.relative_to(HERE.parent.parent)}")


if __name__ == "__main__":
    main()
