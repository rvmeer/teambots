# Configuratie (omgevingsvariabelen)


| Variable | Meaning |
| --- | --- |
| `TB_PUBLIC_URL` | Public address; the redirect URI is `{TB_PUBLIC_URL}/auth/callback` |
| `TB_TENANT_ID`, `TB_CLIENT_ID` | Entra app registration |
| `TB_KEYVAULT_URL` | Key Vault holding `teambots-admins`, `teambots-secret-key`, `teambots-entra-client-secret`, `teambots-mcp-key-pepper`, optionally `teambots-voice-key` and `teambots-github-*` |
| `TB_FOUNDRY_ENDPOINT`, `TB_FOUNDRY_RESOURCE_ID` | AI Foundry for chat and for the list of deployments |
| `TB_VOICE_ENDPOINT`, `TB_VOICE_MODEL` | Spraak (beta, [spraak.md](../specs/spraak.md)): Azure OpenAI-endpoint met een GPT-Live-deployment (standaard de Foundry-resource en `gpt-live-1`). Key in Key Vault-secret `teambots-voice-key`, anders managed identity. Een admin zet het per project aan |
| `TB_ROUTER_MODEL` | Microsoft-Decision deployment in the same Foundry resource for the automatic @mention (deploy default `router-decision`; empty: off). Per project an owner switches it on |
| `TB_ROUTER_THRESHOLD_HUMAN`, `TB_ROUTER_THRESHOLD_BOT`, `TB_ROUTER_MARGIN`, `TB_ROUTER_TIMEOUT` | When a guess becomes a mention: 0.75 for a person, 0.85 for a bot, at least 0.2 ahead of number two, within 3 s. Calibrate with `python -m app.eval_router` |
| `TB_SANDBOX` | `docker` (production, via sandboxd) or `local` (development) |
| `TB_IDLE_MINUTES` | Stop a project computer after this long without use (default 120) |
| `TB_APPROVALS` | `1`: bots ask for approval before commands, file writes, DevOps writes and pushes (rules in `app/tools.py`). Off by default (every action allowed), also on the VM via `deploy.sh` (since 30-11-2026); pass `TB_APPROVALS=1` to `deploy.sh` to turn them on |
| `TB_KNOWLEDGE_REPO` | Back-up of every project's `/workspace/knowledge`: `<org>/<project>/<repo>` in Azure DevOps, one branch `project/<id>-<slug>` per project (`app/knowledge.py`, besluit 037). Empty (default): no sync. `deploy.sh` sets `ictnv/Center of Innovation/teambots-knowledge` |
| `TB_DEVOPS_ORG` | Default DevOps organisation (`ictnv`) |
| `TB_DEV_LOGIN` | `1` enables the development login. Never on a server |
| `TB_BRIDGE`, `TB_BRIDGE_PORT` | `1` starts the bridge for coding agents (default port 8091) |
| `TB_BRIDGE_URL` | How a project container reaches the bridge (default `http://172.30.0.1:8091`) |
| `TB_SANDBOXD_URL`, `TB_SANDBOXD_TOKEN`, `TB_SANDBOXD_CA` | sandboxd on another host (`https://<private ip>:8443`, see `docker-compose.sandbox-host.yml`). Wins over `TB_SANDBOXD_SOCKET`; token required, same value as on the sandbox host |
| `TB_BRIDGE_PRIVATE_IP` | Compose: the web VM's private IP (VNet or WireGuard) where sandbox hosts elsewhere reach the bridge; unset: loopback only |
| secret `teambots-compute-targets` | JSON with the extra sandbox hosts (Azure, Hetzner, other) a TeamBots admin can choose per project; see `app/sandbox/targets.py` and `docs/plans/compute-targets.md` |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | Sends traces, metrics and logs to Application Insights (set by `deploy.sh`); unset: stdout only |
| `TB_LOG_LEVEL` | Level of the `app.*` loggers (default `INFO`) |
| `TB_VERSION` | Shown as `service.version` in telemetry (the image tag, set by `deploy.sh`) |
| `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG` | Trace sampling, e.g. `microsoft.fixed_percentage` and `0.25` |
| `TB_TIMEZONE` | Time zone for bots and the UI (default `Europe/Amsterdam`, set by `deploy.sh`) |
| `TB_ENABLE_DOCS` | `1`: Swagger UI at `/api/v1/docs` (default off) |
| `TB_MAX_UPLOAD_MB`, `TB_MAX_STEPS` | Upload limit (25 MB) and steps per chat-bot turn (40) |
| `TB_DATA_DIR`, `TB_DB_URL` | Where the app keeps its data and database |
| `TB_SANDBOXD_SOCKET` | Socket of sandboxd |
| `TB_SANDBOX_IMAGE`, `TB_SANDBOX_NETWORK`, `TB_SANDBOX_RUNTIME` | Image, Docker network and runtime of the project computers (in sandboxd) |
| `TB_DEVCONTAINER_PREFIX` | `<acr>/tb-devcontainer/`: the only repository sandboxd runs devcontainer images from, and only `p<project>:` of the project itself; empty = off. In sandboxd. See decision 034 |
| `TB_ACR_ID`, `TB_ACR_SERVER`, `TB_DEVCONTAINER_FEATURE_REGISTRIES` | The app: ACR (resource id, login server) for building project computers from devcontainer.json with ACR Tasks, and the registries features may come from. See decision 034 |
| `TB_SSH_LISTEN` | Address sshd in each project computer listens on (port 2222), for VS Code Remote-SSH; empty (default) = no sshd. In sandboxd. See decision 028 |
| `TB_SCM_URL_PREFIXES` | Git URLs the git-worker may reach (in sandboxd) |
| `TB_GITHUB_MODELS` | `1`: chat-bots can use GitHub Models (`github:<publisher>/<model>`) on the GitHub token of the person who addresses them ([030](../decisions/030-github-models-op-eigen-account.md)); default off in the app, but `deploy.sh` sets `1` (Ralf, 30-11). The paying organisation is a project setting |
| `TB_GITHUB_MODELS_URL` | Other GitHub Models endpoint than `https://models.github.ai/` (tests) |
| `TB_GITHUB_HOSTS` | Extra GitHub hosts (GHE with data residency) as JSON, e.g. `{"ictgroup.ghe.com": {}}`; `api_url` and `models_url` default to `https://api.<host>/` and `https://models.<host>/`. People link such a host by pasting their own token (no GitHub App); its models are `github:<host>/<publisher>/<model>`; `deploy.sh` sets `{"ictgroup.ghe.com": {}}` |
| `TB_COPILOT_CLI` | `1`: personal bots can use the owner's GitHub Copilot CLI (`copilot:<model>`), in the owner's own computer, with a device login per host ([033](../decisions/033-copilot-cli-voor-persoonlijke-bots.md)); default off in the app, but `deploy.sh` and self-host compose enable it. Self-host: set `0` in `.env` to disable. `TB_COPILOT_HOME` moves the login folder (tests) |
| `TB_CLAUDE_PERSONAL` | `1`: personal bots can use Claude Code on the owner's own Claude subscription (`claude:opus`, `claude:sonnet`, `claude:haiku`), in the owner's own computer, with a browser login or pasted `claude setup-token` and no AI Foundry ([038](../decisions/038-claude-op-eigen-abonnement-voor-persoonlijke-bots.md)); default off in the app, `deploy.sh` sets `1`. `TB_CLAUDE_PERSONAL_HOME` moves the login folder (tests) |
| `TB_LLM_BASE_URL`, `TB_LLM_API_KEY`, `TB_MODELS` | OpenAI-compatible endpoint instead of Foundry (development, mock LLM) |
| `TB_MCP_ALLOWED_ORIGINS` | Browser origins allowed on `/mcp` besides the app's own |
| `TB_MCP_RATE_PER_MINUTE`, `TB_MCP_AUTH_FAILURES_PER_MINUTE`, `TB_MCP_WRITES_PER_MINUTE` | MCP limits: calls per key/grant (60), calls without a valid key per IP (10), `chat_post` per key/grant (10) |
| `TB_OAUTH_REDIRECT_ALLOWLIST` | Hosts OAuth clients may redirect to (default `grok.com,x.ai,localhost`) |
| `TB_SCHEDULE_MIN_MINUTES`, `TB_SCHEDULE_MAX_PER_PROJECT` | Planned tasks: minimum minutes between two runs (15) and active tasks per project (20) |
| `TB_VOICE_VOICE` | Voice of GPT-Live for Spraak (default `marin`) |
| `TB_NOVNC_DIR` | Directory of the noVNC viewer served at `/novnc/` (default `/opt/novnc`) |
| `TB_LOGIN_ALLOW` | Wie zonder uitnodiging mag inloggen met Google of GitHub: e-mailadressen, `@domein` of `*` (kommagescheiden). Admins, bekende accounts en uitnodigingslinks mogen altijd ([inloggen-google-github.md](inloggen-google-github.md)) |
| `TB_GOOGLE_ALLOWED_HD` | Alleen Google Workspace-accounts van deze domeinen (kommagescheiden); leeg: ook gmail.com |
| `TB_GOOGLE_CLIENT_ID`, `TB_GITHUB_LOGIN_CLIENT_ID` | Overschrijven de Key Vault-secrets `teambots-google-client-id` / `teambots-github-login-client-id` |
| `TB_GITHUB_CLIENT_ID`, `TB_GITHUB_APP_SLUG` | Override the Key Vault secrets `teambots-github-client-id` / `-app-slug` |
| `TB_DEVOPS_BASE_URL`, `TB_GITHUB_API_URL`, `TB_GITHUB_BASE_URL`, `TB_GITHUB_OAUTH_URL` | Replace the DevOps/GitHub URLs (tests) |
| `TB_SECRET_<NAAM>` | Overrides Key Vault secret `<naam>` (e.g. `TB_SECRET_TEAMBOTS_SECRET_KEY`); for development |


