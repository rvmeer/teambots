# TeamBots op Azure, ontwerp

Datum: 2026-11-20
Repo: `teambots_devops` (Azure DevOps, Center of Innovation)
Referentie: `~/git/teambots` (alleen ter inspiratie, vooral voor de look and feel van de UI; er wordt geen code geport of gekopieerd zonder dat het hier beschreven staat)

## Waarom

Een klein team binnen ICT wil samen met AI-bots werken in gedeelde projecten. Elk project heeft een eigen "computer" (een container) waarin de bots commando's uitvoeren en bestanden bewerken. Het moet in Azure draaien, inloggen gaat met het ICT Entra-account, en de modellen komen uit de bestaande AI Foundry `tandi-openai`. De eerste versie is bewust klein; groei (meer gebruikers, meer projecten) loopt via de roadmap.

## Doelen

- Teamleden loggen in met Entra ID (single-tenant, ICT Group tenant).
- Een gebruiker maakt eigen projecten aan en wordt lid van andere projecten via een uitnodigingslink.
- Per project: meerdere bots, gedeelde chats waarin mensen met elkaar praten en bots aanspreken, een gedeelde projectcontainer, bestanden uploaden, gedeelde projectinstructies (`AGENTS.md`).
- Bots gebruiken alleen modellen uit AI Foundry `tandi-openai`; per bot is het model (deployment) te kiezen.
- Admins kunnen projecten archiveren en terugzetten.
- Een TeamBots-project is gekoppeld aan een Azure DevOps-project (met al zijn repositories). Per bot is instelbaar of hij DevOps mag gebruiken; zo'n bot kan volledig met DevOps werken (repos, branches, commits en pushes, pull requests, work items, pipelines), namens de persoon die hem aanspreekt. Later moet hetzelfde werken met Bitbucket (Atlassian).
- De hele omgeving is reproduceerbaar uit de repo op te bouwen (infra als code plus een deploy-script).

## Niet in deze versie (non-goals)

- Overview-bot / persoonlijke bot en persoonlijke container per gebruiker.
- Privechats met een bot.
- Bots die zelf beslissen of ze reageren (zonder `@`-vermelding).
- Coding bots (Claude Code harnas).
- Andere modelproviders: geen OpenAI-compatible endpoints, Copilot, Claude CLI of router. Geen endpoint-beheer in de UI.
- Kostenoverzicht, budgetten, router.
- Activity feed, routines, MCP, secrets, handoff tussen bots.
- Bitbucket-koppeling (wel voorbereid via de provider-interface, zie DevOps-koppeling).
- Koppeling met meer dan een DevOps-project per TeamBots-project.
- Virtueel scherm met browser (computer use, noVNC).
- Kennisbank in git, memory, skills, leren uit gesprekken.
- App-rollen in Entra, SSO-groepsfilter.
- Voice / externe API, PWA.

## Anti-goals (zou een mislukking zijn, ook als het technisch werkt)

- Een bot of gebruiker kan bij een project, chat of container waar hij geen toegang toe heeft.
- Iemand die geen lid is van een project kan de chats, bestanden of bots van dat project zien (ook admins niet, tenzij ze lid zijn).
- Sleutels of wachtwoorden staan in de repo, in images of in de container van een project. Dat geldt ook voor DevOps-tokens van gebruikers.
- Een bot doet in DevOps iets wat de persoon die hem aansprak zelf niet mag, of handelt namens iemand anders dan die persoon.
- Een container kan de VM overnemen (bijvoorbeeld via de Docker-socket).
- De app is vanaf internet bereikbaar zonder Entra-login (behalve de loginflow en een health check).

## Randvoorwaarden

