# Besluit 027: bots gebruiken externe MCP-servers (TeamBots als MCP-client)

- **Status:** gebouwd, fase (a) en (b) van het plan, plus schrijf-tools met goedkeuring (Koen, chat over Gmail/Drive, 29-11)
- **Code:** `app/mcp_client.py`, `app/api/mcp_servers.py`, `McpServer`/`McpCall` in `app/db.py`, `renderMcpServers` in `app/static/app.js`
- **Spec:** [../specs/mcp-client.md](../specs/mcp-client.md)

## Context
Bots konden alleen hun eigen tools gebruiken. Voor Gmail, Drive, GitHub en andere diensten bestaan kant-en-klare MCP-servers; Koen wil die niet zelf nabouwen. TeamBots was al MCP-*server* (besluit 022), nog geen *client*.

## Besluit
- **Per project, onder Instellingen > MCP-servers.** Een eigenaar van het project voegt een server toe: naam, type (`stdio`: een commando, `http`: een URL met headers), optioneel een geheim (besluit 024). Elk lid ziet de servers en hun tools.
- **Servers draaien op de projectcomputer, niet in de app.** Een stdio-server start per aanroep (initialize, één `tools/list` of `tools/call`, stoppen); een http-server wordt vanaf de projectcomputer aangeroepen. De sleutels van het geheim komen in de omgeving van de stdio-server en vullen `${SLEUTEL}` in headers; de app stuurt geen waarden mee en leest ze niet.
- **Geen aparte gateway met warme processen** (afwijking van het plan): per aanroep starten is eenvoudiger en houdt niets draaiend; de prijs is een koude start per aanroep (een `npx`-server ~1-3 s). De tools-lijst wordt bewaard (`McpServer.tools`), dus een beurt start zonder de servers te raadplegen. Een warme gateway kan later als het te traag blijkt.
- **Chatbots en coding-bots via één pad.** Chatbots krijgen de tools als `mcp__<server>__<tool>` in `tools.definitions`; coding-bots krijgen dezelfde tools via de MCP-server van de bridge (in Claude Code `mcp__teambots__mcp__<server>__<tool>`). Goedkeuring, eigenaar-filter, maskering en logboek zitten daardoor op één plek (`mcp_client.execute`).
- **Per tool aan/uit en lezen/schrijven.** Nieuwe tools staan aan; *lezen* alleen als de server ze `readOnlyHint` geeft, anders *schrijven*. Lezen gaat zonder goedkeuring, schrijven vraagt goedkeuring zoals `run_command` (besluit 005, ook "Altijd toestaan" en auto-approve). Een eigenaar kan dat per tool aanpassen; de keuzes blijven bij vernieuwen staan.
- **Alleen voor de eigenaar (standaard aan).** De tools van zo'n server zijn er alleen in beurten waarin de eigenaar van de server degene is die handelt (besluit 004). Zo leest niemand anders via een bot iemands persoonlijke mail.
- **Logboek:** elke aanroep krijgt een rij in `McpCall` (server, tool, bot, persoon, uitkomst, duur), zonder argumenten of uitvoer. Eigenaars zien de laatste 100 onder *Logboek*.
- Uitvoer gaat door de bestaande maskering van geheimen en is begrensd op 20.000 tekens; per beurt maximaal 80 MCP-tools.

## Gevolgen
- *Alleen voor de eigenaar* is een afscherming in TeamBots, geen afscherming op de projectcomputer: het geheimbestand is daar voor alle bots leesbaar (besluit 024). Voor echt persoonlijke koppelingen blijft een apart account het veiligst.
- Alleen eigenaars van het project voegen servers toe, omdat een stdio-commando op de projectcomputer draait.
- Nog niet gebouwd: de knop *Koppelen* voor OAuth (Google), presets zoals workspace-mcp, generieke MCP-OAuth voor remote servers, resources en prompts van servers (alleen tools nu), afbeeldingen in tool-uitvoer (komen als tekst `[image …, niet getoond]`).
