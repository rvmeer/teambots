# Besluit 035: OpenCode als coding-engine voor projectbots

- **Status:** genomen (Ralf, 30-11-2026, chat #90)
- **Werkitem:** AB#333638
- **Code:** `app/opencode.py`, `app/coding.py`, `app/bridge.py`, `app/api/bots.py`, `sandbox/Dockerfile`

## Context

Projectbots op Claude Code kunnen alleen Claude-deployments gebruiken. Voor coding met andere AI Foundry-modellen
is een modelonafhankelijke harness nodig, zonder persoonlijke accounts of Foundry-geheimen in de projectcomputer.

## Besluit

- Coding-projectbots kiezen **Claude Code** (bestaande standaard) of **OpenCode** als engine. OpenCode biedt de
  Anthropic- en OpenAI-deployments uit de bestaande Foundry-modellijst aan. Persoonlijke bots blijven ongewijzigd.
- Modelaanroepen gaan door de bridge met een token per beurt. De bridge controleert de deploymentlijst en gebruikt
  de app-identiteit; de projectcomputer krijgt geen Foundry-key of Entra-token.
- OpenCode gebruikt Anthropic Messages, OpenAI Chat Completions of Responses (Sol), passend bij de deployment.
  De bridge bewaart modeltrace en tokengebruik, inclusief achtergrond- en subagentaanroepen, voor de bestaande
  kostenregistratie. Chat Completions vertaalt `max_tokens` naar `max_completion_tokens` waar het model dat vereist.
- Per beurt schrijft de runner een config en lokale `tool.execute.before`-plugin. De plugin vraagt de bridge om
  goedkeuring en blokkeert bij weigering of een onbereikbare bridge. Dezelfde goedkeuringskaart, `auto_approve`-,
  spraak- en SCM-regels blijven gelden. Automatisch delen en updates staan uit.
- De beurtconfiguratie is leidend: een geïsoleerde `HOME`/config-directory en
  `OPENCODE_DISABLE_PROJECT_CONFIG=1` voorkomen dat een `opencode.json` of plugin uit een repository de provider of
  goedkeuringen overschrijft. Projectinstructies blijven via `AGENTS.md` en de TeamBots-systeemprompt beschikbaar.
- JSON-events worden naar de bestaande runner vertaald. Coding-slots, stoppen, heraansluiten na een app-herstart,
  tooltraces en voortgang worden gedeeld met Claude Code. Agentdata staat op het projectvolume onder
  `.teambots/opencode`; sessie-id's blijven per bot en chat in `CodingSession`.
- Zonder nieuwe JSON-events stopt OpenCode na tien minuten met een expliciete foutmelding. Tijdens tooluitvoering
  of wachten op de goedkeuringskaart wordt deze stilstandtimer gepauzeerd; de totale limiet blijft negentig minuten.
- Wisselen van engine verwijdert de oude sessiekoppelingen. Dit kan alleen als de bot geen actieve beurten heeft.

## Gevolgen

OpenCode wordt gepind in het sandbox-image. Een nieuwe versie vereist controle van configuratie, pluginhooks en
JSON-events. Modelgebruik heeft dezelfde geschatte lijstprijskosten als de andere Foundry-aanroepen; voor een
onbekende modelprijs blijven tokens zichtbaar en kosten onbekend. Dit besluit voegt geen OpenCode/Copilot-login
of persoonlijke OpenCode-bots toe.
