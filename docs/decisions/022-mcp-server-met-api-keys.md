# Besluit 022: MCP-server voor externe assistenten, met persoonlijke API-keys

- **Status:** gebouwd (Koen, #33 mcp + oauth; PR 97703, op `main` 27-11). OAuth (PR 97711) staat nog open.
- **Code:** `app/mcp/server.py`, `app/mcp/tools.py`, `app/mcp/keys.py`, `app/mcp/redact.py`, `db.McpAudit`
- **Spec:** [../specs/mcp.md](../specs/mcp.md)

## Context
Koen wil vanuit een assistent als Grok kunnen vragen "wat staat er voor mij open in TeamBots?". De read-only API ([012](012-read-only-api-v1.md)) vraagt een browsersessie; een assistent heeft die niet.

## Besluit
- Een **MCP-server op `/mcp`** van de app (streamable HTTP, stateless, één JSON-antwoord per verzoek, geen SSE). Los van de `/mcp` van de bridge, die alleen voor coding-bots is.
- De tools zijn **dunne lagen over `/api/v1`**: dezelfde logica en dezelfde toegangsregels, geen tweede implementatie.
- Toegang met een **persoonlijke API-key** (`tbk_…`): de key handelt namens de persoon, zoals een bot namens de aanspreker handelt ([004](004-handelen-namens-de-aanspreker.md)).
  - Alleen een HMAC-SHA256 met pepper uit Key Vault (`teambots-mcp-key-pepper`) staat in de database. De key zie je één keer.
  - Scope `read` of `write`, verloopt na standaard 90 dagen (max 365), intrekbaar, max 20 actieve per persoon.
  - Keys beheren kan alleen met de gewone login, niet met een key.
- **Verdediging in lagen:** Origin-check tegen DNS-rebinding, rate-limit per IP zonder geldige key, rate-limit per key, scope en lidmaatschap per tool, en **redactie** van tokens en wachtwoorden in elk resultaat.
- Elke aanroep komt in een **audit-log** (`McpAudit`): key, persoon, IP, tool, argumenten zonder geheimen, uitkomst, duur.
- Zonder pepper in Key Vault antwoordt `/mcp` met 503: liever uit dan onveilig.

## Gevolgen
- Alle tools zijn nu read-only. Schrijvende tools (bijvoorbeeld een bericht in een chat zetten, met herkomst) zijn bedacht maar niet gebouwd; zie [voorstellen](../specs/voorstellen.md).
- Assistenten die alleen OAuth kennen (zoals ChatGPT-connectors) hebben PR 97711 nodig.
