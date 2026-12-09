#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -gt 1 ]]; then
  echo "Gebruik: TB_DEPLOY_HOST=root@host $0 [git-ref]" >&2
  exit 2
fi

repo_root="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
cd "$repo_root"

deploy_host="${TB_DEPLOY_HOST:-}"
if [[ -z "$deploy_host" || "$deploy_host" == -* ]]; then
  echo "Stel TB_DEPLOY_HOST in, bijvoorbeeld root@2.29.204.82." >&2
  exit 2
fi

ref="${1:-origin/main}"
if [[ "$ref" == origin/main ]]; then
  git fetch origin '+refs/heads/main:refs/remotes/origin/main'
fi

commit="$(git rev-parse --verify "${ref}^{commit}")"
if [[ ! "$commit" =~ ^[0-9a-f]{40,64}$ ]]; then
  echo "Ongeldige commit: $commit" >&2
  exit 2
fi

command -v docker >/dev/null || { echo "Docker ontbreekt op deze werkplek." >&2; exit 1; }
command -v gzip >/dev/null || { echo "gzip ontbreekt op deze werkplek." >&2; exit 1; }
docker info >/dev/null || { echo "De lokale Docker Engine is niet bereikbaar." >&2; exit 1; }

if git ls-tree -r --name-only "$commit" -- deploy/selfhost/.env | grep -Fxq 'deploy/selfhost/.env'; then
  echo "Weiger te deployen: deploy/selfhost/.env staat in de broncommit." >&2
  exit 2
fi

deployment_id="${commit}-$(date -u +%Y%m%dT%H%M%SZ)"
release_dir="/opt/teambots/releases/$deployment_id"
local_platform="$(docker info --format '{{.OSType}}/{{.Architecture}}')"

echo "Bron: $ref ($commit)"
echo "Doel: $deploy_host:$release_dir"

remote_platform="$(ssh "$deploy_host" 'set -eu
env_file=/opt/teambots/deploy/selfhost/.env
[ -f "$env_file" ] || { echo "Bestaande Hetzner .env ontbreekt: $env_file" >&2; exit 1; }
data_path=$(sed -n "s/^TB_DATA_PATH=//p" "$env_file")
case "$data_path" in
  /*) [ -d "$data_path" ] || { echo "TB_DATA_PATH bestaat niet: $data_path" >&2; exit 1; } ;;
  *) echo "Weiger uitrol: TB_DATA_PATH moet naar de bestaande absolute datamap wijzen." >&2; exit 1 ;;
esac
docker compose version >/dev/null 2>&1 || { echo "docker compose ontbreekt op de VPS." >&2; exit 1; }
docker info --format "{{.OSType}}/{{.Architecture}}"
')"
if [[ "$local_platform" != "$remote_platform" ]]; then
  echo "Architectuurverschil: lokaal $local_platform, Hetzner $remote_platform." >&2
  exit 1
fi

build_dir="$(mktemp -d "${TMPDIR:-/tmp}/teambots-deploy.XXXXXX")"
trap 'rm -rf -- "$build_dir"' EXIT
source_dir="$build_dir/source"
source_archive="$build_dir/source.tar.gz"
mkdir "$source_dir"
git archive --format=tar "$commit" | tar -xf - -C "$source_dir"
cp -p "$repo_root/deploy/selfhost/install.sh" "$source_dir/deploy/selfhost/install.sh"
grep -q 'SKIP_BUILD' "$source_dir/deploy/selfhost/install.sh" || {
  echo "Lokale install.sh mist ondersteuning voor SKIP_BUILD=1." >&2
  exit 1
}
tar -czf "$source_archive" -C "$source_dir" .

cat "$source_archive" |
  ssh "$deploy_host" "set -eu; mkdir -p /opt/teambots/releases; mkdir '$release_dir'; tar -xzf - -C '$release_dir'"
ssh "$deploy_host" "ln -s /opt/teambots/deploy/selfhost/.env '$release_dir/deploy/selfhost/.env'"

image_names="$(ssh "$deploy_host" "cd '$release_dir/deploy/selfhost' && docker compose config --format json | python3 -c 'import json,sys; c=json.load(sys.stdin); print(c[\"services\"][\"app-image\"][\"image\"]); print(c[\"services\"][\"sandbox-image\"][\"image\"])'")"
mapfile -t images <<< "$image_names"
if [[ ${#images[@]} -ne 2 || -z "${images[0]}" || -z "${images[1]}" ]]; then
  echo "Kon de effectieve app- en sandbox-image namen niet bepalen op de VPS." >&2
  exit 1
fi

app_image="${images[0]}"
sandbox_image="${images[1]}"
echo "Lokaal bouwen: $app_image en $sandbox_image"
docker build --tag "$app_image" "$source_dir"
docker build --tag "$sandbox_image" "$source_dir/sandbox"

echo "Images gecomprimeerd naar de VPS sturen"
docker save "$app_image" "$sandbox_image" |
  gzip -1 |
  ssh "$deploy_host" 'bash -o pipefail -c "gzip -dc | docker load"'

ssh "$deploy_host" "SKIP_BUILD=1 sh '$release_dir/deploy/selfhost/install.sh'"

echo "Uitrol geslaagd: $commit"
echo "Release bewaard op de VPS: $release_dir"
