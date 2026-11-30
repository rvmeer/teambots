# Voorstellen en ideeën (nog niet gebouwd)

Ontwerpen uit de chats die nog niet op `main` staan. Wordt er een gebouwd, dan verhuist het naar een spec en zo nodig een besluit.

| Onderwerp | Status | Chat | Waar |
|---|---|---|---|
| Website en projectcomputers loskoppelen (sandbox-VM, Hetzner, `compute_target`) | voorgesteld, wacht op Koen | #37 Vps | [besluit 019](../decisions/019-compute-loskoppelen.md) |
| Automatische modelselector (snel/normaal/diep) | on hold | #40 Model router | [besluit 020](../decisions/020-automatische-modelselector.md) |
| Project-pod (netwerk, harness, agent) met Tailscale | besloten, nog te bouwen | #19 Tailscale | [besluit 001](../decisions/001-project-pod.md) |
| Meer schrijvende MCP-tools (OAuth en `chat_post` staan sinds 27-11 op `main`, [mcp.md](mcp.md)) | idee | #33 mcp + oauth | [022](../decisions/022-mcp-server-met-api-keys.md) |
| Inbox over projecten heen | on hold | #33 | — |
| Inloggen met meerdere identity providers | nog niet klaar | #33 | — |
| Status per chat: beschrijving, deliverables (de scheduler is gebouwd: [025](../decisions/025-geplande-opdrachten.md)) | idee | #29 status | — |
| WebDAV op de Bestanden-pagina | later | #32 bestanden | [app-en-ui.md](app-en-ui.md) |
| Observability: alerts, dashboard, fase 2 | open | #17 logging | [besluit 015](../decisions/015-observability-otel-app-insights.md) |
| Pushmeldingen in de PWA | idee | #41 PWA | [besluit 017](../decisions/017-pwa-zonder-offline-cache.md) |
| Web en worker scheiden (stap 3 van [021](../decisions/021-beurten-overleven-een-herstart.md)): een UI-uitrol raakt de bots niet | volgende stap | #1 | — |
| Scherm voor bots: headless browser, screenshot, `drawio_render` en het Scherm (noVNC) staan sinds 27-11 op `main` ([app-en-ui.md](app-en-ui.md)); computer use volgt nog | deels gebouwd | #44 computer display | — |
| Kennisbank: `/workspace/knowledge` als git-repo zonder remote; Claude Code memory en skills via symlinks; review-hooks om te leren van gesprekken | ontwerp | #46 Skills | — |
| Documenten-pagina, vervolg na fase 1 (fase 1 en opmerkingen per regel staan sinds 27-11 op `main`, PR 97747; bewerken van repo-bestanden via een worktree sinds PR 97759; zie [bestanden-en-diagrammen.md](bestanden-en-diagrammen.md)); "deliverables" geschrapt door Koen | vervolgfasen | #38 md review tool | `docs/superpowers/specs/2026-11-26-md-editor-design.md` |
| Spraak: GPT-Live voor de bots, beta per project door admin (zie [spraak.md](spraak.md)); getest: gpt-realtime-2.1(-mini) en gpt-live-1 (`/workspace/voice-test`), Grok wacht op `XAI_API_KEY` | beta | #35 voice 2 voice | roadmap 333075 |
| Coding-opdracht hervatten na goedkeuring (`claude --resume`) | idee | #37 | [besluit 019](../decisions/019-compute-loskoppelen.md) |

Niet over TeamBots: chat #20 *agency* gaat over de uitrol van DigitalNXT Agency (on-prem alternatieven, `BlobStore` met obstore). Dat hoort in de documentatie van die repo.

## Roadmap in Azure DevOps
De roadmap staat alleen in Azure DevOps: [Epic 333053 "TeamBots roadmap"](https://dev.azure.com/ictnv/Center%20of%20Innovation/_workitems/edit/333053) met vier Features en de PBI's met tag `TeamBots` ([alle items met hun staat](https://dev.azure.com/ictnv/Center%20of%20Innovation/_queries/query/?wiql=SELECT%20%5BSystem.Id%5D%2C%5BSystem.WorkItemType%5D%2C%5BSystem.Title%5D%2C%5BSystem.State%5D%2C%5BSystem.ChangedDate%5D%20FROM%20WorkItems%20WHERE%20%5BSystem.TeamProject%5D%20%3D%20%40project%20AND%20%5BSystem.Tags%5D%20CONTAINS%20%27TeamBots%27%20AND%20%5BSystem.State%5D%20%3C%3E%20%27Removed%27%20ORDER%20BY%20%5BSystem.State%5D%2C%5BSystem.ChangedDate%5D%20DESC)). De stand wordt daar bijgehouden, niet hier of in de README: een chat over een roadmap-item wordt eraan gekoppeld en de staat volgt de PR's ([besluit 029](../decisions/026-chats-en-werkitems.md)). Een wekelijks rapport meldt wat achterloopt ([werkitems.md](werkitems.md)).
