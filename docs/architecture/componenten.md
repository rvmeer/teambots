# Componenten (`app/`)

| Module | Verantwoordelijkheid |
|---|---|
| `main.py` | FastAPI-app, routers, startup (migraties, geheugen naar sandboxd, beurten hervatten, idle-stop en verversen naar een nieuw image, werkitem-sync, planner, bridge) |
| `config.py`, `secrets.py`, `admins.py` | Omgevingsvariabelen, Key Vault-secrets en versleuteling, admin-lijst (5 min cache) |
| `auth.py` | Entra-login (OIDC), sessies, gedelegeerd DevOps-token per persoon |
| `github_auth.py` | "Koppel GitHub": OAuth via de GitHub App, versleutelde tokens per persoon, refresh |
| `access.py` | Lidmaatschap, eigenaarsregels (`set_owner`, `remove_member`), toegang tot chats |
| `db.py` | SQLModel-tabellen (Project, Membership, Chat, Message, Bot, Turn, Approval, Question, Mention, …) en tijdhelpers |
| `people.py` | Handles, rollen per project, team-sectie voor bots, vervolg op vragen |
| `agent.py` | Beurten: wachtrij en locks per bot per chat, tool-loop van chat-bots, goedkeuringen, vragen (72 uur), bot-ketens |
| `coding.py` | Runner voor coding-bots: Claude Code en OpenCode met JSON-events, sessies, voortgang, max runs per project; Copilot in de persoonlijke computer |
| `opencode.py` | OpenCode-config en startcommando, permissieplugin naar de bridge en normalisatie van JSON-events naar de gedeelde runner |
| `bridge.py` | Foundry-proxy en MCP-server (goedkeuring, browser/scherm, chat-tools, `request_secret`, `schedule_*`, SCM- en werkitem-tools) met token per beurt |
| `llm.py` | Eén client voor chat completions (OpenAI), Responses API (Sol) en Anthropic Messages (Claude); lijst van deployments |
| `tools.py` | Tools van chat-bots en `needs_approval` (niveaus never/default/always), `summary` |
| `chat_tools.py` | `list_chats`, `read_chat`, `post_chat`, `request_secret`, `schedule_create/list/delete` |
| `browser.py` | Browser en scherm van de projectcomputer (`browser_*`, `drawio_render`, `screen`), via `tb-browser` |
| `project_secrets.py` | Projectgeheimen: versleuteld opgeslagen, als `/workspace/.secrets/<naam>.env` in de projectcomputer, gemaskeerd in botuitvoer ([024](../decisions/024-projectgeheimen.md)) |
| `voice.py` | Spraak (beta) via GPT-Live ([spraak](../specs/spraak.md)) |
| `usage.py` | Modelgebruik en geschatte kosten per project, bot en beurt |
| `workitems.py`, `workitem_report.py` | Chats gekoppeld aan werkitems/issues, status volgt de PR's (sync elke 10 min), wekelijkse controle ([026](../decisions/026-chats-en-werkitems.md)) |
| `scm/` | `base.py` (`ScmProvider`), `azure_devops.py`, `github.py`, `tools.py` (`scm_*`-tools, git-worker) |
| `router.py`, `decision.py`, `eval_router.py` | Automatische @mention met Microsoft-Decision-1.1 en de ijking |
| `sandbox/` | `base.py` (interface), `docker.py` (via sandboxd), `local.py` (ontwikkeling, tmux) |
| `sandboxd.py` | Daemon met de Docker-socket: containers, exec, git-workers, geheugen/CPU, image-controle (`/outdated`), VNC-doorgifte voor het scherm |
| `idle.py` | Stopt projectcomputers na `TB_IDLE_MINUTES`, en computers op een oud image zodra geen bot bezig is |
| `schedules.py` | Geplande opdrachten: cron-regels, de planner (elke 30 s, claimen, overslaan, pauzeren) en de tools `schedule_*` via `chat_tools.py` |
| `telemetry.py` | OpenTelemetry naar Application Insights |
| `events.py` | SSE-events naar de browser |
| `api/` | REST: `projects`, `chats`, `bots`, `files`, `docs` (Documenten), `tree`, `scm`, `admin`, `models`, `events`, `schedules` (Gepland), `project_secrets` (Geheimen), `overview` (Projectoverzicht), `screen` (scherm/computer, websocket), `voice` (spraak-websocket), `v1` (read-only API), `discovery` (OpenAPI, `llms.txt`) |
| `mcp/` | MCP-server voor externe assistenten (`server.py`, `tools.py`), API-keys (`keys.py`), OAuth (`oauth.py`), `redact.py` |
| `static/` | Single-page UI (`app.js`, `docs.js`), PWA (`manifest.webmanifest`, `sw.js`) |

Buiten `app/`: `sandbox/` (image van de projectcomputer, `tb-worktree`, `tb-browser`), `deploy/` (Caddyfile, `sandbox-net.sh`), `infra/` (Bicep), `scripts/` (deploy, cloud-init, `fetch-novnc.py`), `tests/` (pytest, `mock_llm`, `mock_devops`).
