# MCP-server voor assistenten

TeamBots heeft op `/mcp` een MCP-server (Model Context Protocol) waarmee een externe assistent, zoals Grok in de auto of op grok.com, namens een persoon kan lezen wat er in TeamBots speelt en berichten kan plaatsen. Toegang gaat met een persoonlijke API-key of via OAuth met de gewone Microsoft-login. Deze spec is voor wie een assistent koppelt en voor wie de server beheert of beveiligt. Dit is iets anders dan de `/mcp` van de bridge, die alleen coding-bots binnen de projectcomputer gebruiken, en dan [mcp-client.md](mcp-client.md), waarin bots zelf externe MCP-servers gebruiken.

## Waarom

- **Een assistent heeft geen browsersessie.** De read-only API ([api-v1.md](api-v1.md)) vraagt de sessiecookie van de app. @koen wilde vanuit Grok vragen "wat staat er voor mij open?" ([besluit 022](../decisions/022-mcp-server-met-api-keys.md); chat *mcp + oauth*, [3460]). MCP is het protocol dat zulke assistenten spreken; de Tesla-versie van Grok kan een MCP-server inmiddels rechtstreeks aanspreken ([4987]).
- **Dunne laag over `/api/v1`.** Elke tool roept dezelfde functie aan als het bijbehorende endpoint, als de eigenaar van de key of het token. Er is geen tweede implementatie van toegang of logica: een assistent ziet precies wat die persoon in de app ziet.
- **Eerst API-keys, daarna OAuth.** Keys waren het snelst. Al bij de oplevering bleek dat de custom connectors van grok.com OAuth verwachten ([3618]); @koen besloot daarom ook OAuth te bouwen ([3915]).
- **TeamBots als eigen OAuth-server, alleen voor `/mcp`.** Twee soorten OAuth zijn uitgezocht ([2923]): inloggen via meerdere identity providers (Google, GitHub, andere Entra-tenants) en TeamBots als authorization server voor externe apps. Het eerste is groot werk (DevOps-token loskoppelen van de login, een `Identity`-tabel, risico's bij multi-tenant) en is buiten scope gebleven; voor ICT is alleen Entra gewenst, identity providers per omgeving horen later bij een admin ([2984]). Gekozen: TeamBots geeft zelf tokens uit voor `/mcp`, wie je bent komt uit de bestaande Microsoft-login ([3922]).
- **Herkomst afgedwongen door de server.** Voor berichten via een assistent wilde @koen een echt herkomstlabel, niet iets wat een app zelf meestuurt ([2864], voorstel [2919]). Het label hoort bij de credential (de naam van de key of de OAuth-client) en de server zet het; bots zien "Naam (via Grok)" en weten dat het van een assistent komt, mogelijk uit spraak.
- **Schrijven, maar beperkt.** Alleen lezen was "wel erg weinig, ik wil ook kunnen posten" ([3970]). Er is één schrijftool, `chat_post`, die precies doet wat typen in de app doet. Goedkeuren, verwijderen en instellingen wijzigen kan niet via MCP: een verkeerd verstane spraakopdracht mag niet ongezien iets goedkeuren ([4101]).
- **Vaste lijst voor redirect-URI's.** Elke https-URI toestaan zou een kwaadwillende app laten aanmelden en via phishing toegang laten krijgen ([3923]). Daarom alleen hosts van een lijst.
- **Liever uit dan onveilig.** Zonder pepper in Key Vault zijn keys en tokens niet veilig op te slaan; de server antwoordt dan 503 in plaats van terug te vallen op iets zwakkers.
- **Afgewezen of geparkeerd:** een aparte overview-chat (vervangen door lees-tools voor bots en `my_open_items`, [2493]), taak-comments (`task_comment`, nog geen goed concept, [3915]) en een inbox-pagina (eerst ontwerp bespreken).

## Wat het doet

### Koppelen

**Met OAuth** (bijvoorbeeld een custom connector in Grok):
1. Geef in de assistent alleen de URL `https://<teambots>/mcp`; laat headers leeg.
2. De assistent doet een `POST /mcp` zonder token en krijgt 401 met `WWW-Authenticate: Bearer … resource_metadata="https://<teambots>/.well-known/oauth-protected-resource/mcp"`.
3. Uit die metadata vindt hij `/.well-known/oauth-authorization-server`, meldt zich aan via `/oauth/register` en opent `/oauth/authorize`.
4. Niet ingelogd: eerst de Microsoft-login, daarna terug. Dan volgt een toestemmingspagina van TeamBots: welke app, op wiens naam, wat hij mag (lezen; bij `write` ook berichten plaatsen, "gemarkeerd als via <app>", maar niet goedkeuren, verwijderen of instellingen wijzigen) en naar welke host je teruggaat. *Toestaan* of *Weigeren*.
5. De assistent wisselt de code in voor een access token (`tbo_…`, 1 uur) en een refresh token (`tbr_…`, 30 dagen) en roept daarmee `/mcp` aan.

**Met een API-key** (scripts, assistenten met een header):
1. Maak een key met de gewone login: `POST /api/me/api-keys` met `name`, `scope` (`read` of `write`) en `expires_days` (standaard 90, maximaal 365). De key (`tbk_…`) staat alleen in dit antwoord.
2. Zet in de assistent de header `Authorization: Bearer tbk_…` (of `X-API-Key: tbk_…`).

Testen: `npx @modelcontextprotocol/inspector --cli https://<host>/mcp --transport http --header "Authorization: Bearer tbk_..." --method tools/list`. Zonder header doorloopt Inspector zelf de OAuth-flow.

### Tools

| Tool | Scope | Doet | Zelfde functie als |
|---|---|---|---|
| `projects_list` | read | je projecten (id, naam); begin hier | `GET /api/v1/projects` |
| `project_status` | read | open vragen, bezige bots, wachtende goedkeuringen | `GET …/status` |
| `chats_list` | read | chats met laatste bericht en bezige bots; `include_archived` | `GET …/chats` |
| `chat_read` | read | tekstberichten, oudste eerst, `before_id`, `limit` (max 100), met `via` | `GET …/chats/{cid}/messages` |
| `chats_search` | read | zoeken (1 tot 200 tekens), `chat_id`, `include_archived`, `limit` (max 50) | `GET …/search` |
| `my_open_items` | read | wat op jou wacht: vragen, goedkeuringen, mentions, taken; één of alle projecten | `GET /api/v1/me/open-items` |
| `tasks_list` | read | bot-taken, `status` `open`/`recent`/`all` | `GET …/tasks` |
| `pr_status` | read | pull requests van de gekoppelde repo's, met jouw account | `GET …/pull-requests` |
| `chat_post` | write | plaatst een bericht (max 8000 tekens) in een chat, als jij | `chats.post_text`, net als het invoerveld |

- Elke tool beschrijft zijn argumenten als JSON-schema; onbekende argumenten worden geweigerd. Annotaties: `readOnlyHint` voor leestools, nooit `destructiveHint`, `openWorldHint` alleen voor `pr_status` (die gaat naar Azure DevOps of GitHub).
- Het resultaat is JSON, als tekst en als `structuredContent`. Een fout (geen lid, verkeerde argumenten, time-out van 30 s, interne fout) komt terug als toolresultaat met `isError: true` en een korte Nederlandse tekst, nooit met een stacktrace.
- `tools/list` toont alleen de tools die de scope toelaat: een read-key ziet `chat_post` niet.

**`chat_post`** gedraagt zich als typen in de app: automatische mention, `@bot` start die bot, een antwoord zonder `@` gaat naar de bot die jou in die chat iets vroeg. In een gearchiveerde chat kan het niet (409). De server zet `Message.meta.via` met `source: mcp`, het soort credential, `client` (de naam van de key of de OAuth-client) en het id van key of grant; de client kan dat niet meesturen of wijzigen. Bots zien de afzender als "Naam (via Grok)"; `chat_read` en de API geven `via` terug. Het antwoord noemt welke bots gestart zijn en de link naar het bericht.

### Transport

MCP-protocolversies 2025-06-18 en 2025-03-26, streamable HTTP, stateless: één JSON-RPC-bericht per `POST`, één JSON-antwoord, geen SSE en geen sessie-id. Ondersteund: `initialize` (met korte instructies), `ping`, `tools/list`, `tools/call`. Notificaties en antwoorden van de client krijgen 202. `GET` en `DELETE /mcp` geven 405 met `Allow: POST`. Een onbekende `MCP-Protocol-Version`-header geeft 400; een body boven 64 KB 413.

### Beveiliging, in de volgorde waarin een verzoek ze tegenkomt

1. **Origin.** Stuurt de browser een `Origin` mee, dan moet die de eigen origin zijn of in `TB_MCP_ALLOWED_ORIGINS` staan, anders 403 (tegen DNS-rebinding: een webpagina kan de server niet via iemands browser aansturen). Verzoeken zonder `Origin` (servers, apps) gaan door.
2. **Ingericht?** Zonder Key Vault-secret `teambots-mcp-key-pepper` (minstens 32 tekens): 503.
3. **Credential.** Een API-key of OAuth-access-token dat bestaat, niet is ingetrokken en niet is verlopen (een OAuth-token ook alleen voor deze `/mcp`). Zo niet: eerst de limiet per IP voor mislukte pogingen (`TB_MCP_AUTH_FAILURES_PER_MINUTE`, standaard 10; daarna 429), dan 401 met de `WWW-Authenticate`-header.
4. **Limiet per key of grant** (`TB_MCP_RATE_PER_MINUTE`, standaard 60): 429 met `Retry-After: 60`.
5. **Per tool:** de scope moet de tool toestaan (`write` omvat `read`), de argumenten moeten kloppen, schrijftools hebben een eigen limiet (`TB_MCP_WRITES_PER_MINUTE`, standaard 10 per key of grant), en de tool controleert lidmaatschap van het project zoals de app (anders "Project niet gevonden").
6. **Redactie.** Elke tekst in het resultaat, ook sleutels in JSON, gaat door `redact.py`: private keys, `tbk_`-keys, JWT's, GitHub-tokens, OpenAI- en Anthropic-keys, Slack-tokens, AWS- en Google-keys, Azure-storage-sleutels en SAS-handtekeningen, `Bearer …`, `gebruiker:wachtwoord@` in URL's en waarden achter `password=`, `secret:`, `token=` en dergelijke worden `[verborgen]`. Chatberichten zijn vrije tekst; iemand kan daar een token geplakt hebben.

**Audit.** Een geweigerde origin en elk verzoek vanaf stap 3 (ongeldige key, limiet, `initialize`, `tools/list`, elke `tools/call` met uitkomst `ok`, `denied`, `invalid`, `error` of `rate_limited`) komt in `McpAudit`: key of grant, persoon, IP, methode, tool, argumenten (geredigeerd, max 1000 tekens), uitkomst, detail en duur. `ping`, notificaties en de 429 van de IP-limiet worden niet vastgelegd.

### API-keys

| Endpoint | Doet |
|---|---|
| `GET /api/me/api-keys` | je keys: naam, prefix (eerste 10 tekens), scope, aangemaakt, verloopt, laatst gebruikt, ingetrokken, status (`active`, `expired`, `revoked`); nooit de key zelf |
| `POST /api/me/api-keys` | nieuwe key; maximaal 20 actieve per persoon (409); 503 zonder pepper |
| `DELETE /api/me/api-keys/{id}` | intrekken; daarna werkt hij nooit meer |

Een key is `tbk_` plus 43 willekeurige tekens. Alleen een HMAC-SHA256 met de pepper staat in de database, zodat de database alleen niet genoeg is om een key te gebruiken of te herkennen. Beheer kan alleen met de gewone login, niet met een key.

### OAuth

| Endpoint | Doet |
|---|---|
| `/.well-known/oauth-protected-resource[/mcp]` (RFC 9728) | resource `…/mcp`, de authorization server, scopes `read` en `write`, alleen via header |
| `/.well-known/oauth-authorization-server[/mcp]` (RFC 8414) | de endpoints; alleen `code`, `authorization_code` en `refresh_token`, PKCE `S256`, publieke clients, `iss` in het antwoord |
| `POST /oauth/register` (RFC 7591) | client aanmelden: 1 tot 5 redirect-URI's, alleen `token_endpoint_auth_method: none`; naam uit `client_name` (max 80 tekens) of de host. 10 per IP per minuut |
| `GET /oauth/authorize` | controleert client, exacte redirect-URI, PKCE S256, `resource` (moet `…/mcp` zijn) en scope; toont de toestemmingspagina |
| `POST /oauth/authorize` | verwerkt *Toestaan* of *Weigeren*; geeft een code (`tba_…`, 10 minuten, één keer bruikbaar) met `state` en `iss` |
| `POST /oauth/token` | code of refresh token naar tokens; 30 per IP per minuut |
| `POST /oauth/revoke` (RFC 7009) | access of refresh token intrekken; antwoordt altijd 200 |
| `GET /api/me/oauth-grants`, `DELETE /api/me/oauth-grants/{id}` | apps met toegang: naam, terugkeer-hosts, scope, data, status; intrekken. Alleen gewone login |

Regels:
- **Redirect-URI's**: https op een host uit `TB_OAUTH_REDIRECT_ALLOWLIST` of een subdomein daarvan (standaard `grok.com`, `x.ai`, `localhost`). Voor `localhost` en `127.0.0.1` mag http of https, als `localhost` op de lijst staat. Geen fragment, geen gebruikersnaam of wachtwoord, max 500 tekens.
- **Fouten voordat de redirect-URI geverifieerd is** (onbekende client, URI hoort niet bij de client) toont de server op een eigen pagina; daarna gaan fouten als `error=` terug naar de client. Nooit naar een ongecontroleerd adres.
- **Toestemmingspagina**: door de server gemaakt (niet in `app/static`), met `X-Frame-Options: DENY`, een strikte CSP, `no-store` en `no-referrer`. Het formulier draagt een HMAC over de gebruiker, de parameters en de tijd; het is 10 minuten geldig en alleen voor die gebruiker.
- **Scope**: geen scope = `read`; `write` alleen als erom gevraagd is; een onbekende scope geeft `invalid_scope`.
- **Hergebruik = diefstal**: een code die voor de tweede keer wordt ingewisseld, of een oud refresh token na rotatie, trekt de hele grant in.
- **Opruimen**: een client die nooit toestemming kreeg, verdwijnt na 24 uur; oude codes na een dag.
- Tokens worden opgeslagen als HMAC met dezelfde pepper. In `/mcp` doorloopt een OAuth-token dezelfde stappen als een API-key.

## Regels en randgevallen

- **Zonder login bereikbaar**: `POST /mcp` (geeft zonder credential 401 met de verwijzing), `GET`/`DELETE /mcp` (405), de twee `/.well-known/oauth-*`-documenten, `/oauth/register`, `/oauth/token`, `/oauth/revoke` en `GET /oauth/authorize` (die zonder sessie naar de login stuurt). Gegevens komen alleen met een geldige key of token.
- **Een assistent ziet wat de persoon ziet**: alleen projecten waar die lid van is, geen verwijderde chats, gearchiveerde chats alleen op verzoek. Archiveert iemand een project of verliest hij het lidmaatschap, dan stopt de toegang via MCP vanzelf.
- **Wat schrijven betekent**: met `write` kan een assistent via `@bot` bots aan het werk zetten op naam van de persoon, met diens DevOps- of GitHub-token. Met goedkeuringen uit (de standaard in de code) gebeurt dat zonder kaart. Alles staat in de audit en bots zien de herkomst.
- **Wisselen van pepper** maakt alle API-keys, OAuth-tokens en codes ongeldig. Kies hem één keer.
- **Pepper later toegevoegd**: de app probeert de secret opnieuw zolang hij ontbreekt, dus aanzetten werkt zonder herstart.
- **Proxy**: Caddy stuurt alles behalve `/drawio/` naar de app, dus `/mcp`, `/oauth/*` en `/.well-known/*` komen vanzelf aan. `TB_PUBLIC_URL` moet de publieke https-URL zijn: het adres van de OAuth-server en van de resource worden daarvan afgeleid.
- **Clientnaam**: de naam op de toestemmingspagina en in het via-label kiest de client zelf bij het aanmelden; alleen de terugkeer-host is door TeamBots gecontroleerd.

## Configuratie

| Wat | Waar | Standaard |
|---|---|---|
| `teambots-mcp-key-pepper` | Key Vault | geen; zonder: 503. Minstens 32 tekens; `deploy.sh` maakt hem bij een volledige uitrol, niet met `TB_APP_ONLY=1` |
| `TB_MCP_ALLOWED_ORIGINS` | omgeving | leeg (alleen de eigen origin) |
| `TB_MCP_RATE_PER_MINUTE` | omgeving | 60 per key of grant |
| `TB_MCP_AUTH_FAILURES_PER_MINUTE` | omgeving | 10 per IP |
| `TB_MCP_WRITES_PER_MINUTE` | omgeving | 10 `chat_post` per key of grant |
| `TB_OAUTH_REDIRECT_ALLOWLIST` | omgeving | `grok.com,x.ai,localhost` |
| `TB_PUBLIC_URL` | omgeving | basis voor issuer en resource |

## Waar in de code

| Bestand | Wat |
|---|---|
| `app/mcp/server.py` | `POST`/`GET`/`DELETE /mcp`, origin-controle, limieten, `_audit`, `_via`, `_call` |
| `app/mcp/tools.py` | `TOOLS`, argumentmodellen, `_post` (chat_post) |
| `app/mcp/keys.py` | `/api/me/api-keys`, `lookup`, `key_hash`, `allows`, `configured` |
| `app/mcp/oauth.py` | metadata, `/oauth/*`, toestemmingspagina, `lookup_access`, `/api/me/oauth-grants` |
| `app/mcp/redact.py` | `redact`, `redact_all` |
| `app/api/chats.py` | `post_text` (gedeeld met het invoerveld) |
| `app/agent.py` | `via_label` ("Naam (via Grok)") |
| `app/api/v1.py` | de datafuncties achter de leestools |
| `app/db.py` | `ApiKey`, `OAuthClient`, `OAuthCode`, `OAuthGrant`, `McpAudit` |
| Tests | `tests/test_mcp.py`, `tests/test_mcp_oauth.py` |

## Geschiedenis en bronnen

| Commit | Datum | Onderwerp |
|---|---|---|
| `852e275` | 26-11 | MCP-server op `/mcp` met persoonlijke API-keys (PR 97703) |
| `6f8d110` | 26-11 | OAuth 2.1 voor `/mcp`, alleen scope `read` (PR 97711) |
| `2e80fbb` | 26-11 | scope `write` met `chat_post` en herkomstlabel `via` (PR 97711) |

Beide PR's zijn op 27-11 gemerged; de pepper staat sinds 30-11 in Key Vault en een koppeling vanuit Grok werkte daarna ([8972]).

Chat *mcp + oauth*: overview-chat afgeraden [2493]; herkomstlabel en OAuth-impact gevraagd [2864], voorstel herkomstlabel [2919], twee soorten OAuth en SSO [2923]; identity providers per admin [2984]; bouwopdracht [3460]; MCP-server opgeleverd, OAuth-risico voor Grok [3618]; taak-comments vallen, OAuth nodig [3915]; plan OAuth [3922], [3923]; scope write gevraagd [3970]; OAuth gebouwd [4099]; plan posten en risico [4101]; gemerged [4920]; pepper gezet [8617]; 405 op GET verklaard en verbetering voorgesteld [8928]; koppelen zonder headers [8968]; werkt [8972]; PR voor 401 op GET [9003]. Besluiten: [012](../decisions/012-read-only-api-v1.md), [022](../decisions/022-mcp-server-met-api-keys.md), [004](../decisions/004-handelen-namens-de-aanspreker.md).

## Open punten

- **401 op GET zonder token** (PR 97851): een client die eerst met `GET` verkent, krijgt nu 405 zonder verwijzing naar de OAuth-login. De PR geeft zonder geldig token dezelfde 401 als een POST, met origin-controle, limieten en audit. Niet in deze stand van `main`.
- **Geen knoppen in de app** voor API-keys en OAuth-koppelingen: aanmaken, bekijken en intrekken kan alleen via de API (in de chat werd daarvoor een `fetch` in de browserconsole gegeven, [8968]).
- **`cursor.com` als redirect-host**: mogelijk nodig voor Grok, niet toegevoegd zolang het niet nodig bleek.
- **Meer schrijftools** (goedkeuren, taken, `task_comment`) en **meerdere identity providers**: niet gebouwd; zie [voorstellen.md](voorstellen.md).
- **Strengere regel voor berichten via een assistent** (bijvoorbeeld eerst bevestigen bij een bericht via Grok voordat een bot iets ingrijpends doet): genoemd in [4101], niet gebouwd.
- **Redactie mist eigen OAuth-tokens**: `tbo_`, `tbr_` en `tba_` staan niet in de patronen van `redact.py` (wel `tbk_`); los geplakt in een chat worden ze niet verborgen, alleen in de vorm `Bearer …` of `token=…`.
- **Clientnaam kiest de client**: een client kan zich aanmelden als "TeamBots" of een andere vertrouwd klinkende naam; de toestemmingspagina toont wel de terugkeer-host, die op de allowlist moet staan.
- **`llms.txt`** beschrijft MCP nog als alleen lezen met een API-key; zie [api-v1.md](api-v1.md).
- **Rate limits** staan in het geheugen van één app-proces: ze verdwijnen bij een herstart en gelden per proces.
