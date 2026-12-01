# The TeamBots app and sandboxd (same image, different command; see docker-compose.yml).
# docker-cli is used by sandboxd only, the one container with the Docker socket.
# BASE: scripts/deploy.sh passes a copy in our own ACR (base/python), because ACR builds pull Docker Hub
# anonymously from shared IPs and run into its rate limit.
ARG BASE=python:3.12-slim
FROM $BASE
RUN apt-get update && apt-get install -y --no-install-recommends docker-cli ca-certificates sqlite3 \
    && rm -rf /var/lib/apt/lists/* && command -v docker
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# noVNC (only core/ and vendor/, ES modules) for watching a project's screen in the app (app/api/screen.py).
ARG NOVNC_VERSION=1.6.0
ARG NOVNC_SHA256=5066103959ef4e9b10f37e5a148627360dd8414e4cf8a7db92bdbd022e728aaa
COPY scripts/fetch-novnc.py /tmp/fetch-novnc.py
RUN python /tmp/fetch-novnc.py /opt/novnc && rm /tmp/fetch-novnc.py
# xterm.js (+ fit addon) for the terminal in the app (app/api/terminal.py).
ARG XTERM_VERSION=6.0.0
ARG XTERM_SHA256=908e66e04af6c8dc6b00dd3b54de088e2e81e5ed866284fd6c2fb3c2d1c7a3f6
ARG XTERM_FIT_VERSION=0.11.0
ARG XTERM_FIT_SHA256=26003b4517a132b64e4ff228fd88a5fda3fff5e606c76093f6dcff772e9ecec0
COPY scripts/fetch-xterm.py /tmp/fetch-xterm.py
RUN python /tmp/fetch-xterm.py /opt/xterm && rm /tmp/fetch-xterm.py
COPY app ./app
# The TeamBots layer of a project computer built from a repo's devcontainer.json (app/devcontainer.py) uses these
COPY sandbox/Dockerfile sandbox/tb-worktree sandbox/tb-browser sandbox/tb-sshd sandbox/sshd_config ./sandbox/
ENV TB_DATA_DIR=/data TB_SANDBOX=docker PYTHONUNBUFFERED=1
EXPOSE 8080
# Open event streams never end by themselves: stop waiting for them after a few seconds so the app's shutdown
# (which leaves running turns for the next process) runs well within compose's stop_grace_period.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers", "--forwarded-allow-ips", "*", "--timeout-graceful-shutdown", "5"]
