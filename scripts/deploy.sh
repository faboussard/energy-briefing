#!/bin/sh
# Déploie l'image publiée par la CI (.github/workflows/ci.yml), étiquetée par son commit.
#
#   ssh <vps> deploy <commit>        appelé par GitHub Actions (jeton ghcr.io sur l'entrée standard)
#   scripts/deploy.sh deploy <commit>   à la main sur le VPS (image publique, ou déjà connecté)
#
# La clé SSH de la CI est limitée à ce script dans ~/.ssh/authorized_keys :
#   command="/home/ubuntu/energy-briefing/scripts/deploy.sh",restrict ssh-ed25519 AAAA… ci
# La commande demandée arrive alors dans SSH_ORIGINAL_COMMAND : on la valide strictement.
#
# Étapes : code au même commit (avance rapide seulement), téléchargement de l'image, redémarrage
# de web et stream, vérification de santé, retour à l'image précédente en cas d'échec.

# Tout le script est lu avant d'être exécuté (fonction main) : « git merge » peut le modifier
# pendant qu'il tourne sans effet sur l'exécution en cours.
main() {
    set -eu
    cd "$(dirname "$0")/.."
    # shellcheck disable=SC2086 # découpage voulu de la commande SSH
    set -- ${SSH_ORIGINAL_COMMAND:-$*}
    [ "${1:-}" = deploy ] || { echo "usage : deploy <commit>" >&2; exit 2; }
    TAG=${2:-}
    echo "$TAG" | grep -Eq '^[0-9a-f]{40}$' || { echo "commit invalide : $TAG" >&2; exit 2; }

    C="docker compose -f docker-compose.prod.yml"
    PREV=$(grep -E '^IMAGE_TAG=' .env | cut -d= -f2- || true)
    echo "=== $(date -Is) déploiement de $TAG (précédent : ${PREV:-aucun})"

    # 1. Code (compose, Caddyfile, scripts) au commit de l'image. Avance rapide seulement : une
    #    modification locale non poussée bloque le déploiement au lieu d'être écrasée.
    git fetch -q origin main
    git merge -q --ff-only "$TAG"

    # 2. Image : jeton éphémère de la CI (entrée standard), effacé aussitôt après usage.
    if [ ! -t 0 ]; then
        TOKEN=$(cat)
        [ -n "$TOKEN" ] && printf '%s' "$TOKEN" | docker login ghcr.io -u ci --password-stdin > /dev/null
    fi
    IMAGE_TAG=$TAG $C pull -q web
    docker logout ghcr.io > /dev/null 2>&1 || true

    # 3. Redémarrage : seuls les conteneurs dont l'image ou la configuration change.
    set_tag "$TAG"
    $C up -d --no-build --remove-orphans

    # 4. Santé : le site doit répondre (healthcheck Docker), sinon retour arrière.
    if ! wait_healthy; then
        echo "ÉCHEC : le site ne répond pas, retour à ${PREV:-l'image précédente}" >&2
        $C logs --tail 30 web >&2 || true
        if [ -n "$PREV" ]; then
            set_tag "$PREV"
            $C up -d --no-build
        fi
        exit 1
    fi

    # 5. Ménage : on garde l'image déployée et la précédente (retour arrière possible).
    docker image ls "$(image_name)" --format '{{.Tag}}' \
        | grep -vx -e "$TAG" -e "${PREV:-$TAG}" -e latest \
        | while read -r old; do docker image rm "$(image_name):$old" > /dev/null || true; done
    docker image prune -f > /dev/null
    echo "=== OK : $TAG en ligne"
}

image_name() {
    grep -E '^IMAGE=' .env | cut -d= -f2- | grep . || echo ghcr.io/faboussard/energy-briefing
}

set_tag() {
    if grep -q '^IMAGE_TAG=' .env; then
        sed -i "s/^IMAGE_TAG=.*/IMAGE_TAG=$1/" .env
    else
        printf '\n# Image déployée (scripts/deploy.sh)\nIMAGE_TAG=%s\n' "$1" >> .env
    fi
}

wait_healthy() {
    i=0
    while [ $i -lt 30 ]; do
        id=$(docker compose -f docker-compose.prod.yml ps -q web)
        [ -n "$id" ] && [ "$(docker inspect -f '{{.State.Health.Status}}' "$id")" = healthy ] && return 0
        i=$((i + 1))
        sleep 5
    done
    return 1
}

main "$@"
exit
