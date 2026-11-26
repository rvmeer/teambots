# Read-only API v1

Zie [besluit 012](../decisions/012-read-only-api-v1.md). Status: PR 97679 (controleer of hij op `main` staat).

| Endpoint | Geeft |
|---|---|
| `GET /api/v1/projects` | je projecten |
| `GET /api/v1/projects/{id}/status` | open acties en wachtende goedkeuringen |
| `GET /api/v1/me/notifications` | ongelezen mentions en kaarten (`?include_read=true` voor alles) |
| `GET /api/v1/me/approvals` | goedkeuringen die op jou wachten |
| `GET /api/v1/projects/{id}/{actions\|approvals\|notifications}/{itemId}` | één item, ook als het gesloten is |

- Elk item heeft dezelfde velden (`title`, `summary`, `channel`, `since`, `from`, `waiting_on`, `status` open/closed, `outcome`, `url`, `api_url`); elk antwoord een `generated_at`.
- Een "open actie" = een open vraag van een bot aan een persoon of een bot die bezig is.
- Vindbaarheid: `/api/v1/openapi.json`, `/llms.txt`, `/.well-known/api-catalog`, `robots.txt`, Link-headers. Swagger op `/api/v1/docs` alleen met `TB_ENABLE_DOCS=1`.
