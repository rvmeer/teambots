#!/bin/sh
# Installs or updates TeamBots on this machine (docs/operations/self-host.md). Idempotent: run it again after
# `git pull` to update. Needs Docker with the compose plugin, and root (or sudo) for the firewall rules.
#
#   sh deploy/selfhost/install.sh          build, start, isolate the project network
#   SKIP_FIREWALL=1 sh .../install.sh      without the iptables rules (e.g. a NAS without iptables)
set -eu
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

command -v docker >/dev/null || { echo "Docker ontbreekt (https://docs.docker.com/engine/install/)"; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "docker compose (plugin) ontbreekt"; exit 1; }

if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  echo ".env aangemaakt uit .env.example"
fi

# Generate the keys that must exist and stay the same (the secret key decrypts stored tokens).
gen() {
  if grep -q "^$1=..*" .env; then return; fi
  value="$(openssl rand -hex 32 2>/dev/null || head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')"
  if grep -q "^$1=" .env; then
    sed -i "s|^$1=.*|$1=$value|" .env
  else
    printf '%s=%s\n' "$1" "$value" >> .env
  fi
  echo "  $1 gegenereerd"
}
gen TB_SECRET_TEAMBOTS_SECRET_KEY
gen TB_SECRET_TEAMBOTS_MCP_KEY_PEPPER

missing=""
for k in TB_PUBLIC_URL TB_SECRET_TEAMBOTS_ADMINS TB_LLM_BASE_URL TB_LLM_API_KEY TB_MODELS; do
  grep -q "^$k=..*" .env || missing="$missing $k"
done
has() { grep -q "^$1=..*" .env; }
login=0
if has TB_TENANT_ID && has TB_CLIENT_ID && has TB_SECRET_TEAMBOTS_ENTRA_CLIENT_SECRET; then login=1; fi
if { has TB_GOOGLE_CLIENT_ID || has TB_SECRET_TEAMBOTS_GOOGLE_CLIENT_ID; } \
   && has TB_SECRET_TEAMBOTS_GOOGLE_CLIENT_SECRET; then login=1; fi
if { has TB_GITHUB_LOGIN_CLIENT_ID || has TB_SECRET_TEAMBOTS_GITHUB_LOGIN_CLIENT_ID; } \
   && has TB_SECRET_TEAMBOTS_GITHUB_LOGIN_CLIENT_SECRET; then login=1; fi
if [ "$login" = 0 ]; then
  missing="$missing (login: volledige Entra-, Google- of GitHub-configuratie; zie .env.example)"
fi
if grep -q "example.nl\|<resource>" .env; then missing="$missing (voorbeeldwaarden)"; fi
if [ -n "$missing" ]; then
  echo "Vul eerst in $DIR/.env in:$missing"
  exit 2
fi

data="$(sed -n 's/^TB_DATA_PATH=//p' .env)"
mkdir -p "${data:-./data}"

echo "Images bouwen (de eerste keer duurt dit een tijd: het projectimage bevat Chromium)"
docker compose build
echo "Starten"
docker compose up -d --remove-orphans

if [ "${SKIP_FIREWALL:-}" = 1 ]; then
  echo "Let op: projectnetwerk niet afgeschermd (SKIP_FIREWALL=1)"
else
  # The project network's firewall rules, now and at every boot (after Docker).
  SUDO=""; [ "$(id -u)" = 0 ] || SUDO=sudo
  $SUDO sh ../sandbox-net.sh
  if command -v systemctl >/dev/null && [ -d /etc/systemd/system ]; then
    $SUDO sh -c "cat > /etc/systemd/system/teambots-net.service" <<UNIT
[Unit]
Description=TeamBots sandbox network isolation
After=docker.service
Requires=docker.service
[Service]
Type=oneshot
ExecStart=/bin/sh $(cd .. && pwd)/sandbox-net.sh
[Install]
WantedBy=multi-user.target
UNIT
    $SUDO systemctl daemon-reload
    $SUDO systemctl enable teambots-net.service >/dev/null 2>&1
  fi
fi

docker compose ps --format '{{.Service}} {{.State}} {{.Health}}'
echo "Klaar: $(sed -n 's/^TB_PUBLIC_URL=//p' .env)"
