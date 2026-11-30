# Specificaties

Wat TeamBots doet, per feature: gedrag, regels en waar het in de code zit. Ontwerpkeuzes staan in [../decisions/](../decisions/README.md). Het oorspronkelijke ontwerp (20-11) staat in [../superpowers/specs/2026-11-20-teambots-azure-design.md](../superpowers/specs/2026-11-20-teambots-azure-design.md); deze specs beschrijven de stand van `main` op 29-11-2026 (5ec2759).

| Spec | Onderwerp |
|---|---|
| [projecten-en-leden.md](projecten-en-leden.md) | Inloggen, admins, projecten, uitnodigingen, eigenaars, rollen |
| [chats-en-mentions.md](chats-en-mentions.md) | Chats, markdown, afbeeldingen, @mentions, badges, vragen, auto-mention |
| [bots.md](bots.md) | Chat- en coding-bots, modellen, tools, goedkeuringen, andere chats |
| [coding-bots.md](coding-bots.md) | Claude Code, bridge, parallelle runs, worktrees |
| [repos.md](repos.md) | Azure DevOps en GitHub, `ScmProvider`, git-worker |
| [bestanden-en-diagrammen.md](bestanden-en-diagrammen.md) | Uploads, bestanden-pagina, draw.io-editor, Documenten (md-editor met opmerkingen) |
| [werkitems.md](werkitems.md) | Chats gekoppeld aan werkitems/issues, status volgt de PR's |
| [projectoverzicht.md](projectoverzicht.md) | Overzicht per project: kosten, gebruikers, bots, repo's, deployments, issues |
| [api-v1.md](api-v1.md) | Read-only API voor assistenten |
| [mcp.md](mcp.md) | MCP-server op `/mcp`, API-keys, OAuth, `chat_post`, beveiliging |
| [skills.md](skills.md) | Skills: stappenplannen per project, per bot te kiezen, `use_skill`/`skill_manage`, `@skill:` |
| [mcp-client.md](mcp-client.md) | Externe MCP-servers voor bots (Instellingen > MCP-servers) |
| [spraak.md](spraak.md) | Spraak (beta): praten met een bot via GPT-Live |
| [app-en-ui.md](app-en-ui.md) | PWA, bezig-bolletje, deploy-overlay, workspace-links, Bestanden-pagina, Scherm en projectcomputer, URL's |
| [besluit 025](../decisions/025-geplande-opdrachten.md) | Geplande opdrachten (*Gepland*, `schedule_*`); het besluit beschrijft ook het gedrag |
| [voorstellen.md](voorstellen.md) | Ontwerpen, ideeën en de roadmap (Epic 333053) |
