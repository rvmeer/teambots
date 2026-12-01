# Plan: een TeamBots-instance per organisatie, met je eigen thuisbasis

Status (01-12-2026): self-host (PR 97825) en Google/GitHub-login (PR 97898) staan op main.
De vervolgbouw staat in [PR 97957](https://dev.azure.com/ictnv/Center%20of%20Innovation/_git/teambots/pullrequest/97957)
op `bot/code-sol/organisation-gateway`: algemene OIDC,
accountkoppeling en voordeur, kortlevende gatewaytokens, REST/SSE/Scherm-proxy,
gezamenlijk project-/statusoverzicht, privéprofiel, telemetrie/workbook en een
digest-gepinde fleet-releasepipeline. **Nog niet in productie uitgerold.**
Keuze van Koen (01-12): **geen aparte gateway**. Een gewone instance werkt met
`TB_GATEWAY=on` als thuisbasis, naast haar eigen projecten, chats en workers.
Bots mogen na eenmalige goedkeuring bij een gekoppelde instance lezen en posten;
een `@bot` start daar een bot **namens de aanspreker**. Geen remote exec of
bestands-/geheimenoverdracht via deze bottools.
Microsoft-consumer is gebouwd (`type: microsoft-consumer`) maar niet live getest;
acceptatie met echte providers/instances blijft open.
Thuisbasisuitbreiding gecontroleerd met 201 gerichte regressies; na de laatste
main-integratie nog 115 tests rond federatie, UI, bots, schedules en coding groen
(overlappende suites, niet optellen). Chromium controleert eigen plus twee
gesimuleerde instances, botsende ID's, gescheiden concepten en toestemming.
PR 97957 blijft voor review, zonder autocomplete of uitrol.
Configuratie en grenzen: [organisatie-instances.md](../operations/organisatie-instances.md).

## Doel
- Elke organisatie draait **een eigen instance**: eigen database, opslag, projectcomputers, geheimen en login. De data van organisaties raakt nooit gemengd.
- Toch heeft een gebruiker **één interface**: je logt één keer in en ziet al je projecten van alle organisaties in dezelfde UI. Het maakt niet uit waar een project echt draait.
- Organisatiegegevens blijven bij de organisatie; de thuisbasis toont ze via een proxy.
  Een expliciet goedgekeurde remote chatactie brengt wel tekst naar de bronchat/bot
  of plaatst tekst in de doelchat. Dat is een bewuste gegevensuitwisseling, geen
  automatische synchronisatie van organisaties.

## Wat is een organisatie?
Een organisatie is één eigen TeamBots-instance met eigen leden, database, geheimen en projectcomputers: ICT Group, het consortium, of Koen privé (`type: private`). Elke regel in `fleet.yaml` is er één.

## Keuzes (Koen, 30-11-2026)
1. **Eén gezamenlijke interface** met project- en statusoverzicht, geen los beheerdashboard.
2. **Elke organisatie een eigen tenant**, en **niet elke organisatie heeft Microsoft**. De login moet dus met elke OIDC-provider werken.
3. **Instances blijven ook los bereikbaar**, met hun eigen login, naast de voordeur.
4. **Privé-instances** (Gmail, Outlook.com, GitHub) worden ondersteund, maar **niet als dienst** van ICT Group: alleen self-host of eigen cloud.
5. **Geen aparte voordeurserver** (01-12): elke gewone/private instance kan thuisbasis zijn.
6. **Bots tussen instances:** lezen, posten en via een mention een bot starten, namens
   de aanspreker; telkens expliciete goedkeuring en audit aan beide kanten.

## Architectuur

```
            gebruiker (één login + gekoppelde accounts)
                          │
                ┌─────────▼─────────┐
                │ eigen thuisbasis   │  TB_GATEWAY=on
                │ UI + eigen projecten│ gewone instance + fleet.yaml
                └──┬──────┬──────┬──┘
     kort JWT per   │      │      │   REST, SSE, Scherm-websocket
     instance       ▼      ▼      ▼
              org A (Entra) org B (Okta)  privé (Google)
              eigen login   eigen login   eigen login
```

### 1. Algemene OIDC-login per instance
- Per instance stel je één of meer providers in (issuer, client-id, secret in Key Vault of `.env`): Entra, Okta, Google Workspace, Keycloak, Auth0, of persoonlijke accounts.
- Een gebruiker wordt herkend aan `(issuer, sub)`, niet meer aan het Entra-`oid`. Bestaande gebruikers gaan mee via een migratie.
- `app/social_login.py` behoudt Google/GitHub. `app/oidc.py` voegt generieke discovery, PKCE, nonce en ondertekende ID-tokenvalidatie toe via `TB_OIDC_PROVIDERS`; `email_verified=true` blijft verplicht. Microsoft-consumer: `type: microsoft-consumer` (vaste tenant, `tid`-controle, e-mailclaim zonder `email_verified`). Zie [inloggen-google-github.md](../operations/inloggen-google-github.md).
- De bestaande `User.oid/tid` blijven behouden. Een aparte `FederatedIdentity` legt `(issuer, sub)` vast; Entra wordt bij de volgende login gemigreerd, Google/GitHub via hun stabiele provider-ID, nooit op e-mail.
- De Azure DevOps-koppeling blijft apart (`UserToken`, provider `azure-devops`), alleen voor organisaties die DevOps gebruiken.

### 2. De thuisbasis
- Een gewone `TEAMBOTS_MODE=instance` met `TB_GATEWAY=on`; ook te combineren met
  `TEAMBOTS_PROFILE=private`. Eigen database, workers en projectcomputers blijven actief.
  `TEAMBOTS_MODE=gateway` en de oude gatewaytemplates zijn alleen compatibiliteit
  met het eerdere ontwerp, niet meer de aanbevolen inrichting.
- Register `fleet.yaml` met per instance: `org`, `url`, `instance_id`, `type` (`organisatie` of `private`), eigenaar en een `idp`-blok (issuer, client-id, type).
- Je logt in met één account. Onder **Organisatie koppelen** log je één keer in bij de provider van elke andere organisatie; de voordeur bewaart per gebruiker de gekoppelde `(issuer, sub)`.
- De beheerder configureert kandidaat-instances en wederzijds vertrouwen. Gebruikers
  koppelen zelf hun eigen accounts en staan op de doel-instance hun thuisbasis toe.

### 3. Vertrouwen tussen voordeur en instance
- De voordeur stuurt per verzoek een JWT van 60 s. `iss` is de vertrouwde voordeur, `account_issuer` de provider van het gekoppelde organisatieaccount en `sub` diens subject. E-mail wordt niet gebruikt om via een token rechten toe te kennen.
- De instance (`app/auth.py`, `signed_in_user`) controleert handtekening/JWKS, exacte gateway-`iss`, `aud = instance_id`, geldigheid en een lokaal ingestelde accountprovider. Er moet al een lokale identiteit bestaan: eerst rechtstreeks inloggen.
- De instance koppelt het aan haar eigen `User` en **controleert zelf lidmaatschap en rechten**. De toegang blijft bij de organisatie.
- De doel-instance heeft `TB_TRUSTED_GATEWAYS`, een lijst van expliciete issuer/JWKS-paren.
  De gebruiker staat elke bron afzonderlijk toe via **Toegang van andere instances**.
  Intrekken blokkeert nieuwe verzoeken direct; open streams moet je sluiten.
  Authenticatie wordt gelogd, zonder tokens of chatinhoud. Er wordt niet automatisch
  een derde instance doorgekoppeld.

### 4. Proxy en project-ID's
- De voordeur levert de bestaande UI (`app/static`) en stuurt `/api/projects/{org}:{id}/...` door naar de juiste instance, inclusief live updates (SSE) en de Scherm-websocket (`/projects/{id}/screen/ws`).
- Lokale `Project.id` en bestaande links blijven integers; alleen projecten van
  gekoppelde instances krijgen in UI/URL's `org:id`. De thuisbasis haalt `org:` eraf.
- Losse chat-/bot-/documentroutes worden via `/f/{org}/api/...` aan de instance gebonden; lokale nummers blijven daar integers. Ook concepten en documentcaches zijn per organisatie gescheiden.

### 5. Gezamenlijk project- en statusoverzicht
- `GET /api/projects` blijft lokaal. `GET /api/fleet/projects` combineert de eigen
  projecten met de gekoppelde instances, gelabeld **Deze instance**, organisatie of **Privé**.
- Per project: laatste activiteit, open acties, wachtende approvals, bezige bots. Bron: het bestaande `/api/v1/projects/{id}/status` ([besluit 012](../decisions/012-read-only-api-v1.md)).
- Approvals en `/me/open-items` worden over alle organisaties samengevoegd.
- Een instance die niet reageert: projecten grijs met "niet bereikbaar", de rest werkt door.
- "Nieuw project" vraagt in welke organisatie, als je bij meer dan één hoort.

### 6. Links en notificaties
- Per instance `PUBLIC_BASE_URL` (voordeur of directe URL) voor links in notificaties, mails en DevOps-notes. Beide URL's blijven werken.

### 7. Beheer en versies
- Elke instance krijgt `TEAMBOTS_INSTANCE=<org>` op alle telemetrie (`service.instance.id`), naar een centrale Log Analytics-workspace. Een Azure Monitor-workbook toont per instance health, versie, gebruik, tokens/kosten en fouten (zonder chatinhoud).
- Eén release-pipeline voor alle instances in `fleet.yaml`, zodat UI (van de voordeur) en API van de instances dezelfde versie houden. De API moet compatibel blijven.

### 8. Bots tussen instances
- `remote_list_projects`, `remote_list_chats`, `remote_read_chat`, `remote_post_chat`
  gebruiken uitsluitend het gekoppelde account van de aanspreker.
- Elke aanroep vraagt **eenmalige** goedkeuring, ook met auto-approve, spraak of
  globaal uitgeschakelde approvals. Geen "altijd toestaan".
- Het token is behalve op issuer/audience ook gebonden aan de exacte chatactie
  en inhoud, met een unieke operatie-ID. Herhaling wordt geweigerd.
- De doel-instance controleert opnieuw projectlidmaatschap en chat, toont
  herkomst/bot in het bericht en start vermelde bots als haar lokale gebruiker.
  Resultaten worden niet automatisch teruggestuurd: opnieuw lezen is een nieuwe
  goed te keuren actie. Geen generieke HTTP-tool, remote shell of bestanden.
- Beide instances bewaren auditmetadata (gebruiker, peer, actie, project/chat,
  operatie en uitkomst), geen tekst/token in de audit.

## Privé-instances
- Een instance voor één persoon of een klein groepje, met `TEAMBOTS_PROFILE=private`: geen organisatiebeheer, standaardlimieten (bijvoorbeeld 5 projecten, 1 coding-slot), projectcomputers die pas starten bij gebruik en stoppen bij inactiviteit.
- Login met Google, Microsoft-consumer of GitHub, **alleen op uitnodiging**.
- Eigen AI-sleutels via Geheimen; GitHub of Azure DevOps optioneel.
- ZIP-export van applicatiegegevens/bestanden en bevestigd verwijderen door de eigenaar zijn gebouwd. Ciphertext blijft intact; credentials/configuratie en infrastructuur vallen buiten de export/verwijdering. Verwijderen ondersteunt bewust alleen een eigen SQLite-instance; hosting/back-ups verwijdert de beheerder.
- Via de voordeur staat een privé-instance als eigen regel in `fleet.yaml` (`type: private`).

## Hosting
| Optie | Stand |
|---|---|
| Azure (Bicep, `infra/`) | bestaat |
| Thuisbasis + fleet-release | PR 97957: gewone instance met `TB_GATEWAY=on`, geen extra host; optionele fleet-pipeline/workbook; nog niet uitgerold |
| Privéprofiel | implementatie op dezelfde branch; limieten, uitnodigingen, gegevensexport/verwijderen; geen gehoste dienst |
| VPS met Docker + cloud-init (Hetzner, DigitalOcean, TransIP, OVH, Lightsail, GCE) | gebouwd, `deploy/selfhost/`, PR 97825 |
| Self-host-PaaS en NAS (Coolify, Dokploy, Synology, Unraid) | gebouwd, [self-host.md](../operations/self-host.md) |
| Kubernetes met Helm, `TB_SANDBOX=k8s` | later, voor organisaties met Kubernetes |
| Externe sandbox (Fly Machines, E2B), `TB_SANDBOX=fly` | later, als je geen server wilt beheren |
| ICT Group als dienst | voorlopig niet |

Nieuwe sandbox-backends moeten een gezamenlijke contracttest voor `Sandbox` (`app/sandbox/base.py`) doorstaan: exec, bestanden, sessies, Scherm.

## Bouwvolgorde en huidige uitwerking
1. **Algemene OIDC in de instance**: generieke issuer, Microsoft-consumer, migratie naar `(issuer, sub)`. Tests met Entra en Keycloak in een testcontainer.
2. **Voordeur-token accepteren** in de instance, met `iss`/`aud`/geldigheid en `TEAMBOTS_GATEWAY_TRUST`. Tests: verkeerde `iss`, verkeerde `aud` en verlopen token worden geweigerd.
3. **Thuisbasis** (`TB_GATEWAY=on`) met eigen projecten, gekoppelde accounts en `fleet.yaml`.
4. **Proxy** voor REST, SSE en websocket, met `org:id`-routing.
5. **Samengevoegde projectlijst en status**, en de UI-aanpassingen (label per organisatie, organisatiekeuze bij "Nieuw project").
6. **`TEAMBOTS_INSTANCE`-telemetrie en workbook** (los van de rest te doen).
7. **Privé-profiel** (`TEAMBOTS_PROFILE=private`), export/verwijderen.
8. **Remote chattools**, verplichte eenmalige approvals, herroepbaar vertrouwen per
   gebruiker/bron en audit aan beide kanten.

Stappen 2 t/m 8 zijn in de vervolgimplementatie opgenomen. Stap 1 is aangevuld
met generieke OIDC, Microsoft-consumer en identiteitsmigratie, maar niet met
een live IdP-testcontainer. Alle instances gebruiken dezelfde app-image,
met één immutable digest per opt-in fleet-release; de bestaande productiepipeline
wordt niet vervangen. De eerste provisioning en provideracceptatie blijven bewust
aparte operatorhandelingen.

## Open vragen
- Welke concrete instances en providers worden voor de eerste acceptatie gekoppeld?
- Welke providers gebruiken de organisaties zonder Microsoft concreet (Google Workspace, Okta, ...)? Is er een organisatie zonder eigen provider, zodat een reserve-optie (e-maillink of gehoste Entra External ID) nodig is?
