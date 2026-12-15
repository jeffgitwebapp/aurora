#!/bin/sh
# Backup do banco `aurora` num arquivo único, compactado e com checksum.
#
# Uso (na pasta do docker-compose):
#   sh infra/mongo/backup.sh [pasta_destino]          # padrão: ./backups
#   AURORA_COMPOSE="docker compose -f docker-compose.prod.yml" sh infra/mongo/backup.sh /opt/aurora/backups
#
# Roda o mongodump dentro do container `mongo` com o usuário root, cuja senha já está no
# ambiente do container: nenhuma senha passa pela linha de comando do host.
# Só os dados do banco `aurora`; o usuário `aurora_app` é recriado em cada máquina pelo
# script de init com a senha do .env dela. O Chroma não entra: é reconstruído a partir do
# Mongo (scripts/rebuild_vector_index.py, fase G3).
set -eu

COMPOSE=${AURORA_COMPOSE:-docker compose}
DEST=${1:-./backups}
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
FILE="$DEST/aurora-$STAMP.archive.gz"

mkdir -p "$DEST"
umask 077

# shellcheck disable=SC2016 # as variáveis são do container, não do host
$COMPOSE exec -T mongo sh -c 'exec mongodump --quiet \
    --username root --password "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin \
    --db "${AURORA_MONGODB_DATABASE:-aurora}" --archive --gzip' > "$FILE.partial"

if [ ! -s "$FILE.partial" ]; then
    rm -f "$FILE.partial"
    echo "backup vazio: confira se o serviço mongo está no ar" >&2
    exit 1
fi

mv "$FILE.partial" "$FILE"
(cd "$DEST" && sha256sum "$(basename "$FILE")" > "$(basename "$FILE").sha256")
echo "backup: $FILE ($(du -h "$FILE" | cut -f1))"
