# Plan: een TeamBots-instance per organisatie, met één voordeur

Status: voorstel (opus, 30-11-2026), op vraag van Koen. Keuzes van Koen staan hieronder. **Gebouwd:** self-host (PR 97825) en inloggen met Google/GitHub (PR 97898). **Nog niet gebouwd:** algemene OIDC per instance, de voordeur, de proxy, het overzicht over alle organisaties en het privé-profiel.

## Doel
- Elke organisatie draait **een eigen instance**: eigen database, opslag, projectcomputers, geheimen en login. De data van organisaties raakt nooit gemengd.
- Toch heeft een gebruiker **één interface**: je logt één keer in en ziet al je projecten van alle organisaties in dezelfde UI. Het maakt niet uit waar een project echt draait.
- Chats, bestanden en Scherm blijven in de instance van de organisatie. De voordeur stuurt alleen door.

## Keuzes (Koen, 30-11-2026)
1. **Eén gezamenlijke interface** met project- en statusoverzicht, geen los beheerdashboard.
2. **Elke organisatie een eigen tenant**, en **niet elke organisatie heeft Microsoft**. De login moet dus met elke OIDC-provider werken.
3. **Instances blijven ook los bereikbaar**, met hun eigen login, naast de voordeur.
4. **Privé-instances** (Gmail, Outlook.com, GitHub) worden ondersteund, maar **niet als dienst** van ICT Group: alleen self-host of eigen cloud.

## Architectuur

```
            gebruiker (één login + gekoppelde accounts)
                          │
                ┌─────────▼─────────┐
                │ voordeur (gateway) │  TEAMBOTS_MODE=gateway
                │ UI + fleet.yaml    │  geen chatinhoud
                └──┬──────┬──────┬──┘
     kort JWT per   │      │      │   REST, SSE, Scherm-websocket
     instance       ▼      ▼      ▼
              org A (Entra) org B (Okta)  privé (Google)
              eigen login   eigen login   eigen login
```

### 1. Algemene OIDC-login per instance
- Per instance stel je één of meer providers in (issuer, client-id, secret in Key Vault of `.env`): Entra, Okta, Google Workspace, Keycloak, Auth0, of persoonlijke accounts.
- Een gebruiker wordt herkend aan `(issuer, sub)`, niet meer aan het Entra-`oid`. Bestaande gebruikers gaan mee via een migratie.
- Basis is er al: `app/social_login.py` (Google OIDC, GitHub OAuth) met toegang op uitnodiging, `TB_LOGIN_ALLOW`, `email_verified` en `TB_GOOGLE_ALLOWED_HD`. Zie [inloggen-google-github.md](../operations/inloggen-google-github.md). Wat ontbreekt: een generieke OIDC-provider (willekeurige issuer) en Microsoft-consumer.
- De Azure DevOps-koppeling blijft apart (`UserToken`, provider `azure-devops`), alleen voor organisaties die DevOps gebruiken.

### 2. De voordeur
- Dezelfde codebase in `TEAMBOTS_MODE=gateway`, met een eigen Bicep-module en een eigen domein.
- Register `fleet.yaml` met per instance: `org`, `url`, `instance_id`, `type` (`organisatie` of `private`), eigenaar en een `idp`-blok (issuer, client-id, type).
- Je logt in met één account. Onder **Organisatie koppelen** log je één keer in bij de provider van elke andere organisatie; de voordeur bewaart per gebruiker de gekoppelde `(issuer, sub)`.
- Geen admin consent nodig: elke organisatie registreert de voordeur als gewone OIDC-client.

### 3. Vertrouwen tussen voordeur en instance
- De voordeur stuurt per verzoek een kort geldig JWT (~60 s), ondertekend met een sleutel in Key Vault, met `iss`/`sub`/e-mail van het **gekoppelde account van die organisatie**.
- De instance (`app/auth.py`, `signed_in_user`) accepteert dit naast de cookie, controleert via de JWKS van de voordeur, `aud = instance_id` en dat `iss` een eigen ingestelde provider is.
- De instance koppelt het aan haar eigen `User` en **controleert zelf lidmaatschap en rechten**. De toegang blijft bij de organisatie.
- Per instance aan/uit met `TEAMBOTS_GATEWAY_TRUST=on`; een organisatie kiest zelf of ze meedoet.

### 4. Proxy en project-ID's
- De voordeur levert de bestaande UI (`app/static`) en stuurt `/api/projects/{org}:{id}/...` door naar de juiste instance, inclusief live updates (SSE) en de Scherm-websocket (`/projects/{id}/screen/ws`).
- `Project.id` blijft een int per instance; in UI en URL's wordt het `org:id`. De voordeur haalt `org:` eraf, de instance verandert niet.

