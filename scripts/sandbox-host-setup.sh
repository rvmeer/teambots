#!/bin/sh
# Prepares a separate sandbox host: a server that runs only sandboxd and the project containers, for one compute
# target (app/sandbox/targets.py). Provider-neutral: an Azure VM in the VNet, a Hetzner server, or any other
# Ubuntu 22.04/24.04 host. Run as root from a checkout of the repo; idempotent.
#
#   LISTEN_IP=10.60.1.5 BRIDGE_HOST=10.60.0.4 sh scripts/sandbox-host-setup.sh
#
#   LISTEN_IP    this host's private address (VNet, or WireGuard tunnel IP); sandboxd listens only there, port 8443
#   BRIDGE_HOST  the web VM's private address as seen from here; containers may reach only tcp/8091 there
#   DENY_NETS    optional, extra networks the containers may not reach (space separated), e.g. the WireGuard
#                subnet or the provider's private network: "10.99.0.0/24 10.0.0.0/8"
#   ACR, SANDBOXD_TAG, SANDBOX_TAG   images (as in /opt/teambots/.env on the web VM)
#   ACR_USER, ACR_PASSWORD           optional: an ACR token with pull rights (hosts without an Azure identity)
#
# Afterwards: add the printed entry to the secret teambots-compute-targets (Key Vault) and copy the CA to the web
# VM (/etc/teambots/tls/ca-<target>.crt); see docs/plans/compute-targets.md.
set -eu
: "${LISTEN_IP:?LISTEN_IP ontbreekt}" "${BRIDGE_HOST:?BRIDGE_HOST ontbreekt}"
: "${ACR:?ACR ontbreekt}" "${SANDBOXD_TAG:?SANDBOXD_TAG ontbreekt}" "${SANDBOX_TAG:?SANDBOX_TAG ontbreekt}"
REPO=$(cd "$(dirname "$0")/.." && pwd)

if ! command -v docker >/dev/null 2>&1; then
  apt-get update -q
  apt-get install -yq docker.io docker-compose-v2 openssl
fi

mkdir -p /opt/teambots /etc/teambots/tls
cp "$REPO/deploy/sandbox-net.sh" /opt/teambots/sandbox-net.sh
cp "$REPO/docker-compose.sandbox-host.yml" /opt/teambots/docker-compose.yml
printf 'ACR=%s\nSANDBOXD_TAG=%s\nSANDBOX_TAG=%s\nSANDBOXD_LISTEN=%s:8443\n' \
  "$ACR" "$SANDBOXD_TAG" "$SANDBOX_TAG" "$LISTEN_IP" > /opt/teambots/.env
printf 'TB_BRIDGE_HOST=%s\nTB_SANDBOX_DENY_NETS="%s"\n' "$BRIDGE_HOST" "${DENY_NETS:-}" > /etc/teambots/sandbox-net.env

cat > /etc/systemd/system/teambots-net.service <<'UNIT'
[Unit]
Description=TeamBots sandbox network isolation
After=docker.service
Requires=docker.service
[Service]
Type=oneshot
EnvironmentFile=/etc/teambots/sandbox-net.env
ExecStart=/bin/sh /opt/teambots/sandbox-net.sh
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now teambots-net.service
# The service runs at boot; run it now too, so a changed BRIDGE_HOST or DENY_NETS applies at once.
set -a; . /etc/teambots/sandbox-net.env; set +a
sh /opt/teambots/sandbox-net.sh

# Token: made once, kept on later runs.
if [ ! -s /etc/teambots/sandboxd.env ]; then
  umask 077
  printf 'TB_SANDBOXD_TOKEN=%s\n' "$(openssl rand -hex 32)" > /etc/teambots/sandboxd.env
fi
chmod 600 /etc/teambots/sandboxd.env

# TLS: a small CA of this host and a certificate for LISTEN_IP. The web VM trusts only this CA for this target.
cd /etc/teambots/tls
if [ ! -s ca.key ]; then
  umask 077
  openssl req -x509 -newkey rsa:3072 -nodes -days 3650 -subj "/CN=teambots-sandbox-ca" -keyout ca.key -out ca.crt
fi
if [ ! -s sandboxd.crt ] || ! openssl x509 -in sandboxd.crt -noout -ext subjectAltName 2>/dev/null | grep -q "IP Address:$LISTEN_IP"; then
  umask 077
  openssl req -newkey rsa:3072 -nodes -subj "/CN=sandboxd" -keyout sandboxd.key -out sandboxd.csr
  printf 'subjectAltName=IP:%s\nextendedKeyUsage=serverAuth\n' "$LISTEN_IP" > sandboxd.ext
  openssl x509 -req -in sandboxd.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 825 -extfile sandboxd.ext \
    -out sandboxd.crt
  rm -f sandboxd.csr sandboxd.ext
fi
chmod 644 ca.crt sandboxd.crt
chmod 600 ca.key sandboxd.key  # sandboxd runs as root in its container (it holds the Docker socket anyway)

cd /opt/teambots
if [ -n "${ACR_USER:-}" ]; then
  printf '%s' "$ACR_PASSWORD" | docker login "$ACR" -u "$ACR_USER" --password-stdin
fi
docker compose pull -q
docker pull -q "$ACR/teambots-sandbox:$SANDBOX_TAG"
docker compose up -d

TOKEN=$(sed -n 's/^TB_SANDBOXD_TOKEN=//p' /etc/teambots/sandboxd.env)
echo
echo "Klaar. Voeg toe aan teambots-compute-targets (Key Vault), met een eigen naam:"
printf '  "<naam>": {"label": "<label>", "provider": "<azure|hetzner|...>", "url": "https://%s:8443",\n' "$LISTEN_IP"
printf '             "token": "%s", "ca": "/etc/teambots/tls/ca-<naam>.crt",\n' "$TOKEN"
printf '             "bridge_url": "http://%s:8091"}\n' "$BRIDGE_HOST"
echo "en zet /etc/teambots/tls/ca.crt van deze host op de web-VM als /etc/teambots/tls/ca-<naam>.crt."
