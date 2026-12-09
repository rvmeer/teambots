# Organisatie-instances: uitrol en observability

Elke organisatie houdt haar eigen database, opslag, geheimen en projectcomputers.
Sinds de keuze van Koen op 01-12-2026 is **geen aparte gateway** nodig:
een gewone instance kan als persoonlijke thuisbasis de eigen én gekoppelde
projecten/chats tonen. Dit document beschrijft configuratie, geen uitgevoerde uitrol.

## Thuisbasis op een gewone instance (aanbevolen)

Behoud de gewone Compose-stack, projectcomputers en workers. Voeg aan haar eigen
app-configuratie toe:

```dotenv
TEAMBOTS_MODE=instance
TB_GATEWAY=on
TB_INSTANCE_ID=koen-prive
TB_PUBLIC_URL=https://koen.example.org
TB_FLEET_FILE=/data/fleet.yaml
```

Plaats het register uit de volgende paragraaf in de bestaande app-datamap (bij
self-host bijvoorbeeld `data/fleet.yaml`, zichtbaar als `/data/fleet.yaml`).
Gebruik nooit het workerloze `gateway-compose.yaml` voor deze thuisbasis.
Configureer haar bestaande login en het secret `teambots-gateway-signing-key`
(RSA-PEM, minimaal 2048 bits). De publieke sleutel verschijnt op
`/.well-known/jwks.json`; de private sleutel gaat nooit naar projectcomputers.
Per gebruiker worden alleen de zelf gekoppelde accounts gebruikt; de beheerder
bepaalt welke doel-URL's/providers in `fleet.yaml` staan.

Op iedere **ontvangende** instance stelt de beheerder expliciet in welke bronnen
vertrouwd kunnen worden (geen automatische discovery of transitief vertrouwen):

```dotenv
TB_INSTANCE_ID=ict
TB_TRUSTED_GATEWAYS=[{"issuer":"https://koen.example.org","jwks_url":"https://koen.example.org/.well-known/jwks.json"},{"issuer":"https://consortium.example.org","jwks_url":"https://consortium.example.org/.well-known/jwks.json"}]
```

Een expliciete lege lijst weigert alle bronnen, ook als oude trustinstellingen
nog bestaan. Het oude enkele issuer/JWKS-paar is alleen compatibiliteit; voor
nieuwe federatie en remote bottools is de lijst nodig.

De gebruiker logt eerst **rechtstreeks** bij ICT in, kiest **Toegang van andere
instances** en staat de thuisbasis toe. Daarna koppelt hij vanuit zijn thuisbasis
bij **Organisaties koppelen** het ICT-account. Gebruik bij Entra dezelfde
appregistratie voor de directe callback en de `/auth/fleet/ict/callback` van de
thuisbasis (subjectidentiteiten mogen niet veranderen). De thuisbasis hoeft de
e-mailclaim van een koppeling niet te vertrouwen: alleen een reeds bestaande
lokale identiteit en haar rechten geven toegang.

Intrekken bij de doel-instance blokkeert alle **nieuwe** verzoeken van die bron
voor die gebruiker, ook met een nog geldig 60-seconden-token. Ontkoppelen op de
thuisbasis verwijdert haar gekoppelde account/cache. Reeds geopende SSE-/Scherm-/
terminal-/voiceverbindingen worden niet tijdens ieder frame opnieuw geautoriseerd;
sluit die bij intrekken (of herstart de betrokken app bij een incident).
Een vertrouwde, gehackte thuisbasis kan zich als een toegestaan gekoppeld account
voordoen: kies bronnen bewust, beperk toegang en trek vertrouwen in bij twijfel.

De gewone `/api/projects` en alle integer-ID's blijven lokaal. De UI gebruikt
`/api/fleet/projects` voor het gecombineerde overzicht; alleen remote projecten
krijgen `org:id`. Nieuwe projecten kunnen op **Deze instance** of een gekoppelde
organisatie worden gemaakt. Lokale en remote concepten/gebruikersidentiteiten
blijven gescheiden. Een ontvangen bearer-token kan niet de fleet van de
ontvanger doorlopen naar weer een andere instance.

## Remote chattools voor bots

