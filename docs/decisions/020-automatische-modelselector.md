# Besluit 020 (geparkeerd): automatische modelselector

- **Status:** **on hold** (Koen, 26-11, chat #40 Model router). Open vraag: welke deployments bij welk niveau horen.
- **Bron:** `/workspace/plans/model-router.md`
- **Raakt:** `app/db.py` (`Bot.model = "auto"`, `ModelTier`), `app/router.py`, `app/llm.py`

## Uitgangspunten
- Kwaliteit gaat voor kosten; bij twijfel het zwaardere model.
- Gebruikers zien één bot; het model is een interne keuze.
- De persona van de bot bepaalt de **ondergrens**; een bericht kan een niveau hoger kiezen, nooit lager.

## Ontwerp
- Niveaus **snel / normaal / diep**, per niveau een geordende lijst deployments (voorstel: gpt-4o-mini / gpt-4o of 4.1 / Claude Opus).
- Eerst regels (lengte, bijlagen, tools, codeblokken, trefwoorden), bij twijfel classificeert het snelle model. Gekozen niveau = max(persona, bericht).
- `/model <naam>` voor één bericht, `/model <naam> vast` voor de chat, `/model auto` terug.
- Eén model per beurt; geen wissel binnen een tool-loop.
- Bij 429/5xx: volgende deployment in hetzelfde niveau, daarna hoger. **Nooit stil naar een lichter model.**
- Onder elk antwoord: model, niveau en reden. Per beurt gelogd (zie [015](015-observability-otel-app-insights.md)).
