# MCP-server voor assistenten

Zie [besluit 022](../decisions/022-mcp-server-met-api-keys.md). Op `main` sinds 27-11 (PR 97703).

## Aansluiten
1. Maak in TeamBots een API-key aan (`/api/me/api-keys`, met je gewone login). Je ziet de key één keer.
2. Zet in je assistent een MCP-server: URL `https://<teambots>/mcp`, header `Authorization: Bearer tbk_…` (of `X-API-Key`).

## Tools (alle read-only)
| Tool | Geeft | Over `/api/v1` |
|---|---|---|
| `projects_list` | je projecten (id, naam) | `GET /projects` |
| `project_status` | open vragen, lopende beurten, wachtende goedkeuringen | `GET /projects/{id}/status` |
| `chats_list` | chats met laatste bericht en bezige bots | `GET /projects/{id}/chats` |
| `chat_read` | berichten van een chat, pagineren met `before_id` | `GET /projects/{id}/chats/{cid}/messages` |
| `chats_search` | zoeken in alle chats van een project | `GET /projects/{id}/search` |
| `my_open_items` | wat op jou wacht: vragen, goedkeuringen, mentions, taken | `GET /me/open-items` |
| `tasks_list` | bot-taken (wie, welke bot, welke chat, status) | `GET /projects/{id}/tasks` |
| `pr_status` | pull requests van de gekoppelde repo's, met jouw account | `GET /projects/{id}/pull-requests` |

## API-keys
| Endpoint | Doet |
|---|---|
| `GET /api/me/api-keys` | je keys (zonder de key zelf) |
| `POST /api/me/api-keys` | nieuwe key: naam, scope `read`/`write`, geldigheid (standaard 90, max 365 dagen) |
| `DELETE /api/me/api-keys/{id}` | intrekken; werkt daarna nooit meer |

## Beveiliging (in volgorde)
1. Origin moet in `TB_MCP_ALLOWED_ORIGINS` staan (of de eigen origin) als de browser hem meestuurt.
2. Rate-limit per IP voor verzoeken zonder geldige key.
3. Key: bekend, niet ingetrokken, niet verlopen.
4. Rate-limit per key (`TB_MCP_RATE_PER_MINUTE`, standaard 60).
5. Per tool: scope van de key en lidmaatschap van het project.
6. Elke tekst in het resultaat gaat door `redact.py` (private keys, JWT's, GitHub-, OpenAI/Anthropic-, Slack-, AWS-, Google-keys, SAS, `password=` …).

Alles vanaf stap 2 komt in `McpAudit`. Zonder Key Vault-secret `teambots-mcp-key-pepper` (≥ 32 tekens) antwoordt `/mcp` met 503.

## Transport
MCP 2025-06-18 en 2025-03-26, streamable HTTP, stateless: één JSON-RPC-bericht per POST, één JSON-antwoord; notificaties krijgen 202; `GET`/`DELETE /mcp` geven 405.

## Nog niet gebouwd
OAuth voor assistenten die geen API-key kennen (PR 97711), schrijvende tools. Zie [voorstellen.md](voorstellen.md).
