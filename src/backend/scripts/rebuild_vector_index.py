"""Recria os vetores a partir dos trechos guardados no Mongo (G3/T7).

O backend nunca gera vetores sozinho na subida: só avisa no log quando faltam. Este
script os refaz e **gasta a cota do Gemini**, um texto por vetor.
Lê as mesmas variáveis do backend (AURORA_MONGODB_URI, AURORA_MONGODB_DATABASE,
GEMINI_API_KEY). Dentro do compose:

    docker compose exec backend python scripts/rebuild_vector_index.py --missing
    docker compose exec backend python scripts/rebuild_vector_index.py --scope v0.03

`--missing` refaz só o que falta ou foi feito com outro modelo. Sem opções, recria o
rascunho (`kb_draft`) e todas as versões guardadas.
"""

import argparse
import asyncio
import sys

from aurora_backend.contexts.conversation.services.embedding_model import (
    create_embedding_model,
)
from aurora_backend.contexts.knowledge_admin.services.documents.mongo_repository import (
    MongoDocumentRepository,
)
from aurora_backend.contexts.knowledge_admin.services.versions.rebuild import (
    rebuild_vector_index,
    stale_scopes,
)
from aurora_backend.shared.persistence.mongo import MongoSettings, connect_mongo
from aurora_backend.shared.persistence.vector_index.mongo import MongoVectorIndex


async def main(scopes: set[str] | None, missing: bool) -> int:
    settings = MongoSettings.from_env()
    if settings is None:
        print("Defina AURORA_MONGODB_URI.", file=sys.stderr)
        return 2
    connection = await connect_mongo(settings)
    try:
        model = create_embedding_model()
        index = MongoVectorIndex(connection.database)
        repository = MongoDocumentRepository(connection.database)
        if missing:
            scopes = await stale_scopes(repository, index, model)
        results = await rebuild_vector_index(repository, index, model, scopes=scopes)
    finally:
        await connection.close()
    if not results:
        print("Nada a refazer.")
    for result in results:
        print(f"{result.scope}: {result.collection} recriada com {result.vectors} vetores")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--missing", action="store_true", help="só o que falta")
    group.add_argument("--scope", action="append", help="draft ou id da versão (repetível)")
    arguments = parser.parse_args()
    chosen = set(arguments.scope) if arguments.scope else None
    sys.exit(asyncio.run(main(chosen, arguments.missing)))
