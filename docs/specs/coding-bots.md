# Coding-bots

- **Engine**: Claude Code (`claude -p … --output-format stream-json`), en voor persoonlijke bots de GitHub Copilot CLI van de eigenaar in diens eigen computer ([033](../decisions/033-copilot-cli-voor-persoonlijke-bots.md)); later misschien opencode ([006](../decisions/006-chat-en-coding-bots-apart.md)).
- **Bridge** ([007](../decisions/007-coding-bot-via-bridge.md)): Foundry-proxy voor Claude-deployments met de identiteit van de app, en MCP-server voor goedkeuringen, `scm_*`- en werkitem-tools, chat-tools (`list_chats`, `read_chat`, `post_chat`, `request_secret`, `schedule_*`) en de browser- en schermtools. Een token per beurt; `MCP_TOOL_TIMEOUT` is ruim zodat een late goedkeuring nog telt.
- **Voortgang**: stream-events worden stappen in de chat ("gestart", tool-aanroepen, todo's); een afbeelding die een tool teruggaf staat onder de uitvoer in de stapdetails; de Stop-knop stopt alleen de beurt in die chat.
- **Parallel** ([008](../decisions/008-parallel-per-chat-en-worktrees.md)): verschillende chats tegelijk; per project max "Coding-runs tegelijk" (advies uit het geheugen). Wachtend: "wacht op vrije plek (n/m bezig)". Geheugentekort wordt gemeld.
- **Worktrees**: `tb-worktree <repo> <branch>` → eigen map per chat (`work/chat-<id>/<repo>`), branch met beschrijvende naam zoals `bot/code/fix-login-timeout`; `bot/<handle>/chat-<id>` alleen als terugval ([014](../decisions/014-beschrijvende-branchnamen.md)).
- **Time-outs**: `MCP_TOOL_TIMEOUT` en `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT` staan op `MAX_MINUTES` (90 minuten), zodat een aanroep die op goedkeuring wacht niet na de korte standaard van Claude Code wordt afgebroken. Alleen de goedkeuringskaart telt als goedkeuring, niet een "ja" in de chat.
- **Goedkeuring**: Claude Code's eigen tools vallen onder "Commando's automatisch goedkeuren"; schrijven naar DevOps/GitHub vraagt de aanspreker (zie [bots.md](bots.md)). Met `TB_APPROVALS` uit draait Claude Code zonder eigen goedkeuringen (`--dangerously-skip-permissions`).
- Tokens per beurt gaan als metric naar Application Insights; de kosten staan als attribuut `teambots.coding.cost_usd` op de trace ([observability](../operations/observability.md)).

## Wachten op een vrije plek
- Staat er "wacht op vrije plek (X/Y bezig)" in de runbalk, dan draaien er al Y coding-runs in het project (alle chats samen). De nieuwe run start zodra er een vrijkomt (chat #42).
- Standaardlimiet (`app/coding.py`): `min((geheugen − 1 GB) / 1,5 GB, aantal CPU's)`. Met 8 GB en 4 CPU's is dat 4.
- De eigenaar zet `max_parallel_coding` (1 t/m 6) in de projectinstellingen; dat geldt meteen, ook voor wachtende runs. Boven het advies kan een run stoppen door geheugengebrek (exit 137).
- Een hangende run geeft zijn plek uiterlijk na `MAX_MINUTES` (90) vrij.
- Bedacht, niet gebouwd (op verzoek van Koen): duidelijkere wachttekst, links naar de runs die de plekken bezetten.

## Herstart van de app
Een uitrol onderbreekt geen beurt meer, van chat- en coding-bots: claude draait door in de projectcomputer en de nieuwe app leest verder waar de oude stopte; een chat-beurt wordt hervat. Na 3 herstarts (`MAX_RESUMES`) geeft een beurt op met een melding. Goedkeuringskaarten die bij de herstart openstonden, vervallen. Zie [besluit 021](../decisions/021-beurten-overleven-een-herstart.md).
