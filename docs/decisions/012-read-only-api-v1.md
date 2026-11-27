# Besluit 012: een read-only API voor assistenten

- **Status:** gebouwd (Koen/Ralf, 25-11-2026, chat #30; PR 97679)
- **Code:** `app/api/v1.py`, `app/api/discovery.py`

## Besluit
- `/api/v1` is **alleen GET** (anders 405): projecten, projectstatus, chats en berichten, zoeken, taken, pull requests, meldingen, goedkeuringen, open items over projecten heen, items met stabiele id's (`q-`, `turn-`, `apr-`, `n-`, `p-`). Tijden in UTC met `Z`.
- Dezelfde login als de app; niet-lid krijgt 404.
- De API hergebruikt de logica van de app (72-uursregel, live beurten, ongelezen mentions, toegang); geen dubbele implementaties.
- Vindbaar voor agents: `/api/v1/openapi.json` (alleen v1), `/llms.txt`, `/.well-known/api-catalog` (RFC 9727), `robots.txt`, Link-headers en `<link>` in de HTML-head.
- **Swagger UI standaard uit** (`TB_ENABLE_DOCS=1` zet `/api/v1/docs` aan). De docs van de hele app blijven uit.

## Vervolg
Opgelost in [022](022-mcp-server-met-api-keys.md): persoonlijke API-keys en een MCP-server op `/mcp`. Sinds PR 97711 ook OAuth en de schrijftool `chat_post`.
