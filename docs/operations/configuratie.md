# Configuratie (omgevingsvariabelen)


| Variable | Meaning |
| --- | --- |
| `TB_PUBLIC_URL` | Public address; the redirect URI is `{TB_PUBLIC_URL}/auth/callback` |
| `TB_TENANT_ID`, `TB_CLIENT_ID` | Entra app registration |
| `TB_KEYVAULT_URL` | Key Vault holding `teambots-admins`, `teambots-secret-key`, `teambots-entra-client-secret` |
| `TB_FOUNDRY_ENDPOINT`, `TB_FOUNDRY_RESOURCE_ID` | AI Foundry for chat and for the list of deployments |
| `TB_ROUTER_MODEL` | Microsoft-Decision deployment in the same Foundry resource for the automatic @mention (deploy default `router-decision`; empty: off). Per project an owner switches it on |
| `TB_ROUTER_THRESHOLD_HUMAN`, `TB_ROUTER_THRESHOLD_BOT`, `TB_ROUTER_MARGIN`, `TB_ROUTER_TIMEOUT` | When a guess becomes a mention: 0.75 for a person, 0.85 for a bot, at least 0.2 ahead of number two, within 3 s. Calibrate with `python -m app.eval_router` |
| `TB_SANDBOX` | `docker` (production, via sandboxd) or `local` (development) |
| `TB_IDLE_MINUTES` | Stop a project computer after this long without use (default 120) |
| `TB_APPROVALS` | `1`: bots ask for approval before commands, file writes, DevOps writes and pushes (rules in `app/tools.py`). Default off: every action is allowed |
| `TB_DEVOPS_ORG` | Default DevOps organisation (`ictnv`) |
| `TB_DEV_LOGIN` | `1` enables the development login. Never on a server |
| `TB_BRIDGE`, `TB_BRIDGE_PORT` | `1` starts the bridge for coding agents (default port 8091) |
| `TB_BRIDGE_URL` | How a project container reaches the bridge (default `http://172.30.0.1:8091`) |
| `TB_SANDBOXD_URL`, `TB_SANDBOXD_TOKEN`, `TB_SANDBOXD_CA` | sandboxd on another host (`https://<private ip>:8443`, see `docker-compose.sandbox-host.yml`). Wins over `TB_SANDBOXD_SOCKET`; token required, same value as on the sandbox host |
| `TB_BRIDGE_BIND` | Compose: address the bridge port is published on (default `172.30.0.1`; with a separate sandbox host the web VM's private IP) |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | Sends traces, metrics and logs to Application Insights (set by `deploy.sh`); unset: stdout only |
| `TB_LOG_LEVEL` | Level of the `app.*` loggers (default `INFO`) |
| `TB_VERSION` | Shown as `service.version` in telemetry (the image tag, set by `deploy.sh`) |
| `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG` | Trace sampling, e.g. `microsoft.fixed_percentage` and `0.25` |


Secrets in Key Vault: `teambots-admins`, `teambots-secret-key`, `teambots-entra-client-secret`, en optioneel de drie `teambots-github-*` ([github-app.md](github-app.md)). Nieuwe secrets worden binnen 5 minuten opgepakt.
