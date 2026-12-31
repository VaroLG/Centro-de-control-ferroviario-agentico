#!/usr/bin/env bash
# Pone en marcha la versión aprobada en GitHub. Lo lanza el servidor cada pocos minutos; si no hay nada nuevo, no toca
# nada. Usa una copia del repo SOLO para esto: cambia los archivos a los del commit aprobado.
#
#   bash scripts/desplegar.sh             # panel público completo (con túnel)
#   bash scripts/desplegar.sh sondeo ui   # sin túnel, para probarlo en un PC
#
# Repetir el despliegue de la misma versión (p. ej. tras cambiar .env): borrar antes .git/desplegado
set -euo pipefail  # parar en el primer error: mejor seguir con la versión anterior que quedarse a medias

# Todo dentro de una función: bash lee los scripts a trozos y `git checkout` puede cambiar este mismo archivo.
main() {
  cd "$(dirname "$0")/.."
  [ $# -gt 0 ] || set -- sondeo ui tunel

  # 1. ¿Qué commit está aprobado? Lo lleva anotado la imagen a la que apunta la etiqueta `produccion`.
  local imagen="ghcr.io/varolg/ccf-base:produccion" commit
  docker pull -q "$imagen" > /dev/null
  commit=$(docker image inspect "$imagen" --format '{{index .Config.Labels "org.opencontainers.image.revision"}}')
  [[ $commit =~ ^[0-9a-f]{40}$ ]] || { echo "La imagen no dice de qué commit es: '$commit'" >&2; exit 1; }

  # 2. ¿Es el que ya está en marcha? Entonces no hay nada que hacer.
  [ "$(cat .git/desplegado 2> /dev/null)" != "$commit" ] || exit 0

  # 3. Archivos de Compose e imágenes, los dos de ese mismo commit.
  echo "$(date -Is) desplegando $commit"
  git fetch -q origin
  git checkout -q --detach "$commit"
  export CCF_VERSION="sha-${commit::7}"
  local compose=(docker compose -f docker-compose.yml -f docker-compose.publico.yml)
  "${compose[@]}" pull -q --include-deps "$@"  # descargar antes de parar nada acorta el corte
  "${compose[@]}" up -d "$@"                   # falla si la API no llega a estar sana

  # 4. Solo cuenta como desplegado si el panel responde; si no, se reintenta en la próxima vuelta.
  curl -fsS -o /dev/null --retry 20 --retry-delay 3 --retry-all-errors http://localhost:8501/_stcore/health
  echo "$commit" > .git/desplegado
  echo "$(date -Is) en marcha $commit"
  # shortcut: no borra las imágenes de versiones anteriores, añadir un `docker image prune` cuando llenen el disco
}
main "$@"
