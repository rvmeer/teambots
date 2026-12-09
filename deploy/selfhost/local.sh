#!/bin/sh
# TeamBots locally with Docker (compose.local.yml): http://localhost:8080, development login, mock LLM.
# See docs/operations/self-host.md, "Lokaal met Docker".
#
#   sh deploy/selfhost/local.sh up       build, start and wait until /healthz answers (the smoke test)
#   sh deploy/selfhost/local.sh smoke    only check /healthz and the login page of a running stack
#   sh deploy/selfhost/local.sh down     stop (data stays in deploy/selfhost/data-local)
#   sh deploy/selfhost/local.sh <any docker compose command>, e.g. logs -f app
set -eu
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

command -v docker >/dev/null || { echo "Docker ontbreekt (https://docs.docker.com/get-docker/)"; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "docker compose (plugin) ontbreekt"; exit 1; }

# Defaults from local.env; a value already set in the shell wins (compose interpolation does the same).
while IFS='=' read -r key value; do
  case "$key" in ''|\#*) continue ;; esac
  eval "[ -n \"\${$key+x}\" ] || export $key=\"\$value\""
done < local.env
TB_LOCAL_PORT="${TB_LOCAL_PORT:-8080}"
# A different port needs a matching public URL (login redirects, draw.io).
case "$TB_PUBLIC_URL" in *":$TB_LOCAL_PORT") ;; *) TB_PUBLIC_URL="http://localhost:$TB_LOCAL_PORT" ;; esac
export TB_LOCAL_PORT TB_PUBLIC_URL
URL="http://127.0.0.1:$TB_LOCAL_PORT"

dc() { docker compose --env-file local.env -f docker-compose.yml -f compose.local.yml "$@"; }

smoke() {
  # /healthz through caddy proves caddy, app and sandboxd (the app starts only once sandboxd is healthy).
  tries="${1:-1}"
  i=0
  while [ "$i" -lt "$tries" ]; do
    if curl -fsS "$URL/healthz" >/dev/null 2>&1; then
      curl -fsS "$URL/" | grep -qi "<html" || { echo "FOUT: / geeft geen pagina"; return 1; }
      curl -fsS "$URL/api/config" | grep -q '"dev_login": *true' || { echo "FOUT: development-login staat uit"; return 1; }
      jar="$(mktemp)"
      curl -fsS -c "$jar" -H 'Content-Type: application/json' -d '{"email":"smoke@localhost"}' \
        "$URL/auth/dev-login" >/dev/null || { rm -f "$jar"; echo "FOUT: inloggen mislukt"; return 1; }
      me="$(curl -fsS -b "$jar" "$URL/api/me" || true)"; rm -f "$jar"
      echo "$me" | grep -q 'smoke@localhost' || { echo "FOUT: /api/me na inloggen: $me"; return 1; }
      echo "OK: TeamBots draait op http://localhost:$TB_LOCAL_PORT (healthz, pagina, dev-login)"
      return 0
    fi
    i=$((i + 1))
    [ "$i" -lt "$tries" ] && sleep 5
  done
  echo "FOUT: $URL/healthz antwoordt niet. Kijk in: sh $0 logs app sandboxd caddy"
  return 1
}

case "${1:-up}" in
  up)
    mkdir -p "$TB_DATA_PATH"
    echo "Images bouwen (de eerste keer 5 tot 15 minuten: het projectimage bevat Chromium)"
    dc build
    dc up -d --remove-orphans
    smoke 60
    ;;
  smoke) smoke 1 ;;
  down) dc down ;;
  *) dc "$@" ;;
esac
