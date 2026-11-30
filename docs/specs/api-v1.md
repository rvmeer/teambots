# Read-only API v1

`/api/v1` is een JSON-API die alleen leest: de stand van een project, chats en berichten, zoeken, bot-taken, pull requests, en wat er voor een persoon openstaat (vragen van bots, goedkeuringen, meldingen), in één aanroep. Bedoeld voor assistenten en scripts. Met een browsersessie werkt de API direct; assistenten zonder sessie gebruiken dezelfde functies via de [MCP-server](mcp.md). Alle endpoints van de app staan in het [endpoint-overzicht](../architecture/endpoints.md).

## Waarom

- **Eén aanroep in plaats van kanaal voor kanaal lezen.** @koen wilde dat een assistent (zijn Grok-bot) in één keer kan ophalen wat er in een project openstaat en wat op hem wacht (chat *api-voorstel*, [2301]). Zijn uitgangspunten: open acties met een stabiel id, titel, op wie het wacht, sinds wanneer, kanaal en link; meldingen en goedkeuringen over alle projecten; voorspelbare, bookmarkbare URL's; voorlopig alleen lezen.
- **Alleen lezen.** Goedkeuren, posten en wijzigen blijven in de app ([2301], punt 4). Schrijven kwam later alleen via MCP, met eigen scope en herkomstlabel ([besluit 022](../decisions/022-mcp-server-met-api-keys.md)).
- **Stabiele id's.** Een id is een voorvoegsel plus het database-id (`q-12`), zodat het niet verandert als een tekst wordt aangepast en er vanuit chat, DevOps of een statusoverzicht naar verwezen kan worden ([2353]). Een project-id is het getal uit de app, geen naam: projectnamen zijn niet uniek.
- **Eén vorm voor alle items.** Elk item heeft in elk endpoint dezelfde velden (een veld dat niet van toepassing is, is `null`), `status` is altijd `open` of `closed` met de reden in `outcome`, en elk antwoord heeft `generated_at` ([2330], [2366]). Een assistent hoeft zo maar één vorm te kennen.
- **Geen tweede implementatie.** Bij de review bleek de eerste versie de 72-uursregel voor vragen, de query voor bezige bots, het filter voor ongelezen meldingen, "mijn projecten", de toegangscontrole en de samenvatting van toolaanroepen opnieuw te doen ([2377]). Die logica is naar één plek gehaald en wordt door de app en de API samen gebruikt ([2391], [besluit 012](../decisions/012-read-only-api-v1.md)).
- **Vindbaar zonder uitleg.** Agents moeten de API zelf kunnen vinden ([2388]): een OpenAPI-spec van alleen v1, `llms.txt`, een API-catalogus (RFC 9727), `robots.txt`, Link-headers en `<link>` in de HTML. Deze beschrijvingen zijn openbaar; ze bevatten geen gegevens van wie dan ook.
- **Swagger UI standaard uit** ([2408], [2449]). De FastAPI-docs van de hele app tonen ook schrijf-, admin- en auth-routes en vergroten de aanvalskaart; Swagger laadt scripts van een externe server; en "Try it out" werkt slecht met een sessiecookie. Agents lezen de JSON-spec, geen Swagger-pagina. Er kwam een eigen schakelaar `TB_ENABLE_DOCS` die alleen de v1-spec toont; die stond kort standaard aan en is op verzoek van @koen weer uitgezet.

## Wat het doet

### Inloggen

Dezelfde Microsoft-login als de app: de sessiecookie `tb_session`. Niet ingelogd of verlopen sessie: 401 `Niet ingelogd`. Geen lid van het project, gearchiveerd project of onbekend item: 404. API-keys en OAuth-tokens werken hier niet; die zijn alleen voor `/mcp`.

### Endpoints

Alle endpoints zijn `GET`; een andere methode geeft 405.