Op een thuisbasis met `TB_GATEWAY=on` krijgen chat- en coding-bots:
`remote_list_projects(org)`, `remote_list_chats(org, project_id)`,
`remote_read_chat(org, project_id, chat_id, limit?, before_id?)` en
`remote_post_chat(org, project_id, chat_id, text)`. Instance-slugs staan in de
toolbeschrijving; de bot kan geen eigen URL opgeven.

Elke aanroep vraagt een **eenmalige goedkeuring van de aanspreker**, ook voor
lezen en ook als de bot auto-approve heeft, approvals globaal uitstaan of de beurt
via spraak begon. Goedkeuring bindt exacte argumenten en is niet herbruikbaar.
Het ontvangsttoken bindt actie, project/chat en de hash van de gehele inhoud.
Er zijn geen remote exec-, bestands- of geheimen-tools.

Een post wordt op de andere instance als de lokale gebruiker geplaatst, zichtbaar
met broninstance en bronnaam van de bot. Een `@handle` start daar volgens de
normale regels een bot namens die gebruiker, met alleen diens rechten en de
middelen van het doelproject. Lezen levert alleen tekstberichten, geen stappen,
approvals, bijlagen of tooloutput. Er is geen automatisch terugkanaal: een later
antwoord lezen vraagt opnieuw goedkeuring.

Beide kanten bewaren metadata in `FederationAudit`; rechtstreeks ingelogde
gebruikers zien hun laatste 100 acties op `/api/federation/audit` (ook bereikbaar
via **Toegang van andere instances**). Audit bevat geen tekst of tokens.
Ontvangen operaties worden vooraf geregistreerd en bij herhaling geweigerd.
Bij een netwerkfout is de uitkomst mogelijk onbekend: controleer doelchat/audit
voordat je opnieuw goedkeurt/post. Er wordt niet automatisch opnieuw gepost.
Authenticaties en wijzigingen van gebruikerstoestemming worden daarnaast gelogd.

## Eerder gatewayontwerp (alleen compatibiliteit)

Onderstaande aparte gateway-infra en voorbeelden blijven beschikbaar voor het
eerder gemaakte ontwerp. Ze zijn **niet nodig** voor de thuisbasis hierboven.
De fleet-release kan gewone instances zonder extra gateway uitrollen: laat
`--gateway-url`/`--gateway-instance-id` weg (of de overeenkomstige pipelineparameters
leeg). Gebruik daarvoor een operator-release-register met alle uit te rollen hosts;
het runtime-register van elke thuisbasis bevat alleen haar peers, niet zichzelf.

## Wat is aangesloten?

- `scripts/deploy.sh` blijft de **bestaande single-instance-uitrol**. Die bouwt
  images met committags, beheert Entra-registratie/secrets en plaatst de gewone
  Compose-stack op de VM. Het script leest geen `fleet.yaml`, ondersteunt geen
  gateway en is **geen** deploy-adapter voor onderstaande fleet-release.
- `infra/gateway.bicep` is een **los, opt-in provisioning-template**, niet
  aangeroepen door `infra/main.bicep` of `scripts/deploy.sh`.
- `infra/fleet-workbook.bicep` is eveneens een los template.
- `scripts/release-fleet.py` valideert en orkestreert de meegeleverde
  `scripts/deploy-fleet-instance.py`: SSH naar bestaande hosts, Compose-image
  pinnen, pull/start en healthcontrole. Het bouwt geen images en doet geen
  Azure-wijzigingen. Zonder `--execute` wordt niets op de hosts uitgevoerd.

## Register en runtime-instellingen

Gebruik het volgende registerformaat. `client_secret` is een **secretnaam**, nooit
de geheime waarde of een URL. Beheer dit bestand als operationele configuratie:
wijzigingen bepalen naar welke instances de gateway verkeer mag sturen.

```yaml
instances:
  - org: voorbeeld
    url: https://voorbeeld.example.org
    instance_id: teambots-voorbeeld
    type: organisatie
    owner: beheerder@example.org
    idp:
      issuer: https://identity.example.org/realms/voorbeeld
      client_id: gateway-voorbeeld
      client_secret: voorbeeld-gateway-oidc-secret
      type: oidc
```

