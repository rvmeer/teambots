# Read-only API v1

Zie [besluit 012](../decisions/012-read-only-api-v1.md). Op `main` sinds 27-11. Externe assistenten gebruiken dezelfde logica via de [MCP-server](mcp.md). Alle endpoints staan in het [endpoint-overzicht](../architecture/endpoints.md).

| Endpoint | Geeft |
|---|---|
| `GET /api/v1/projects` | je projecten |
| `GET /api/v1/projects/{id}/status` | open acties en wachtende goedkeuringen |
| `GET /api/v1/me/notifications` | ongelezen mentions en kaarten (`?include_read=true` voor alles) |
| `GET /api/v1/me/approvals` | goedkeuringen die op jou wachten |
| `GET /api/v1/projects/{id}/{actions\|approvals\|notifications}/{itemId}` | één item, ook als het gesloten is |
| `GET /api/v1/projects/{id}/chats` | chats met laatste bericht en bezige bots |
| `GET /api/v1/projects/{id}/chats/{cid}/messages` | berichten, pagineren met `before_id` |
| `GET /api/v1/projects/{id}/chats/{cid}/info` | intentie, notities en resultaten van een chat (MCP: `chat_info`) |
| `GET /api/v1/projects/{id}/search` | zoeken in chats |
| `GET /api/v1/me/open-items` | alles wat op jou wacht, één of alle projecten |
| `GET /api/v1/projects/{id}/tasks` | bot-taken |
| `GET /api/v1/projects/{id}/pull-requests` | PR's van de gekoppelde repo's (jouw account) |

- Elk item heeft dezelfde velden (`title`, `summary`, `channel`, `since`, `from`, `waiting_on`, `status` open/closed, `outcome`, `url`, `api_url`); elk antwoord een `generated_at`.
- Elk item heeft ook een webpagina op hetzelfde pad zonder `/api/v1`; die opent de chat (eerst inloggen als dat nodig is).
- Berichten hebben een veld `via`: de herkomst als een assistent het via MCP plaatste ([mcp.md](mcp.md)), anders `null`.
- Een "open actie" = een open vraag van een bot aan een persoon of een bot die bezig is.
- Vindbaarheid: `/api/v1/openapi.json`, `/llms.txt`, `/.well-known/api-catalog`, `robots.txt`, Link-headers. Swagger op `/api/v1/docs` alleen met `TB_ENABLE_DOCS=1`.