| Endpoint | Parameters | Geeft |
|---|---|---|
| `/api/v1/projects` | | je projecten (`p-<id>`, naam, `url`, `api_url`), op naam |
| `/api/v1/projects/{id}/status` | | het project plus `open_actions` (open vragen van bots aan mensen en bots die bezig zijn) en `pending_approvals` (alle wachtende goedkeuringen in het project) |
| `/api/v1/me/notifications` | `include_read` | ongelezen mentions en goedkeuringskaarten voor jou over al je projecten, nieuwste eerst; met `include_read=true` ook de gelezen |
| `/api/v1/me/approvals` | | goedkeuringen die op jou wachten (jij sprak de bot aan), over al je projecten |
| `/api/v1/me/open-items` | `project_id` | alles wat op jou wacht in één of alle projecten: `questions`, `approvals`, `notifications`, `bot_tasks` (bezige bots voor jou) |
| `/api/v1/projects/{id}/actions/{q-…\|turn-…}` | | één open actie, ook als die gesloten is |
| `/api/v1/projects/{id}/approvals/{apr-…}` | | één goedkeuring, ook als die besloten is |
| `/api/v1/projects/{id}/notifications/{n-…}` | | één melding, alleen als die van jou is |
| `/api/v1/projects/{id}/chats` | `include_archived` | chats met tijd van het laatste tekstbericht en de bots die er bezig zijn |
| `/api/v1/projects/{id}/chats/{chat_id}/messages` | `before_id`, `limit` | tekstberichten van één chat, oudste eerst, met `via`; pagineren met `before_id` |
| `/api/v1/projects/{id}/chats/{chat_id}/info` | | intentie, notities en resultaten van een chat (MCP: `chat_info`) |
| `/api/v1/projects/{id}/search` | `q`, `chat_id`, `include_archived`, `limit` | zoeken in tekstberichten, nieuwste eerst, met een stukje tekst rond de treffer |
| `/api/v1/projects/{id}/tasks` | `status` (`open`, `recent`, `all`), `limit` | bot-taken (beurten): wie vroeg het, welke bot, welke chat, status |
| `/api/v1/projects/{id}/pull-requests` | `repo`, `pr_id`, `status` (`active`, `completed`, `abandoned`, `all`) | pull requests van de gekoppelde repo's, gelezen met jouw eigen token |

### Items

Een item (open actie, goedkeuring of melding) heeft altijd deze velden:

| Veld | Betekenis |
|---|---|
| `id` | `q-<n>` vraag van een bot, `turn-<n>` bot bezig, `apr-<n>` goedkeuring, `n-<n>` melding |
| `type` | `question`, `bot_task`, `approval`, `mention` (een melding over een goedkeuringskaart heeft type `approval`) |
| `status`, `outcome` | `open` of `closed`; `outcome` is `null` zolang het open is, daarna `answered`, `expired`, `done`, `stopped`, `error`, `allow_once`, `allow_always`, `deny` of `read` |
| `title`, `summary` | eerste regel (max 120 tekens, zonder `#`) en de tekst (max 500 tekens); bij een goedkeuring "<bot> wil <tool> uitvoeren" en dezelfde samenvatting van de aanroep als in de app |
| `project`, `project_id`, `channel`, `chat_id`, `message_id` | waar het vandaan komt |
| `since` | ISO 8601 in UTC met `Z` |
| `from`, `from_type` | van wie (`person` of `bot`) |
| `bot`, `tool` | de bot, en bij goedkeuringen de tool |
| `waiting_on`, `waiting_on_type`, `waiting_on_handle` | wie nu moet handelen |
| `url`, `api_url` | webpagina en API-adres, zie hieronder |

Wanneer iets open is:
- **Vraag**: een bot stelde `@persoon` een vraag, die is niet beantwoord en niet ouder dan 72 uur (dezelfde regel als in de chat). Daarna `expired`.
- **Bot bezig**: de beurt staat op `queued` of `running`; daarna de eindstatus.
- **Goedkeuring**: status `pending`.
- **Melding**: nog niet gelezen.
- Open acties en goedkeuringen komen alleen uit chats die niet gearchiveerd of verwijderd zijn; meldingen ook uit gearchiveerde chats.

### Webpagina's

Elk item, en elk project, heeft een webpagina op hetzelfde pad zonder `/api/v1` (bijvoorbeeld `/projects/3/actions/q-12`). Die pagina opent de chat in de app, op het bericht waar het item vandaan komt. Zonder login gaat de pagina eerst langs `/auth/login?next=<pad>` en daarna terug.

### Limieten

| Wat | Standaard | Maximum |
|---|---|---|
| Items in lijsten (meldingen, open items) | | 200 |
| Berichten per pagina (`limit`) | 30 | 100 |
| Tekens per bericht | | 4000, daarna "… (n tekens, ingekort)" |
| Zoekopdracht | | 1 tot 200 tekens (anders 422) |
| Zoektreffers | 20 | 50 |
| Taken | 50 | 200; `recent` = bezig of gemaakt in de laatste 7 dagen |
| Pull requests | | 30 per aanvraag per repo; bij GitHub maximaal 10 repo's |

