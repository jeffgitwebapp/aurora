"""Cria o modelo de embeddings a partir do ambiente.

GEMINI_API_KEY = chave da API do Gemini, a mesma do LLM. Continua necessária para os
vetores mesmo que o LLM do chat seja outro (AURORA_LLM_PROVIDER=claude).
"""

import os
from collections.abc import Mapping

from aurora_backend.contexts.conversation.services.embedding_model.port import EmbeddingModel


class EmbeddingModelConfigurationError(ValueError):
    """Credencial ausente; o app não deve subir assim."""


def create_embedding_model(env: Mapping[str, str] = os.environ) -> EmbeddingModel:
    api_key = env.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise EmbeddingModelConfigurationError(
            "GEMINI_API_KEY não definida: os vetores da base são gerados pela API do Gemini"
        )
    from google import genai

    from aurora_backend.contexts.conversation.services.embedding_model.gemini import (
        GeminiEmbeddingModel,
    )

    return GeminiEmbeddingModel(genai.Client(api_key=api_key))