`org`, HTTPS-origin en `instance_id` moeten uniek zijn. `org` begint met een
kleine letter, bevat alleen kleine letters, cijfers en `-`, en is maximaal 40
tekens. `type` is `organisatie` (standaard) of `private`; `idp.type` is `oidc`
(standaard), `microsoft-consumer` of `github`. Microsoft-consumer gebruikt dezelfde
vaste consumer-issuer als de directe login; bij `github` moet `issuer` exact `https://github.com`
zijn, zonder afsluitende slash. Ook een private instance gebruikt dezelfde registervelden.
Een instance staat op een eigen HTTPS-origin, niet onder een subpad. De issuer
mag wel een pad hebben. De release-validator accepteert maximaal 1000 entries
en een register van maximaal 1 MiB. Onbekende velden zijn niet toegestaan,
ook niet onder `idp`. Bewaar SSH-hosts, gebruikersnamen, installatiepaden en
resourcegroepen dus in een **apart deploymentmanifest** van de adapter, niet in
`fleet.yaml`.

Gateway:

```dotenv
TEAMBOTS_MODE=gateway
TEAMBOTS_INSTANCE=gateway
TB_INSTANCE_ID=teambots-gateway
TB_PUBLIC_URL=https://teambots.example.org
PUBLIC_BASE_URL=https://teambots.example.org
TB_FLEET_FILE=/etc/teambots/fleet.yaml
TB_LOGIN_ALLOW=beheerder@example.org
TB_KEYVAULT_URL=https://your-vault.vault.azure.net/
TB_OIDC_PROVIDERS={"beheer":{"issuer":"https://identity.example.org/realms/beheer","client_id":"gateway-login","client_secret":"gateway-login-oidc-secret","label":"Inloggen"}}
```

`TB_OIDC_PROVIDERS` bevat de provider(s) voor de eerste gatewaylogin; de
`fleet.yaml`-providers zijn voor het afzonderlijk koppelen van organisaties.
Beide gebruiken secretnamen in plaats van geheime waarden.

De gateway heeft het private signing-key-secret `teambots-gateway-signing-key`
nodig, plus de per-provider secretreferenties uit het register en een eigen
sessiegeheim `teambots-secret-key`. De signing-key is een onversleutelde
RSA-private key in PEM-formaat van minstens 2048 bits; bewaar deze alleen als
secret. Registreer voor de voorbeelden de volgende callbacks:

- primaire gatewaylogin: `https://teambots.example.org/auth/oidc/beheer/callback`;
- organisatie koppelen: `https://teambots.example.org/auth/fleet/voorbeeld/callback`.

De infra maakt geen app-registraties, private keys, providersecrets of consent aan.

Voor een GitHub-only private instance kan de fleet-entry bijvoorbeeld zijn:

```yaml
instances:
  - org: prive
    url: https://prive.example.org
    instance_id: teambots-prive
    type: private
    owner: eigenaar@example.org
    idp:
      issuer: https://github.com
      client_id: gateway-github-oauth-client-id
      client_secret: prive-gateway-github-secret
      type: github
```

Maak daarvoor een **aparte GitHub OAuth App** voor de gateway met callback
`https://teambots.example.org/auth/fleet/prive/callback`; dit is niet de
GitHub App voor repositorytoegang. De directe private-instance-login houdt
haar eigen registratie en callback. De koppeling gebruikt dezelfde stabiele
GitHub-account-ID, niet de wijzigbare gebruikersnaam. GitHub is hier een
specifieke OAuth-flow, geen generieke OIDC-provider.

Deelnemende instance:

```dotenv
TEAMBOTS_INSTANCE=voorbeeld
TEAMBOTS_GATEWAY_TRUST=on
TB_INSTANCE_ID=teambots-voorbeeld
TB_GATEWAY_ISSUER=https://teambots.example.org
TB_GATEWAY_JWKS_URL=https://teambots.example.org/.well-known/jwks.json
TB_PUBLIC_URL=https://voorbeeld.example.org
PUBLIC_BASE_URL=https://teambots.example.org
TB_OIDC_PROVIDERS={"voorbeeld":{"issuer":"https://identity.example.org/realms/voorbeeld","client_id":"instance-voorbeeld","client_secret":"voorbeeld-instance-oidc-secret","label":"Voorbeeld"}}
TB_LOGIN_ALLOW=@example.org
```

