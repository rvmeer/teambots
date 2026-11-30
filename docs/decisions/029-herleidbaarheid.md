# Besluit 029: herleidbaarheid van beurten, met prompts, 7 dagen bewaard

- **Status:** genomen (Koen, 28-11; akkoord Ralf 30-11, chat herleidbaarheid). Stap 1 van 4 gebouwd (PR 97815).
- **Code:** `app/trace.py`, `app/db.py` (`LlmCall`, `PromptBlob`, `ToolCall`, velden op `Turn`), `app/llm.py`, `app/bridge.py`, `app/agent.py`, `app/coding.py`, `app/main.py` (opruimen)
- **Plan:** [plans/herleidbaarheid.md](../plans/herleidbaarheid.md)

## Context
Als een bot iets fout doet (een kapotte PR, een verkeerde push), willen we later kunnen terugvinden waarom: wat werd gevraagd, met welk model en welke instructies, wat het model zag en antwoordde, welke tools het riep en met welke uitkomst. Step-berichten in de chat tonen alleen een samenvatting; de prompts en het transcript van Claude Code werden nergens bewaard. App Insights krijgt bewust geen inhoud ([besluit 015](015-observability-otel-app-insights.md)).

## Besluit
- **Prompts worden bewaard:** elke modelaanroep in een beurt wordt een `LlmCall` met het volledige verzoek en antwoord, van chatbots (`llm.chat`) en van codingbots (Claude Code, via de bridge). Teksten die elke ronde terugkomen (systeemprompt, tooldefinities) staan één keer in `PromptBlob`; een aanroep bewaart alleen de berichten na het deel dat hij deelt met de vorige aanroep van hetzelfde gesprek.
- **Elke toolcall** wordt een `ToolCall`: argumenten, uitvoer (max 100.000 tekens, plus sha256 en lengte van het geheel), status `ok | error | denied | stopped`, goedkeuring, duur en het step-bericht.
- **De beurt** krijgt `parent_turn_id` (de botbeurt die hem startte), `model`, sha256 van de bot-instructies en van AGENTS.md, het OTel-trace-id en de fout.
- **Privacy:** alles in de eigen database, niet in App Insights; besluit 015 blijft staan. Projectgeheimen worden gemaskeerd (`project_secrets.mask`) en afbeeldingen vervangen door hun grootte vóór opslag.
- **Bewaartermijn 7 dagen** (`TB_TRACE_DAYS`) voor inhoud: prompts, antwoorden, toolargumenten en -uitvoer. Het idle-proces wist die elke 10 minuten na `content_expires_at`; metadata (model, tokens, duur, status, hashes) blijft.
- **Uitkomsten van PR's** komen later via **periodiek opvragen** bij Azure DevOps, niet via service hooks.

## Gevolgen
- De database groeit met de inhoud van een week aan beurten; door delta-opslag en gzip blijft dat beperkt. Kijken na een week productie.
- Step-berichten in de chat houden hun eigen samenvatting en uitvoer zoals voorheen; de bewaartermijn geldt voor de trace-tabellen.
- Nog te bouwen: koppelingen naar branch/commit/PR (stap 2), de pagina "Herleiding" met API en MCP (stap 3), uitkomsten en 👍/👎 (stap 4).
