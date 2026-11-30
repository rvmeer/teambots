# Repo's: Azure DevOps en GitHub

Een TeamBots-project kan gekoppeld worden aan een Azure DevOps-project of aan een selectie GitHub-repo's. Bots met het vinkje *Repo's gebruiken* kunnen daar dan clonen, fetchen, pushen en de REST-API van de provider aanroepen, altijd namens de persoon die ze aanspreekt. Deze spec is voor wie een project koppelt, wie bots op repo's laat werken en wie de koppeling beheert of uitbreidt.

## Waarom

- **Werken als de aanspreker, niet als een bot-account.** Vanaf het eerste ontwerp (20-11) loopt elke actie in DevOps met het gedelegeerde token van wie de bot aanspreekt ([besluit 004](../decisions/004-handelen-namens-de-aanspreker.md)). Commits, PR's en werkitems staan op diens naam, de audit trail van de provider toont de echte persoon en een bot kan nooit meer dan die persoon. Rechtenproblemen (zoals TF401019) liggen daardoor altijd bij het account van de persoon.
- **De provider hoort bij het project, niet bij de bot** ([besluit 002](../decisions/002-scm-provider-bij-project.md)). Toen GitHub erbij kwam, was de vraag of een bot "DevOps" of "GitHub" moest kiezen. Afgewezen: de gebruiker hoort geen techniek te kiezen. Een project heeft één koppeling; het vinkje bij de bot zegt alleen *of* de bot bij de repo's mag (een keuze over rechten, bijvoorbeeld een informatie-bot zonder repo-toegang). Het vinkje heette eerst "DevOps gebruiken" en werd provider-neutraal "Repo's gebruiken" (chat *azure to github?*, [1624]).
- **Eén abstractie voor alle providers.** `ScmProvider` bevat alles wat per provider verschilt (REST-API, git-URL, auth-header, web-URL, teksten voor de bot). Tools, git-worker en goedkeuringen zijn gedeeld, zodat een volgende provider (Bitbucket staat op de roadmap) één subklasse plus een eigen login is.
- **GitHub via een GitHub App met tokens per persoon** ([besluit 003](../decisions/003-github-app-tokens-per-persoon.md)). Vergeleken zijn een PAT, het installatietoken van een App (`teambots[bot]`) en user-to-server-tokens van een App (chat *azure to github?*, [1538], [1574]):
  - Een PAT moet iemand met de hand maken en plakken, is lang geldig en werkt niet meer als die persoon vertrekt. Afgewezen, hooguit als tijdelijke testoplossing.
  - Het installatietoken geeft de bot een eigen identiteit. Dat past niet bij "handelen namens de aanspreker"; het is bewaard voor later, voor routines zonder aanspreker.
  - User-to-server-tokens werken net als de Entra-login voor DevOps: iedereen koppelt één keer, tokens zijn kort geldig en worden vernieuwd, en niemand slaat een PAT op. Gekozen.
  - Er is geen private key nodig, alleen client-id, slug en client-secret.
- **Eén App per TeamBots-omgeving, installeerbaar door elke organisatie** ("Any account"). Welke organisaties meedoen, beslissen die op GitHub zelf door de App te installeren; aan Key Vault verandert dan niets en niemand hoeft opnieuw te koppelen (chat *github repo support*, [1892]). "Any account" is geen risico op zich: alleen TeamBots-gebruikers kunnen een project koppelen en de drie voorwaarden voor toegang blijven gelden ([1895]).
- **Duidelijke foutmeldingen in plaats van kale 403/404.** In het voorbeeld uit [1811] liepen collega's zonder rechten, zonder koppeling of na het verwijderen van de App tegen 404's aan zonder te weten waarom. Daarom vertaalt TeamBots een weigering van GitHub naar een regel die zegt welke voorwaarde ontbreekt, toont het met welk GitHub-account iemand gekoppeld is en waarschuwt het als de koppeling niet meer werkt (PR 97500).
- **Zien wie de repo niet kan bereiken.** Een bot faalt voor een collega zonder toegang pas als die hem aanspreekt. Daarom controleert de ledenlijst voor elk lid of de repo met diens eigen token bereikbaar is (chat *Diff between repo access and people in project.*, [6717]). De vraag of dat mag met tokens van anderen zonder hun actie is door @koen bevestigd ("all members", [6762]).

