# Besluit 007: coding-bots draaien Claude Code achter de bridge van de app

- **Status:** genomen (Ralf, 23-11-2026, chat #3)
- **Code:** `app/coding.py`, `app/bridge.py`, `sandbox/Dockerfile`, `deploy/sandbox-net.sh`
- **Plan:** [../superpowers/plans/2026-11-23-coding-bot-claude-code.md](../superpowers/plans/2026-11-23-coding-bot-claude-code.md)

## Context
Claude Code kan met env-variabelen met AI Foundry praten, maar een Foundry-key in de projectcomputer zou voor elk projectlid leesbaar zijn en toegang geven tot heel `tandi-openai`. De projectcontainers kunnen de managed identity niet bereiken (geblokkeerd in `sandbox-net.sh`).

## Besluit
- De app draait een **bridge** (`TB_BRIDGE`, poort 8091) met:
  - een **proxy** voor Claude-deployments die het token van de app-identiteit erop zet;
  - een **MCP-server** voor goedkeuringen (dezelfde kaart in de chat), SCM- en werkitem-tools, chat-tools (ook `request_secret` en `schedule_*`) en de browser- en schermtools.
- De projectcomputer krijgt alleen een **token per beurt**; `sandbox-net.sh` laat alleen de bridge-poort door.
- Claude Code draait met `-p ... --output-format stream-json`; sessie per bot + chat; stream-events worden voortgang in de chat.

## Gevolgen
- Geen geheimen in `/workspace`. Gebruik per bot/project is meetbaar in de bridge.
- Het token wordt pas ingetrokken als het proces echt gestopt is.