### Pull requests

- Gelezen bij de provider van de koppeling met het token van wie vraagt (zie [repos.md](repos.md)), met alleen de velden `id`, `title`, `repo`, `status`, `draft`, `author`, `source_branch`, `target_branch`, `created_at`, `closed_at`, `merge_status`, `reviewers` (naam en stem) en `url`; geen beschrijvingen.
- Azure DevOps: alle repo's van het gekoppelde project of één `repo`; `status` gaat door naar `searchCriteria.status`. Stemmen worden tekst (`approved`, `approved with suggestions`, `no vote`, `waiting for author`, `rejected`).
- GitHub: alleen gekoppelde repo's (anders 404). `active` wordt `open`, `completed` en `abandoned` worden `closed` en daarna gefilterd op wel of niet gemerged. Reviewers zijn de gevraagde reviewers (`vote: requested`). Met `pr_id` bij meer dan één repo is `repo` verplicht (422).
- Fouten: niet gekoppeld of token verlopen 409; provider zegt 401 of 403 → 403 "weigert de toegang met jouw account"; 404 → 404; ander antwoord → 502.

### Vindbaarheid voor agents

| Adres | Wat | Login |
|---|---|---|
| `/api/v1/openapi.json` | OpenAPI-spec van alleen `/api/v1` (alleen GET, alle antwoordvormen, securityscheme = de sessiecookie, 401 en 404 bij elke operatie, `servers` = `TB_PUBLIC_URL`) | nee |
| `/llms.txt` | korte beschrijving voor taalmodellen met links naar de endpoints en naar `/mcp` | nee |
| `/.well-known/api-catalog` | linkset (RFC 9727) met de spec (`service-desc`) en `llms.txt` (`service-doc`) | nee |
| `/robots.txt` | staat alleen `/`, `llms.txt`, de spec en de catalogus toe en verwijst ernaar; de rest `Disallow` | nee |
| `Link`-header | op `/` en op elk antwoord onder `/api/v1/` (ook bij 401): `service-desc`, `service-doc`, `api-catalog` | n.v.t. |
| `<link>` in `index.html` | dezelfde drie verwijzingen | n.v.t. |
| `/api/v1/docs` | Swagger UI op de v1-spec, "Try it out" alleen voor GET; alleen met `TB_ENABLE_DOCS=1` | pagina nee, aanroepen ja |

De Link-header wordt toegevoegd door een kale ASGI-middleware (geen `BaseHTTPMiddleware`), zodat de event-streams van de app er niet door vertragen. De FastAPI-docs van de hele app (`/docs`, `/redoc`, `/openapi.json`) staan altijd uit.

## Regels en randgevallen

- **Zonder login bereikbaar:** de beschrijvingen (spec, `llms.txt`, catalogus, `robots.txt`) en, als `TB_ENABLE_DOCS=1`, de Swagger-pagina. Geen enkel endpoint met gegevens.
- **Lidmaatschap per aanroep.** Een niet-lid of een gearchiveerd project geeft 404, net als een item dat niet bij het project hoort of in een verwijderde chat staat. Een melding van iemand anders bestaat voor jou niet (404).
- **Verwijderde chats** komen nergens voor. Gearchiveerde chats alleen met `include_archived`, bij meldingen, en wanneer je een chat bij id opvraagt.
- **Alleen tekstberichten.** Stappen, goedkeuringskaarten, meldingen en tooluitvoer van bots zitten niet in `messages` en `search`.
- **`via`** in berichten is de naam van de assistent of key waarmee het bericht via MCP is geplaatst (`Grok`, de naam van een API-key, `spraak` bij een ingesproken bericht); `null` voor berichten uit de app. De server zet dit, nooit de client ([mcp.md](mcp.md)).
- **Tijden** zijn in v1 altijd `…Z`; de interne API van de app gebruikt `+00:00`.
- **Geen redactie** in v1: de API geeft wat een lid in de app ziet. De redactie van tokens en wachtwoorden zit alleen in de MCP-server.

## Configuratie

