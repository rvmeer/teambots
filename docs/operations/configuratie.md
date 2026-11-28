# Configuratie (omgevingsvariabelen)


| Variable | Meaning |
| --- | --- |
| `TB_PUBLIC_URL` | Public address; the redirect URI is `{TB_PUBLIC_URL}/auth/callback` |
| `TB_TENANT_ID`, `TB_CLIENT_ID` | Entra app registration |
| `TB_KEYVAULT_URL` | Key Vault holding `teambots-admins`, `teambots-secret-key`, `teambots-entra-client-secret`, `teambots-mcp-key-pepper` |
| `TB_FOUNDRY_ENDPOINT`, `TB_FOUNDRY_RESOURCE_ID` | AI Foundry for chat and for the list of deployments |
| `TB_VOICE_ENDPOINT`, `TB_VOICE_MODEL` | Spraak (beta, [spraak.md](../specs/spraak.md)): Azure OpenAI-endpoint met een GPT-Live-deployment (standaard de Foundry-resource en `gpt-live-1`). Key in Key Vault-secret `teambots-voice-key`, anders managed identity. Een admin zet het per project aan |
| `TB_ROUTER_MODEL` | Microsoft-Decision deployment in the same Foundry resource for the automatic @mention (deploy default `router-decision`; empty: off). Per project an owner switches it on |
| `TB_ROUTER_THRESHOLD_HUMAN`, `TB_ROUTER_THRESHOLD_BOT`, `TB_ROUTER_MARGIN`, `TB_ROUTER_TIMEOUT` | When a guess becomes a mention: 0.75 for a person, 0.85 for a bot, at least 0.2 ahead of number two, within 3 s. Calibrate with `python -m app.eval_router` |
| `TB_SANDBOX` | `docker` (production, via sandboxd) or `local` (development) |
| `TB_IDLE_MINUTES` | Stop a project computer after this long without use (default 120) |
| `TB_APPROVALS` | `1`: bots ask for approval before commands, file writes, DevOps writes and pushes (rules in `app/tools.py`). Off by default in the app (every action allowed), but `deploy.sh` sets `1`, so on the VM approvals are on unless you pass `TB_APPROVALS=` |
| `TB_DEVOPS_ORG` | Default DevOps organisation (`ictnv`) |
| `TB_DEV_LOGIN` | `1` enables the development login. Never on a server |
| `TB_BRIDGE`, `TB_BRIDGE_PORT` | `1` starts the bridge for coding agents (default port 8091) |
| `TB_BRIDGE_URL` | How a project container reaches the bridge (default `http://172.30.0.1:8091`) |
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
| `TB_SCM_URL_PREFIXES` | Git URLs the git-worker may reach (in sandboxd) |
| `TB_GITHUB_MODELS` | `1`: chat-bots can use GitHub Models (`github:<publisher>/<model>`) on the GitHub token of the person who addresses them ([025](../decisions/025-github-models-op-eigen-account.md)); default off. The paying organisation is a project setting |
| `TB_GITHUB_MODELS_URL` | Other GitHub Models endpoint than `https://models.github.ai/` (tests) |
| `TB_GITHUB_HOSTS` | Extra GitHub hosts (GHE with data residency) as JSON, e.g. `{"ictgroup.ghe.com": {}}`; `api_url` and `models_url` default to `https://api.<host>/` and `https://models.<host>/`. People link such a host by pasting their own token (no GitHub App); its models are `github:<host>/<publisher>/<model>` |
| `TB_LLM_BASE_URL`, `TB_LLM_API_KEY`, `TB_MODELS` | OpenAI-compatible endpoint instead of Foundry (development, mock LLM) |
| `TB_MCP_ALLOWED_ORIGINS` | Browser origins allowed on `/mcp` besides the app's own |
| `TB_MCP_RATE_PER_MINUTE`, `TB_MCP_AUTH_FAILURES_PER_MINUTE`, `TB_MCP_WRITES_PER_MINUTE` | MCP limits: calls per key/grant (60), calls without a valid key per IP (10), `chat_post` per key/grant (10) |
| `TB_OAUTH_REDIRECT_ALLOWLIST` | Hosts OAuth clients may redirect to (default `grok.com,x.ai,localhost`) |
| `TB_SECRET_<NAAM>` | Overrides Key Vault secret `<naam>` (e.g. `TB_SECRET_TEAMBOTS_SECRET_KEY`); for development |


Secrets in Key Vault: `teambots-admins`, `teambots-secret-key`, `teambots-entra-client-secret`, `teambots-mcp-key-pepper` (maakt `deploy.sh` aan) en optioneel de drie `teambots-github-*` ([github-app.md](github-app.md)). Wijzigingen in `teambots-admins` en de GitHub-secrets worden binnen 5 minuten opgepakt; de andere pas na een herstart van de app.
