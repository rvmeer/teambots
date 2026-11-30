# Specificaties

Wat TeamBots doet en waarom, per onderdeel. Begin bij [wat-en-waarom.md](wat-en-waarom.md): doel, begrippen, ontwerpprincipes en een kaart van alle specs.

Elke spec heeft dezelfde opbouw: **Waarom** (doel en afwegingen uit de chats en besluiten), **Wat het doet** (het gedrag vanuit de gebruiker), **Regels en randgevallen**, **Configuratie**, **Waar in de code**, **Geschiedenis en bronnen** (commits en chats met bericht-id's) en **Open punten** (voorgesteld maar niet gebouwd, verschillen tussen chats en code, bekende beperkingen). Bij een verschil tussen een chat en de code volgt de spec de code.

De specs beschrijven de stand van `main` op 30-11-2026. Ontwerpkeuzes staan in [../decisions/](../decisions/README.md), het oorspronkelijke ontwerp (20-11) in [../superpowers/specs/2026-11-20-teambots-azure-design.md](../superpowers/specs/2026-11-20-teambots-azure-design.md).

| Spec | Onderwerp |
|---|---|
| [wat-en-waarom.md](wat-en-waarom.md) | Doel, begrippen, ontwerpprincipes, verloop van een beurt, kaart van de specs |
| [projecten-en-leden.md](projecten-en-leden.md) | Inloggen, admins, projecten, uitnodigingen, eigenaars, rollen |
| [chats-en-mentions.md](chats-en-mentions.md) | Chats, markdown, afbeeldingen, @mentions, badges, vragen, auto-mention, archiveren en verwijderen |
| [bots.md](bots.md) | Chat-bots, modellen, tools, goedkeuringen, handelen namens de aanspreker, andere chats, ketens van bots |
| [coding-bots.md](coding-bots.md) | Claude Code, bridge, parallelle runs, worktrees, branchnamen, sessies |
| [projectcomputer.md](projectcomputer.md) | De container per project: terminal, netwerk, geheugen, browser en scherm, geheimen, SSH voor VS Code |
| [geplande-opdrachten.md](geplande-opdrachten.md) | Geplande opdrachten (*Gepland*, `schedule_*`) |
| [spraak.md](spraak.md) | Spraak (beta): praten met een bot via GPT-Live |
| [repos.md](repos.md) | Azure DevOps en GitHub, `ScmProvider`, GitHub App, git-worker |
| [werkitems.md](werkitems.md) | Chats gekoppeld aan werkitems en issues, status volgt de PR's |
| [bestanden-en-diagrammen.md](bestanden-en-diagrammen.md) | Uploads, Bestanden-pagina, draw.io-editor, Documenten (md-editor met opmerkingen) |
| [projectoverzicht.md](projectoverzicht.md) | Overzicht per project: kosten, leden, bots, repo's, deployments, issues |
| [app-en-ui.md](app-en-ui.md) | Zijbalk, PWA, bezig-bolletje, deploy-overlay, workspace-links, URL's |
| [api-v1.md](api-v1.md) | Read-only API voor assistenten en discovery |
| [mcp.md](mcp.md) | MCP-server op `/mcp`, API-keys, OAuth, `chat_post`, beveiliging |
| [skills.md](skills.md) | Skills: stappenplannen per project, per bot te kiezen, `use_skill`/`skill_manage`, `@skill:` |
| [mcp-client.md](mcp-client.md) | Externe MCP-servers voor bots (Instellingen > MCP-servers) |
| [herleidbaarheid.md](herleidbaarheid.md) | Van chat tot PR: wat per beurt wordt vastgelegd en hoe lang |
| [voorstellen.md](voorstellen.md) | Ontwerpen, ideeen en de roadmap (Epic 333053) |
