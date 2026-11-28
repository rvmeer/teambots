# Componenten (`app/`)

| Module | Verantwoordelijkheid |
|---|---|
| `main.py` | FastAPI-app, routers, startup (migraties, geheugen naar sandboxd, beurten hervatten, idle-stop, bridge) |
| `config.py`, `secrets.py`, `admins.py` | Omgevingsvariabelen, Key Vault-secrets en versleuteling, admin-lijst (5 min cache) |
| `auth.py` | Entra-login (OIDC), sessies, gedelegeerd DevOps-token per persoon |
| `github_auth.py` | "Koppel GitHub": OAuth via de GitHub App, versleutelde tokens per persoon, refresh |
| `access.py` | Lidmaatschap, eigenaarsregels (`set_owner`, `remove_member`), toegang tot chats |
| `db.py` | SQLModel-tabellen (Project, Membership, Chat, Message, Bot, Turn, Approval, Question, Mention, …) en tijdhelpers |
| `people.py` | Handles, rollen per project, team-sectie voor bots, vervolg op vragen |
| `agent.py` | Beurten: wachtrij en locks per bot per chat, tool-loop van chat-bots, goedkeuringen, vragen (72 uur), bot-ketens |
| `coding.py` | Runner voor coding-bots: Claude Code met stream-json, sessies, voortgang, max runs per project |
| `bridge.py` | Foundry-proxy en MCP-server (goedkeuring, SCM-, chat-tools) met token per beurt |
| `llm.py` | Eén client voor chat completions (OpenAI), Responses API (Sol) en Anthropic Messages (Claude); lijst van deployments |
| `tools.py` | Tools van chat-bots en `needs_approval` (niveaus never/default/always), `summary` |
| `chat_tools.py` | `list_chats`, `read_chat`, `post_chat` |
| `scm/` | `base.py` (`ScmProvider`), `azure_devops.py`, `github.py`, `tools.py` (`scm_*`-tools, git-worker) |
| `router.py`, `decision.py`, `eval_router.py` | Automatische @mention met Microsoft-Decision-1.1 en de ijking |
| `sandbox/` | `base.py` (interface), `docker.py` (via sandboxd), `local.py` (ontwikkeling, tmux) |
| `sandboxd.py` | Daemon met de Docker-socket: containers, exec, git-workers, geheugen/CPU |
| `idle.py` | Stopt projectcomputers na `TB_IDLE_MINUTES` |
| `schedules.py` | Geplande opdrachten: cron-regels, de planner (elke 30 s, claimen, overslaan, pauzeren) en de tools `schedule_*` via `chat_tools.py` |
| `telemetry.py` | OpenTelemetry naar Application Insights |
| `events.py` | SSE-events naar de browser |
| `api/` | REST: `projects`, `chats`, `bots`, `files`, `docs` (Documenten), `tree`, `scm`, `admin`, `models`, `events`, `schedules` (Gepland), `v1` (read-only API), `discovery` (OpenAPI, `llms.txt`) |
| `mcp/` | MCP-server voor externe assistenten (`server.py`, `tools.py`), API-keys (`keys.py`), OAuth (`oauth.py`), `redact.py` |
| `static/` | Single-page UI (`app.js`, `docs.js`), PWA (`manifest.webmanifest`, `sw.js`) |

Buiten `app/`: `sandbox/` (image van de projectcomputer, `tb-worktree`), `deploy/` (Caddyfile, `sandbox-net.sh`), `infra/` (Bicep), `scripts/` (deploy, cloud-init), `tests/` (pytest, `mock_llm`, `mock_devops`).
