FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.0 /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY src ./src

# Sem --no-cache, o cache do uv (~170 MB) ficaria dentro da imagem.
RUN uv sync --frozen --no-dev --no-cache

# Manutenção: recriar os vetores a partir dos trechos (G3/T7).
COPY scripts/rebuild_vector_index.py ./scripts/rebuild_vector_index.py

ENV PATH="/app/.venv/bin:$PATH"

USER nobody

EXPOSE 8000

CMD ["uvicorn", "aurora_backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
