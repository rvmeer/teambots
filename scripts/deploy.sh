#!/usr/bin/env bash
# Deploys TeamBots to Azure: infrastructure (Bicep), the Entra app registration, Key Vault secrets,
# container images (ACR build) and the app on the VM. Idempotent: run it again for every release.
#
#   ./scripts/deploy.sh
#
# Needs: az CLI signed in to the ICT tenant, Owner on the subscription, the right to create app
# registrations, git. Settings below can be overridden with environment variables.
#
#   TB_APP_ONLY=1 TB_CLIENT_ID=<id> ./scripts/deploy.sh
#
# App only (the CI/CD pipeline): images and the app on the VM, nothing else. Needs only Contributor on the
# resource group. Stops when infra/ differs from what was last deployed: that stays a full run by an Owner.
set -euo pipefail

SUBSCRIPTION="${TB_SUBSCRIPTION:-T&I Experimentation}"
RG="${TB_RG:-rg-teambots}"
LOCATION="${TB_LOCATION:-westeurope}"
APP_NAME="${TB_APP_NAME:-TeamBots}"
# Only needed on a first deploy (no teambots-admins in Key Vault yet): a comma-separated list of e-mail addresses.
FIRST_ADMINS="${TB_FIRST_ADMINS:-}"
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
APP_ONLY="${TB_APP_ONLY:-}"
INFRA_TREE="$(git rev-parse HEAD:infra)"
if [ "$APP_ONLY" = 1 ]; then
  [ -n "${TB_CLIENT_ID:-}" ] || { echo "TB_APP_ONLY=1 heeft TB_CLIENT_ID nodig"; exit 1; }
  log "Infrastructuur (alleen controle)"
  if [ "$(az group show -n "$RG" --query "tags.\"teambots-infra-tree\"" -o tsv)" != "$INFRA_TREE" ] \
     || [ "$(az deployment group show -g "$RG" -n teambots --query properties.provisioningState -o tsv)" \
          != Succeeded ]; then
    echo "  infra/ is gewijzigd sinds de laatste uitrol: draai scripts/deploy.sh lokaal (Owner) en daarna deze opnieuw"
    exit 1
  fi
  echo "  infra ongewijzigd"
  OUT="$(az deployment group show -g "$RG" -n teambots --query properties.outputs -o json)"
else
# Only create: on an existing group `az group create` can replace its tags, and the infra tags below live there.
az group show -n "$RG" -o none 2>/dev/null || az group create -n "$RG" -l "$LOCATION" -o none

KEY="$STATE/teambots_ed25519"
[ -f "$KEY.pub" ] || ssh-keygen -q -t ed25519 -N "" -C "teambots-admin" -f "$KEY"
DEPLOYER="$(az ad signed-in-user show --query id -o tsv)"

log "Infrastructuur (Bicep)"
# Skipped when infra/ and its parameters are unchanged since the last successful run (a tag on the group):
# the outputs then come from that run. TB_FORCE_INFRA=1 always deploys.
INFRA="$(printf '%s\n' "$INFRA_TREE" "$(cat "$KEY.pub")" "$DEPLOYER" "$LOCATION" | shasum | cut -c1-16)"
[ -z "$(git status --porcelain -- infra)" ] || INFRA="dirty-$(date +%s)"
if [ "${TB_FORCE_INFRA:-}" != 1 ] \
   && [ "$(az group show -n "$RG" --query "tags.\"teambots-infra\"" -o tsv 2>/dev/null)" = "$INFRA" ] \
   && [ "$(az deployment group show -g "$RG" -n teambots --query properties.provisioningState -o tsv 2>/dev/null)" \
        = Succeeded ]; then
  echo "  infra ongewijzigd, overgeslagen"
  OUT="$(az deployment group show -g "$RG" -n teambots --query properties.outputs -o json)"
else
  OUT="$(az deployment group create -g "$RG" -n teambots -f infra/main.bicep -p infra/main.bicepparam \
    -p sshPublicKey="$(cat "$KEY.pub")" deployerObjectId="$DEPLOYER" location="$LOCATION" \
    --query properties.outputs -o json)"
  # teambots-infra-tree tells an app-only run (the pipeline) which infra/ is live
  az group update -n "$RG" --set "tags.teambots-infra=$INFRA" "tags.teambots-infra-tree=$INFRA_TREE" -o none
