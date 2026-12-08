#!/bin/sh
# Lance une tâche dans le conteneur « jobs » et alerte en cas d'échec. Appelé par la crontab
# du VPS (voir scripts/crontab.prod.example).
#
#   scripts/job.sh daily                 ingestion + point du jour
#   scripts/job.sh --quiet brief --if-missing   nouvel essai silencieux du point du jour
#   scripts/job.sh disk                  alerte si le disque dépasse 80 %
#
# Alerte : notification ntfy (gratuite, application mobile ntfy) si NTFY_TOPIC est défini
# dans .env. Choisir un nom de sujet long et aléatoire : quiconque le connaît peut le lire.
set -u
cd "$(dirname "$0")/.." || exit 1
NTFY_TOPIC=$(grep -E '^NTFY_TOPIC=' .env 2>/dev/null | cut -d= -f2-)
DOMAIN=$(grep -E '^DOMAIN=' .env 2>/dev/null | cut -d= -f2-)

alert() {
    echo "ALERTE : $1"
    [ -n "$NTFY_TOPIC" ] && curl -fsS -m 10 -H "Title: ${DOMAIN:-marche-data}" \
        -d "$1" "https://ntfy.sh/$NTFY_TOPIC" > /dev/null
}

QUIET=0
[ "${1:-}" = "--quiet" ] && { QUIET=1; shift; }

if [ "${1:-}" = "disk" ]; then
    USED=$(df --output=pcent / | tail -1 | tr -dc '0-9')
    [ "$USED" -ge 80 ] && alert "Disque du VPS rempli à $USED %."
    exit 0
fi

echo "=== $(date -Is) energy $*"
docker compose -f docker-compose.prod.yml run --rm -T jobs uv run --no-sync energy "$@"
STATUS=$?
if [ "$STATUS" -ne 0 ] && [ "$QUIET" -eq 0 ]; then
    alert "Échec de « energy $* » (code $STATUS). Journal : logs/ sur le VPS."
fi
exit "$STATUS"
