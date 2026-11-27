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
| Status per chat: beschrijving, deliverables, scheduler | idee | #29 status | — |
| WebDAV op de Bestanden-pagina | later | #32 bestanden | [app-en-ui.md](app-en-ui.md) |
| Observability: alerts, dashboard, fase 2 | open | #17 logging | [besluit 015](../decisions/015-observability-otel-app-insights.md) |
| Pushmeldingen in de PWA | idee | #41 PWA | [besluit 017](../decisions/017-pwa-zonder-offline-cache.md) |
| Web en worker scheiden (stap 3 van [021](../decisions/021-beurten-overleven-een-herstart.md)): een UI-uitrol raakt de bots niet | volgende stap | #1 | — |
| Scherm voor bots: headless browser + screenshot, `drawio_render`, later computer use en noVNC op aanvraag; internet mag, met banner | in de maak | #44 computer display | — |
| Kennisbank: `/workspace/knowledge` als git-repo zonder remote; Claude Code memory en skills via symlinks; review-hooks om te leren van gesprekken | ontwerp | #46 Skills | — |
| Documenten-pagina, vervolg na fase 1 (fase 1 en opmerkingen per regel staan sinds 27-11 op `main`, PR 97747; zie [bestanden-en-diagrammen.md](bestanden-en-diagrammen.md)); "deliverables" geschrapt door Koen | vervolgfasen | #38 md review tool | `docs/superpowers/specs/2026-11-26-md-editor-design.md` |
| Spraak: GPT-Live voor de bots, beta per project door admin (zie [spraak.md](spraak.md)); getest: gpt-realtime-2.1(-mini) en gpt-live-1 (`/workspace/voice-test`), Grok wacht op `XAI_API_KEY` | beta | #35 voice 2 voice | roadmap 333075 |
| Coding-opdracht hervatten na goedkeuring (`claude --resume`) | idee | #37 | [besluit 019](../decisions/019-compute-loskoppelen.md) |

Niet over TeamBots: chat #20 *agency* gaat over de uitrol van DigitalNXT Agency (on-prem alternatieven, `BlobStore` met obstore). Dat hoort in de documentatie van die repo.

## Roadmap in Azure DevOps
De roadmap staat als [Epic 333053 "TeamBots roadmap"](https://dev.azure.com/ictnv/Center%20of%20Innovation/_workitems/edit/333053), met vier Features en 19 PBI's (chat #13). Hoe ver ze zijn (27-11):

| Item | Stand |
|---|---|
| [333076 Externe API](https://dev.azure.com/ictnv/Center%20of%20Innovation/_workitems/edit/333076) | `/api/v1` en MCP (API-keys, OAuth, `chat_post`) op `main`. De PWA is al klaar ([017](../decisions/017-pwa-zonder-offline-cache.md)) |
| [333064 Bots die zelf bepalen of ze reageren](https://dev.azure.com/ictnv/Center%20of%20Innovation/_workitems/edit/333064) | deels: auto-mention ([009](../decisions/009-automatische-mention.md)) |
| [333065 Overdracht tussen bots](https://dev.azure.com/ictnv/Center%20of%20Innovation/_workitems/edit/333065) | deels: `post_chat` en `@handle` door bots ([011](../decisions/011-bots-lezen-en-posten-in-andere-chats.md), [023](../decisions/023-alleen-at-als-de-bot-iets-moet-doen.md)) |
| [333072 Kosten en budgetten](https://dev.azure.com/ictnv/Center%20of%20Innovation/_workitems/edit/333072) | meten is gebouwd (metrics naar App Insights, [015](../decisions/015-observability-otel-app-insights.md)), maar er komt pas iets binnen als de observability-infra is uitgerold; geen overzicht of budget |
| [333061 Bitbucket / meer DevOps-projecten](https://dev.azure.com/ictnv/Center%20of%20Innovation/_workitems/edit/333061) | basis: `ScmProvider` met DevOps en GitHub |
| [333069 Virtueel scherm](https://dev.azure.com/ictnv/Center%20of%20Innovation/_workitems/edit/333069), [333070 Kennisbank](https://dev.azure.com/ictnv/Center%20of%20Innovation/_workitems/edit/333070), [333075 Spraak](https://dev.azure.com/ictnv/Center%20of%20Innovation/_workitems/edit/333075) | ontwerp of onderzoek, zie tabel hierboven |
| [333062 Eén soort bot](https://dev.azure.com/ictnv/Center%20of%20Innovation/_workitems/edit/333062) | wacht op besluit; nu apart ([006](../decisions/006-chat-en-coding-bots-apart.md)) |
| Overige (333058–60, 333063, 333066–68, 333071, 333073–74) | nog niet begonnen |
