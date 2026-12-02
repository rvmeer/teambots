# Besluiten (ADR's)

Elk besluit is een los bestand: context, besluit, gevolgen, en waar het in de code zit. Een nieuw besluit krijgt het volgende nummer; een vervangen besluit blijft staan met een verwijzing.

| Nr | Besluit | Datum | Chat |
|---|---|---|---|
| [001](001-project-pod.md) | Project-pod zonder nesting (netwerk, harness, agent) | 26-11 | #19 Tailscale |
| [002](002-scm-provider-bij-project.md) | Repo-provider hoort bij het project, niet bij de bot | 24-11 | #1 algemeen |
| [003](003-github-app-tokens-per-persoon.md) | GitHub via een GitHub App, tokens per persoon | 24-11 | #1, #22 |
| [004](004-handelen-namens-de-aanspreker.md) | Een bot handelt namens wie hem aanspreekt | 20–26-11 | ontwerp, #1 |
| [005](005-goedkeuringsniveaus.md) | Drie niveaus van goedkeuring | 23-11 | #6 concurrency |
| [006](006-chat-en-coding-bots-apart.md) | Chat- en coding-bots blijven apart | 26-11 | #1 algemeen |
| [007](007-coding-bot-via-bridge.md) | Coding-bots achter de bridge (proxy + MCP) | 23-11 | #3 claude code |
| [008](008-parallel-per-chat-en-worktrees.md) | Parallel per chat, worktree per chat | 23-11 | #6 concurrency |
| [009](009-automatische-mention.md) | Automatische @mention met beslismodel (beta) | 25-11 | #27 |
| [010](010-meerdere-eigenaars.md) | Meerdere, gelijke eigenaars | 24-11 | #24 |
| [011](011-bots-lezen-en-posten-in-andere-chats.md) | Bots lezen/posten in andere chats en sturen elkaar aan | 26-11 | #1 algemeen |
| [012](012-read-only-api-v1.md) | Read-only API voor assistenten | 25-11 | #30 api-voorstel |
| [013](013-infra-wijziging-stopt-pipeline.md) | Infra-wijziging stopt de automatische uitrol | — | README |
| [014](014-beschrijvende-branchnamen.md) | Coding-bots kiezen een beschrijvende branchnaam | 26-11 | #39 branch names |
| [015](015-observability-otel-app-insights.md) | Observability: OTel naar Application Insights, zonder chatinhoud | 24-11 | #17 logging |
| [016](016-archiveren-en-verwijderen.md) | Iedereen archiveert, alleen toevoeger/eigenaar verwijdert | 23-11 | #5 |
| [017](017-pwa-zonder-offline-cache.md) | Installeerbaar als PWA, zonder offline-cache en push | 26-11 | #41 PWA |
| [018](018-deploy-overlay.md) | Overlay tijdens een deploy i.p.v. fouten | 24-11 | #9 notificaties |
| [019](019-compute-loskoppelen.md) | *Voorstel:* website en projectcomputers loskoppelen | 26-11 | #37 Vps |
| [020](020-automatische-modelselector.md) | *Geparkeerd:* automatische modelselector | 26-11 | #40 Model router |
| [021](021-beurten-overleven-een-herstart.md) | Beurten overleven een herstart van de app | 27-11 | #1 algemeen |
| [022](022-mcp-server-met-api-keys.md) | MCP-server voor assistenten met persoonlijke API-keys | 27-11 | #33 mcp + oauth |
| [023](023-alleen-at-als-de-bot-iets-moet-doen.md) | `@handle` alleen als de bot iets moet doen | 27-11 | #45 documentatie |
| [024](024-projectgeheimen.md) | Geheimen voor bots via Instellingen, niet via de chat | 27-11 | secrets |
| [025](025-geplande-opdrachten.md) | Geplande opdrachten (cron en eenmalig) als gewone berichten | 27/28-11 | #50 cron support |
| [026](026-chats-en-werkitems.md) | Chats gekoppeld aan werkitems, status volgt de PR's | 28-11 | #62 |
| [027](027-mcp-client.md) | Bots gebruiken externe MCP-servers (MCP-client) | 29-11 | MCP-servers voor bots |
| [028](028-vscode-via-ssh.md) | VS Code op de projectcomputer via SSH (route B, deel 1 gebouwd) | 29-11 | VS Code / remote |
| [029](029-herleidbaarheid.md) | Herleidbaarheid: prompts en toolcalls per beurt, 7 dagen bewaard | 28/30-11 | herleidbaarheid |
| [030](030-github-models-op-eigen-account.md) | *Achter vlag:* GitHub-modellen op het eigen GitHub-account van de aanspreker | 28-11 | Copilot-modellen |
| [031](031-persoonlijke-bots.md) | *Achter vlag:* persoonlijke bots, alleen voor de eigenaar en op diens GitHub-account | 30-11 | Copilot-modellen |
| [032](032-bots-wachten-niet-op-builds.md) | Bots wachten niet op builds; TeamBots wekt ze bij merge of mislukte build | 30-11 | wachten op builds |
| [033](033-copilot-cli-voor-persoonlijke-bots.md) | *Achter vlag:* persoonlijke bots op de eigen Copilot CLI, in een eigen computer | 30-11 | 333501 |
| [034](034-devcontainer-projectcomputer.md) | Projectcomputer uit de devcontainer.json van een repo (ACR Tasks, vaste TeamBots-laag) | 30-11 | devcontainers |
| [035](035-opencode-als-coding-engine.md) | OpenCode als coding-engine voor projectbots | 30-11 | OpenCode |
| [036](036-skills-per-bot.md) | Skills centraal per project, per bot te kiezen | 30-11 | skills support |
| [037](037-kennisbank-sync.md) | Kennisbank per project bewaard in één repo, branch per project | 30-11 | Vibe-context |
| [038](038-claude-op-eigen-abonnement-voor-persoonlijke-bots.md) | *Achter vlag:* persoonlijke bots op Claude Code met het eigen Claude-abonnement, in een eigen computer | 30-11 | persoonlijke Claude-bot |
| [039](039-vm-alleen-tijdens-kantooruren.md) | De VM draait alleen op werkdagen van 09:00 tot 18:00: auto-shutdown en een Logic App die hem start | 02-12 | infra |
