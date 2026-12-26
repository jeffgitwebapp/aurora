"""Conexão com o MongoDB (banco `aurora`) e índices das coleções do plano (seção 5.2).

AURORA_MONGODB_URI      = mongodb://usuario:senha@mongo:27017/aurora?authSource=aurora
                          Opcional nesta fase: sem ela o backend sobe como antes, em memória.
AURORA_MONGODB_DATABASE = aurora (padrão)

A URI tem a senha do banco: nunca vai para log, trace ou mensagem de erro.
"""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pymongo import ASCENDING, DESCENDING, AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import ConfigurationError, PyMongoError

DEFAULT_DATABASE = "aurora"
DATABASE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
SERVER_SELECTION_TIMEOUT_MS = 5_000


class MongoConfigurationError(ValueError):
    """URI ou nome de banco inválidos; o app não deve subir assim."""


class MongoUnavailableError(RuntimeError):
    """Mongo fora do ar ou credencial recusada (falha fechada)."""


@dataclass(frozen=True)
class IndexSpec:
    collection: str
    name: str
    keys: tuple[tuple[str, int], ...]
    unique: bool = False
    partial_filter: Mapping[str, Any] | None = None


# Coleções e atributos em inglês (GU-07). Nomes de índice fixos: recriar é idempotente.
INDEXES: tuple[IndexSpec, ...] = (
    IndexSpec("users", "users_login_unique", (("login", ASCENDING),), unique=True),
    IndexSpec("permissions", "permissions_login_unique", (("login", ASCENDING),), unique=True),
    IndexSpec("permissions", "permissions_user_id", (("user_id", ASCENDING),)),
    IndexSpec(
        "reporter_records",
        "reporter_records_user_kind",
        (("user_id", ASCENDING), ("kind", ASCENDING)),
    ),
    # O `source_id` é o id estável da fonte (ex.: `lei-14188-2021`): único (G3/T1).
    IndexSpec("documents", "documents_source_id_unique", (("source_id", ASCENDING),), unique=True),
    IndexSpec("documents", "documents_state", (("state", ASCENDING),)),
    IndexSpec("chunks", "chunks_kb_version", (("kb_version", ASCENDING),)),
    IndexSpec("chunks", "chunks_document_id", (("document_id", ASCENDING),)),
    IndexSpec("chunks", "chunks_content_hash", (("content_hash", ASCENDING),)),
    IndexSpec(
        "chunk_vectors",
        "chunk_vectors_collection_record",
        (("collection", ASCENDING), ("record_id", ASCENDING)),
    ),
    # A versão ativa é o ponteiro `kb_state/active`, trocado com uma escrita só (G3/T1);
    # o índice parcial `kb_versions_single_active` da G1 saiu com essa mudança.
    IndexSpec("audit_log", "audit_log_at", (("at", DESCENDING),)),
)


@dataclass(frozen=True)
class MongoSettings:
    uri: str = field(repr=False)
    database: str = DEFAULT_DATABASE

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "MongoSettings | None":
        uri = env.get("AURORA_MONGODB_URI", "").strip()
        if not uri:
            return None
        if not uri.startswith(("mongodb://", "mongodb+srv://")):
            raise MongoConfigurationError("AURORA_MONGODB_URI deve começar com mongodb://")
        database = env.get("AURORA_MONGODB_DATABASE", "").strip() or DEFAULT_DATABASE
        if not DATABASE_PATTERN.fullmatch(database):
            raise MongoConfigurationError(f"AURORA_MONGODB_DATABASE inválido: {database!r}")
        return cls(uri=uri, database=database)


class MongoConnection:
    """Cliente e banco abertos na subida do app e fechados no desligamento."""

    def __init__(self, client: AsyncMongoClient[dict[str, Any]], database: str):
        self.client = client
        self.database: AsyncDatabase[dict[str, Any]] = client[database]

    async def close(self) -> None:
        await self.client.close()


async def connect_mongo(settings: MongoSettings) -> MongoConnection:
    try:
        client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(
            settings.uri,
            appname="aurora-backend",
            tz_aware=True,
            serverSelectionTimeoutMS=SERVER_SELECTION_TIMEOUT_MS,
        )
    except ConfigurationError:
        # A mensagem do pymongo pode repetir a URI; só o tipo do erro sai daqui.
        raise MongoConfigurationError("AURORA_MONGODB_URI inválida") from None
    connection = MongoConnection(client, settings.database)
    try:
        await connection.database.command("ping")
    except PyMongoError as exc:
        await connection.close()
        raise MongoUnavailableError(f"Mongo indisponível ({type(exc).__name__})") from None
    return connection


async def ensure_indexes(database: AsyncDatabase[dict[str, Any]]) -> tuple[str, ...]:
    """Cria os índices que faltam; os existentes com o mesmo nome ficam como estão."""
    created: list[str] = []
    for spec in INDEXES:
        options: dict[str, Any] = {"name": spec.name, "unique": spec.unique}
        if spec.partial_filter is not None:
            options["partialFilterExpression"] = dict(spec.partial_filter)
        try:
            created.append(await database[spec.collection].create_index(list(spec.keys), **options))
        except PyMongoError as exc:
            raise MongoUnavailableError(
                f"falha ao criar o índice {spec.name} ({type(exc).__name__})"
            ) from None
    return tuple(created)