`TB_PUBLIC_URL` blijft het directe callback-origin. `PUBLIC_BASE_URL` is de
afzonderlijke basis voor notificatielinks; wijzig daarmee geen OIDC-callbacks.
De instance blijft zelf verantwoordelijk voor lidmaatschap en projectrechten.
Gateway-trust is een expliciete keuze van iedere organisatie.
Gebruik voor `TEAMBOTS_INSTANCE` exact de `org`-slug uit het register, zodat
notificatielinks via `config.project_url()` het juiste organisatieprefix krijgen.

Registreer de directe callback
`https://voorbeeld.example.org/auth/oidc/voorbeeld/callback` bij de provider
van de instance. De generieke OIDC-flow vereist expliciet de booleaanse claim
`email_verified=true`. Providers die deze niet leveren worden geweigerd; andere
providers moeten op hun daadwerkelijke claims worden gecontroleerd.

Persoonlijke Microsoft-accounts (Outlook.com) kennen die claim niet. Gebruik
daarvoor `"type":"microsoft-consumer"` met de vaste issuer
`https://login.microsoftonline.com/9188040d-6c67-4c5b-b112-36a304b66dad/v2.0`
(appregistratie met doelgroep "Alleen persoonlijke Microsoft-accounts"):
`{"outlook":{"issuer":"<issuer>","client_id":"...","client_secret":"<secretnaam>","type":"microsoft-consumer","label":"Microsoft"}}`.
De login eist `tid` van de consumer-tenant en een `email`-claim; werk- en
schoolaccounts worden geweigerd. Toegang blijft alleen op uitnodiging. Nog niet
met een live account gevalideerd.

De gebruiker moet eerst rechtstreeks bij de instance hebben ingelogd, daarna
hetzelfde account aan de gateway koppelen. Gatewaytokens provisionen geen
lokale gebruiker. De instance zoekt een reeds bekende identiteit op via
`(account_issuer, sub)`; de provider moet dus bij beide registraties dezelfde
subjectidentiteit leveren (let op pairwise subjects). Het ondertekende JWT heeft
`iss=https://teambots.example.org`, `account_issuer` gelijk aan de OIDC-issuer,
`sub` gelijk aan het gekoppelde subject, `aud` gelijk aan `instance_id` en een
geldigheidsduur van 60 seconden. Verwar gateway-issuer en account-issuer niet.
Nieuwe generieke OIDC-gebruikers moeten via `TB_LOGIN_ALLOW`, de bestaande
adminlijst of een geldige uitnodiging zijn toegelaten; de gateway heeft geen
eigen projecten om een uitnodigingslink voor te maken. Stel daarom voor de
eerste gatewaylogin expliciet het toegestane account in.

## Gateway op de bestaande VM/container-basis

Het gateway-template hergebruikt `scripts/cloud-init.yaml`: Ubuntu, Docker
Compose, Azure CLI, managed identity en een eigen datadisk. Het verwacht een
bestaand ACR, Key Vault en workspace-backed Application Insights **in dezelfde
resource group**. Het kent alleen `AcrPull`, `Key Vault Secrets User` en
`Monitoring Metrics Publisher` aan de VM toe; geen Foundry- of ACR-buildrechten.
Gebruik bij voorkeur een aparte gateway-vault: Secrets User geldt op vaultniveau.
Voer provisioning alleen bewust uit, met de bestaande deploymentidentiteit.

Parameters: `dnsLabel`, `domain`, `sshPublicKey`, `acrName`, `keyVaultName`,
`appInsightsName`, `oidcProviders`; optioneel `instanceId`, `signingSecretName`, `fleetFile`,
`namePrefix`, `vmSize`. De outputs geven VM/IP, niet-geheime runtimeconfiguratie
en een signing-key-referentie terug. Het template plaatst **geen app/config** en
configureert geen DNS, back-up of identiteitsprovider. Alleen 80/443 zijn in de
NSG geopend; SSH en Docker API-poorten niet.
`oidcProviders` is een object met dezelfde niet-geheime structuur als
`TB_OIDC_PROVIDERS` hierboven; Bicep serialiseert het naar die env-instelling.
Het template heeft geen Foundry- of Entra-appregistratie als dependency.

Een beheerde deploy-adapter moet:

