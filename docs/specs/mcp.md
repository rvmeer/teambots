# MCP-server voor assistenten

Zie [besluit 022](../decisions/022-mcp-server-met-api-keys.md). API-keys en leestools op `main` sinds 27-11 (PR 97703); OAuth en de schrijftool `chat_post` sinds 27-11 (PR 97711). Code: `app/mcp/` (`server.py`, `tools.py`, `keys.py`, `oauth.py`, `redact.py`).

## Aansluiten
Twee manieren:
- **API-key:** maak in TeamBots een key aan (`/api/me/api-keys`, met je gewone login). Je ziet de key één keer. Zet in je assistent een MCP-server met URL `https://<teambots>/mcp` en header `Authorization: Bearer tbk_…` (of `X-API-Key`).
- **OAuth** (bijv. de custom connectors van Grok): geef alleen de URL `https://<teambots>/mcp`. De assistent vindt de OAuth-endpoints zelf, je logt in met je gewone Microsoft-login en geeft toestemming op een pagina van TeamBots.

## Tools
| Tool | Scope | Geeft / doet | Over `/api/v1` |
|---|---|---|---|
| `projects_list` | read | je projecten (id, naam) | `GET /projects` |
| `project_status` | read | open vragen, lopende beurten, wachtende goedkeuringen | `GET /projects/{id}/status` |
| `chats_list` | read | chats met laatste bericht en bezige bots | `GET /projects/{id}/chats` |
| `chat_read` | read | berichten van een chat, pagineren met `before_id`; met `via` | `GET /projects/{id}/chats/{cid}/messages` |
| `chats_search` | read | zoeken in alle chats van een project | `GET /projects/{id}/search` |
| `my_open_items` | read | wat op jou wacht: vragen, goedkeuringen, mentions, taken | `GET /me/open-items` |
| `tasks_list` | read | bot-taken (wie, welke bot, welke chat, status) | `GET /projects/{id}/tasks` |
| `pr_status` | read | pull requests van de gekoppelde repo's, met jouw account | `GET /projects/{id}/pull-requests` |
| `chat_post` | write | plaatst een bericht in een chat, als jij | — (zelfde code als het invoerveld) |

Elke tool roept dezelfde functie aan als de app en draait als de eigenaar van de key of het token: je ziet precies wat je in de app ziet.

**`chat_post`** gaat door `api/chats.post_text`, net als typen in de app: auto-mention, `@bot` start die bot, een antwoord zonder `@` gaat naar de bot die iets vroeg. De server zet de herkomst in `Message.meta.via` (`source`, `credential`, `client` = naam van de key of OAuth-client); de client kan dat niet zetten of wijzigen. Bots zien de afzender als `Koen (via Grok)`. Niet mogelijk via MCP: goedkeuren, verwijderen, instellingen wijzigen. Limiet: `TB_MCP_WRITES_PER_MINUTE` (standaard 10) per key of grant.

## API-keys (`keys.py`)
| Endpoint | Doet |
|---|---|
| `GET /api/me/api-keys` | je keys (prefix, scope, verloop, laatste gebruik, status; nooit de key zelf) |
| `POST /api/me/api-keys` | nieuwe key: naam, scope `read`/`write`, geldigheid (standaard 90, max 365 dagen) |
| `DELETE /api/me/api-keys/{id}` | intrekken; werkt daarna nooit meer |

Keys beheren kan alleen met de gewone login, niet met een key. Maximaal 20 actieve keys per persoon. Opgeslagen wordt alleen een HMAC-SHA256 met een pepper uit Key Vault.

## OAuth (`oauth.py`)
TeamBots is de authorization server, alleen voor `/mcp`. Wie je bent komt uit de gewone Microsoft-login.

| Endpoint | Doet |
|---|---|
| `/.well-known/oauth-protected-resource/mcp` (RFC 9728) | `/mcp` zonder geldig token geeft 401 met een verwijzing hierheen |
| `/.well-known/oauth-authorization-server` (RFC 8414) | lijst van de endpoints |
| `POST /oauth/register` (RFC 7591) | alleen publieke clients; redirect-URI https op een host uit `TB_OAUTH_REDIRECT_ALLOWLIST` (standaard `grok.com,x.ai,localhost`); voor localhost/127.0.0.1 mag ook http. Nooit goedgekeurde clients verdwijnen na 24 uur. 10 per IP per minuut |
| `GET`/`POST /oauth/authorize` | authorization code, alleen PKCE S256, exacte redirect-URI. Toestemmingspagina (door de server gemaakt) toont client, terugkeer-host en scope; het formulier is 10 minuten geldig |
| `POST /oauth/token` | code → access token `tbo_…` (1 uur) + refresh token `tbr_…` (30 dagen). Refresh roteert beide; een oud refresh token of hergebruikte code trekt de hele grant in. 30 per IP per minuut |
| `POST /oauth/revoke` (RFC 7009) | token intrekken |
| `GET`/`DELETE /api/me/oauth-grants[/{id}]` | apps met toegang bekijken en intrekken (alleen gewone login) |

Scopes `read` en `write` (write omvat read); zonder scope krijgt een client read. Tokens worden als HMAC met dezelfde pepper opgeslagen. Een OAuth-token doorloopt in `/mcp` dezelfde controles als een API-key.

## Beveiliging (in volgorde)
1. Origin moet de eigen origin zijn of in `TB_MCP_ALLOWED_ORIGINS` staan, als de browser hem meestuurt (anders 403).
2. Rate-limit per IP voor verzoeken zonder geldige key of token (`TB_MCP_AUTH_FAILURES_PER_MINUTE`, standaard 10).
3. Key of token: bekend, niet ingetrokken, niet verlopen (anders 401 met `WWW-Authenticate`).
4. Rate-limit per key of grant (`TB_MCP_RATE_PER_MINUTE`, standaard 60); 429 met `Retry-After`.
5. Per tool: scope (een read-key ziet de write-tools niet eens) en lidmaatschap van het project.
6. Elke tekst in het resultaat gaat door `redact.py` (private keys, JWT's, tokens en API-keys, SAS, `password=`, credentials in URL's …).

Alles vanaf stap 2 komt in `McpAudit` (met `oauth_grant_id` bij OAuth). Zonder Key Vault-secret `teambots-mcp-key-pepper` (≥ 32 tekens) antwoordt `/mcp` met 503 en kun je geen keys maken; een andere pepper maakt alle keys en tokens ongeldig.

## Transport
MCP 2025-06-18 en 2025-03-26, streamable HTTP, stateless: één JSON-RPC-bericht per POST, één JSON-antwoord; notificaties krijgen 202; `GET`/`DELETE /mcp` geven 405.

Testen: `npx @modelcontextprotocol/inspector --cli https://<host>/mcp --transport http --header "Authorization: Bearer tbk_..." --method tools/list`.

## Nog niet gebouwd
Meer schrijvende tools (goedkeuren, taken) en meerdere identity providers. Zie [voorstellen.md](voorstellen.md).