fi
fi
out() { echo "$OUT" | jq -r ".$1.value"; }
FQDN="$(out fqdn)"; ACR="$(out acrName)"; ACR_SERVER="$(out acrLoginServer)"
KV="$(out keyVaultName)"; KV_URL="$(out keyVaultUrl)"; VM="$(out vmName)"; FOUNDRY_ID="$(out foundryResourceId)"
APPINSIGHTS="$(out appInsightsConnectionString)"; [ "$APPINSIGHTS" != null ] || APPINSIGHTS=""
echo "  $FQDN, $ACR, $KV, $VM"

if [ "$APP_ONLY" = 1 ]; then
APP_ID="$TB_CLIENT_ID"
else
log "Entra app-registratie"
# Never pick an app by display name alone: that could be someone else's registration. Use, in order,
# TB_CLIENT_ID, the id saved by an earlier run, or one of your own apps with this name; otherwise create it.
APP_ID="${TB_CLIENT_ID:-$(cat "$STATE/app-id" 2>/dev/null || true)}"
[ -n "$APP_ID" ] || APP_ID="$(az ad app list --show-mine --display-name "$APP_NAME" --query "[0].appId" -o tsv)"
if [ -z "$APP_ID" ]; then
  if ! APP_ID="$(az ad app create --display-name "$APP_NAME" --sign-in-audience AzureADMyOrg --query appId -o tsv)"; then
    cat <<MSG

Je mag in deze tenant geen app-registratie aanmaken. Vraag een Entra-beheerder om:
  1. App-registratie '$APP_NAME', alleen deze organisatie (single tenant)
  2. Redirect URI (Web): https://$FQDN/auth/callback
  3. Gedelegeerde API-permissies: Microsoft Graph openid, profile, email, offline_access;
     Azure DevOps user_impersonation; en admin consent daarvoor
  4. Een client secret
  5. Jou als eigenaar van de app-registratie (optioneel; dan kan dit script hem bijwerken)
Draai daarna:  TB_CLIENT_ID=<application id> TB_CLIENT_SECRET=<secret> ./scripts/deploy.sh
MSG
    exit 1
  fi
fi
echo "$APP_ID" > "$STATE/app-id"
if [ -n "${TB_CLIENT_ID:-}" ]; then
  # A registration handed over by an Entra admin: we are not its owner, so do not try to update it.
  OWN_APP=0
  echo "  app $APP_ID van TB_CLIENT_ID, wordt niet bijgewerkt (redirect URI en permissies beheert de Entra-beheerder)"
else
  scope_id() { az ad sp show --id "$1" --query "oauth2PermissionScopes[?value=='$2'].id | [0]" -o tsv; }
  cat > "$STATE/permissions.json" <<JSON
[
  {"resourceAppId": "$GRAPH_API", "resourceAccess": [
    {"id": "$(scope_id $GRAPH_API openid)", "type": "Scope"},
    {"id": "$(scope_id $GRAPH_API profile)", "type": "Scope"},
    {"id": "$(scope_id $GRAPH_API email)", "type": "Scope"},
    {"id": "$(scope_id $GRAPH_API offline_access)", "type": "Scope"}]},
  {"resourceAppId": "$DEVOPS_API", "resourceAccess": [
    {"id": "$(scope_id $DEVOPS_API user_impersonation)", "type": "Scope"}]}
]
JSON
  if az ad app update --id "$APP_ID" --web-redirect-uris "https://$FQDN/auth/callback" \
       --required-resource-accesses "@$STATE/permissions.json" 2>/dev/null; then
    OWN_APP=1
    az ad sp show --id "$APP_ID" -o none 2>/dev/null || az ad sp create --id "$APP_ID" -o none
  else
    OWN_APP=0
    echo "  Let op: kan app $APP_ID niet bijwerken (geen eigenaar). Controleer redirect URI en permissies zelf."
  fi
fi
echo "  client id $APP_ID"

log "Key Vault-secrets (rol van de deployer kan even duren)"
kv_has() { az keyvault secret show --vault-name "$KV" -n "$1" --query id -o tsv >/dev/null 2>&1; }
kv_set() { az keyvault secret set --vault-name "$KV" -n "$1" --value "$2" -o none; }
retry az keyvault secret list --vault-name "$KV" -o none
if [ -n "${TB_CLIENT_SECRET:-}" ]; then
  retry kv_set teambots-entra-client-secret "$TB_CLIENT_SECRET"
