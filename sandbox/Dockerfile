# The project computer: one container per project, shared by the project's bots. Each bot has its own
# tmux session in it. python3 is used by TeamBots for file operations; add what the bots need here.
# No credentials are baked in; DevOps tokens are handed to single git commands only.
# BASE: scripts/deploy.sh passes a copy in our own ACR (base/python), because ACR builds pull Docker Hub
# anonymously from shared IPs and run into its rate limit.
ARG BASE=python:3.12-slim
FROM $BASE
RUN apt-get update && apt-get install -y --no-install-recommends \
        git curl jq ca-certificates tmux nodejs npm less procps \
    && rm -rf /var/lib/apt/lists/* \
    && command -v tmux && command -v git
# Claude Code for coding bots. It reaches the AI Foundry only through the app's bridge (see app/bridge.py).
RUN npm install -g @anthropic-ai/claude-code && claude --version
# OpenCode for project bots on Foundry; its config, plugin hooks and JSON events are pinned together.
RUN npm install -g opencode-ai@1.19.6 && opencode --version
RUN npm install --prefix /opt/tb-opencode --save-exact --no-audit --no-fund @opencode-ai/plugin@1.19.6
# GitHub Copilot CLI for personal bots (app/copilot.py): runs only in a person's own computer, on their own login.
# Pinned: its JSON events and hooks are what app/copilot.py reads.
RUN npm install -g @github/copilot@1.0.117 && copilot --version
# Each chat of a coding bot works in its own git worktree (see the script).
# No COPY --chmod: ACR builds with the classic builder, which needs BuildKit for that
COPY tb-worktree /usr/local/bin/tb-worktree
RUN chmod 755 /usr/local/bin/tb-worktree
# The project's browser and screen (see the script and app/browser.py): Chromium through Playwright in its own
# venv, so bots' own pip installs cannot break it, and Xvfb + x11vnc for the screen people can watch, started
# only on request. The draw.io viewer renders .drawio files offline; same version as the editor
# (docker-compose.yml, drawio). libatomic1: Playwright's own node needs it, also to install the deps.
ARG DRAWIO_VERSION=v32.7.7
ARG DRAWIO_VIEWER_SHA256=96a2186cdecaf94c51d414871029ec0a6a39e8e189c400f06bd99e49eb52bbc9
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright
RUN apt-get update && apt-get install -y --no-install-recommends xvfb x11vnc tmux fonts-dejavu fonts-liberation \
        fonts-noto-color-emoji libatomic1 \
    && python3 -m venv /opt/tb-browser && /opt/tb-browser/bin/pip install --no-cache-dir playwright==1.65.2 \
    && /opt/tb-browser/bin/playwright install --with-deps chromium \
    && curl -fsSL -o /opt/tb-browser/viewer-static.min.js \
        "https://raw.githubusercontent.com/jgraph/drawio/${DRAWIO_VERSION}/src/main/webapp/js/viewer-static.min.js" \
    && echo "${DRAWIO_VIEWER_SHA256}  /opt/tb-browser/viewer-static.min.js" | sha256sum -c - \
    && rm -rf /var/lib/apt/lists/* && command -v Xvfb && command -v x11vnc && command -v tmux
COPY tb-browser /usr/local/bin/tb-browser
RUN chmod 755 /usr/local/bin/tb-browser && tb-browser --help >/dev/null
# SSH for people (VS Code Remote-SSH, docs/decisions/028-vscode-via-ssh.md): sshd runs as user bot on port 2222
# (sandbox/tb-sshd), only when sandboxd sets TB_SSH_LISTEN. No host keys in the image: each project gets its own in
# the read-only volume /etc/tb-ssh, together with the members' public keys.
RUN apt-get update && apt-get install -y --no-install-recommends openssh-server \
    && rm -rf /var/lib/apt/lists/* /etc/ssh/ssh_host_* && command -v sshd && command -v ssh-keygen
COPY sshd_config /etc/tb-sshd/sshd_config
COPY tb-sshd /usr/local/bin/tb-sshd
RUN chmod 644 /etc/tb-sshd/sshd_config && chmod 755 /usr/local/bin/tb-sshd && mkdir -m 755 /etc/tb-ssh
# ~/.vscode-server (tb-p<id>-vscode), ~/.copilot (tb-u<person>-copilot, the Copilot login, besluit 033) and
# ~/.claude-personal (tb-u<person>-claude, the own Claude subscription, besluit 038) are their own volumes; the folders
# exist here so a new volume gets bot as owner (otherwise root, and the login cannot write).
RUN useradd -m -u 1000 bot && mkdir /workspace /home/bot/.vscode-server /home/bot/.copilot /home/bot/.claude-personal \
    && chmod 700 /home/bot/.claude-personal \
    && chown bot:bot /workspace /home/bot/.vscode-server /home/bot/.copilot /home/bot/.claude-personal
USER bot
WORKDIR /workspace
CMD ["sleep", "infinity"]
