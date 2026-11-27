# Voorstel: automatische modelselector

Status: **geparkeerd** door Koen (26-11-2026). Nog niets gebouwd.
Open vraag: welke deployments horen bij welk niveau (zie onderaan).

## Aanleiding
Elke bot heeft nu één vast model (`Bot.model` in `app/db.py`) en `llm.chat()` stuurt alles naar die Foundry-deployment. Gebruikers willen niet zelf tussen modellen kiezen en willen één bot zien.

## Uitgangspunten (besproken met Koen)
- **Kwaliteit gaat voor kosten.** Bij twijfel kiest de selector het zwaardere model. Een lichter model alleen als een bericht duidelijk eenvoudig is.
- **Gebruikers zien één bot.** Het model is een interne keuze van die bot; geen aparte bots per model.
- **De persona bepaalt de ondergrens.** Een bericht kan de bot een niveau hoger laten kiezen, nooit lager dan wat bij zijn rol past.
- **Overrulen mag**, via `/model` in de chat.

## Plan
1. **Eén bot met `model = "auto"`.** `Bot.model` mag `"auto"` zijn; in de UI bovenaan de optie "Automatisch (aanbevolen)". Nieuwe bots krijgen standaard `auto`, bestaande bots houden hun vaste model tenzij een beheerder het omzet.
2. **Modeltabel per niveau.** Nieuwe `ModelTier`-tabel, in te stellen door een beheerder, met de niveaus `snel`, `normaal` en `diep`. Per niveau een rij deployments uit `llm.list_deployments()` op volgorde van voorkeur. Kosten zijn alleen een tiebreaker binnen een niveau.
3. **Persona-ondergrens.** Bij het opslaan van de bot-instructie stelt een klein model één keer de ondergrens vast, opgeslagen als `Bot.persona_tier` (bv. architect/adviseur/reviewer → `diep`, helpdesk → `normaal`). Een beheerder kan die in de UI aanpassen; er wordt niet per bericht opnieuw gerekend.
4. **Keuze per bericht** in nieuw `app/router.py`:
   - Eerst regels: lengte, bijlagen/afbeeldingen, aantal tools, codeblokken, trefwoorden (plan, architectuur, debug, refactor, review, waarom).
   - Bij twijfel classificeert het `snel`-model de vraag.
   - Gekozen niveau = max(persona-ondergrens, berichtniveau).
5. **Overrulen in de chat.**
   - `/model <naam>` geldt voor dit ene bericht.
   - `/model <naam> vast` geldt voor de hele chat (per chat opgeslagen).
   - `/model auto` zet de chat terug op automatisch.
   - `/model` zonder naam toont de beschikbare modellen en de huidige keuze.
6. **Eén model per beurt.** Alle tool-aanroepen binnen één beurt gebruiken hetzelfde model; de Anthropic-, Responses- en Chat-API's hebben elk een ander berichtformaat.
7. **Uitwijken bij fouten.** Bij 429 of 5xx eerst het volgende model in hetzelfde niveau, daarna een niveau hoger. Nooit stil terugvallen naar een lichter model; als het echt niet anders kan, staat dat in het antwoord. Komt bovenop de bestaande foutafhandeling in `llm._post`.
8. **Zichtbaarheid en bijsturen.** Onder elk antwoord klein het model, niveau en de reden (bv. "Claude · diep · persona architect"). Per beurt loggen: niveau, reden, tokens, latency en overrulingen. Veel overrulen naar een hoger model = regels te zuinig, aanscherpen.
9. **Tests.** Unit-tests voor de regels, de persona-ondergrens, het parsen van `/model` en de uitwijkroute, met een nagebootste `list_deployments`.

## Uitvoering
Door de code-bot op `feature/model-router`, met een PR naar `main`. Volgorde: eerst stap 1, 2 en 4 als basis, daarna persona-ondergrens, `/model`, uitwijken en zichtbaarheid.

## Voorgestelde niveaus (nog niet bevestigd)
- `snel`: gpt-4o-mini
- `normaal`: gpt-4o / gpt-4.1
- `diep`: Claude Opus, met Sol als reserve