1. De eigen DNS-record naar de publieke IP-output laten wijzen.
2. `infra/gateway-compose.yaml` en `infra/gateway.Caddyfile` op de VM plaatsen.
   Gebruik uitsluitend deze kleine stack, niet de normale sandbox-stack.
3. `/etc/teambots/gateway.env` (modus `0600`), het read-only register en
   `/datadisk/teambots/gateway` plaatsen. De Compose-config fixeert het
   registerpad op `/etc/teambots/fleet.yaml`; pas bij een ander `fleetFile` zowel
   mount als containerinstelling aan.
4. `APP_IMAGE=repository@sha256:...`, `TB_DOMAIN` en `TB_VERSION` instellen.
   Gebruik voor `TB_VERSION` dezelfde commit/revisie-identificatie op alle
   targets, ook als het image via digest wordt gepind.
5. De bestaande, reeds toegestane identiteitscontext gebruiken voor pull en
   uitrol; geen deployer- of DevOps-gebruikerscredentials in de app plaatsen.
6. Een begrensde start- en `/healthz`-controle uitvoeren, en falen bij een
   mismatch tussen verwachte en gerapporteerde versie.

De gatewaycontainer heeft geen hostpoorten, geen sandboxd en geen
`/var/run/docker.sock`-mount; alleen Caddy publiceert 80/443. Caddy logt hier geen
access-URLs. De gatewaydata bevat accounts/koppelingen: beperk toegang en regel
back-up/retentie apart. De bestaande cloud-init maakt geen gateway-back-up.

**Runtime:** gateway-startup valideert het register en de signing-key;
`idp.client_secret` wordt tijdens de flow via de bestaande secretloader opgelost.
In gatewaymodus starten geen coding-workers, sandbox, scheduler of PR-watcher.
`signingSecretName` is een
referentie-output voor de adapter, geen automatisch opgeloste env-instelling.
Een afwijkende secretnaam vraagt expliciete mapping door de adapter naar het
runtime-secret `teambots-gateway-signing-key`. Deze templates vervangen geen
runtime-authenticatie of configuratievalidatie.

## Gebruikersinterface en privéprofiel

De gateway gebruikt dezelfde interface. Via **Organisaties koppelen** koppel je
accounts en open je een instance ook rechtstreeks. Projecten krijgen een
organisatielabel, lokale nummers worden `org:id` en **Nieuw project** vraagt om
de organisatie. Chats, bestanden en Scherm gaan via een streaming proxy; cookies,
browser-Authorization en hostheaders worden niet naar de andere instance
doorgestuurd. Conceptberichten en documentstatus blijven per organisatie gescheiden.
**Alle organisaties: open acties** combineert projectstatus, vragen, goedkeuringen,
bezige bots en meldingen. Alleen projectlijstmetadata wordt bewaard voor de grijze
weergave bij onbereikbaarheid; bij 401/403 wordt deze metadata verwijderd.

Een gewone instance verandert niet zolang de nieuwe modus/instellingen ontbreken.
Voor een privé-instance:

```dotenv
TEAMBOTS_MODE=instance
TEAMBOTS_PROFILE=private
TB_PRIVATE_OWNER=eigenaar@example.org
TB_PRIVATE_MAX_PROJECTS=5
```

De eigenaar meldt zich aan met een door de provider bevestigd e-mailadres en
nodigt anderen uit. `TB_LOGIN_ALLOW=*` opent dit profiel niet voor onbekenden.
Organisatiebeheer staat uit; projectinstellingen blijven beschikbaar voor
projecteigenaars. Er zijn standaard vijf actieve projecten en altijd hoogstens
één coding-run tegelijk over de hele instance, ook bij meerdere app-workers.
Projectcomputers blijven het bestaande starten-bij-gebruik en idle-stopmechanisme
gebruiken.

De instantie-eigenaar vindt **Privé-instance beheren** in het eigen accountmenu:
ZIP-export en verwijderen met de exacte bevestiging `DELETE PRIVATE INSTANCE`.
Stop eerst alle bots. De export is maximaal 256 MiB en houdt databaseciphertext
intact, zonder encryptiesleutel, credentialmappen, symlinks of deploymentconfiguratie.
Dit is een gegevensarchief, geen automatische herstelprocedure.
Verwijderen vereist een eigen SQLite `teambots.db` direct in `TB_DATA_DIR` en wist
uitsluitend applicatietabellen en de bekende projectworkspaces. Een tombstone
blokkeert daarna inloggen/hergebruik. Containers, credentialvolumes, back-ups,
DNS en cloudresources worden nadrukkelijk **niet** automatisch verwijderd.
Eigen AI-sleutels blijven via de bestaande projectgeheimen/modelconfiguratie lopen.

