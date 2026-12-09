# MCP-servers voor bots (MCP-client)

Bots van een project kunnen tools gebruiken van externe MCP-servers: kant-en-klare koppelingen met diensten als GitHub, Gmail, Drive of een eigen server. Een eigenaar van het project voegt een server toe onder Context › Connectors › MCP-servers; chatbots en coding-bots krijgen dan de tools die hij aanzet. Deze spec is voor eigenaars die servers toevoegen, voor leden die willen weten wat hun bots daarmee kunnen, en voor wie het onderdeel onderhoudt. Het omgekeerde, assistenten die TeamBots als MCP-server gebruiken, staat in [mcp.md](mcp.md).

## Waarom

- **Niet zelf nabouwen wat al bestaat.** @koen wilde dat een bot zijn Gmail en Drive kon lezen. Inloggen via de browser van de projectcomputer liep vast (Google blokkeert geautomatiseerde browsers), en een eigen tool met IMAP of de Google-API's ([6491], [6493], [6495]) wees hij af: "neen dit gaan we niet bouwen, is er geen mcp voor drive en google mail?" (chat *mcp client*, [6596]). Voor zulke diensten bestaan MCP-servers; TeamBots moest ze kunnen gebruiken, ook voor coding-bots ([6618]) ([besluit 027](../decisions/027-mcp-client.md)).
- **Servers draaien op de projectcomputer, niet in de app.** Zo blijven inloggegevens waar alles van de bots al staat (een projectgeheim, [besluit 024](../decisions/024-projectgeheimen.md)), en draait een willekeurig `npx`-commando nooit in het proces van de app.
- **Per aanroep starten in plaats van een warme gateway.** Het plan noemde een gateway die servers warm houdt ([6644]). Gebouwd is de eenvoudigere variant: een stdio-server start per aanroep en stopt daarna. Niets blijft draaien; de prijs is een koude start (een `npx`-server 1 tot 3 seconden). De lijst met tools wordt bewaard, zodat een beurt start zonder servers te raadplegen ([8424]).
- **Eén pad voor chatbots en coding-bots.** Beide krijgen dezelfde tools via dezelfde uitvoerfunctie, zodat goedkeuring, eigenaar-filter, maskering van geheimen en logboek op één plek zitten.
- **Lezen zonder goedkeuring, schrijven met.** Zoals bij de eigen tools: een tool die alleen leest, mag zonder kaart; een tool die iets kan veranderen vraagt goedkeuring ([besluit 005](../decisions/005-goedkeuringsniveaus.md)). Een nieuwe tool is alleen *lezen* als de server dat zelf zegt (`readOnlyHint`).
- **Persoonlijke koppelingen afschermen.** Met *Alleen voor de eigenaar* (standaard aan) zijn de tools er alleen als wie de server toevoegde de bot aanspreekt, zodat niemand anders via een bot iemands mail leest ([6644], punt 5). Dat is een afscherming binnen TeamBots, geen afscherming op de projectcomputer.
- **Alleen eigenaars voegen toe**, omdat een stdio-commando op de projectcomputer draait.

## Wat het doet

### Een server toevoegen (Context › Connectors › MCP-servers)

Elk lid ziet de lijst: naam, commando of URL, het geheim, van wie hij is, voor wie de tools zijn, het aantal tools en een eventuele fout. Alleen een eigenaar van het project ziet *Nieuwe MCP-server*, *Vernieuwen*, *Wijzigen*, *Verwijderen* en *Logboek*, en kan tools aan- of uitzetten.

