# Projectoverzicht

Eén pagina per project met wat het kost en wat erbij hoort. Te zien voor **eigenaars** (zijbalk → Overzicht) en voor **admins** voor elk project, ook zonder lidmaatschap (Beheer → Overzicht). URL: `/?project=<id>&view=overview`.

## Inhoud

- **Kosten (modelgebruik)**: deze maand, vorige maand, totaal, per model en per maand, en per bot. Een schatting in USD tegen de lijstprijs (`app/usage.py`, `PRICES`); de factuur van de AI Foundry is leidend. Een model zonder prijs telt mee in tokens en staat als "prijs onbekend".
- **Gebruikers**: leden met @handle, e-mail en rol.
- **Bots**: soort, model, aantal beurten, laatste beurt, kosten. Verwijderde bots staan erbij als ze beurten of kosten hebben.
- **Repo's, deployments (pipeline-runs) en open issues/werkitems** uit het gekoppelde Azure DevOps-project of de GitHub-repo's, met het token van wie kijkt. Per run een link naar de run en naar het log. Wie daar geen toegang heeft, ziet dat per onderdeel. Maximaal 15 runs en 25 issues; bij GitHub de eerste 10 repo's (`app/api/overview.py`).

## Hoe de kosten ontstaan

- Elke modelaanroep binnen een beurt wordt een rij in de tabel `usage` (project, bot, beurt, model, tokens, `cost_usd`). Chatbots: tokens × lijstprijs (cache lezen tegen de cacheprijs, cache schrijven 1,25× input). Coding bots: het `total_cost_usd` dat Claude Code per run meldt; de bridge telt niet apart, dus niets dubbel.
- Aanroepen buiten een beurt (de router voor auto-mention) en spraak (GPT-Live) tellen niet mee.
- Vastgelegd vanaf deze versie (28-11-2026); gebruik van daarvoor staat alleen in Application Insights.

## Endpoints

- `GET /api/projects/{id}/overview`: project, leden, bots, kosten (database).
- `GET /api/projects/{id}/overview/scm`: repo's, runs, issues; elk onderdeel `{items, error?}`.
