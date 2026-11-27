# Coding-bots

- **Engine**: Claude Code (`claude -p … --output-format stream-json`), later ook opencode/Copilot CLI ([006](../decisions/006-chat-en-coding-bots-apart.md)).
- **Bridge** ([007](../decisions/007-coding-bot-via-bridge.md)): Foundry-proxy voor Claude-deployments met de identiteit van de app, en MCP-server voor goedkeuringen, `scm_*` en chat-tools. Een token per beurt; `MCP_TOOL_TIMEOUT` is ruim zodat een late goedkeuring nog telt.
- **Voortgang**: stream-events worden stappen in de chat ("gestart", tool-aanroepen, todo's); de Stop-knop stopt alleen de beurt in die chat.
- **Parallel** ([008](../decisions/008-parallel-per-chat-en-worktrees.md)): verschillende chats tegelijk; per project max "Coding-runs tegelijk" (advies uit het geheugen). Wachtend: "wacht op vrije plek (n/m bezig)". Geheugentekort wordt gemeld.
- **Worktrees**: `tb-worktree <repo> [branch]` → eigen map en branch `bot/<handle>/<beschrijving>` per chat.
- **Goedkeuring**: Claude Code's eigen tools vallen onder "Commando's automatisch goedkeuren"; schrijven naar DevOps/GitHub vraagt altijd de aanspreker.
- Kosten en tokens per beurt gaan als metrics naar Application Insights ([observability](../operations/observability.md)).
