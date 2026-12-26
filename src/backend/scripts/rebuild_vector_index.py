"""Recria os vetores a partir dos trechos guardados no Mongo (G3/T7).

O backend já gera na subida os vetores que faltam; use este script para refazer todos.
Lê as mesmas variáveis do backend (AURORA_MONGODB_URI, AURORA_MONGODB_DATABASE,
AURORA_EMBEDDING_MODEL_DIR). Dentro do compose:

    docker compose exec backend python scripts/rebuild_vector_index.py
    docker compose exec backend python scripts/rebuild_vector_index.py --scope v0.03

Sem `--scope`, recria o rascunho (`kb_draft`) e todas as versões guardadas.
"""

import argparse
import asyncio
import sys

from aurora_backend.contexts.conversation.services.embedding_model import (
    EmbeddingSettings,
    create_embedding_model,
)
from aurora_backend.contexts.knowledge_admin.services.documents.mongo_repository import (
    MongoDocumentRepository,
)
from aurora_backend.contexts.knowledge_admin.services.versions.rebuild import (
    rebuild_vector_index,
)
from aurora_backend.shared.persistence.mongo import MongoSettings, connect_mongo
from aurora_backend.shared.persistence.vector_index.mongo import MongoVectorIndex


async def main(scopes: set[str] | None) -> int:
    settings = MongoSettings.from_env()
    if settings is None:
        print("Defina AURORA_MONGODB_URI.", file=sys.stderr)
        return 2
    connection = await connect_mongo(settings)
    try:
        model = create_embedding_model(EmbeddingSettings.from_env())
        index = MongoVectorIndex(connection.database)
        results = await rebuild_vector_index(
            MongoDocumentRepository(connection.database), index, model, scopes=scopes
        )
    finally:
        await connection.close()
    for result in results:
        if result.skipped_reason:
            print(f"{result.scope}: pulada ({result.skipped_reason})")
        else:
            print(f"{result.scope}: {result.collection} recriada com {result.vectors} vetores")
    return 1 if any(result.skipped_reason for result in results) else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scope", action="append", help="draft ou id da versão (repetível)")
    arguments = parser.parse_args()
    sys.exit(asyncio.run(main(set(arguments.scope) if arguments.scope else None)))