## Wat het doet

### Het model

| Waar | Veld | Betekenis |
|---|---|---|
| `Project` | `scm_provider` | `azure-devops` of `github`; leeg = niet gekoppeld |
| `Project` | `scm_org` | DevOps-organisatie, of GitHub-account/organisatie |
| `Project` | `scm_project` | DevOps: de projectnaam. GitHub: de gekozen repo's, komma-gescheiden, met de schrijfwijze van GitHub |
| `Bot` | `scm_enabled` | *Repo's gebruiken* |
| `UserToken` | `provider`, `refresh_token_enc`, `account` | per persoon per provider: het versleutelde refresh token (DevOps uit de Entra-login, GitHub uit "Koppel GitHub") en bij GitHub de login (`@account`) |

Een koppeling slaat geen token en geen installatie-id op: het is een toegestane lijst (provider, organisatie, project of repo's). Wie de koppeling maakte, doet er daarna niet meer toe; elke actie loopt met het token van wie op dat moment handelt.

### Koppelen (Context › Connectors, *Repo-koppeling*)

Alleen een eigenaar van het project koppelt, wijzigt of ontkoppelt; elk lid ziet de koppeling.

**Azure DevOps**
1. De eigenaar kiest Azure DevOps. De organisatie staat standaard op `TB_DEVOPS_ORG` (`ictnv`).
2. De app haalt met het DevOps-token van de eigenaar de projecten in die organisatie op (`GET /api/scm/projects`, tot 500).
3. Bij opslaan (`PUT /api/projects/{id}/scm`) controleert de app nog een keer dat het project in die lijst staat.

**GitHub** (alleen zichtbaar als de drie `teambots-github-*`-secrets er zijn)
1. Heeft de eigenaar GitHub nog niet gekoppeld, dan ziet hij eerst de knop *Koppel GitHub*.
2. Daarna toont een keuzelijst de accounts en organisaties waar de TeamBots GitHub App is geinstalleerd en waar dit GitHub-account de installatie ziet (`GET /api/scm/github/accounts`, uit `user/installations`), het eigen account voorop.
3. Na het kiezen van een account toont de app als vinkjes de repo's van die installatie(s) waar de persoon bij kan (`GET /api/scm/projects?provider=github&org=…`, alle pagina's).
4. Is de App daar niet geinstalleerd (of ziet dit account de installatie niet), dan geeft de server 409 en toont de UI een melding met een knop naar `github.com/apps/<slug>/installations/new` en *lijst verversen*. Een gewoon lid van een organisatie kan de installatie alleen aanvragen; een owner installeert.
5. Bij opslaan controleert `check_link` dat elke gekozen repo zichtbaar is (hoofdletterongevoelig) en bewaart de namen zoals GitHub ze schrijft. Minstens één repo is verplicht.

**Na het koppelen**
- De eerste koppeling van een project zet *Repo's gebruiken* aan voor alle bestaande bots, net als voor nieuwe bots in een gekoppeld project. Zonder koppeling is het vinkje grijs en blijft de opgeslagen waarde van een bestaande bot ongemoeid.
- Opnieuw koppelen vervangt de koppeling (ook naar een andere provider). Ontkoppelen (`DELETE /api/projects/{id}/scm`) maakt de drie velden leeg; bots verliezen dan hun repo-tools.
- Elke wijziging stuurt het event `project`, zodat open schermen bijwerken.

### GitHub-account koppelen (per persoon, één keer)

1. *Koppel GitHub* staat in Context › Connectors (*Jouw GitHub-account*) en op de kaart die een bot in de chat zet als het token ontbreekt.
2. `GET /auth/github/login?next=…` (alleen ingelogd, maximaal 10 per IP per minuut) zet een versleutelde cookie met `state`, `next` en het TeamBots-gebruikers-id (10 minuten geldig) en stuurt door naar GitHub.
3. De persoon logt op github.com in met het account dat daar in de browser actief is en geeft toestemming. Gebruikt een organisatie SAML SSO, dan telt die organisatie alleen mee als er bij het koppelen een actieve SSO-sessie is.
4. `GET /auth/github/callback` controleert `state` en dat het dezelfde TeamBots-gebruiker is, wisselt de code in, vraagt `GET /user` op voor de login en bewaart het refresh token versleuteld (of, als de App geen verlopende tokens gebruikt, het access token zelf). Het access token blijft alleen in het geheugen (8 uur, min een minuut).
5. Terug in de app: de melding "GitHub gekoppeld", of "GitHub koppelen mislukt (reden)" via `?github_error=`.
6. Instellingen tonen daarna "Gekoppeld als @login" met *Opnieuw koppelen* en *Ontkoppel* (`DELETE /api/scm/github/link`). De koppeling hoort bij de persoon en geldt voor alle projecten en organisaties.