Azure DevOps kan apart via `/auth/azure-devops/link` aan een bestaand
Google/GitHub/OIDC-account worden gekoppeld, zonder een nieuw TeamBots-account of
samengevoegde identiteiten. Doe providerkoppelingen rechtstreeks op de instance;
een thuisbasis bewaart alleen de tokens voor haar eigen lokale projecten.
Tokens worden nooit doorgestuurd naar peers. Alleen de oude workerloze
gatewaymodus vraagt/bewaart geen DevOps- of repositorytokens.

## Ingebruikname en grenzen

Provisioning, DNS, providers, secretwaarden en de eerste fleet-release zijn nog
operatorhandelingen; deze wijziging maakt of activeert geen organisatie-instance
in productie. Bestaande gebruikers houden hun nummers en lidmaatschappen.
Entra-identiteiten krijgen hun `(issuer, sub)`-mapping bij de volgende normale
login; Google/GitHub kunnen ook veilig via hun bestaande provider-ID worden
gevonden. Er wordt nooit op e-mailadres gemigreerd of samengevoegd.

OIDC is met gesimuleerde providers en echte cryptografische ID-tokens afgedekt,
niet met een live Keycloak/Entra-tenant. De browsercontrole gebruikt twee
gesimuleerde organisaties. Voer voor productie een acceptatie-login per werkelijke
provider en een Scherm-/bestandstest tussen twee echte instances uit.
Microsoft-consumer/Outlook.com is gebouwd (`type: microsoft-consumer`), maar nog niet met een live account getest.
Ook pairwise subjects moeten voor gateway en instance dezelfde sector/identiteit
opleveren, anders wordt toegang veilig geweigerd.
Bij Entra zijn subjects app-afhankelijk: gebruik voor gateway en instance dezelfde
appregistratie met beide callback-URL's. Een aparte gateway-app met een ander
subject werkt niet door alleen hetzelfde e-mailadres te gebruiken.
Een primaire generieke OIDC-login vereist `email_verified=true`; een
organisatieaccount koppelen niet: die flow maakt geen lokale gebruikers en
ontleent geen rechten aan e-mail. Daardoor kan een bestaande Entra-identiteit
ook zonder deze optionele claim worden gekoppeld. De instance blijft de lokale
gebruiker en diens rechten bepalen.

Let op de bestaande infrastructuurguard: toevoegingen onder `infra/` veranderen
de infra-tree. Na merge kan de bestaande app-only pipeline daarom stoppen tot een
Owner de gebruikelijke infrastructuurprocedure heeft uitgevoerd. De opt-in
gateway/workbook worden daardoor niet vanzelf geprovisiond.

## Eén fleet-release

De entrypoint gebruikt Python en PyYAML. Bouw het app-image **eenmaal** vanuit
een gekozen schone commit en laat de bestaande buildomgeving het immutable
digest leveren. Gebruik datzelfde image voor gateway en instances:

```sh
python scripts/release-fleet.py fleet.yaml \
  --image registry.example.org/teambots-app@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef \
  --gateway-url https://teambots.example.org \
  --gateway-instance-id teambots-gateway
```

Dit is een dry-run. De meegeleverde adapter gebruikt een afzonderlijk
operatorbestand, bijvoorbeeld `targets.yaml`:

```yaml
targets:
  voorbeeld:
    ssh_host: deploy@voorbeeld-host.example.org
    port: 22
    compose_path: /opt/teambots/docker-compose.yml
    service: app
  gateway:
    ssh_host: deploy@gateway-host.example.org
    compose_path: /opt/teambots/gateway-compose.yaml
    service: app
```

