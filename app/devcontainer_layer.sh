#!/bin/sh
# The fixed TeamBots layer on top of a repo's devcontainer image (app/devcontainer.py, decision 034). Runs as root
# in an ACR Tasks build, from the generated Dockerfile, in three steps:
#   layer.sh user       Debian/Ubuntu check; the user bot with uid 1000 (an existing uid 1000 such as vscode or
#                       node is renamed to bot, so files the image gave that user stay theirs)
#   layer.sh features   the repo's devcontainer features, in the order of devcontainer.json (/tmp/tb/features/NN)
#   layer.sh tools      what TeamBots needs: git, tmux, python3, Claude Code on its own Node (/opt/tb-node, so the
#                       project's own Node version stays first on PATH), the browser, the screen and sshd
# Keep the tools step in line with sandbox/Dockerfile (the standard project computer).
set -eu
TB=/tmp/tb

user_step() {
  . /etc/os-release
  case " ${ID:-} ${ID_LIKE:-} " in
    *" debian "*|*" ubuntu "*) ;;
    *) echo "TeamBots: alleen een image op basis van Debian of Ubuntu kan een projectcomputer worden (dit is ${ID:-onbekend})" >&2
       exit 1 ;;
  esac
  if old=$(getent passwd 1000 | cut -d: -f1) && [ -n "$old" ]; then
    if [ "$old" != bot ]; then
      usermod -l bot -d /home/bot -m "$old"
      if [ "$(getent group 1000 | cut -d: -f1)" = "$old" ]; then groupmod -n bot "$old"; fi
    fi
  elif getent group 1000 >/dev/null; then
    useradd -m -u 1000 -g 1000 -s /bin/bash bot
  else
    useradd -m -u 1000 -s /bin/bash bot
  fi
  mkdir -p /home/bot /workspace /home/bot/.vscode-server
  chown bot /home/bot /workspace /home/bot/.vscode-server
}

features_step() {
  [ -d "$TB/features" ] || return 0
  for d in "$TB"/features/*/; do
    [ -f "$d/install.sh" ] || continue
    echo "== feature $(cat "$d/tb-id" 2>/dev/null || basename "$d")"
    # Options of the feature and the user, as the devcontainer CLI hands them over
    (cd "$d" && set -a && . ./tb-env && set +a && chmod +x install.sh && ./install.sh)
  done
}

tools_step() {
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y --no-install-recommends git curl jq ca-certificates tmux less procps xz-utils \
      python3 python3-venv openssh-server xvfb x11vnc fonts-dejavu fonts-liberation fonts-noto-color-emoji libatomic1
  command -v tmux && command -v git && command -v python3

  # Claude Code on a Node of its own: the repo decides which node is on PATH, Claude Code does not care
  base=https://nodejs.org/dist/latest-v22.x
  file=$(curl -fsSL "$base/SHASUMS256.txt" | awk '/node-v[0-9.]+-linux-x64.tar.xz$/ {print $2; exit}')
  curl -fsSL -o "/tmp/$file" "$base/$file"
  (cd /tmp && curl -fsSL "$base/SHASUMS256.txt" | grep " $file\$" | sha256sum -c -)
  mkdir -p /opt/tb-node && tar -xJf "/tmp/$file" -C /opt/tb-node --strip-components=1 && rm "/tmp/$file"
  PATH=/opt/tb-node/bin:$PATH npm install -g --prefix /opt/tb-node @anthropic-ai/claude-code
  pkg=/opt/tb-node/lib/node_modules/@anthropic-ai/claude-code
  bin=$pkg/$(/opt/tb-node/bin/node -p "const b = require('$pkg/package.json').bin; typeof b === 'string' ? b : b.claude")
  if head -c 100 "$bin" | grep -q node; then
    printf '#!/bin/sh\nexec /opt/tb-node/bin/node %s "$@"\n' "$bin" > /usr/local/bin/claude
  else
    printf '#!/bin/sh\nexec %s "$@"\n' "$bin" > /usr/local/bin/claude
  fi
  chmod 755 /usr/local/bin/claude && claude --version

  install -m 755 "$TB/tb-worktree" /usr/local/bin/tb-worktree

  # Browser and screen (sandbox/tb-browser): Chromium through Playwright in its own venv; the draw.io viewer
  python3 -m venv /opt/tb-browser
  /opt/tb-browser/bin/pip install --no-cache-dir "playwright==$PLAYWRIGHT_VERSION"
  /opt/tb-browser/bin/playwright install --with-deps chromium
  curl -fsSL -o /opt/tb-browser/viewer-static.min.js \
      "https://raw.githubusercontent.com/jgraph/drawio/${DRAWIO_VERSION}/src/main/webapp/js/viewer-static.min.js"
  echo "${DRAWIO_VIEWER_SHA256}  /opt/tb-browser/viewer-static.min.js" | sha256sum -c -
  install -m 755 "$TB/tb-browser" /usr/local/bin/tb-browser
  tb-browser --help >/dev/null

  # sshd for VS Code Remote-SSH (sandbox/tb-sshd); host keys come from the volume /etc/tb-ssh
  rm -f /etc/ssh/ssh_host_*
  mkdir -p /etc/tb-sshd && install -m 644 "$TB/sshd_config" /etc/tb-sshd/sshd_config
  install -m 755 "$TB/tb-sshd" /usr/local/bin/tb-sshd
  mkdir -p -m 755 /etc/tb-ssh
  rm -rf /var/lib/apt/lists/*
}

case "${1:-}" in
  user) user_step ;;
  features) features_step ;;
  tools) tools_step ;;
  *) echo "usage: layer.sh user | features | tools" >&2; exit 2 ;;
esac
