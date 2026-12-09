# Overzicht

![Architectuur van TeamBots](../diagrams/architectuur.png)

Diagram bewerken: [architectuur.drawio](../diagrams/architectuur.drawio)

TeamBots is een chat-app waarin mensen en AI-bots per project samenwerken. Alles draait in resourcegroep `rg-teambots` (westeurope) op één VM met docker compose:

| Onderdeel | Rol |
|---|---|
| **caddy** | TLS (Let's Encrypt), gzip; routeert `/` naar de app en `/drawio/` naar de draw.io-editor |
| **app** (FastAPI, Python 3.12) | Web-UI + SSE, projecten/chats/bots/mensen, goedkeuringen, agent-loop voor chat-bots, runner voor coding-bots (Claude Code, OpenCode, Copilot CLI), auto-mention router, LLM-client, SCM-tools, skills, MCP-client, resultaten per chat, kennisbank-sync, PR-watch |
| **bridge** (in de app, poort 8091) | Alleen bereikbaar vanuit het sandbox-netwerk: Foundry-proxy (Claude en OpenAI) en MCP-server voor coding-bots, plus de toestemmingsroutes van OpenCode en de Copilot CLI ([007](../decisions/007-coding-bot-via-bridge.md), [035](../decisions/035-opencode-als-coding-engine.md), [033](../decisions/033-copilot-cli-voor-persoonlijke-bots.md)) |
| **sandboxd** | Enige proces met de Docker-socket; geen netwerk, praat via een Unix-socket met de app. Start projectcomputers en git-workers |
| **projectcomputer** `tb-p<id>` | Eén container per project met `/workspace` (met `knowledge/`); een tmux-sessie per bot per chat. Standaardimage, of gebouwd uit de `devcontainer.json` van een repo ([034](../decisions/034-devcontainer-projectcomputer.md)); SSH voor VS Code ([028](../decisions/028-vscode-via-ssh.md)) |
| **persoonlijke computer** `tb-p<id>-u<persoon>` | Per persoon per project, voor persoonlijke bots op de eigen Copilot CLI; de login staat alleen daar ([033](../decisions/033-copilot-cli-voor-persoonlijke-bots.md)) |
| **git-worker** | Kortlevende container per git-actie; krijgt het token via stdin, voert geen hooks of config van de bots uit |
| **SQLite** | `/datadisk/teambots/data` (SQLModel), dagelijkse VM-backup |
| **drawio** | Zelf gehoste `jgraph/drawio` |

Buiten de VM: **Entra ID** (OIDC-login en gedelegeerd DevOps-token; daarnaast login met Google en GitHub, [spec](../operations/inloggen-google-github.md)), **AI Foundry `tandi-openai`** (OpenAI-, Sol- en Claude-deployments, `gpt-live-1` voor spraak en `router-decision`), **Key Vault** (admins, secrets, GitHub App), **ACR** (app, sandbox en devcontainer-images), **Application Insights** (nog niet uitgerold, [observability](../operations/observability.md)), **Azure DevOps** (ook de repo `teambots-knowledge` met een branch per project, [037](../decisions/037-kennisbank-sync.md)) en **GitHub** (App per persoon, Copilot CLI en GitHub Models op het eigen account).

TeamBots draait ook zonder Azure op een eigen server of lokaal: [self-host](../operations/self-host.md).

## Principes
1. **Namens de aanspreker** — tokens en goedkeuringen horen bij de persoon die de bot aanspreekt ([004](../decisions/004-handelen-namens-de-aanspreker.md)).
2. **Geen platform-geheimen in de projectcomputer** — modellen via de bridge, git via de git-worker ([007](../decisions/007-coding-bot-via-bridge.md)). Geheimen die het team zelf geeft staan wel in `/workspace/.secrets` ([024](../decisions/024-projectgeheimen.md)).
3. **Alles is zichtbaar voor het team** — elke chat is voor alle leden; bots zien niets wat de aanspreker niet ziet ([011](../decisions/011-bots-lezen-en-posten-in-andere-chats.md)).
4. **Persoonlijke bots blijven persoonlijk** — alleen de eigenaar ziet, bedient en betaalt ze, op het eigen GitHub-account ([031](../decisions/031-persoonlijke-bots.md)).
5. **Providers achter interfaces** — `ScmProvider`, `Sandbox`, LLM-protocollen; later `NetworkProvider` ([001](../decisions/001-project-pod.md)).
