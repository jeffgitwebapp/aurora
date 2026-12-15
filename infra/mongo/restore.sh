#!/bin/sh
# Restaura um backup feito por backup.sh, **substituindo** o banco `aurora` inteiro.
#
# Uso (na pasta do docker-compose, com o serviço mongo no ar):
#   sh infra/mongo/restore.sh backups/aurora-20261215T180000Z.archive.gz --confirmar
#   AURORA_COMPOSE="docker compose -f docker-compose.prod.yml" sh infra/mongo/restore.sh ARQUIVO --confirmar
#
# Para mudar de máquina: suba o compose na máquina nova (com o .env dela), copie o
# arquivo .archive.gz e o .sha256 para lá e rode este script.
# Depois de restaurar, reinicie o backend para recarregar o que estiver em memória.
set -eu

COMPOSE=${AURORA_COMPOSE:-docker compose}
FILE=${1:-}
CONFIRM=${2:-}

if [ -z "$FILE" ] || [ ! -f "$FILE" ]; then
    echo "uso: sh infra/mongo/restore.sh ARQUIVO.archive.gz --confirmar" >&2
    exit 2
fi
if [ "$CONFIRM" != "--confirmar" ]; then
    echo "a restauração apaga o banco aurora e o substitui pelo backup." >&2
    echo "para seguir, repita o comando com --confirmar no fim." >&2
    exit 2
fi
if [ -f "$FILE.sha256" ]; then
    (cd "$(dirname "$FILE")" && sha256sum -c --quiet "$(basename "$FILE").sha256")
    echo "checksum ok"
else
    echo "aviso: sem $FILE.sha256; restaurando sem conferir a integridade" >&2
fi

# O banco inteiro sai antes, para não sobrar coleção criada depois do backup.
# Os usuários (aurora_app) ficam: o Mongo os guarda à parte e dropDatabase não os apaga.
# shellcheck disable=SC2016 # as variáveis são do container, não do host
$COMPOSE exec -T mongo sh -c 'exec mongosh --quiet \
    --username root --password "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin \
    --eval "db.getSiblingDB(process.env.AURORA_MONGODB_DATABASE || \"aurora\").dropDatabase()"' \
    > /dev/null

# shellcheck disable=SC2016 # as variáveis são do container, não do host
$COMPOSE exec -T mongo sh -c 'exec mongorestore --quiet \
    --username root --password "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin \
    --nsInclude "${AURORA_MONGODB_DATABASE:-aurora}.*" --drop --archive --gzip' < "$FILE"

echo "restaurado: $FILE"