`ssh_host` mag ook een bestaande SSH-configalias zijn. `port` is standaard 22,
`service` standaard `app`; een variant zoals `web-app` mag als die exact in
Compose bestaat. Alle targetvelden worden gevalideerd; extra velden, dubbele
YAML-sleutels, shelltekens en padtraversal worden geweigerd. Paden zijn absolute
bestandsnamen zonder spaties. Gebruik `gateway` als slug voor de gatewaytarget.

Operatorvoorbereiding:

1. Provision hosts en plaats de juiste Compose-stack, `.env`, app-envbestand,
   Caddy-config, opslag en (voor de gateway) `fleet.yaml` en secretreferenties.
   Deze adapter is een **app-release**, geen eerste installatie.
2. Regel SSH-bereikbaarheid en een bestaande deployidentiteit die Docker mag
   uitvoeren en de Compose-directory mag schrijven. Docker-toegang is
   beheerderstoegang; gebruik een afgeschermde deployidentiteit. Het
   gateway-template laat SSH standaard dicht: configureer een goedgekeurde
   beheerroute/ingress apart. De adapter opent geen poorten.
3. Zorg op elke host voor Python 3, Docker en Compose v2 met
   `config --format json`, `up --wait` en `--wait-timeout`. De registry moet
   **vooraf** toegankelijk zijn voor de remote deploygebruiker. De adapter
   doet geen `docker login`, `az login` of credential-acquisitie.
4. Configureer geverifieerde SSH-hostkeys vooraf. `StrictHostKeyChecking=yes`
   en `BatchMode=yes` blijven aan; onbekende hostkeys falen zonder prompt.
   Gebruik bestaande SSH-config/agent, of verwijs via
   `TB_FLEET_SSH_KEY_FILE` en `TB_FLEET_KNOWN_HOSTS_FILE` naar operatorbestanden.
   De adapter kopieert of publiceert die bestanden niet.
5. Geef een immutable, reeds gebouwd app-digest aan de release:

```sh
TB_FLEET_TARGETS="$PWD/targets.yaml" \
python scripts/release-fleet.py fleet.yaml \
  --image registry.example.org/teambots-app@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef \
  --gateway-url https://teambots.example.org \
  --gateway-instance-id teambots-gateway \
  --hook scripts/deploy-fleet-instance.py --execute
```

De release roept de adapter sequentieel aan, organisaties eerst en gateway
laatst, met `--org`, `--url`, `--instance-id`, `--type`, `--image` en `--fleet`.
De adapter leest `TB_FLEET_TARGETS` (of bij direct gebruik `--targets`).
Er wordt geen shellcode opgebouwd uit targetwaarden: SSH krijgt losse
argumenten, een vaste `python3 -`-remotecommand en een Python-script via stdin;
remote Docker krijgt eveneens losse argumenten.

Per host controleert de adapter eerst of de Compose-service bestaat, schrijft
daarnaast atomair `.fleet-<service>.override.json` (JSON is geldige Compose-YAML),
en gebruikt **beide** bestanden voor `pull` en
`up -d --no-deps --wait`. De override fixeert alleen die appservice op het
opgegeven digest en zet `TB_VERSION=sha256:<digest>`, `TEAMBOTS_INSTANCE=<org>`
en `TB_INSTANCE_ID=<audience>`. Andere services, waaronder sandboxd en Caddy,
worden niet uitgerold. Daarna controleert hij de werkelijke container-image
via Docker inspect en HTTPS `/healthz`. Een lokale lock voorkomt gelijktijdige
fleet-releases in dezelfde Compose-directory. Er wordt geen config-, env- of
healthresponse-inhoud gelogd.

De override blijft bewaard, ook als pull/start/health faalt; er is geen
automatische rollback. Gebruik voortaan bij handmatige Compose-acties ook de
override, anders kan Compose terugvallen op het oude image uit de basisstack.
Gebruik niet daarnaast `scripts/deploy.sh` voor dezelfde app: dat script
accepteert het fleet-contract niet en negeert de override.

