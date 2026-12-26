"""Adaptador Gemini (google-genai) da porta EmbeddingModel: vetores gerados por API.

Nenhum modelo fica na memória do servidor; em troca, o texto sai para o Google. No plano
gratuito ele pode ser usado para melhorar produtos e lido por revisores: usar só com
dados sintéticos até ativar o faturamento (mesma regra do adaptador Gemini do LLM).

O `gemini-embedding-2` não aceita `task_type`: o papel do texto vai num prefixo.
"""

import asyncio
import math
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import httpx2
from google import genai
from google.genai import errors, types

from aurora_backend.contexts.conversation.services.embedding_model.port import (
    EmbeddingModelUnavailableError,
    EmbeddingQuotaExhaustedError,
    Vector,
)

MODEL_ID = "gemini-embedding-2"
DIMENSIONS = 768
# A API não publica revisão do modelo; isto identifica o formato enviado (prefixos e
# dimensão). Mudar qualquer um deles exige trocar aqui, revetorizar e publicar a base.
MODEL_REVISION = "768d-prefixos-v1"
QUERY_PREFIX = "task: search result | query: "
PASSAGE_PREFIX = "title: none | text: "

# O plano gratuito aceita 100 textos por minuto; lotes menores aproveitam melhor a cota.
PASSAGE_BATCH = 40
_TRANSPORT_ERRORS = (httpx2.HTTPError, OSError, TimeoutError)
_TEMPORARY_STATUS = frozenset({500, 502, 503, 504})
# A API do Gemini recusa prazos menores que 10 s; o limite real é o `asyncio.wait_for`.
_API_DEADLINE_MS = 30_000
# Pergunta: a usuária está esperando, então falha logo. Trechos: rodam em segundo plano
# e podem esperar a cota por minuto liberar.
QUERY_TIMEOUT_SECONDS, QUERY_MAX_WAIT_SECONDS = 4.0, 1.0
PASSAGE_TIMEOUT_SECONDS, PASSAGE_MAX_WAIT_SECONDS = 30.0, 180.0

Sleep = Callable[[float], Awaitable[None]]


class GeminiEmbeddingModel:
    model = MODEL_ID
    revision = MODEL_REVISION
    dimensions = DIMENSIONS

    def __init__(self, client: genai.Client, *, sleep: Sleep = asyncio.sleep):
        self._client = client
        self._sleep = sleep

    async def embed_query(self, text: str) -> Vector:
        (vector,) = await self._embed(
            (QUERY_PREFIX + text,), QUERY_TIMEOUT_SECONDS, QUERY_MAX_WAIT_SECONDS
        )
        return vector

    async def embed_passages(self, texts: tuple[str, ...]) -> tuple[Vector, ...]:
        vectors: list[Vector] = []
        for start in range(0, len(texts), PASSAGE_BATCH):
            batch = tuple(PASSAGE_PREFIX + text for text in texts[start : start + PASSAGE_BATCH])
            vectors += await self._embed(batch, PASSAGE_TIMEOUT_SECONDS, PASSAGE_MAX_WAIT_SECONDS)
        return tuple(vectors)

    async def _embed(
        self, texts: tuple[str, ...], timeout: float, max_wait: float
    ) -> tuple[Vector, ...]:
        waited, attempt = 0.0, 0
        while True:
            try:
                response = await asyncio.wait_for(self._request(texts), timeout)
                break
            except errors.APIError as exc:
                if _daily_quota_exhausted(exc):
                    raise EmbeddingQuotaExhaustedError(
                        "gemini: cota diária esgotada (HTTP 429)"
                    ) from exc
                reason, delay = f"HTTP {exc.code}", _retry_delay(exc, attempt)
                cause: Exception = exc
            except _TRANSPORT_ERRORS as exc:
                reason, delay = type(exc).__name__, _backoff(attempt)
                cause = exc
            # Só o tipo do erro: o texto da usuária não pode aparecer em log.
            if delay is None or waited + delay > max_wait:
                raise EmbeddingModelUnavailableError(f"gemini: {reason}") from cause
            await self._sleep(delay)
            waited, attempt = waited + delay, attempt + 1

        embeddings = response.embeddings or []
        if len(embeddings) != len(texts):
            raise EmbeddingModelUnavailableError("gemini: quantidade de vetores inesperada")
        return tuple(_normalized(item.values or []) for item in embeddings)

    async def _request(self, texts: tuple[str, ...]) -> types.EmbedContentResponse:
        return await self._client.aio.models.embed_content(
            model=self.model,
            # Um Content por texto: uma lista de strings viraria um vetor só.
            contents=[types.Content(parts=[types.Part(text=text)]) for text in texts],
            config=types.EmbedContentConfig(
                output_dimensionality=self.dimensions,
                http_options=types.HttpOptions(timeout=_API_DEADLINE_MS),
            ),
        )


def _backoff(attempt: int) -> float:
    return float(min(2**attempt, 30))


def _retry_delay(exc: errors.APIError, attempt: int) -> float | None:
    """Segundos até tentar de novo; None = não adianta insistir."""
    if exc.code in _TEMPORARY_STATUS:
        return _backoff(attempt)
    if exc.code != 429:
        return None
    for detail in _error_details(exc.details):
        try:
            return float(str(detail["retryDelay"]).removesuffix("s")) + 1.0
        except (KeyError, ValueError):
            continue
    return _backoff(attempt)


def _daily_quota_exhausted(exc: errors.APIError) -> bool:
    return exc.code == 429 and any(
        "PerDay" in str(violation.get("quotaId", ""))
        for detail in _error_details(exc.details)
        for violation in detail.get("violations", ())
    )


def _error_details(body: Any) -> list[Mapping[str, Any]]:
    error = body.get("error", body) if isinstance(body, Mapping) else {}
    details = error.get("details", ()) if isinstance(error, Mapping) else ()
    return [item for item in details or () if isinstance(item, Mapping)]


def _normalized(values: list[float]) -> Vector:
    norm = math.sqrt(math.fsum(value * value for value in values))
    if len(values) != DIMENSIONS or not math.isfinite(norm) or norm == 0:
        raise EmbeddingModelUnavailableError("gemini: vetor fora do formato esperado")
    return tuple(value / norm for value in values)
