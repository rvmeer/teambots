# Projectoverzicht

Eén pagina per project met wat het kost en wat erbij hoort: modelkosten, leden, bots, en uit de gekoppelde Azure DevOps of GitHub de repo's, de laatste pipeline-runs en de open werkitems of issues. Voor **eigenaars** van het project en voor **TeamBots-admins** (elk project, ook zonder lidmaatschap). URL: `/?project=<id>&view=overview`.

## Waarom

- **Zicht op kosten en gebruik per project.** Tot 28-11 gingen tokens en kosten alleen als telemetrie naar Application Insights; niemand kon per project of bot zien wat het kostte (chat #61 *Projecten overzicht*, bericht 6998; chat #47 *kosten*, bericht 4798).
- **Alles van een project op één plek.** De vraag was een overzicht "met kosten, gebruikers, bots, repos, deployments, logging van deployment, issues" (chat #61, bericht 6991), zodat je niet tussen TeamBots, DevOps en GitHub hoeft te wisselen.
- Keuzes van de aanvrager (@koen, bericht 7032) op de drie vragen uit bericht 6998:
  - **Ook voor eigenaars**, niet alleen voor admins in Beheer.
  - **Kosten vanaf nu**: geen import van het verleden uit Application Insights (daarvoor ontbrak een API-key).
  - **Een link naar het log van een run is genoeg**; het log zelf hoeft niet in TeamBots.
- **Repo-gegevens met het token van wie kijkt** ([besluit 004](../decisions/004-handelen-namens-de-aanspreker.md)), net als de pull requests in de read-only API. Wie daar geen toegang heeft, ziet dat per onderdeel en nooit de gegevens van iemand anders. Een admin zonder DevOps-rechten op het project ziet dus wel de kosten maar niet de runs.
- **Een schatting in USD tegen de lijstprijs** is genoeg om verhoudingen te zien; de factuur van de AI Foundry blijft leidend. Een uitgebreider voorstel met euro's, een prijstabel die admins beheren en budgetten per project (chat #47) is nog niet op `main` (zie Open punten).

## Wat het doet

### Openen
- **Eigenaar**: zijbalk → Project → **Overzicht** (∑). Het project wordt daarbij in de zijbalk geopend.
- **Admin**: **Beheer** → **Overzicht** bij een project, ook als je geen lid bent en ook bij een gearchiveerd project (dat krijgt het label *gearchiveerd*).
- De paginatitel wordt `Overzicht · <project> · TeamBots`, de URL `/?project=<id>&view=overview`, zodat terug, verversen en een link delen werken ([app-en-ui.md](app-en-ui.md)).

### Inhoud, van boven naar beneden
1. **Kop**: naam, omschrijving, aangemaakt op, laatst gebruikt (laatste beurt), geheugen van de projectcomputer, en een link naar de gekoppelde organisatie en het project (Azure DevOps) of de organisatie (GitHub).
2. **Kosten (modelgebruik)**:
   - deze maand, vorige maand, en totaal sinds de eerste vastgelegde aanroep, elk met aantal aanroepen, tokens in en uit, en aanroepen zonder bekende prijs;
   - per model (als er meer dan één is), met "prijs onbekend" voor een model zonder prijs;
   - per maand (als er meer dan één is), de laatste 12 maanden;
   - een toelichting: schatting in USD tegen de lijstprijs, de factuur is leidend, coding bots volgens het totaal dat Claude Code per run meldt.

   Zonder vastgelegd gebruik staat er "Nog geen modelgebruik vastgelegd; de kosten worden bijgehouden vanaf deze versie."
3. **Gebruikers**: leden met naam, `@handle`, e-mailadres en het label *eigenaar*.
4. **Bots**: naam en handle, soort (chatbot of coding bot), model, aantal beurten, laatste beurt en kosten. Een verwijderde bot staat erbij met het label *verwijderd* als hij beurten of kosten heeft.
5. **Repo's**: naam (link) en standaardbranch.
6. **Deployments (pipeline-runs)**: de laatste 15 runs met pipeline, nummer, uitkomst (groen bij geslaagd, oranje bij mislukt of afgebroken), branch, wie hem startte en wanneer, plus links naar de run en naar het **Log**.
7. **Open issues en werkitems**: de laatste 25, met titel (link), type, staat, toegewezen aan en laatst gewijzigd.

Onderdelen 1 tot 4 komen uit de database en staan er direct. Onderdelen 5 tot 7 worden daarna los opgehaald ("Laden ..."), zodat een trage of geweigerde provider de rest niet ophoudt. Elk van die drie onderdelen kan apart een foutmelding tonen.

### Welke gegevens uit de provider

| Onderdeel | Azure DevOps | GitHub |
|---|---|---|
| Repo's | alle niet-uitgeschakelde repo's van het project, op naam | de gekoppelde repo's (max 10) |
| Runs | de laatste 15 builds van het project, nieuwste eerst | per repo de laatste 15 workflow-runs, samen gesorteerd, de nieuwste 15; de log-link is de run zelf |
| Open items | WIQL: werkitems van het project waarvan de staat niet Closed, Done, Removed, Resolved of Completed is, laatst gewijzigd eerst, max 25 | per repo de open issues (zonder pull requests), samen gesorteerd op laatst gewijzigd, max 25 |

### Hoe de kosten ontstaan
- Elke modelaanroep in een bot-beurt wordt een rij in de tabel `usage` (project, bot, beurt, model, tokens in, uit, cache lezen, cache schrijven, `cost_usd`).
- **Chatbots**: tokens maal de lijstprijs per miljoen tokens uit `app/usage.py` (`PRICES`, langste prefix van de modelnaam wint). Cache lezen tegen de cacheprijs, cache schrijven tegen 1,25 maal de inputprijs. Een model zonder prijs krijgt `cost_usd` leeg; de tokens tellen wel mee.
- **Coding bots**: het `total_cost_usd` dat Claude Code aan het eind van een run meldt. De bridge telt de afzonderlijke aanroepen niet, dus niets dubbel.
- Wat **niet** meetelt: aanroepen buiten een beurt (de router voor de automatische @mention) en spraak (GPT-Live).
- Vastgelegd vanaf 28-11-2026 (PR 97812); eerder gebruik staat alleen in Application Insights.
- Een fout bij het opslaan van een rij breekt de beurt nooit af; de rij ontbreekt dan.

## Regels en randgevallen

| Wie | Toegang |
|---|---|
| Eigenaar van het project | ja, zolang het project niet gearchiveerd is |
| Gewoon lid | nee (403 "Alleen een eigenaar van het project mag dit"); geen menu-item |
| Admin | elk project, ook gearchiveerd en zonder lidmaatschap |
| Anderen | 404 "Project niet gevonden" |

- **Geen repo-koppeling**: de drie provider-onderdelen tonen "Dit project is niet gekoppeld aan Azure DevOps of GitHub (Instellingen, Repo's)."
- **Fouten per onderdeel**:
  - "Log opnieuw in bij Azure DevOps in TeamBots; je token is verlopen" (of GitHub);
  - "<provider> weigert de toegang met jouw account" (401 of 403);
  - "Niet gevonden (of geen toegang)" (404);
  - "<provider> gaf HTTP n" of "Ophalen mislukt" bij andere fouten.
- **Schatting**: de bedragen zijn lijstprijzen van de modelmakers, niet de werkelijke Foundry-prijzen of kortingen.

## Waar in de code

- `app/api/overview.py`: `overview_project` (eigenaar of admin), `costs_data`, `GET /api/projects/{id}/overview` (project, leden, bots, kosten), `GET /api/projects/{id}/overview/scm` (repo's, runs, issues; elk onderdeel `{items, error?}`), `_ado_repos`, `_ado_runs`, `_ado_issues`, `_gh_repo_list`, `_gh_runs`, `_gh_issues`, `RUNS_MAX = 15`, `ISSUES_MAX = 25`, `REPOS_MAX = 10`.
- `app/usage.py`: `PRICES`, `price`, `estimate`, `record`.
- `app/llm.py` (chatbots) en `app/coding.py` (coding bots) roepen `usage.record` aan.
- `app/db.py`: `Usage` (`project_id`, `bot_id`, `turn_id`, `model`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `cost_usd`, `created_at`); `Project.last_used_at`.
- `app/static/app.js`: `showOverview`, `usd`, `costLine`, `runTag`; menu-item in `renderSide`, knop in `showAdmin`.

## Geschiedenis en bronnen

| Commit | Datum | Onderwerp |
|---|---|---|
| `066b869` | 28-11 | Projectoverzicht: kosten, gebruikers, bots, repo's, deployments, issues (PR 97812) |

In dezelfde PR is een fout in de Azure DevOps-koppeling opgelost: extra queryparameters (`$top`, `ids`, statusfilters) vielen weg, waardoor filters ook in `scm_api` stilletjes niets deden (chat #61, bericht 7147).

Chats: #61 *Projecten overzicht* (6991, 6998, 7032, 7147, 8196), #47 *kosten* (4773, 4798, 4810, 5572, 8406).

## Open punten

- **Kosten en budgetten in euro's** (PBI 333072, chat #47): PR 97823 (branch `feature/kosten-budgetten`) vervangt de dollartabel door `UsageRecord` in EUR met een prijstabel `ModelPrice` die admins beheren (koers `TB_EUR_PER_USD`), telt ook de router en de bridge per aanroep, en voegt een maandbudget per project toe dat alleen een admin zet, met waarschuwingen bij 80 % en 100 % (nooit blokkeren, geen compute). Op 29-11 klaar maar **niet gemerged**; deze spec beschrijft `main`. De PR noemt zijn besluit 027, maar dat nummer is inmiddels de MCP-client.
- **Router en spraak tellen niet mee** in de kosten.
- **Geen import van eerder gebruik** uit Application Insights (bewuste keuze).
- **Het log van een run** is alleen een link; het log zelf lezen in TeamBots is niet gebouwd (bewuste keuze).
- **Statusoverzicht met open acties** (wachtende goedkeuringen, recente botactiviteit, op wie iets wacht) is in chat #29 *status* voorgesteld (bericht 2300) en niet gebouwd.
- **Admins en projectinhoud**: het beheerscherm belooft "geen inhoud van projecten waar je geen lid van bent". Het overzicht toont admins wel leden met e-mailadres, bots, modellen en kosten (geen chats). Dat is niet als besluit vastgelegd.
