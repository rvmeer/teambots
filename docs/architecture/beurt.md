# Een beurt

![Sequentiediagram van een beurt](../diagrams/beurt.png)

Diagram bewerken: [beurt.drawio](../diagrams/beurt.drawio)

1. **Bericht.** Een persoon post een bericht. Met `@bot` start een beurt; met `@persoon` krijgt die een badge. Zonder @: een open vraag van een bot gaat terug naar die bot ([004](../decisions/004-handelen-namens-de-aanspreker.md)); anders, als het project het aan heeft, raadt de router de ontvanger ([009](../decisions/009-automatische-mention.md)).
2. **Wachtrij.** Eén lock per bot per chat; coding-bots wachten ook op een vrije plek binnen het project ([008](../decisions/008-parallel-per-chat-en-worktrees.md)).
3. **Uitvoeren.**
   - *Chat-bot:* de app roept het model aan met instructies, team en rollen, `AGENTS.md`, de skills van de bot ([skills](../specs/skills.md)) en tools, en voert tool-aanroepen uit in de tmux-sessie van de bot in die chat.
   - *Coding-projectbot:* Claude Code of OpenCode draait in de projectcomputer en bereikt model en TeamBots-tools via de bridge. OpenCode kiest een Claude- of OpenAI-deployment uit AI Foundry ([035](../decisions/035-opencode-als-coding-engine.md)).
4. **Goedkeuring.** Met `TB_APPROVALS=1` (standaard uit, ook op de VM) heeft elke tool een niveau ([005](../decisions/005-goedkeuringsniveaus.md)); de kaart gaat naar de aanspreker.
5. **Git.** `scm_push` en co. starten een kortlevende git-worker met het token van wie handelt.
6. **Antwoord.** Het eindantwoord komt via SSE in de chat. Een `@bot` erin start die bot voor dezelfde persoon (max 5 in een keten).