- Subscription: `T&I Experimentation` (tenant ICT Group, `ictgroup.eu`).
- Resource group: `rg-teambots` (bestaat nog niet, wordt aangemaakt).
- AI Foundry: `tandi-openai` in `tandi-openai-rg`, kind AIServices, regio swedencentral, endpoint `https://tandi-openai.cognitiveservices.azure.com/`. Nu staat er een deployment: `gpt-4o` (2024-11-20, GlobalStandard).
- Gewone gebruikers mogen in deze tenant geen app-registraties maken. De deployer heeft er al meerdere op zijn naam en heeft waarschijnlijk die rechten; anders maakt een Entra-beheerder de registratie aan.
- De deployer is Owner op de subscription, dus Bicep kan alle rollen toewijzen, ook op `tandi-openai` in `tandi-openai-rg`.
- Policy-initiatief `ICTGROUP Default` op de subscription: toegestane regio's o.a. westeurope en swedencentral; Key Vault met RBAC, soft delete en purge protection; managementpoorten (SSH) dicht; alle NSG-poorten beperkt. Er is geen policy die een publiek IP blokkeert.
- Azure DevOps-organisatie `ictnv` (`https://dev.azure.com/ictnv`) hangt aan dezelfde Entra-tenant: een Entra-token van een ICT-gebruiker voor resource `499b84ac-1321-427f-aa17-267ca6975798` (Azure DevOps) werkt direct op de REST-API (getest op 2026-11-20).
- Mogelijk staat user consent voor de gedelegeerde Azure DevOps-permissies in de tenant uit; dan is eenmalig admin consent voor de app-registratie nodig.
- Klein team: tientallen gebruikers en hooguit enkele tientallen projecten, waarvan een paar tegelijk actief.

## Aanpak

Overwogen:

1. **Alles op een VM met docker compose (gekozen).** App, sandbox-beheerder en projectcontainers op een VM. Caddy voor HTTPS, de app doet zelf de Entra-login (OIDC), modellen via de managed identity van de VM. Eenvoudig, goedkoop, lijkt op de referentie.
2. **App op Azure Container Apps, sandboxes op een VM.** Managed HTTPS en Entra (Easy Auth), maar de app en de sandbox-beheerder moeten dan over het netwerk praten in plaats van over een lokale socket. Meer onderdelen en een extra beveiligingsgrens. **Op de roadmap** als mogelijke vervolgstap.
3. **App Service plus VM.** Zelfde nadelen als 2 zonder voordeel; afgevallen.
4. **AKS.** Projectcontainers als pods met een eigen persistente schijf, sandbox-beheer via de Kubernetes-API (beperkt tot een namespace), sterkere isolatie met Pod Sandboxing (Kata), automatisch opschalen. Kost grofweg 2 tot 3 keer zoveel en vraagt Kubernetes-kennis. **Op de roadmap** als migratie.

Gekozen: 1, omdat het voor een klein team het snelst werkend is en het minste kost. Om de weg naar 2 en 4 open te houden zit de sandbox-laag achter een vaste interface met nu alleen een Docker-backend.

## Architectuur

```
Internet --443--> [VM: Standard_D4as_v5, Ubuntu 24.04]
                    caddy (TLS, Let's Encrypt) --> app (FastAPI, :8080)
                    app --unix socket--> sandboxd (enige met Docker-socket, geen netwerk)
                    sandboxd --> tb-p<id> (een container per project, volume tb-p<id>)
                    app --managed identity--> Key Vault (secrets, admins)
                    app --managed identity--> tandi-openai (chat completions, lijst deployments)
```

### Componenten

- **app**: Python 3.12, FastAPI, SQLModel op SQLite (bestand op de datadisk). Web-UI zonder build-stap (`index.html`, `app.css`, `app.js`) in de stijl van de referentie (`~/git/teambots/app/static`): sidebar met projecten en bots, chatweergave, donker en licht thema. Live updates (stappen van een bot, goedkeuringskaarten) via Server-Sent Events.
- **sandboxd**: kleine dienst, zelfde image als de app, met de Docker-socket, `network_mode: none`, luistert op een Unix-socket die alleen met de app gedeeld wordt. Smalle API: container van een project starten/stoppen, commando uitvoeren in de sessie van een bot, bestand lezen/schrijven, project-volume verwijderen. Image, limieten en netwerk komen uit de eigen omgeving van sandboxd, niet uit de verzoeken van de app.
- **Projectcontainer** `tb-p<id>`: image `teambots-sandbox` (Debian/Python slim plus git, curl, jq, nodejs, tmux; geen desktop of browser in deze versie). Draait als gebruiker `bot`, alle capabilities gedropt, 2 CPU / 2 GB / 512 processen. Workspace `/workspace` op volume `tb-p<id>`. Netwerk: uitgaand internet toegestaan, geen toegang tot het Azure-metadata-endpoint (169.254.169.254) zodat een container de managed identity van de VM niet kan gebruiken. Projectcontainers kunnen elkaar, de app en sandboxd niet bereiken (eigen Docker-netwerk zonder inter-container verkeer). *(Keuze van de ontwerper.)*
- **Stilstand**: een projectcontainer die 2 uur niet gebruikt is wordt gestopt en start bij het volgende gebruik opnieuw. Bestanden in `/workspace` blijven, de terminal-sessies van de bots starten dan opnieuw (werkmap en variabelen terug naar begin). *(Keuze van de ontwerper, om geheugen en CPU op de VM vrij te houden.)*
- **caddy**: reverse proxy met automatisch Let's Encrypt-certificaat voor de Azure DNS-naam.