Alle registerentries worden vóór de eerste adapteraanroep gecontroleerd.
Zonder `--gateway-*` worden alleen de instances meegenomen; geef beide flags
mee in de gezamenlijke release-pipeline om ook de UI-gateway bij te werken.
Per target geldt `--timeout` (standaard 600, maximum 3600 seconden); bij een
timeout beëindigt de entrypoint ook de procesgroep van de adapter. Een fout
stopt volgende targets. Er is geen transactionele uitrol, automatische rollback
of garantie dat een zelfgekozen andere adapter het digest werkelijk uitrolt.
De meegeleverde adapter heeft een eigen SSH-timeout van 540 seconden, een
remote totaalbudget van 520 seconden en begrensde Docker/HTTPS-aanroepen.
Een reeds gestarte Docker-daemonactie kan na een verbroken SSH-verbinding nog
afronden; controleer de host voordat je opnieuw uitrolt. Houd API's compatibel tijdens
een gedeeltelijke release. Rollback gebruikt dezelfde entrypoint met een
eerder goedgekeurd digest.

### Aparte Azure Pipeline

Maak expliciet een pipeline vanaf `azure-pipelines-fleet.yml`; de bestaande
single-instance-pipeline blijft ongewijzigd. Automatische triggers staan uit.
Operatorinstellingen:

- Een afgeschermde Linux-agentpool `teambots-fleet` (of parameter `agentPool`)
  met Python 3.12-beschikbaarheid, OpenSSH en netwerktoegang tot de hosts.
  Zorg dat PyYAML geïnstalleerd mag worden. Gebruik een vertrouwde, geïsoleerde
  releaseagent; er zijn geen Azure- of DevOps-servicelogins nodig.
- Azure Pipelines-environment `teambots-fleet`, met operator-approvals en bij
  voorkeur een exclusive-lock check.
- Vier vooraf geautoriseerde Secure Files: fleetregister, targetsmanifest,
  SSH-private key zonder interactieve passphrase (of pas de pipeline bewust
  aan voor een bestaande agent), en handmatig geverifieerde `known_hosts`.
  De pipeline gebruikt de gedownloade key rechtstreeks, overschrijft geen
  `$HOME/.ssh` en vertrouwt op de Secure File-task voor verwijdering na de job.
- Geef de Secure File-namen, `appImage`, `gatewayUrl` en
  `gatewayInstanceId` als runtimeparameters. Dezelfde ene `appImage` wordt
  zonder rebuild voor alle instances én gateway gebruikt.

De job is begrensd op 120 minuten. Een mislukte adapteraanroep faalt de job en
stopt volgende targets. Deze pipeline doet geen eerste hostprovisioning,
secretrotatie, databaseherstel of rollback.

## Centrale observability

Stel `APPLICATIONINSIGHTS_CONNECTION_STRING`, `TB_VERSION` en een stabiele,
niet-persoonlijke `TEAMBOTS_INSTANCE` in op iedere instance én de gateway.
`app/telemetry.py` zet die laatste waarde op OTel-resource
`service.instance.id`; Azure Monitor gebruikt die als `AppRoleInstance`.
De bestaande query-redactie, managed-identity-export en beperking tot
metadata/tellers blijven intact. Gebruik nooit een e-mailadres of secret als
instance-id.

`infra/fleet-workbook.bicep` verwacht `workspaceName` en leest
`infra/fleet-workbook.json`. Alle deelnemende Application Insights-resources
moeten naar die gedeelde Log Analytics-workspace wijzen; het workbook migreert
geen telemetry. De tabellen tonen per instance:

- laatste request/dependency, geobserveerde versie(s) en foutpercentage;
- afgeronde turns en toolcalls;
- input/output/cachetokens per model en een instelbare kostenraming;
- gefaalde requests/dependencies per resultaatcode, zonder fouttekst.

De kostenraming gebruikt twee standaard **nul** geprijsde tarieven per miljoen
tokens in dezelfde valuta. Stel ze bewust in; verschillende modelprijzen,
cachediscounts en niet-gemeten providerkosten maken dit geen factuur.
`/healthz` wordt bewust niet getracet. Een stille instance is niet noodzakelijk
offline en een ontbrekende instance verschijnt niet automatisch in de tabel.
Gebruik externe HTTPS-healthchecks en het register als inventaris. Sampling,
ingestievertraging en de workspace-daglimiet beïnvloeden de getallen.

De workbookqueries lezen geen chattekst, exception messages, URL's of
requestbodies. Bicep-, Compose- en KQL-runtimewerking moeten in de eigen
deploymentomgeving worden gecontroleerd; toevoegen van deze bestanden is geen
bewijs van een geslaagde cloud-uitrol.
