#!/usr/bin/env bash
# Deploys TeamBots to Azure: infrastructure (Bicep), the Entra app registration, Key Vault secrets,
# container images (ACR build) and the app on the VM. Idempotent: run it again for every release.
#
#   ./scripts/deploy.sh
#
# Needs: az CLI signed in to the ICT tenant, Owner on the subscription, the right to create app
# registrations, git. Settings below can be overridden with environment variables.
set -euo pipefail

SUBSCRIPTION="${TB_SUBSCRIPTION:-T&I Experimentation}"
RG="${TB_RG:-rg-teambots}"
LOCATION="${TB_LOCATION:-westeurope}"
APP_NAME="${TB_APP_NAME:-TeamBots}"
FIRST_ADMINS="${TB_FIRST_ADMINS:-ralf.van.meer@ict.nl}"
DEVOPS_API="499b84ac-1321-427f-aa17-267ca6975798"
GRAPH_API="00000003-0000-0000-c000-000000000000"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STATE="$ROOT/.deploy"
mkdir -p "$STATE"
cd "$ROOT"

log() { printf '\n== %s\n' "$*"; }
retry() { local n=0; until "$@"; do n=$((n + 1)); [ "$n" -ge 12 ] && return 1; echo "  (opnieuw over 15 s)"; sleep 15; done; }

log "Subscription en resource group"
az account set --subscription "$SUBSCRIPTION"
TENANT_ID="$(az account show --query tenantId -o tsv)"
az group create -n "$RG" -l "$LOCATION" -o none

KEY="$STATE/teambots_ed25519"
[ -f "$KEY.pub" ] || ssh-keygen -q -t ed25519 -N "" -C "teambots-admin" -f "$KEY"
DEPLOYER="$(az ad signed-in-user show --query id -o tsv)"

log "Infrastructuur (Bicep)"
OUT="$(az deployment group create -g "$RG" -n teambots -f infra/main.bicep -p infra/main.bicepparam \
  -p sshPublicKey="$(cat "$KEY.pub")" deployerObjectId="$DEPLOYER" location="$LOCATION" \
  --query properties.outputs -o json)"
out() { echo "$OUT" | jq -r ".$1.value"; }
FQDN="$(out fqdn)"; ACR="$(out acrName)"; ACR_SERVER="$(out acrLoginServer)"
KV="$(out keyVaultName)"; KV_URL="$(out keyVaultUrl)"; VM="$(out vmName)"; FOUNDRY_ID="$(out foundryResourceId)"
echo "  $FQDN, $ACR, $KV, $VM"

log "Entra app-registratie $APP_NAME"
APP_ID="$(az ad app list --display-name "$APP_NAME" --query "[0].appId" -o tsv)"
if [ -z "$APP_ID" ]; then
  if ! APP_ID="$(az ad app create --display-name "$APP_NAME" --sign-in-audience AzureADMyOrg --query appId -o tsv)"; then
    cat <<EOF
Kon de app-registratie niet aanmaken (rechten). Vraag een Entra-beheerder om:
  - een app-registratie '$APP_NAME' (single tenant) met redirect URI https://$FQDN/auth/callback
  - gedelegeerde permissies: Microsoft Graph openid, profile, email, offline_access; Azure DevOps user_impersonation
  - een client secret, op te slaan in Key Vault $KV als teambots-entra-client-secret
Zet daarna TB_APP_NAME op die naam en draai dit script opnieuw.
EOF
    exit 1
  fi
fi
scope_id() { az ad sp show --id "$1" --query "oauth2PermissionScopes[?value=='$2'].id | [0]" -o tsv; }
cat > "$STATE/permissions.json" <<EOF
[
  {"resourceAppId": "$GRAPH_API", "resourceAccess": [
    {"id": "$(scope_id $GRAPH_API openid)", "type": "Scope"},
    {"id": "$(scope_id $GRAPH_API profile)", "type": "Scope"},
    {"id": "$(scope_id $GRAPH_API email)", "type": "Scope"},
    {"id": "$(scope_id $GRAPH_API offline_access)", "type": "Scope"}]},
  {"resourceAppId": "$DEVOPS_API", "resourceAccess": [
    {"id": "$(scope_id $DEVOPS_API user_impersonation)", "type": "Scope"}]}
]
EOF
az ad app update --id "$APP_ID" --web-redirect-uris "https://$FQDN/auth/callback" \
  --required-resource-accesses "@$STATE/permissions.json"