### 5. Gezamenlijk project- en statusoverzicht
- `GET /api/projects` op de voordeur vraagt bij elke instance de projecten van deze gebruiker op en voegt ze samen, met een label per organisatie (en **Privé**).
- Per project: laatste activiteit, open acties, wachtende approvals, bezige bots. Bron: het bestaande `/api/v1/projects/{id}/status` ([besluit 012](../decisions/012-read-only-api-v1.md)).
- Approvals en `/me/open-items` worden over alle organisaties samengevoegd.
- Een instance die niet reageert: projecten grijs met "niet bereikbaar", de rest werkt door.
- "Nieuw project" vraagt in welke organisatie, als je bij meer dan één hoort.

### 6. Links en notificaties
- Per instance `PUBLIC_BASE_URL` (voordeur of directe URL) voor links in notificaties, mails en DevOps-notes. Beide URL's blijven werken.

### 7. Beheer en versies
- Elke instance krijgt `TEAMBOTS_INSTANCE=<org>` op alle telemetrie (`service.instance.id`), naar een centrale Log Analytics-workspace. Een Azure Monitor-workbook toont per instance health, versie, gebruik, tokens/kosten en fouten (zonder chatinhoud).
- Eén release-pipeline voor alle instances in `fleet.yaml`, zodat UI (van de voordeur) en API van de instances dezelfde versie houden. De API moet compatibel blijven.

## Privé-instances
- Een instance voor één persoon of een klein groepje, met `TEAMBOTS_PROFILE=private`: geen organisatiebeheer, standaardlimieten (bijvoorbeeld 5 projecten, 1 coding-slot), projectcomputers die pas starten bij gebruik en stoppen bij inactiviteit.
- Login met Google, Microsoft-consumer of GitHub, **alleen op uitnodiging**.
- Eigen AI-sleutels via Geheimen; GitHub of Azure DevOps optioneel.
- Export van alles als zip en verwijderen van de hele instance door de eigenaar.
- Via de voordeur staat een privé-instance als eigen regel in `fleet.yaml` (`type: private`).

## Hosting
| Optie | Stand |
|---|---|
| Azure (Bicep, `infra/`) | bestaat |
| VPS met Docker + cloud-init (Hetzner, DigitalOcean, TransIP, OVH, Lightsail, GCE) | gebouwd, `deploy/selfhost/`, PR 97825 |
| Self-host-PaaS en NAS (Coolify, Dokploy, Synology, Unraid) | gebouwd, [self-host.md](../operations/self-host.md) |
| Kubernetes met Helm, `TB_SANDBOX=k8s` | later, voor organisaties met Kubernetes |
| Externe sandbox (Fly Machines, E2B), `TB_SANDBOX=fly` | later, als je geen server wilt beheren |
| ICT Group als dienst | voorlopig niet |

Nieuwe sandbox-backends moeten een gezamenlijke contracttest voor `Sandbox` (`app/sandbox/base.py`) doorstaan: exec, bestanden, sessies, Scherm.

## Bouwvolgorde (advies: de code-bot bouwt dit)
1. **Algemene OIDC in de instance**: generieke issuer, Microsoft-consumer, migratie naar `(issuer, sub)`. Tests met Entra en Keycloak in een testcontainer.
2. **Voordeur-token accepteren** in de instance, met `iss`/`aud`/geldigheid en `TEAMBOTS_GATEWAY_TRUST`. Tests: verkeerde `iss`, verkeerde `aud` en verlopen token worden geweigerd.
3. **Voordeur** (`TEAMBOTS_MODE=gateway`) met login, gekoppelde accounts en `fleet.yaml`.
4. **Proxy** voor REST, SSE en websocket, met `org:id`-routing.
5. **Samengevoegde projectlijst en status**, en de UI-aanpassingen (label per organisatie, organisatiekeuze bij "Nieuw project").
6. **`TEAMBOTS_INSTANCE`-telemetrie en workbook** (los van de rest te doen).
7. **Privé-profiel** (`TEAMBOTS_PROFILE=private`), export/verwijderen.

## Open vragen
- Komt de voordeur-app in de tenant van ICT Group? (aanname: ja)
- Welke providers gebruiken de organisaties zonder Microsoft concreet (Google Workspace, Okta, ...)? Is er een organisatie zonder eigen provider, zodat een reserve-optie (e-maillink of gehoste Entra External ID) nodig is?
