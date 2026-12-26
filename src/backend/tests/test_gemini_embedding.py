"""Adaptador Gemini da porta EmbeddingModel: prefixos, lotes, cota e falha fechada.

Sem rede: o cliente google-genai é trocado por um falso que registra as chamadas.
"""

import asyncio
import math
from types import SimpleNamespace
from typing import Any

import pytest
from google.genai import errors, types

from aurora_backend.contexts.conversation.services.embedding_model import (
    EmbeddingModelConfigurationError,
    EmbeddingModelUnavailableError,
    create_embedding_model,
)
from aurora_backend.contexts.conversation.services.embedding_model.gemini import (
    DIMENSIONS,
    PASSAGE_BATCH,
    GeminiEmbeddingModel,
)
from aurora_backend.contexts.conversation.services.embedding_model.port import (
    EmbeddingQuotaExhaustedError,
)

SECRET_TEXT = "ele me ameaçou ontem"


class FakeModels:
    """Devolve um vetor (não normalizado) por Content; `failures` saem antes, em ordem."""

    def __init__(self, *failures: Exception, values: list[float] | None = None, drop: int = 0):
        self.failures = list(failures)
        self.values = values
        self.drop = drop
        self.calls: list[list[str]] = []
        self.configs: list[types.EmbedContentConfig] = []

    async def embed_content(
        self, *, model: str, contents: list[types.Content], config: types.EmbedContentConfig
    ) -> types.EmbedContentResponse:
        assert model == "gemini-embedding-2"
        texts = [content.parts[0].text or "" for content in contents if content.parts]
        self.calls.append(texts)
        self.configs.append(config)
        if self.failures:
            raise self.failures.pop(0)
        vectors = [self.values or [float(len(text))] * DIMENSIONS for text in texts]
        return types.EmbedContentResponse(
            embeddings=[
                types.ContentEmbedding(values=vector)
                for vector in vectors[: len(vectors) - self.drop]
            ]
        )


def build(models: FakeModels) -> tuple[GeminiEmbeddingModel, list[float]]:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    client: Any = SimpleNamespace(aio=SimpleNamespace(models=models))
    return GeminiEmbeddingModel(client, sleep=sleep), waits


def api_error(code: int, *details: dict[str, Any]) -> errors.APIError:
    return errors.APIError(code, {"error": {"code": code, "details": list(details)}})


def quota_error(quota_id: str, delay: str = "20s") -> errors.APIError:
    return api_error(429, {"violations": [{"quotaId": quota_id}]}, {"retryDelay": delay})


def test_query_and_passages_say_their_role_and_come_normalized() -> None:
    models = FakeModels()
    model, _ = build(models)

    query = asyncio.run(model.embed_query("o que é violência psicológica?"))
    passages = asyncio.run(model.embed_passages(("Art. 147-B.", "Sinal Vermelho")))

    assert models.calls == [
        ["task: search result | query: o que é violência psicológica?"],
        ["title: none | text: Art. 147-B.", "title: none | text: Sinal Vermelho"],
    ]
    assert models.configs[0].output_dimensionality == DIMENSIONS == model.dimensions
    for vector in (query, *passages):
        assert len(vector) == DIMENSIONS
        assert math.fsum(value * value for value in vector) == pytest.approx(1.0)


def test_passages_go_in_batches_and_keep_the_order() -> None:
    models = FakeModels()
    model, _ = build(models)
    texts = tuple(f"trecho {number}" for number in range(PASSAGE_BATCH * 2 + 1))

    vectors = asyncio.run(model.embed_passages(texts))

    assert [len(call) for call in models.calls] == [PASSAGE_BATCH, PASSAGE_BATCH, 1]
    assert [text.removeprefix("title: none | text: ") for c in models.calls for text in c] == [
        *texts
    ]
    assert len(vectors) == len(texts)


def test_empty_passages_do_not_call_the_api() -> None:
    models = FakeModels()

    assert asyncio.run(build(models)[0].embed_passages(())) == ()
    assert models.calls == []


def test_passages_wait_for_the_quota_per_minute() -> None:
    models = FakeModels(quota_error("EmbedContentRequestsPerMinute-FreeTier", "31.5s"))
    model, waits = build(models)

    assert len(asyncio.run(model.embed_passages(("a",)))) == 1
    assert waits == [32.5]


def test_passages_give_up_when_the_quota_does_not_recover() -> None:
    models = FakeModels(*[quota_error("PerMinute", "59s") for _ in range(9)])
    model, waits = build(models)

    with pytest.raises(EmbeddingModelUnavailableError, match="HTTP 429"):
        asyncio.run(model.embed_passages(("a",)))
    assert waits == [60.0, 60.0, 60.0]


@pytest.mark.parametrize(
    "failure",
    [
        api_error(400),
        api_error(403),
    ],
)
def test_errors_that_waiting_does_not_fix_fail_at_once(failure: errors.APIError) -> None:
    model, waits = build(FakeModels(failure))

    with pytest.raises(EmbeddingModelUnavailableError):
        asyncio.run(model.embed_passages(("a",)))
    assert waits == []


def test_exhausted_daily_quota_fails_at_once_and_says_why() -> None:
    quota = "EmbedContentRequestsPerDayPerProjectPerModel-FreeTier"
    model, waits = build(FakeModels(quota_error(quota, "33956s")))

    with pytest.raises(EmbeddingQuotaExhaustedError, match="cota diária esgotada"):
        asyncio.run(model.embed_passages(("a",)))
    assert waits == []


def test_query_does_not_make_the_user_wait_for_the_quota() -> None:
    model, waits = build(FakeModels(quota_error("PerMinute", "20s")))

    with pytest.raises(EmbeddingModelUnavailableError):
        asyncio.run(model.embed_query("oi"))
    assert waits == []


@pytest.mark.parametrize("failure", [api_error(503), TimeoutError(), OSError("rede")])
def test_query_retries_a_temporary_failure_once(failure: Exception) -> None:
    model, waits = build(FakeModels(failure))
    assert len(asyncio.run(model.embed_query("oi"))) == DIMENSIONS
    assert waits == [1.0]

    model, waits = build(FakeModels(failure, failure))
    with pytest.raises(EmbeddingModelUnavailableError):
        asyncio.run(model.embed_query("oi"))
    assert waits == [1.0]


@pytest.mark.parametrize(
    "models",
    [
        FakeModels(values=[0.0] * DIMENSIONS),
        FakeModels(values=[1.0] * 10),
        FakeModels(values=[math.nan] * DIMENSIONS),
        FakeModels(drop=1),
    ],
)
def test_malformed_responses_are_rejected(models: FakeModels) -> None:
    with pytest.raises(EmbeddingModelUnavailableError):
        asyncio.run(build(models)[0].embed_query("oi"))


def test_error_message_never_has_the_text() -> None:
    model, _ = build(FakeModels(api_error(400)))

    with pytest.raises(EmbeddingModelUnavailableError) as raised:
        asyncio.run(model.embed_query(SECRET_TEXT))
    assert str(raised.value) == "gemini: HTTP 400"


def test_the_key_comes_from_the_environment_and_is_required() -> None:
    model = create_embedding_model({"GEMINI_API_KEY": "chave-de-teste"})
    assert isinstance(model, GeminiEmbeddingModel)

    for env in ({}, {"GEMINI_API_KEY": "  "}):
        with pytest.raises(EmbeddingModelConfigurationError, match="GEMINI_API_KEY"):
            create_embedding_model(env)