Secrets in Key Vault: `teambots-admins`, `teambots-secret-key`, `teambots-entra-client-secret`, `teambots-mcp-key-pepper` (maakt `deploy.sh` aan), optioneel `teambots-voice-key` (spraak), de drie `teambots-github-*` ([github-app.md](github-app.md)) en voor inloggen met Google/GitHub `teambots-google-client-id`/`-secret` en `teambots-github-login-client-id`/`-secret` ([inloggen-google-github.md](inloggen-google-github.md)). Wijzigingen in `teambots-admins` worden binnen 5 minuten opgepakt, net als het *toevoegen* van de GitHub-secrets; een gewijzigde client-id of slug pas na een herstart. `teambots-github-client-secret` en `teambots-voice-key` worden bij elk gebruik gelezen; de rest pas na een herstart van de app.

In de projectcomputer zet de app zelf `TB_CHAT_ID`, `TB_BOT_HANDLE` en `TB_WORKSPACE`; `tb-browser` gebruikt `TB_BROWSER_RUN`, `TB_BROWSER_PROFILE` en `TB_DRAWIO_VIEWER`. Variabelen alleen voor `deploy.sh` (`TB_APP_ONLY`, `TB_FORCE_INFRA`, `TB_FIRST_ADMINS`, `TB_SUBSCRIPTION`, `TB_RG`, `TB_LOCATION`, …) staan in [uitrollen.md](uitrollen.md).