Het DevOps-token heeft geen aparte stap: het refresh token komt mee met de gewone Microsoft-login (scope `user_impersonation` op Azure DevOps) en wordt bij elke login opnieuw bewaard.

### Wat een bot krijgt

Een bot met *Repo's gebruiken* in een gekoppeld project krijgt een promptsectie van de provider (organisatie, project of repo's, "je handelt als de persoon die je aansprak", bij GitHub de opdracht om een "Let op:"-regel in eigen woorden door te geven) en deze tools. Coding-bots krijgen dezelfde tools via de MCP-server van de bridge (`mcp__teambots__scm_*`).

| Tool | Doet | Goedkeuring (alleen met `TB_APPROVALS=1`) |
|---|---|---|
| `scm_api` | REST-aanroep als de aanspreker: methode, pad relatief aan de organisatie (DevOps) of aan `api.github.com` (GitHub), optionele JSON-body | `GET` nooit; andere methodes altijd |
| `scm_clone` | repo van het gekoppelde project naar `/workspace/repos/<repo>`, optioneel één branch | nooit |
| `scm_fetch` | alle branches naar `origin/*` in een bestaande clone; mergen of rebasen doet de bot zelf | nooit |
| `scm_push` | lokale branch naar dezelfde branch bij de provider | altijd; zie hieronder |
| `link_work_item`, `work_item_note`, `work_item_report` | chats en werkitems, zie [werkitems.md](werkitems.md) | nooit, standaard, nooit |

Pushen: "Altijd toestaan" geldt per aanspreker. Daarnaast kan een persoon per bot *Mijn pushes naar feature-branches automatisch toestaan* aanzetten (`PushAllow`), omdat die push op zijn naam loopt. Een push naar `main` of `master` vraagt altijd goedkeuring, ook met die keuze, en de kaart biedt daar geen "Altijd toestaan". Zonder `TB_APPROVALS=1` is alles toegestaan; `deploy.sh` zet het op de VM wel aan ([besluit 005](../decisions/005-goedkeuringsniveaus.md)).

### Wie handelt, met welk token

| Situatie | Wie handelt (token, goedkeuring) |
|---|---|
| Iemand spreekt een bot aan | die persoon |
| Een bot vroeg `@persoon` iets en die antwoordt (binnen 72 uur) | de antwoorder; de taak blijft van de oorspronkelijke opdrachtgever |
| Een bot start een andere bot (`@handle` in een antwoord of `post_chat`) | dezelfde persoon als in de beurt van de eerste bot |
| Een assistent plaatst via MCP een bericht ([mcp.md](mcp.md)) | de eigenaar van de API-key of OAuth-grant |

"Namens <collega>" typen verandert daar niets aan: een push loopt altijd met het token van wie de bot aanspreekt (chat *github repo support*, [2048]).

| Provider | REST | git |
|---|---|---|
| Azure DevOps | `https://dev.azure.com/<org>/<pad>`, `api-version=7.1` erbij als die ontbreekt, `Authorization: Bearer <Entra-token>`; een lijst als body gaat als `application/json-patch+json` (werkitems) | `https://dev.azure.com/<org>/<project>/_git/<repo>`, header `Authorization: Bearer …` |
| GitHub | `https://api.github.com/<pad>`, `Authorization: Bearer <user-to-server-token>`, `X-GitHub-Api-Version: 2022-11-28` | `https://github.com/<owner>/<repo>.git`, header `Authorization: Basic x-access-token:<token>`; alleen gekoppelde repo's |

