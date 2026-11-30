# Endpoints

Alle HTTP-endpoints van TeamBots in één plaat: Caddy voor de app, de groepen routes in de app met hun bronbestand, de bridge (alleen voor projectcomputers) en de interne API van sandboxd.

![Alle HTTP-endpoints](../diagrams/endpoints.png)

[endpoints.drawio](../diagrams/endpoints.drawio) · generator: [src/gen_endpoints.py](../diagrams/src/gen_endpoints.py) · stand `main @ 6351c6c` (30-11)

| Deel | Wie mag erbij | Details |
|---|---|---|
| `caddy :80/:443` | internet | TLS, gzip; `/drawio/*` naar de drawio-container, de rest naar de app; 502/503/504 geeft de deploy-melding ([018](../decisions/018-deploy-overlay.md)) |
| `app :8080` `/api/*` | ingelogde leden (sessie), ook de websockets voor scherm en spraak; ook Kennis, skills, MCP-servers, SSH-sleutels, Copilot-login en chatresultaten | per feature in [specs/](../specs/README.md) |
| `app :8080` `/api/v1/*` | sessie, alleen GET | [specs/api-v1.md](../specs/api-v1.md) |
| `app :8080` `/mcp`, `/oauth/*` | persoonlijke API-key (`tbk_…`) of OAuth-token (`tbo_…`) | [specs/mcp.md](../specs/mcp.md) |
| `bridge :8091` | alleen netwerk `tb-sandbox`, token per beurt; ook `/openai/v1/*` (OpenCode) en `/copilot/permission`, `/opencode/permission` | [besluit 007](../decisions/007-coding-bot-via-bridge.md) |
| sandboxd (Unix-socket) | alleen de app | [sandbox-en-netwerk.md](sandbox-en-netwerk.md) |

Let op: twee verschillende `/mcp`'s. Die van de **app** is voor assistenten van buiten (Grok e.d.); die van de **bridge** is voor coding-bots in de projectcomputer (goedkeuren, browser en scherm, `drawio_render`, chat-tools, `request_secret`, `schedule_*`, `scm_*` en werkitem-tools).

Het diagram is een momentopname. Komen er routes bij, werk dan `src/gen_endpoints.py` bij en draai het opnieuw (`/tmp/tb-venv/bin/python docs/diagrams/src/gen_endpoints.py`, Pillow nodig).