az ad sp show --id "$APP_ID" -o none 2>/dev/null || az ad sp create --id "$APP_ID" -o none
echo "  client id $APP_ID"

log "Key Vault-secrets (rol van de deployer kan even duren)"
kv_has() { az keyvault secret show --vault-name "$KV" -n "$1" --query id -o tsv >/dev/null 2>&1; }
kv_set() { az keyvault secret set --vault-name "$KV" -n "$1" --value "$2" -o none; }
retry az keyvault secret list --vault-name "$KV" -o none
if ! kv_has teambots-entra-client-secret; then
  SECRET="$(az ad app credential reset --id "$APP_ID" --append --display-name teambots --years 2 --query password -o tsv)"
  retry kv_set teambots-entra-client-secret "$SECRET"
  unset SECRET
fi
kv_has teambots-secret-key || retry kv_set teambots-secret-key "$(openssl rand -hex 32)"
kv_has teambots-admins || retry kv_set teambots-admins "$FIRST_ADMINS"

log "Images bouwen in $ACR"
TAG="$(git rev-parse --short HEAD)"
[ -z "$(git status --porcelain -- app sandbox Dockerfile requirements.txt)" ] || TAG="$TAG-dirty-$(date +%s)"
az acr build -r "$ACR" -t "teambots-app:$TAG" --no-logs -o none .
az acr build -r "$ACR" -t "teambots-sandbox:$TAG" --no-logs -o none sandbox
echo "  tag $TAG"

log "Wachten op cloud-init van $VM"
az vm run-command invoke -g "$RG" -n "$VM" --command-id RunShellScript \
  --scripts "cloud-init status --wait >/dev/null; cloud-init status" --query "value[0].message" -o tsv | tail -3

log "App uitrollen op $VM"
b64() { base64 < "$1" | tr -d '\n'; }
cat > "$STATE/app.env" <<EOF
TB_PUBLIC_URL=https://$FQDN
TB_TENANT_ID=$TENANT_ID
TB_CLIENT_ID=$APP_ID
TB_KEYVAULT_URL=$KV_URL
TB_FOUNDRY_ENDPOINT=https://tandi-openai.cognitiveservices.azure.com/
TB_FOUNDRY_RESOURCE_ID=$FOUNDRY_ID
TB_TIMEZONE=Europe/Amsterdam
EOF
printf 'ACR=%s\nTAG=%s\nTB_DOMAIN=%s\n' "$ACR_SERVER" "$TAG" "$FQDN" > "$STATE/compose.env"
cat > "$STATE/remote.sh" <<EOF
set -e
mkdir -p /opt/teambots /etc/teambots /datadisk/teambots/data
echo '$(b64 docker-compose.yml)' | base64 -d > /opt/teambots/docker-compose.yml
echo '$(b64 deploy/Caddyfile)' | base64 -d > /opt/teambots/Caddyfile
echo '$(b64 deploy/sandbox-net.sh)' | base64 -d > /opt/teambots/sandbox-net.sh
echo '$(b64 "$STATE/compose.env")' | base64 -d > /opt/teambots/.env
echo '$(b64 "$STATE/app.env")' | base64 -d > /etc/teambots/app.env
chmod 600 /etc/teambots/app.env
cd /opt/teambots
az login --identity -o none
az acr login -n $ACR -o none
docker compose pull -q
docker pull -q $ACR_SERVER/teambots-sandbox:$TAG
sh /opt/teambots/sandbox-net.sh
systemctl enable teambots-net.service >/dev/null 2>&1 || true
docker compose up -d --remove-orphans
sleep 20
docker compose ps --format '{{.Service}} {{.State}} {{.Health}}'
EOF
az vm run-command invoke -g "$RG" -n "$VM" --command-id RunShellScript --scripts "@$STATE/remote.sh" \
  --query "value[0].message" -o tsv

log "Klaar"
echo "  https://$FQDN"
echo "  Admins aanpassen: az keyvault secret set --vault-name $KV -n teambots-admins --value 'a@ict.nl,b@ict.nl'"