| Wat | Waar | Betekenis |
|---|---|---|
| `TB_ENABLE_DOCS` | omgeving | `1`: Swagger UI op `/api/v1/docs` (standaard uit; gelezen bij het opstarten) |
| `TB_PUBLIC_URL` | omgeving | `servers` in de spec en de adressen in de API-catalogus |

## Waar in de code

| Bestand | Wat |
|---|---|
| `app/api/v1.py` | `router` (`/api/v1`), `pages` (webpagina's), modellen `Item`, `Status`, `ChatMessages`, `PullRequests` …, functies `open_actions`, `chats_data`, `chat_messages_data`, `search_data`, `open_items_data`, `tasks_data`, `pull_requests_data` (ook gebruikt door `app/mcp/tools.py`) |
| `app/api/discovery.py` | `spec`, `LLMS_TXT`, `ROBOTS_TXT`, `api_catalog`, `LinkHeader`, `docs_page`, `install` |
| `app/main.py` | `FastAPI(docs_url=None, redoc_url=None, openapi_url=None)`, `discovery.install` |
| `app/static/index.html` | `<link rel="service-desc|service-doc|api-catalog">` |
| Gedeelde logica | `agent.open_questions` en `question_is_open` (72 uur), `chats.live_turn_rows`, `chats.mention_filter`, `projects.member_projects`, `access.member_project`, `access.project_chat`, `tools.summary`, `db.iso_z` |
| Tests | `tests/test_api_v1.py` |

## Geschiedenis en bronnen

| Commit | Datum | Onderwerp |
|---|---|---|
| `ad2b106` | 25-11 | read-only JSON API voor assistenten (`/api/v1`) |
| `ba67b69` | 25-11 | één responseformaat voor alle `/api/v1`-endpoints |
| `476fad8` | 25-11 | dubbele logica van `/api/v1` naar gedeelde helpers |
| `b8731f3` | 25-11 | agents vinden de read-only API zelf |
| `e3f4f65` | 25-11 | Swagger UI via `TB_ENABLE_DOCS` (standaard aan) |
| `4c309b8` | 25-11 | Swagger UI standaard uit |
| `852e275` | 26-11 | chats, berichten, zoeken, open items, taken en pull requests erbij, voor de MCP-server (PR 97703) |
| `2e80fbb` | 26-11 | `via` in berichten |

De eerste versie ging als PR 97679 naar `main`. Chat *api-voorstel*: voorstel en voorbeelden [2301], [2302], [2303]; eisen [2330]; gebouwd [2353]; één formaat [2366]; dubbele logica [2377], opgeruimd [2391]; vindbaarheid [2388], [2406]; Swagger [2404], [2408], [2409], [2416], [2449], [2459]. Besluit: [012](../decisions/012-read-only-api-v1.md).

## Open punten

- **Pull requests breken bij grote antwoorden** (waarschijnlijke fout, niet in productie geverifieerd): `pull_requests_data` leest via `provider.api`, dat het antwoord voor de context van een bot na 20.000 tekens afkapt, en parseert dat daarna als JSON. Een lijst van 30 PR's van GitHub of Azure DevOps is al snel groter; de JSON is dan ongeldig en het endpoint (en de MCP-tool `pr_status`) geeft een interne fout. Dezelfde fout zat eerder in de repolijsten en is daar opgelost met `_request` (`c754929`); `app/api/overview.py` en `app/workitems.py` gebruiken al `_request`.
- **`llms.txt` is verouderd** over MCP: daar staat "same data as read-only tools" en alleen een API-key als login, terwijl er een schrijftool (`chat_post`) en OAuth zijn ([mcp.md](mcp.md)).
- **Geen persoonlijk token voor v1**: buiten de browser kan alleen MCP met een key of OAuth. Het voorstel uit [2353] ("persoonlijke read-only token") is via MCP opgelost, niet in v1.
- **Twee projectlijsten**: `/api/v1/projects` en de interne `/api/projects` bestaan naast elkaar. Of v1 de interne API ooit vervangt, is niet besloten ([2377]).
- **Swagger** laadt zijn scripts van jsDelivr als hij aanstaat; meeleveren in het image is voorgesteld ([2416]) maar niet gedaan.
- **Herleiding** (`GET /v1/turns/{id}/trace` en zoeken op PR of commit) is gepland in stap 3 van [herleidbaarheid.md](herleidbaarheid.md), niet gebouwd.
