# Etapa do modelo de embeddings: separada do código para o download (~490 MB) ficar em
# cache entre builds. Modelo e revisão iguais aos de local_e5.py (um teste confere).
FROM python:3.12-slim AS embedding-model

ARG EMBEDDING_MODEL=intfloat/multilingual-e5-small
ARG EMBEDDING_REVISION=614241f622f53c4eeff9890bdc4f31cfecc418b3

RUN pip install --no-cache-dir "huggingface-hub==2.7.0" \
    && hf download "$EMBEDDING_MODEL" \
        onnx/model.onnx config.json tokenizer.json tokenizer_config.json special_tokens_map.json \
        --revision "$EMBEDDING_REVISION" \
        --local-dir /models/multilingual-e5-small \
    && rm -rf /models/multilingual-e5-small/.cache

FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.0 /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY src ./src

RUN uv sync --frozen --no-dev

COPY --from=embedding-model /models /app/models
# Manutenção: recriar os vetores a partir dos trechos (G3/T7).
COPY scripts/rebuild_vector_index.py ./scripts/rebuild_vector_index.py

# O backend nunca baixa nada em execução (O-02): o modelo já está na imagem.
ENV PATH="/app/.venv/bin:$PATH" \
    HF_HUB_OFFLINE=1 \
    AURORA_EMBEDDING_MODEL_DIR=/app/models/multilingual-e5-small

USER nobody

EXPOSE 8000

CMD ["uvicorn", "aurora_backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