elif ! kv_has teambots-entra-client-secret; then
  if [ "$OWN_APP" != 1 ]; then
    echo "Geen client secret in Key Vault. Draai opnieuw met TB_CLIENT_SECRET=<secret van de beheerder>."
    exit 1
  fi
  SECRET="$(az ad app credential reset --id "$APP_ID" --append --display-name teambots --years 2 --query password -o tsv)"
  retry kv_set teambots-entra-client-secret "$SECRET"
  unset SECRET
fi
kv_has teambots-secret-key || retry kv_set teambots-secret-key "$(openssl rand -hex 32)"
kv_has teambots-mcp-key-pepper || retry kv_set teambots-mcp-key-pepper "$(openssl rand -hex 32)"
if ! kv_has teambots-admins; then
  [ -n "$FIRST_ADMINS" ] || { echo "Nog geen admins in Key Vault: draai opnieuw met TB_FIRST_ADMINS=<e-mail>[,<e-mail>]"; exit 1; }
  retry kv_set teambots-admins "$FIRST_ADMINS"
fi
fi

log "Images bouwen in $ACR"
# Built from a clean export of the commit, never from the working tree: edits made while this runs (or not yet
# committed) cannot end up in an image under a commit's tag.
TAG="$(git rev-parse --short HEAD)"
[ -z "$(git status --porcelain -- app sandbox Dockerfile requirements.txt)" ] || \
  echo "  Let op: niet-gecommitte wijzigingen worden niet uitgerold"
SRC="$(mktemp -d)"
git archive HEAD | tar -x -C "$SRC"
# The base image from our own ACR when it is there: an ACR build pulls Docker Hub anonymously from shared IPs and
# hits its rate limit (toomanyrequests). Put it there once with docker pull/tag/push to <acr>/base/python:3.12-slim.
BASE_ARG=()
if az acr repository show -n "$ACR" --image base/python:3.12-slim -o none 2>/dev/null; then
  BASE_ARG=(--build-arg "BASE=$ACR.azurecr.io/base/python:3.12-slim")
fi
# sandboxd runs from the app image but gets its own tag: the last commit that changed what it runs. Then a release
# that does not touch it leaves sandboxd running (docker compose only recreates a container whose image changed).
SANDBOXD_TAG="sandboxd-$(git log -1 --format=%h -- app/sandboxd.py app/sandbox app/config.py app/__init__.py \
  Dockerfile requirements.txt)"
SANDBOXD_BUILD=()
if az acr repository show -n "$ACR" --image "teambots-app:$SANDBOXD_TAG" -o none 2>/dev/null; then
  echo "  sandboxd ongewijzigd, tag $SANDBOXD_TAG hergebruikt"
else
  SANDBOXD_BUILD=(-t "teambots-app:$SANDBOXD_TAG")
fi
az acr build -r "$ACR" -t "teambots-app:$TAG" ${SANDBOXD_BUILD[@]+"${SANDBOXD_BUILD[@]}"} \
  ${BASE_ARG[@]+"${BASE_ARG[@]}"} --no-logs -o none "$SRC"
# The sandbox image is tagged with the last commit that changed sandbox/ and only built when ACR does not have
# it yet: app-only releases skip that build, and project containers keep their image (no needless recreate).
SANDBOX_TAG="$(git log -1 --format=%h -- sandbox)"
if az acr repository show -n "$ACR" --image "teambots-sandbox:$SANDBOX_TAG" -o none 2>/dev/null; then
  echo "  sandbox ongewijzigd, tag $SANDBOX_TAG hergebruikt"
else
  az acr build -r "$ACR" -t "teambots-sandbox:$SANDBOX_TAG" ${BASE_ARG[@]+"${BASE_ARG[@]}"} --no-logs -o none "$SRC/sandbox"
fi
rm -rf "$SRC"
echo "  tag $TAG, sandbox $SANDBOX_TAG, $SANDBOXD_TAG"

# Outside office hours the VM is deallocated (infra/main.bicep): start it for the deploy and stop it again afterwards.
VM_POWER="$(az vm get-instance-view -g "$RG" -n "$VM" --query "instanceView.statuses[?starts_with(code, 'PowerState/')].code | [0]" -o tsv)"
if [ "$VM_POWER" != "PowerState/running" ]; then
  log "$VM staat uit ($VM_POWER), starten voor de uitrol"
  az vm start -g "$RG" -n "$VM" -o none
fi