| Veld | Betekenis |
|---|---|
| Naam | `[a-z0-9][a-z0-9-]{0,19}`, uniek per project, niet te wijzigen. Tools heten `mcp__<naam>__<tool>`; tekens buiten `A-Z a-z 0-9 _ -` worden `_`, en de naam wordt na 64 tekens afgekapt |
| Type | `stdio`: een commando op de projectcomputer, gesplitst zoals een shell doet (bijvoorbeeld `npx -y @modelcontextprotocol/server-everything`). `http`: een `http(s)`-URL (streamable HTTP) |
| Headers | alleen bij `http`, één per regel. `${SLEUTEL}` wordt de waarde uit het geheim; de app bewaart en toont alleen het sjabloon. Namen alleen letters, cijfers en `-`; geen regeleinden in waarden |
| Geheim | optioneel, de naam van een geheim onder Instellingen > Geheimen; het moet bestaan. Een stdio-server krijgt alle sleutels van dat geheim in zijn omgeving |
| Alleen voor de eigenaar | standaard aan; de tools zijn er alleen als de eigenaar van de server de bot aanspreekt |
| Aan | uit = de tools zijn voor niemand beschikbaar |

Bij *Opslaan* (`PUT /api/projects/{id}/mcp-servers/{naam}`) en *Vernieuwen* haalt de app de tools op met `tools/list` (alle pagina's, maximaal 20, time-out 180 s voor een eerste `npx`-download). Mislukt dat, dan wordt de server toch bewaard met de fout erbij, zodat de eigenaar het commando of het geheim kan verbeteren. Per tool bewaart de app naam, beschrijving (max 1000 tekens), invoerschema en `readOnlyHint`. Keuzes per tool blijven bij vernieuwen staan; een nieuwe tool staat aan, op *lezen* als de server `readOnlyHint` geeft en anders op *schrijven*. Wie een server aanmaakt, wordt de eigenaar; wijzigt een andere projecteigenaar hem later, dan blijft de oorspronkelijke eigenaar staan.

Elke wijziging stuurt het event `mcp_servers`; open Instellingen-pagina's laden de lijst opnieuw.

### Wat een bot krijgt

1. Bij het samenstellen van de tools voor een beurt (`tools.definitions` voor chatbots, `bridge._definitions` voor coding-bots) voegt de app de tools toe van servers die aan staan en die deze persoon mag gebruiken (niet *alleen voor de eigenaar*, of de aanspreker is de eigenaar). Alleen tools die aan staan, maximaal 80 per beurt over alle servers, met de beschrijving "[MCP-server <naam>] …".
2. Een chatbot ziet ze als `mcp__<server>__<tool>`; een coding-bot via de MCP-server van de bridge, in Claude Code als `mcp__teambots__mcp__<server>__<tool>`.
3. Roept de bot een tool aan, dan controleert `mcp_client.execute` opnieuw of de tool bestaat, aan staat en van deze persoon mag zijn; anders "fout: tool … is niet beschikbaar (uitgezet, of van een andere eigenaar)".

Goedkeuring (alleen met `TB_APPROVALS=1`): *lezen* nooit; *schrijven* zoals `run_command`: een kaart voor de aanspreker, tenzij de bot automatisch goedkeurt of de persoon eerder *Altijd toestaan* koos. Coding-bots: Claude Code laat de eigen toestemmingsvraag voor `mcp__teambots__*` door, en de bridge vraagt zelf goedkeuring volgens dezelfde regels. Bij een beurt die met spraak is gestart, en zonder `TB_APPROVALS`, is alles toegestaan.

### Een aanroep

1. De app start op de projectcomputer `python3 -I -c <CLIENT>` en geeft het verzoek als JSON op stdin: type, commando of URL en headers, het pad van het geheimbestand, `list` of `call`, tool, argumenten en time-out.
2. Het script leest het geheimbestand (`/workspace/.secrets/<naam>.env`, regels `SLEUTEL=waarde`) en print aan het eind één regel `TBMCP:{"ok": …}` of `TBMCP:{"error": …}`. Waarden van het geheim worden nooit geprint.
3. **stdio**: het script start de server in een eigen procesgroep met de sleutels in de omgeving, doet `initialize` (protocol 2025-06-18), `notifications/initialized` en dan `tools/list` of `tools/call`. Een `ping` van de server krijgt antwoord, andere verzoeken van de server krijgen "not supported". Daarna wordt de hele procesgroep gestopt. De stderr van de server gaat niet mee (die kan geheimen loggen), behalve de laatste regels bij een fout.
4. **http**: `POST` met `Accept: application/json, text/event-stream`; de server mag antwoorden als JSON of als SSE. `Mcp-Session-Id` en `MCP-Protocol-Version` gaan mee na `initialize`. Een HTTP-fout of onbereikbare server wordt een foutmelding.
5. Time-out van een aanroep: 300 s.

De uitkomst voor de bot:
- tekstdelen samengevoegd; `resource` als zijn tekst (of `[bron <uri>]`); `resource_link` als `[link naam: uri]`; andere typen (zoals afbeeldingen) als `[type mime, niet getoond]`; zonder tekst de `structuredContent` als JSON;
- `isError` van de server wordt `fout: …`;
- maximaal 20.000 tekens, daarna "… (n tekens, ingekort)";
- bij chatbots daarna gemaskeerd voor de waarden van projectgeheimen voordat het model of de chat het ziet; bij coding-bots worden de stap in de chat en de herleiding gemaskeerd, maar gaat de uitvoer ongemaskeerd naar Claude Code (de bridge maskeert niet; niet verder geverifieerd).

### Logboek

Elke aanroep wordt een rij in `McpCall`: server, tool, bot, beurt, persoon, uitkomst (`ok`, `error`, `unavailable`), een korte fout (gemaskeerd) en de duur. Argumenten en uitvoer worden niet bewaard. Eigenaars zien de laatste 100 onder *Logboek* (`GET /api/projects/{id}/mcp-calls`). De volledige argumenten en uitvoer staan, zoals bij elke toolcall, 7 dagen in de herleiding ([herleidbaarheid.md](herleidbaarheid.md)).

### Endpoints

| Endpoint | Wie | Doet |
|---|---|---|
| `GET /api/projects/{id}/mcp-servers` | lid | servers met tools, eigenaar, fout, `can_edit` |
| `PUT /api/projects/{id}/mcp-servers/{naam}` | eigenaar | toevoegen of wijzigen, daarna tools ophalen |
| `POST /api/projects/{id}/mcp-servers/{naam}/refresh` | eigenaar | tools opnieuw ophalen |
| `PATCH /api/projects/{id}/mcp-servers/{naam}/tools/{tool}` | eigenaar | `enabled`, `access` (`read`/`write`) |
| `DELETE /api/projects/{id}/mcp-servers/{naam}` | eigenaar | verwijderen |
| `GET /api/projects/{id}/mcp-calls` | eigenaar | laatste 100 aanroepen |

## Regels en randgevallen

- **Rechten.** Lezen: elk lid. Toevoegen, wijzigen, tools instellen, vernieuwen, verwijderen en het logboek: eigenaar van het project (anders 403 of 404). Een niet-lid krijgt 404.
- **Alleen voor de eigenaar is geen geheimhouding.** Het geheimbestand op de projectcomputer is leesbaar voor alle bots, en via die bots voor iedereen die ze aanspreekt (`run_command`). Voor echt persoonlijke koppelingen blijft een apart account het veiligst ([besluit 027](../decisions/027-mcp-client.md)).
- **Netwerk.** Servers draaien in het netwerk van de projectcomputer: internet mag, maar de VNet, de VM, andere projectcomputers en Azure-metadata zijn afgeschermd ([../architecture/sandbox-en-netwerk.md](../architecture/sandbox-en-netwerk.md)). Een MCP-server in het interne netwerk is daardoor niet te bereiken.
- **Software.** De projectcomputer heeft Node en npm, dus `npx`-servers werken; een server die iets anders nodig heeft, moet dat zelf installeren of meebrengen.
- **Headers zijn zichtbaar voor elk lid.** De app toont de headers zoals ze zijn opgeslagen. Wie er een token letterlijk in zet in plaats van `${SLEUTEL}`, maakt het zichtbaar voor iedereen in het project en zet het onversleuteld in de database.
- **Eigenaar blijft bij wijzigen.** Een andere projecteigenaar kan het commando of de URL van een server *alleen voor de eigenaar* wijzigen; de tools draaien daarna nog steeds in de beurten van de oorspronkelijke eigenaar.
- **Naam wijzigen** kan niet; verwijderen en opnieuw toevoegen. Verwijderen wist ook de keuzes per tool.
- **Toolnamen** worden na 64 tekens afgekapt; twee tools die dan dezelfde naam krijgen, tellen als één (de eerste blijft).
- **Prompts en resources** van MCP-servers worden niet gebruikt; alleen tools.

## Configuratie

| Wat | Waar | Betekenis |
|---|---|---|
| MCP-servers | Context › Connectors › MCP-servers (per project) | zie boven |
| Geheimen | Instellingen > Geheimen | waarden voor `${SLEUTEL}` en de omgeving van stdio-servers |
| `TB_APPROVALS` | omgeving | of *schrijven* goedkeuringskaarten oplevert |

Er zijn geen eigen omgevingsvariabelen of Key Vault-secrets.

## Waar in de code

| Bestand | Wat |
|---|---|
| `app/mcp_client.py` | `CLIENT` (script op de projectcomputer), `refresh`, `definitions`, `find`, `approval_policy`, `execute`, `fn_name`, `server_argv`; constanten `LIST_TIMEOUT` (180), `CALL_TIMEOUT` (300), `MAX_TOOLS` (80), `RESULT_LIMIT` (20.000) |
| `app/api/mcp_servers.py` | de endpoints hierboven |
| `app/tools.py` | `definitions` (chatbots), `approval_policy`, `needs_approval` |
| `app/bridge.py` | `_definitions` (coding-bots) |
| `app/agent.py`, `app/coding.py` | maskering van tooluitvoer en stappen (`project_secrets.mask`) |
| `app/static/app.js` | `renderMcpServers`, `mcpEditor` |
| `app/db.py` | `McpServer` (naam, transport, argv, url, headers, secret, owner_only, enabled, owner_id, tools, error, tools_at), `McpCall` |
| Tests | `tests/test_mcp_client.py`, `tests/fake_mcp_server.py` |

## Geschiedenis en bronnen

| Commit | Datum | Onderwerp |
|---|---|---|
| `bc4b93b` | 29-11 | bots gebruiken externe MCP-servers (PR 97824, besluit 027) |

Chat *mcp client*: Google blokkeert de projectbrowser [6388]; Gmail via IMAP [6491], [6493]; Drive via OAuth [6495]; "niet bouwen, is er geen MCP" [6596]; bestaande MCP-servers [6605]; wens voor chat- en coding-bots [6618]; voorstel met gateway, eigenaar-filter en *Koppelen* [6644]; bouwopdracht zonder Gmail en Drive [8317]; opgeleverd, afwijking van het plan [8424]; live [8439]. Besluiten: [027](../decisions/027-mcp-client.md), [024](../decisions/024-projectgeheimen.md), [005](../decisions/005-goedkeuringsniveaus.md), [004](../decisions/004-handelen-namens-de-aanspreker.md).

## Open punten

- **Knop *Koppelen* voor OAuth** (Google-toestemming in de eigen browser, token naar de projectcomputer) en een **generieke MCP-OAuth** voor remote servers: niet gebouwd. Tot dan moet een token met de hand in een geheim.
- **Presets** voor veelgebruikte servers (zoals workspace-mcp voor Gmail en Drive, alleen lezen): niet gebouwd; Gmail en Drive zelf zijn bewust nog niet aangesloten ([8317]).
- **Warme gateway** voor snellere aanroepen: alleen als de koude start te traag blijkt.
- **Afbeeldingen in tooluitvoer** komen als `[image …, niet getoond]`; prompts en resources van servers worden niet gebruikt.
- **Op productie niet met een echte server getest** bij de oplevering ([8439]); lokaal wel met `@modelcontextprotocol/server-everything`.
- **Plan** `plans/mcp-client.md` stond in `/workspace` van het project, niet in deze repo.