### Sandbox-interface

Een abstracte interface (`start`, `stop`, `exec_in_session`, `read_file`, `write_file`, `destroy`) met nu alleen `DockerBackend` (via sandboxd). Een `KubernetesBackend` kan later naast komen zonder de rest van de app te wijzigen.

### Terminal-sessie per bot

Alle bots van een project delen een container. Elke bot heeft daarin een eigen, blijvende terminal-sessie (tmux-sessie `bot<id>`), zodat werkmap en omgevingsvariabelen tussen commando's behouden blijven. Er is een sessie per bot, gedeeld over alle chats van het project (alles in een project is voor alle leden zichtbaar). Beurten van dezelfde bot uit verschillende chats worden achter elkaar afgewerkt (een wachtrij per bot). Een commando van de bot wordt in zijn sessie uitgevoerd; de app wacht op afronding (met timeout, standaard 60 s, max instelbaar) en geeft output plus exitcode terug. *(Keuze van de ontwerper: tmux als mechanisme; de bouwer mag een gelijkwaardig mechanisme kiezen, zolang de sessie per bot blijft bestaan en output en exitcode betrouwbaar terugkomen.)*

## Functionaliteit

### Inloggen

- OIDC authorization code flow met PKCE tegen Entra ID, single-tenant app-registratie. Elke gebruiker in de ICT-tenant mag inloggen; geen app-rollen, geen "toewijzing vereist".
- De gebruiker wordt geidentificeerd met `oid` (+ `tid`); e-mail uit `preferred_username`/`email` en naam uit `name` worden bij elke login bijgewerkt.
- Na login een sessiecookie (HttpOnly, Secure, SameSite=Lax), geldig 30 dagen. Geen lokale wachtwoorden.

### Admins

- Key Vault-secret `teambots-admins`: kommagescheiden lijst e-mailadressen, beginwaarde `ralf.van.meer@ict.nl`.
- De app leest het secret bij het opstarten en daarna elke 5 minuten opnieuw; vergelijking zonder hoofdlettergevoeligheid.
- Admins zien alle projecten (ook gearchiveerde) in een beheerscherm en kunnen archiveren en terugzetten. Admins zien geen chats, bots of bestanden van projecten waar ze geen lid van zijn; het beheerscherm toont alleen naam, eigenaar, aantal leden en status.

### Projecten en leden

- Iedere gebruiker kan een project aanmaken (naam, optioneel klant/omschrijving) en wordt eigenaar.
- Je ziet alleen projecten waar je lid van bent.
- Lid worden alleen via een uitnodigingslink (`/?invite=<code>`) die de eigenaar maakt. De eigenaar kan links intrekken en leden verwijderen. Een link is herbruikbaar tot hij wordt ingetrokken. *(Keuze van de ontwerper; vervaldatum is een latere uitbreiding.)*
- Rollen binnen een project: eigenaar en lid. Een project kan meerdere eigenaars hebben, allemaal gelijk. Elke eigenaar kan een bestaand lid eigenaar maken, een eigenaar terugzetten naar lid of verwijderen, zolang er minstens één eigenaar overblijft. Een TeamBots-admin kan via het beheerscherm hetzelfde, ook zonder lid te zijn. Eigenaarschap staat in `Membership.role`; `Project.owner_id` is alleen nog "aangemaakt door".
- **Archiveren** (admin): het project verdwijnt voor alle leden, de container wordt gestopt, chats, bestanden en volume blijven bewaard. **Terugzetten** (admin) maakt het weer zichtbaar; de container start bij het eerste gebruik.
- Verwijderen van een project is in deze versie niet mogelijk (alleen archiveren).

### Bots

- Elk lid kan bots maken in een project. Instellingen: naam, instructies, model (deployment uit `tandi-openai`), en "commando's automatisch goedkeuren" (standaard uit).
- Elk lid mag een bot wijzigen of verwijderen. Verwijderen is een soft delete: de bot verdwijnt uit de UI en kan niet meer aangesproken worden, maar zijn berichten blijven in de chats staan. *(Keuze van de ontwerper.)*
- Een verwijderd lid verliest toegang; zijn berichten blijven in de chats staan. *(Keuze van de ontwerper.)*
- De modellijst wordt opgehaald via de Azure Resource Manager-API (deployments van `tandi-openai`, gecachet 10 minuten). Alleen deployments met capability `chatCompletion: "true"` worden getoond. Een nieuwe chat-deployment in de Foundry verschijnt dus vanzelf. *(Keuze van de ontwerper.)*
- Contextvenster en parameterverschillen (bijv. `max_completion_tokens` en geen `temperature` bij reasoning-modellen) komen uit een kleine tabel in de code per modelfamilie, met een veilige standaard (128k tokens, `max_completion_tokens`, geen temperature). *(Keuze van de ontwerper.)*