log "Wachten op cloud-init van $VM"
az vm run-command invoke -g "$RG" -n "$VM" --command-id RunShellScript \
  --scripts "cloud-init status --wait >/dev/null; cloud-init status" --query "value[0].message" -o tsv | tail -3

log "App uitrollen op $VM"
b64() { base64 < "$1" | tr -d '\n'; }
# GitHub hosts besides github.com (GHE with data residency), for GitHub models and the Copilot CLI (besluit 033).
# Pass TB_GITHUB_HOSTS= to turn them off.
GITHUB_HOSTS='{"ictgroup.ghe.com": {}}'
[ -z "${TB_GITHUB_HOSTS+x}" ] || GITHUB_HOSTS=$TB_GITHUB_HOSTS
cat > "$STATE/app.env" <<EOF
TB_PUBLIC_URL=https://$FQDN
TB_TENANT_ID=$TENANT_ID
TB_CLIENT_ID=$APP_ID
TB_KEYVAULT_URL=$KV_URL
TB_FOUNDRY_ENDPOINT=https://tandi-openai.cognitiveservices.azure.com/
TB_FOUNDRY_RESOURCE_ID=$FOUNDRY_ID
TB_ROUTER_MODEL=${TB_ROUTER_MODEL-router-decision}
TB_TIMEZONE=Europe/Amsterdam
TB_APPROVALS=${TB_APPROVALS-0}
TB_KNOWLEDGE_REPO=${TB_KNOWLEDGE_REPO-ictnv/Center of Innovation/teambots-knowledge}
TB_GITHUB_MODELS=${TB_GITHUB_MODELS-1}
TB_COPILOT_CLI=${TB_COPILOT_CLI-1}
TB_CLAUDE_PERSONAL=${TB_CLAUDE_PERSONAL-1}
TB_GITHUB_HOSTS='$GITHUB_HOSTS'
TB_VERSION=$TAG
APPLICATIONINSIGHTS_CONNECTION_STRING=$APPINSIGHTS
TB_ACR_ID=$(az acr show -n "$ACR" --query id -o tsv)
TB_ACR_SERVER=$ACR_SERVER
EOF
printf 'ACR=%s\nTAG=%s\nSANDBOX_TAG=%s\nSANDBOXD_TAG=%s\nTB_DOMAIN=%s\n' "$ACR_SERVER" "$TAG" "$SANDBOX_TAG" \
  "$SANDBOXD_TAG" "$FQDN" > "$STATE/compose.env"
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
# Every release leaves an app image (~380 MB) behind; without this the disk fills up in about a week and pull or
# up hangs until the run command times out. Removes only images no container uses (running or stopped) that are
# older than 3 days, so the last releases stay for a quick rollback; ACR keeps every tag.
docker image prune -af --filter until=72h >/dev/null || true
docker compose pull -q
docker pull -q $ACR_SERVER/teambots-sandbox:$SANDBOX_TAG
sh /opt/teambots/sandbox-net.sh
systemctl enable teambots-net.service >/dev/null 2>&1 || true
# Caddy keeps running across deploys: load a changed Caddyfile now, before the app restarts, so the browser
# already gets the "TeamBots wordt bijgewerkt" answers during this deploy (fails harmlessly on a first deploy).
docker compose exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile 2>/dev/null || true
docker compose up -d --remove-orphans
sleep 20
docker compose ps --format '{{.Service}} {{.State}} {{.Health}}'
EOF
az vm run-command invoke -g "$RG" -n "$VM" --command-id RunShellScript --scripts "@$STATE/remote.sh" \
  --query "value[0].message" -o tsv

# Not when the deploy ran into office hours (weekdays 09:00-18:00, see autoStartHour/autoShutdownTime in infra/main.bicep).
HOUR="$(TZ=Europe/Amsterdam date +%-H)"; WEEKDAY="$(TZ=Europe/Amsterdam date +%u)"
if [ "$VM_POWER" != "PowerState/running" ] && { [ "$WEEKDAY" -ge 6 ] || [ "$HOUR" -lt 9 ] || [ "$HOUR" -ge 18 ]; }; then
  log "$VM weer stoppen (stond uit voor de uitrol)"
  az vm deallocate -g "$RG" -n "$VM" --no-wait
fi

log "Klaar"
echo "  https://$FQDN"
echo "  Admins aanpassen: az keyvault secret set --vault-name $KV -n teambots-admins --value 'a@ict.nl,b@ict.nl'"
