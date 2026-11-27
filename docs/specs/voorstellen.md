# Voorstellen en ideeën (nog niet gebouwd)

Ontwerpen uit de chats die nog niet op `main` staan. Wordt er een gebouwd, dan verhuist het naar een spec en zo nodig een besluit.

| Onderwerp | Status | Chat | Waar |
|---|---|---|---|
| Website en projectcomputers loskoppelen (sandbox-VM, Hetzner, `compute_target`) | voorgesteld, wacht op Koen | #37 Vps | [besluit 019](../decisions/019-compute-loskoppelen.md) |
| Automatische modelselector (snel/normaal/diep) | on hold | #40 Model router | [besluit 020](../decisions/020-automatische-modelselector.md) |
| Project-pod (netwerk, harness, agent) met Tailscale | besloten, nog te bouwen | #19 Tailscale | [besluit 001](../decisions/001-project-pod.md) |
| MCP-connector voor TeamBots (API-keys) en OAuth | in PR (97703, 97711) | #33 mcp + oauth | branches `feature/mcp-connector`, `feature/mcp-oauth` |
| Inbox over projecten heen | on hold | #33 | — |
| Inloggen met meerdere identity providers | nog niet klaar | #33 | — |
| Status per chat: beschrijving, deliverables, scheduler | idee | #29 status | — |
| WebDAV op de Bestanden-pagina | later | #32 bestanden | [app-en-ui.md](app-en-ui.md) |
| Observability: alerts, dashboard, fase 2 | open | #17 logging | [besluit 015](../decisions/015-observability-otel-app-insights.md) |
| Pushmeldingen in de PWA | idee | #41 PWA | [besluit 017](../decisions/017-pwa-zonder-offline-cache.md) |
| Coding-opdracht hervatten na goedkeuring (`claude --resume`) | idee | #37 | [besluit 019](../decisions/019-compute-loskoppelen.md) |

Niet over TeamBots: chat #20 *agency* gaat over de uitrol van DigitalNXT Agency (on-prem alternatieven, `BlobStore` met obstore). Dat hoort in de documentatie van die repo.