### Chats

- Een project heeft een of meer chats (een soort kanalen); elk lid kan een chat aanmaken en hernoemen. Bij een nieuw project wordt een chat `algemeen` aangemaakt. *(Keuze van de ontwerper.)*
- Elk lid van het project ziet alle chats volledig: berichten van mensen, antwoorden van bots en de stappen die bots zetten.
- Mensen praten in een chat met elkaar. Een bot reageert alleen als hij in een bericht van een mens met `@botnaam` wordt aangesproken. Berichten van bots activeren geen andere bots, zodat bots niet op elkaar blijven reageren. *(Laatste deel: keuze van de ontwerper.)* `@` in het berichtvak toont de bots van het project.
- Een bot ziet bij een beurt de recente berichten van die chat (van mensen en bots) als context.
- Agent-loop: systeemprompt = algemene werkwijze + instructies van de bot + `AGENTS.md` van het project + datum. Tool calling via de Azure OpenAI chat completions API. Maximaal 40 tool-rondes per beurt.
- Stappen van de bot (commando's, bestandsacties) worden per beurt ingeklapt getoond; output opent bij klikken.
- Stopknop beeindigt een lopende beurt.
- Geschiedenis die niet meer in het contextvenster past wordt afgekapt (oudste berichten eerst). Samenvatten is een latere uitbreiding.

### Tools van een bot

- `run_command(command, timeout?)`: in de eigen terminal-sessie van de bot.
- `read_file(path)`, `write_file(path, content)`, `list_files(path)`: binnen `/workspace` van het project.

### Goedkeuring

- `run_command` en `write_file` vragen goedkeuring, tenzij "automatisch goedkeuren" aan staat bij de bot. `read_file` en `list_files` niet.
- Goedkeuringskaart in de chat: Eenmalig toestaan / Altijd toestaan / Weigeren. "Altijd toestaan" geldt voor die tool (`run_command` of `write_file`) voor deze bot in deze chat, niet voor andere chats. *(Keuze van de ontwerper.)* Alleen de persoon die de bot aansprak kan de kaart beantwoorden; de andere leden zien de kaart en de uitkomst wel.

### Bestanden

- Uploaden via een Bestanden-pagina per project, de paperclip in de chat, of slepen. Bestanden komen in `/workspace/uploads/` van het project; elk lid en elke bot van het project kan ze lezen.
- Max 25 MB per bestand, niets wordt overschreven (volgnummer bij dubbele naam). Downloaden en verwijderen via de Bestanden-pagina.

### Projectinstructies

- `AGENTS.md` per project, opgeslagen in de database, door elk lid te bewerken in de UI. Maximaal 12.000 tekens in de prompt.

## DevOps-koppeling

### Koppelen

- De eigenaar van een TeamBots-project koppelt het aan een Azure DevOps-project: organisatie (standaard `ictnv`) en project, gekozen uit de projecten die de eigenaar zelf in DevOps ziet. Ontkoppelen of wijzigen kan alleen de eigenaar. Een TeamBots-project heeft hooguit een koppeling.
- Er wordt niets automatisch gecloned; bots clonen de repos die ze nodig hebben.

### Identiteit: namens de aanspreker

- Bij het inloggen vraagt de app naast de OIDC-scopes en `offline_access` de gedelegeerde Azure DevOps-scope `user_impersonation` onder resource `499b84ac-1321-427f-aa17-267ca6975798`. Een bot heeft in DevOps dus dezelfde rechten als de persoon die hem aanspreekt; de app beperkt dat met de instelling "DevOps gebruiken" per bot en goedkeuring voor elke schrijfactie. Besloten op 2026-11-23, omdat de app-registratie zo is ingericht; de smallere scopes `vso.project`, `vso.code_write`, `vso.work_write` en `vso.build_execute` staan op de roadmap. De app bewaart per gebruiker het refresh token versleuteld in de database (sleutel uit Key Vault) en haalt daarmee kortlevende access tokens op (MSAL, confidential client).
- Een DevOps-actie van een bot gebruikt altijd het token van de persoon die de bot in dat bericht aansprak. Heeft die persoon geen rechten in DevOps, dan faalt de actie met de foutmelding van DevOps; de bot meldt dat in de chat.
- Is het refresh token verlopen of ingetrokken, dan toont de chat een kaart "Opnieuw inloggen voor DevOps" voor die persoon.

### Instelling per bot

- Bot-instelling "DevOps gebruiken" (standaard uit). Alleen bots met deze instelling krijgen de DevOps-tools, en alleen als het project gekoppeld is.

### Tools (alleen voor bots met DevOps aan)

- `scm_api(method, path, body?)`: generieke aanroep van de REST-API van de provider, relatief aan de organisatie (bijv. `GET {project}/_apis/git/repositories`). Hiermee kan de bot alles wat de REST-API biedt: repos, branches, pull requests (aanmaken, reageren, stemmen, afronden), work items (WIQL, aanmaken, bijwerken, reageren), pipelines (lijst, starten, status, logs). Alleen hosts van de provider (`dev.azure.com`, `vssps.dev.azure.com`, `*.visualstudio.com`) zijn toegestaan; het pad mag niet buiten de gekoppelde organisatie gaan. Antwoorden worden ingekort tot een vaste maximale lengte.
- `scm_clone(repo, branch?)`: clonet een repo van het gekoppelde project naar `/workspace/repos/<repo>` in de projectcontainer.
- `scm_fetch(repo)` en `scm_push(repo, branch)`: fetch/pull en push voor een gecloonde repo.
- Bij clone, fetch en push geeft de app het token alleen voor de duur van dat ene git-commando mee via stdin aan een git credential helper in een kortlevend proces; het token komt niet in de git-config, de omgeving van de bot-sessie of op schijf in de container. *(Keuze van de ontwerper; de bouwer mag een gelijkwaardig mechanisme kiezen dat aan dezelfde eis voldoet, bijv. een eenmalige worker-container zoals `git_push` in de referentie.)*
- Commits die de bot in de container maakt krijgen als auteur de naam en het e-mailadres van de aanspreker (via `GIT_AUTHOR_*`/`GIT_COMMITTER_*` in de omgeving van dat commando). *(Keuze van de ontwerper.)*
- In de systeemprompt van een bot met DevOps staan de gekoppelde organisatie en het project, en een korte uitleg van de tools.

### Goedkeuring

- Lezen (`scm_api` met GET, `scm_clone`, `scm_fetch`) vraagt geen goedkeuring.
- Schrijven (`scm_api` met POST/PUT/PATCH/DELETE, `scm_push`) vraagt goedkeuring van de aanspreker, ook als "commando's automatisch goedkeuren" aan staat. "Altijd toestaan" geldt hier per tool, per bot, per chat en per aanspreker: een schrijfactie onder iemands naam vraagt altijd eerst diens eigen goedkeuring. (Aangepast na de code-review.) *(Keuze van de ontwerper: schrijfacties in DevOps gebeuren onder de naam van een persoon.)*

### Provider-interface

- Een interface `ScmProvider` met `list_projects(user)`, `api(user, method, path, body)`, `git_credentials(user)`, `allowed_hosts()`. Nu alleen `AzureDevOpsProvider`. Een `BitbucketProvider` (Atlassian OAuth 2.0 per gebruiker, eenmalig koppelen) komt later; de tools en de koppeling zijn provider-onafhankelijk opgezet (`scm_*`).

## Azure-infrastructuur

Alles in `rg-teambots`, regio **westeurope** *(keuze van de ontwerper: dichtbij de gebruikers; de Foundry blijft in swedencentral)*, beschreven in Bicep in de repo:

- **VNet** met een subnet en **NSG**: inbound alleen 443 en 80 (80 voor de Let's Encrypt-challenge en redirect naar 443). Geen SSH vanaf internet.
- **Public IP** (Standard, statisch) met DNS-label, bijvoorbeeld `teambots-ict` -> `teambots-ict.westeurope.cloudapp.azure.com`.
- **VM** Standard_D4as_v5 (4 vCPU, 16 GB), Ubuntu 24.04, OS-disk 64 GB, **datadisk 128 GB** (Premium SSD) voor Docker-data, SQLite en volumes. System-assigned managed identity. Cloud-init installeert Docker en de compose-plugin.
- **Container Registry** (Basic): images `teambots-app` en `teambots-sandbox`. De VM haalt ze op met zijn managed identity (AcrPull).
- **Key Vault** (RBAC-modus, soft delete en purge protection aan, verplicht door policy): secrets `teambots-admins`, `teambots-secret-key` (sessie-ondertekening), `teambots-entra-client-secret`. VM-identity: Key Vault Secrets User.
- **Rollen op `tandi-openai`** voor de VM-identity: Cognitive Services OpenAI User (chat completions) en Reader (deployments lijsten).
- **Entra app-registratie** `TeamBots`: single-tenant, redirect URI `https://<dns-naam>/auth/callback`, client secret in Key Vault. API-permissies: Microsoft Graph `openid`, `profile`, `email`, `offline_access` en Azure DevOps `user_impersonation` (gedelegeerd). Aangemaakt door het deploy-script met `az ad app` (of handmatig door een Entra-beheerder als de rechten ontbreken).
- **Backup**: Azure Backup van de VM (dagelijks, 7 dagen bewaren) via een Recovery Services-kluis.
- **Kantooruren**: de VM draait op werkdagen van 09:00 tot 18:00. Azure auto-shutdown zet hem om 18:00 uit en de Logic App `logic-teambots-start` start hem van maandag tot en met vrijdag om 09:00; in het weekend blijft hij uit ([besluit 039](../../decisions/039-vm-alleen-tijdens-kantooruren.md)).

### Deployen

- `infra/main.bicep` plus parameters.
- `scripts/deploy.sh`: Bicep uitrollen, app-registratie aanmaken/bijwerken, secrets zetten (admins alleen bij eerste keer), images bouwen met `az acr build`, en op de VM via `az vm run-command` de compose-file plaatsen en `docker compose pull && docker compose up -d` draaien.
- Beheer van de VM via `az vm run-command`. Voor echte SSH zet je tijdelijk een NSG-regel voor je eigen IP open.
- Een Azure DevOps-pipeline is een latere stap (roadmap).

## Beveiliging (samengevat)

- Alleen de app praat met sandboxd; alleen sandboxd heeft de Docker-socket.
- Projectcontainers hebben geen toegang tot het metadata-endpoint van de VM (iptables-regel op de Docker-bridge), dus niet tot de managed identity, Key Vault of de Foundry.
- Elk API-verzoek controleert lidmaatschap van het project; het live-eventkanaal (SSE) stuurt alleen events van projecten waar de gebruiker lid van is. Gearchiveerde projecten zijn voor niet-admins onbereikbaar (404).
- Geen geheimen in repo of images; alles via Key Vault en managed identity.
- Rate limit op de loginroutes; `/docs` en `/openapi.json` uit.

## Testen

- `pytest` met een mock van de Azure OpenAI-API (tool calls scriptbaar, zoals `tests/mock_llm.py` in de referentie) en een lokale sandbox-backend (subprocess, alleen voor tests en ontwikkeling).
- Tests voor de DevOps-tools tegen een mock van de DevOps-API: token van de aanspreker wordt gebruikt, hosts buiten de provider worden geweigerd, schrijfacties vragen altijd goedkeuring, bots zonder DevOps-instelling krijgen de tools niet.
- Tests voor toegangsregels: lidmaatschap, uitnodigingen, archiveren, admins, wie een goedkeuringskaart mag beantwoorden, bots die alleen op `@`-vermelding van een mens reageren.
- Rooktest na deploy: inloggen, project aanmaken, bot maken, bot in een chat aanspreken, commando laten uitvoeren met goedkeuring, bestand uploaden, project koppelen aan een DevOps-project, een repo laten clonen en een work item laten lezen.

## Roadmap (na deze versie)

- App naar Azure Container Apps (optie 2).
- Migratie naar AKS (projectcontainers als pods, KubernetesBackend, Pod Sandboxing).
- Azure DevOps-pipeline voor build en deploy.
- Privechats met een bot; bots die zelf beslissen of ze reageren.
- Virtueel scherm met browser, routines, MCP, secrets, kennisbank, kostenoverzicht.
- Overview-bot, coding bots.
- Bitbucket-provider (Atlassian), meerdere DevOps-projecten per TeamBots-project.
- App-rollen of groepsfilter in Entra.

## Overgelaten aan de bouwer

- Datamodel en API-routes in detail.
- Exacte UI-opbouw, zolang die de stijl van de referentie volgt.
- Hoe de agent-loop beurten en annulering intern afhandelt.
- Precieze inhoud van het sandbox-image (aanvullen met wat bots nodig hebben).
