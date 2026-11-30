#!/usr/bin/env bash
# Runs once after the dev container is created: the same dependencies as the CI's test stage (azure-pipelines.yml).
set -euo pipefail
sudo apt-get update -qq && sudo apt-get install -y -qq tmux sqlite3 >/dev/null
python -m pip install -q --upgrade pip
python -m pip install -q -r requirements.txt
echo "Klaar: python -m pytest -q -p no:warnings"
