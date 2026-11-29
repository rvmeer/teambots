# MCP-servers voor bots (MCP-client)

Zie [besluit 027](../decisions/027-mcp-client.md). Code: `app/mcp_client.py` (client, definities, uitvoeren, goedkeuringsbeleid), `app/api/mcp_servers.py` (endpoints), `McpServer` en `McpCall` in `app/db.py`, `renderMcpServers`/`mcpEditor` in `app/static/app.js`.

## Instellen
Instellingen > MCP-servers. Elk lid ziet de lijst; eigenaars van het project voegen toe, wijzigen, vernieuwen en verwijderen.

| Veld | Betekenis |
|---|---|
| Naam | `[a-z0-9][a-z0-9-]{0,19}`; de tools heten `mcp__<naam>__<tool>` (max 64 tekens, andere tekens worden `_`) |
| Type | `stdio`: commando op de projectcomputer (gesplitst zoals een shell doet), `http`: streamable HTTP-URL |
| Headers | alleen `http`; `${SLEUTEL}` wordt de waarde uit het geheim. De app bewaart en toont alleen het sjabloon |
| Geheim | naam bij Geheimen (moet bestaan); `stdio` krijgt alle sleutels in zijn omgeving |
| Alleen voor de eigenaar | standaard aan; de tools zijn er alleen als wie de server toevoegde de bot aanspreekt |
| Aan | uit = de tools zijn voor niemand beschikbaar |

Opslaan en *Vernieuwen* halen `tools/list` op (met paginering, time-out 180 s). Mislukt dat, dan wordt de server toch bewaard met de fout erbij. Per tool: aan/uit en *lezen* (geen goedkeuring) of *schrijven* (goedkeuring). Nieuwe tools: aan, lezen alleen bij `annotations.readOnlyHint`.

## Endpoints
| Endpoint | Wie | Doet |
|---|---|---|
| `GET /api/projects/{id}/mcp-servers` | lid | servers met tools, eigenaar, fout |
| `PUT /api/projects/{id}/mcp-servers/{naam}` | eigenaar | toevoegen of wijzigen, daarna tools ophalen |
| `POST /api/projects/{id}/mcp-servers/{naam}/refresh` | eigenaar | tools opnieuw ophalen |
| `PATCH /api/projects/{id}/mcp-servers/{naam}/tools/{tool}` | eigenaar | `enabled`, `access` (`read`/`write`) |
| `DELETE /api/projects/{id}/mcp-servers/{naam}` | eigenaar | verwijderen |
| `GET /api/projects/{id}/mcp-calls` | eigenaar | laatste 100 aanroepen (logboek) |

Wijzigingen sturen het event `mcp_servers`; open Instellingen-pagina's laden de lijst opnieuw.

## Aanroepen
- `mcp_client.CLIENT` draait met `python3 -I -c` op de projectcomputer (`sandbox.run`), krijgt het verzoek als JSON op stdin en print één regel `TBMCP:{...}`. stdio: start de server in een eigen sessie, `initialize` → `notifications/initialized` → `tools/list`/`tools/call`, beantwoordt `ping` van de server, stopt de procesgroep. stderr van de server wordt niet doorgegeven, alleen de laatste regels bij een fout. http: POST met `Accept: application/json, text/event-stream`, `Mcp-Session-Id` en `MCP-Protocol-Version`, antwoorden als JSON of SSE.
- Chatbots: `tools.definitions(bot, project, requester_id)` voegt de tools toe; `tools.execute` stuurt `mcp__*` naar `mcp_client.execute`, dat opnieuw controleert of de tool aan staat en de persoon hem mag gebruiken.
- Coding-bots: de bridge (`bridge._definitions`) biedt dezelfde tools aan; Claude Code's eigen toestemmingsvraag voor `mcp__teambots__*` gaat door, de bridge vraagt zelf goedkeuring volgens `tools.needs_approval`.
- Uitkomst: tekstdelen samengevoegd, `resource` als tekst, `resource_link` als link, andere typen als `[type mime, niet getoond]`, anders `structuredContent` als JSON; `isError` geeft `fout: …`. Max 20.000 tekens, daarna door de maskering van geheimen.
- Time-out van een aanroep: 300 s.