Beide: time-out 60 s, geen redirects volgen, methodes `GET`/`POST`/`PUT`/`PATCH`/`DELETE`. Het antwoord voor de bot wordt na 20.000 tekens afgekapt; TeamBots zelf leest lijsten (projecten, repo's) volledig.

### De git-worker

Clone, fetch en push draaien niet in de shell van de bot maar in een aparte worker, zodat bots het token niet kunnen zien en geen config of hooks kunnen meegeven:
- Docker (productie): een eenmalige container met het volume van het project, gebruiker 1000, alle capabilities weg, `no-new-privileges`, 256 processen, 1 GB, 1 CPU, netwerk `tb-sandbox`, time-out 600 s.
- Het token komt via stdin binnen en gaat alleen als `http.extraheader` naar die ene netwerkstap. `HOME` is een lege map, globale en systeemconfig staan uit, `core.hooksPath=/dev/null`, `core.fsmonitor=false`, `http.followRedirects=false`.
- Clone: in een tijdelijke map, daarna gekopieerd naar `repos/<repo>`; bestaat die al, dan meldt de worker "gebruik scm_fetch".
- Fetch: eerst in een verse, lege bare repo met het token, daarna lokaal (zonder token, zonder omgeving) naar `refs/remotes/origin/*` van de clone.
- Push: eerst een lokale bare kopie van de clone, daarna alleen `refs/heads/<branch>` naar dezelfde branch.
- De URL bouwt TeamBots altijd zelf uit de koppeling, nooit uit een remote in de repo. sandboxd accepteert alleen https-URL's die beginnen met een prefix uit `TB_SCM_URL_PREFIXES` en controleert repo- en branchnamen nog een keer.

### Weigeringen en foutmeldingen

| Wat de provider zegt | Wat er gebeurt |
|---|---|
| Geen of verlopen token (DevOps: refresh mislukt; GitHub: geen koppeling, refresh mislukt of 401) | De bot zet een kaart in de chat: "<naam>, log opnieuw in om Azure DevOps te gebruiken" met *Opnieuw inloggen*, of *Koppel GitHub*. De knop staat alleen bij de persoon om wie het gaat. De bot krijgt de tekst dat die persoon opnieuw moet inloggen. Bij GitHub 401 wordt het gecachte token eerst weggegooid. |
| GitHub 403 (API op een repo, of git "denied"/"error: 403") | Achter het resultaat: "Let op: GitHub-account @login mag dit niet in <org>/<repo>. … schrijfrechten op de repo nodig … en de App moet die actie toestaan." |
| GitHub 404 op een repo-pad, of git "repository not found" | "Let op: @login heeft geen toegang tot <org>/<repo>, of de App is daar niet (meer) geinstalleerd … SAML SSO: koppel opnieuw met een actieve SSO-sessie." Een 404 op een pad buiten `repos/<org>/<repo>` is meestal een verkeerd pad en krijgt geen uitleg. |
| Azure DevOps 401/403/TF401019 | Ongewijzigd doorgegeven. Meestal mist het account access level Basic (Stakeholder kan niet bij Repos in een privaat project) of projectlidmaatschap (chat *github repo support*, [2059], [2067]). |

Wat de bot op GitHub mag, is altijd het kleinste van drie dingen: de repo zit in de installatie van de App, de permissies van de App staan de actie toe (Contents en Pull requests lezen en schrijven, Metadata lezen), en het GitHub-account van de aanspreker heeft die rechten zelf (eigenaar, collaborator, basisrechten van de organisatie, team of rol). Iemand met alleen lezen kan via een bot clonen maar niet pushen ([1801], [1811]).

### Controles in Context › Connectors

- **Werkt de koppeling nog voor mij?** Bij het openen van Context › Connectors roept de app `GET /api/projects/{id}/scm/check` aan: `check_link` met het eigen token. Niet bereikbaar (App verwijderd, repo uit de selectie, geen toegang) geeft een waarschuwing; geen geldig token geeft `ok: null` met `relogin`.
- **Kunnen alle leden erbij?** `GET /api/projects/{id}/scm/members-check` doet dezelfde controle voor elk lid met diens eigen opgeslagen token, alleen lezend (de lijst projecten of repo's), parallel. In *Leden* krijgt een lid zonder toegang het label *geen repo-toegang* met de reden; zonder geldig token *repo-toegang onbekend* ("Moet (opnieuw) inloggen in TeamBots en GitHub koppelen …"). Leden met toegang krijgen geen label. Elk lid mag dit opvragen.

## Regels en randgevallen

- **Rechten in TeamBots.** Koppelen en ontkoppelen: eigenaar van het project. Providers, accounts en projectlijsten opvragen: elke ingelogde gebruiker, met het eigen token. Controles: elk lid. Een niet-lid krijgt 404.
- **Zonder GitHub-secrets** is GitHub onzichtbaar (`configured` is onwaar) en stuurt `/auth/github/login` meteen terug naar `next`. Ontbrekende secrets worden elke vijf minuten opnieuw in Key Vault gezocht, dus toevoegen werkt zonder herstart.
- **Eén koppeling per project, één GitHub-account of organisatie per koppeling.** Repo's uit twee organisaties in één project kan niet.
- **GitHub-namen** zijn hoofdletterongevoelig; de opgeslagen lijst houdt de schrijfwijze van GitHub en dubbele namen vallen weg. Toegestaan: owner `[A-Za-z0-9-]`, max 39 tekens; repo `[A-Za-z0-9._-]`, max 100, niet `.` of `..`.
- **REST-paden** moeten relatief zijn: geen schema, geen host, geen `/` vooraan, geen backslash, geen `..`-segment.
- **Clone en push** gaan bij GitHub alleen naar gekoppelde repo's ("repo X hoort niet bij dit project"). Bij DevOps naar elke repo van het gekoppelde project.
- **`scm_api` is niet beperkt tot de koppeling.** Het pad gaat naar de API-root van de provider met het token van de aanspreker; zie Open punten.
- **Verlopen GitHub-installatie.** Haalt een owner de App weg of een repo uit de selectie, dan blijft de koppeling in TeamBots staan. Elke actie geeft dan 404 met de "Let op"-uitleg, en Instellingen waarschuwen.
- **Ontkoppelen van GitHub** (`DELETE /api/scm/github/link`) wist alleen het token in TeamBots; de autorisatie op github.com blijft bestaan tot de persoon die daar intrekt.
- **Login-redirect.** `next` bij `/auth/github/login` (en `/auth/login`) moet met `/` beginnen en niet met `//`; anders wordt het `/`. Zie Open punten over `/\`.
- **Tokens in rust** zijn versleuteld met een sleutel afgeleid van `teambots-secret-key` (Fernet). Access tokens staan alleen in het geheugen van de app.
- **Commit-auteur.** Voor chatbots zet `run_command` `GIT_AUTHOR_*` en `GIT_COMMITTER_*` op naam en e-mail van de aanspreker. De push (de pusher bij de provider) loopt voor alle bots met diens token.

## Configuratie

| Wat | Waar | Betekenis |
|---|---|---|
| `TB_DEVOPS_ORG` | omgeving | standaardorganisatie voor DevOps (`ictnv`) |
| `TB_APPROVALS` | omgeving | `1`: goedkeuringskaarten voor `scm_api`-schrijfacties en pushes (standaard uit, sinds 30-11-2026 ook in productie) |
| `TB_SCM_URL_PREFIXES` | omgeving van sandboxd | git-hosts waar een token heen mag (standaard `https://dev.azure.com/,https://github.com/`; alleen https) |
| `TB_PUBLIC_URL` | omgeving | basis voor de callback-URL `…/auth/github/callback` |
| `teambots-github-client-id`, `teambots-github-app-slug`, `teambots-github-client-secret` | Key Vault | de GitHub App; zonder client-id is GitHub verborgen. `TB_GITHUB_CLIENT_ID` en `TB_GITHUB_APP_SLUG` overschrijven de eerste twee |
| `teambots-entra-client-secret` | Key Vault | app-registratie voor Entra, ook voor het DevOps-token |
| `teambots-secret-key` | Key Vault | sleutel voor de versleuteling van refresh tokens |
| `TB_DEVOPS_BASE_URL`, `TB_GITHUB_API_URL`, `TB_GITHUB_BASE_URL`, `TB_GITHUB_OAUTH_URL` | omgeving | vervangen de URL's van de providers (tests) |
| Repo-koppeling, *Repo's gebruiken*, *pushes automatisch toestaan* | projectinstellingen en bot | zie boven |

Eenmalige inrichting van de GitHub App: [../operations/github-app.md](../operations/github-app.md).

## Waar in de code

| Bestand | Wat |
|---|---|
| `app/scm/base.py` | `ScmProvider` (`api`, `list_projects`, `git_auth_header`, `clone_url`, `web_url`, `api_help`, `prompt`, `check_link`, `denied`, `denied_hint`, `repos`, `login_path`, `configured`), `check_path`, `PROVIDERS`, `get_provider` |
| `app/scm/azure_devops.py` | `AzureDevOpsProvider` |
| `app/scm/github.py` | `GitHubProvider`, `AppNotInstalled`, `split_repos`, `accounts` |
| `app/scm/tools.py` | toolbeschrijvingen, `scm_approval_policy`, `protected_push`, `execute_scm`, `_relogin` (kaart `kind="relogin"`), `_hint` |
| `app/github_auth.py` | `/auth/github/login`, `/auth/github/callback`, `DELETE /api/scm/github/link`, `get_token`, `account`, `install_url` |
| `app/auth.py` | Entra-login, `DEVOPS_SCOPES`, `save_refresh_token`, `get_devops_token`, `ReloginRequired` |
| `app/api/scm.py` | `GET /api/scm/providers`, `GET /api/scm/github/accounts`, `GET /api/scm/projects`, `PUT`/`DELETE /api/projects/{id}/scm`, `GET …/scm/check`, `GET …/scm/members-check` |
| `app/tools.py` | `needs_approval` (PushAllow, AlwaysAllow, beschermde branches), `git_identity` |
| `app/sandbox/base.py`, `app/sandbox/docker.py`, `app/sandboxd.py` | `GIT_WORKER`, `_git_worker`, `GitReq` met URL-controle |
| `app/bridge.py` | `_definitions`: dezelfde `scm_*`-tools voor coding-bots |
| `app/static/app.js` | `renderScm`, `renderGithubAccount`, de ledenlabels (members-check), `renderRelogin`, *Repo's gebruiken* in de botdialoog |
| `app/db.py` | `Project.scm_*`, `Bot.scm_enabled`, `UserToken`, `PushAllow`, `AlwaysAllow` |
| Tests | `tests/test_scm.py`, `tests/test_github.py`, `tests/mock_devops.py` |

## Geschiedenis en bronnen

| Commit | Datum | Onderwerp |
|---|---|---|
| `13b1c0f` | 20-11 | koppeling met Azure DevOps namens de aanspreker |
| `ef70ffa` | 20-11 | git met DevOps-token in een aparte worker zonder bot-config |
| `59ba558` | 20-11 | Altijd toestaan voor DevOps-schrijfacties geldt per aanspreker |
| `2fd1a51`, `1e349de` | 23-11 | smallere `vso.*`-scopes geprobeerd en teruggedraaid naar `user_impersonation` (de app-registratie heeft die met admin consent) |
| `6c74be8` | 23-11 | pushes naar feature-branches zonder goedkeuring, per persoon per bot |
| `51705a9` | 24-11 | wie een vraag van een bot beantwoordt, keurt goed en werkt in DevOps |
| `f646cd6` | 24-11 | source control achter een abstracte `ScmProvider` (PR 97496) |
| `e252676` | 24-11 | "Repo's gebruiken" in plaats van "DevOps gebruiken", standaard aan |
| `50004ae` | 24-11 | GitHub als tweede provider (GitHub App, token per persoon; PR 97499) |
| `d5b45ef` | 24-11 | gekoppeld account tonen, App-installatie, duidelijke weigeringen (PR 97500) |
| `760a4bd` | 24-11 | keuzelijst met de accounts waar de App is geinstalleerd |
| `c754929` | 24-11 | repo- en projectlijsten volledig lezen, niet afgekapt voor de bot |
| `c717385` | 24-11 | eerste koppeling zet *Repo's gebruiken* aan voor bestaande bots |
| `509f8b7`, `1a8736f` | 24-11 | uitleg GitHub App: eigenaar, unieke naam, per omgeving (PR 97501) |
| `f66dadc` | 27-11 | repo-toegang van alle projectleden controleren (PR 97811) |

Chats:
- *azure to github?*: PAT tegenover GitHub App [1537], [1538], [1574]; provider bij het project [1578]; gratis accounts en persoonlijke accounts [1580]; het vinkje [1624].
- *github repo support*: hoe de App werkt en de drie voorwaarden [1798], [1801]; koppelen in twee stappen [1809]; voorbeeld met vijf collega's [1811]; GitHub koppelen per persoon [1817]; gebouwd [1860]; globaal of per organisatie [1892]; unieke naam en eigenaar [1895]; "namens" verandert het token niet [2048]; DevOps-rechten [2059], [2067].
- *Diff between repo access and people in project.*: [6717], [6761], [6762].
- Besluiten: [002](../decisions/002-scm-provider-bij-project.md), [003](../decisions/003-github-app-tokens-per-persoon.md), [004](../decisions/004-handelen-namens-de-aanspreker.md), [005](../decisions/005-goedkeuringsniveaus.md).

## Open punten

- **Meerdere koppelingen per project** (bijvoorbeeld DevOps-backend en GitHub-frontend, of repo's uit twee organisaties): op de roadmap; de tools krijgen dan een `source`-parameter die de bot kiest, de gebruiker stelt bij de bot niets in ([besluit 002](../decisions/002-scm-provider-bij-project.md)).
- **Bitbucket** als derde provider: alleen voorzien in de abstractie.
- **Smallere DevOps-scopes** (`vso.project`, `vso.code_write`, `vso.work_write`, `vso.build_execute`): op 23-11 gebouwd en dezelfde dag teruggedraaid; staat op de roadmap. Tot dan heeft een bot in DevOps alle rechten van de aanspreker.
- **Geen uitleg per voorwaarde bij DevOps**: `denied_hint` bestaat alleen voor GitHub; TF401019 komt kaal door.
- **Installatietoken (`[bot]`)** voor routines zonder aanspreker is bewaard voor later ([besluit 003](../decisions/003-github-app-tokens-per-persoon.md)), niet gebouwd.
- **`scm_api` is niet beperkt tot de koppeling** (risico). Clone en push gaan bij GitHub alleen naar gekoppelde repo's, maar `scm_api` accepteert elk relatief pad onder `api.github.com`: een bot kan daarmee elke repo bereiken die de installatie en de aanspreker toelaten, ook buiten de koppeling. Bij DevOps geldt hetzelfde voor elk project in de organisatie. Het bericht bij de oplevering ("een bot kan geen andere repo's clonen of pushen", [1792]) klopt voor git, niet voor de REST-API.
- **Commit-auteur van coding-bots** (niet geverifieerd): voor chatbots zet TeamBots de naam van de aanspreker als auteur, maar de omgeving van Claude Code (`app/coding.py`) krijgt geen `GIT_AUTHOR_*`/`GIT_COMMITTER_*`. De prompt van de provider belooft "Commits you make carry the name of the person who addressed you". Welke auteur er bij coding-bots in commits staat, is niet nagegaan.
- **Tekst voor coding-bots**: `CODING_RULES` zegt "Azure DevOps works through the teambots MCP tools (scm_*)", ook in een GitHub-project.
- **Eigenaar van de GitHub App**: de App staat onder het persoonlijke account `koenvanwijk`; [1895] adviseerde een organisatie. Overdragen kan later (zie [github-app.md](../operations/github-app.md)).
- **Tokens van anderen in de ledencontrole**: `members-check` gebruikt de opgeslagen tokens van alle leden zonder hun actie, en elk lid kan dat starten. Bevestigd in de chat ([6762]), maar zonder besluit in `docs/decisions/`.
- **Ontkoppelen trekt de GitHub-autorisatie niet in**; de persoon moet dat op github.com doen.
- **`next`-controle in de login**: `next` mag niet met `//` beginnen, maar `/\evil.com` gaat door de controle. Starlette codeert de backslash in de `Location`-header als `%5C`, waardoor de browser op het eigen domein blijft (lokaal nagegaan met Starlette 1.10). De bescherming hangt zo af van het gedrag van een niet-vastgepinde bibliotheek; een strengere controle (geen `\`, geen stuurtekens) in `app/auth.py` en `app/github_auth.py` is veiliger.
