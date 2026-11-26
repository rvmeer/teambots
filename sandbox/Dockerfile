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
# Each chat of a coding bot works in its own git worktree (see the script).
# No COPY --chmod: ACR builds with the classic builder, which needs BuildKit for that
COPY tb-worktree /usr/local/bin/tb-worktree
RUN chmod 755 /usr/local/bin/tb-worktree
RUN useradd -m -u 1000 bot && mkdir /workspace && chown bot:bot /workspace
USER bot
WORKDIR /workspace
CMD ["sleep", "infinity"]
