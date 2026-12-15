"""Baixa o multilingual-e5-small (ONNX fp32) na revisão fixada, só com os arquivos usados.

Uso (em src/backend):  uv run python scripts/download_embedding_model.py [pasta]
Padrão da pasta: AURORA_EMBEDDING_MODEL_DIR ou /app/models/multilingual-e5-small.
O Dockerfile roda este script no build; em execução o backend não acessa a internet (O-02).
"""

import os
import sys
from pathlib import Path

from huggingface_hub import hf_hub_download

from aurora_backend.contexts.conversation.services.embedding_model.factory import (
    DEFAULT_MODEL_DIR,
)
from aurora_backend.contexts.conversation.services.embedding_model.local_e5 import (
    MODEL_FILES,
    MODEL_ID,
    MODEL_REVISION,
)


def main() -> None:
    target = Path(
        sys.argv[1]
        if len(sys.argv) > 1
        else os.environ.get("AURORA_EMBEDDING_MODEL_DIR") or DEFAULT_MODEL_DIR
    )
    target.mkdir(parents=True, exist_ok=True)
    for name in MODEL_FILES:
        hf_hub_download(MODEL_ID, name, revision=MODEL_REVISION, local_dir=target)
        size = (target / name).stat().st_size
        print(f"{name}: {size / 1e6:.1f} MB")
    print(f"{MODEL_ID}@{MODEL_REVISION[:12]} em {target}")


if __name__ == "__main__":
    main()
