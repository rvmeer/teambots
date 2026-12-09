# Self-host: TeamBots op een eigen server

TeamBots draait op elke Linux-machine met Docker, zonder Azure-VM, Key Vault of managed identity. De bestanden staan in [`deploy/selfhost/`](../../deploy/selfhost):

| Bestand | Wat |
|---|---|
| `docker-compose.yml` | sandbox-image, sandboxd, app, drawio, caddy. Bouwt de images uit de repo en maakt het netwerk `tb-sandbox` voor de projectcomputers |
| `compose.https.yml` | Caddy op poort 80/443 met een Let's Encrypt-certificaat (eigen server) |
| `compose.cloudflare-tunnel.yml` | Caddy op `127.0.0.1:18080` voor een Cloudflare Tunnel op dezelfde host |
| `cloudflared.config.example.yml`, `teambots-tunnel.service` | Voorbeeldconfiguratie en bootservice voor een bestaande Cloudflare Tunnel |
| `.env.example` | Alle instellingen en secrets; `install.sh` maakt er `.env` van |
| `install.sh` | Installeren en bijwerken: sleutels genereren, controleren, bouwen, starten, projectnetwerk afschermen |
| `cloud-init.yaml` | Een kale Ubuntu-VPS in één keer inrichten |
| `compose.local.yml`, `local.env`, `local.sh` | Lokaal met Docker: alles op `http://localhost:8080`, met development-login en nep-model |

Het verschil met de Azure-VM ([uitrollen.md](uitrollen.md)): secrets staan als `TB_SECRET_*` in `.env` in plaats van in Key Vault, de images worden op de machine zelf gebouwd in plaats van in ACR, en de modellen lopen via een API-key (`TB_LLM_*`) in plaats van managed identity.

## Wat je nodig hebt

- Linux met Docker en de compose-plugin, x86-64. Minimaal 2 vCPU, 4 GB RAM en 40 GB schijf; reken met 1 GB RAM per actieve projectcomputer (Chromium voor Scherm).
- Een domeinnaam. Voor direct HTTPS is een A-record naar de server nodig; een bestaande Cloudflare Tunnel kan HTTPS aan de edge afhandelen.
- **Login**: minstens één volledig ingestelde provider: Entra (tenant-id, client-id en secret), Google of GitHub (client-id en secret). Entra gebruikt `https://<domein>/auth/callback`; Google en GitHub hebben eigen callbacks. Zie [inloggen-google-github.md](inloggen-google-github.md). Een Google/GitHub-login levert geen Azure DevOps-token.
- **Modellen**: normaal een Azure AI Foundry- of Azure OpenAI-resource met een API-key. `TB_MODELS` noemt de deployments; namen die met `claude` beginnen gaan via de Anthropic-API, ook voor de coding-bots. OpenAI of Anthropic rechtstreeks werkt nog niet: de app gebruikt de Azure-paden (`/openai/deployments/...`). Zonder modelinstellingen kan de app tijdelijk in login-only modus draaien met `TB_LOGIN_ONLY=1`; Foundry-modellen worden dan niet opgehaald of aangeboden. Zet de waarde terug op `0` en vul `TB_LLM_BASE_URL`, `TB_LLM_API_KEY` en `TB_MODELS` in om ze aan te zetten.
- Niet beschikbaar zonder Azure-identity: de automatische @mention (`TB_ROUTER_MODEL`), Spraak, de deploymentlijst uit ARM (vervangen door `TB_MODELS`) en Application Insights (zet zelf `APPLICATIONINSIGHTS_CONNECTION_STRING` als je dat wilt).

## A. Een VPS (Hetzner, DigitalOcean, TransIP, OVH, Lightsail/EC2, GCE)

1. Maak een DNS-record voor het domein.
2. Maak een Ubuntu 24.04-server en plak [`cloud-init.yaml`](../../deploy/selfhost/cloud-init.yaml) als *user data* / *cloud-init*, na het invullen van `REPO_URL` (bij een privé-repo met een leestoken), `REPO_REF` en `DOMAIN`. De server installeert Docker, haalt de repo op in `/opt/teambots` en genereert de sleutels.
   - Hetzner: *Cloud config* bij het aanmaken. DigitalOcean: *Advanced options → Add initialization scripts*. TransIP/OVH/Lightsail/EC2/GCE: het veld *user data* / *startup script*.
   - Zonder cloud-init: installeer `docker.io docker-compose-v2 docker-buildx git` en clone de repo zelf.
3. Log in met ssh, vul `/opt/teambots/deploy/selfhost/.env` aan (login, admins, modellen) en draai:
   ```sh
   sudo sh /opt/teambots/deploy/selfhost/install.sh
   ```
   De eerste build duurt 5 tot 15 minuten (het projectimage bevat Chromium, Claude Code en Copilot CLI).
4. Open `https://<domein>` en log in met een adres uit `TB_SECRET_TEAMBOTS_ADMINS`.

Alleen poort 22, 80 en 443 hoeven open. De bridge voor coding-bots (8091) luistert alleen op het projectnetwerk.

**Bijwerken op een VPS met een Git-checkout**: `cd /opt/teambots && git pull && sudo sh deploy/selfhost/install.sh`. Lopende beurten worden na de herstart hervat, net als op de VM.

**Handmatig uitrollen vanaf deze werkplek naar de bestaande Hetzner-server** (zonder Git-toegang op de VPS):

```sh
TB_DEPLOY_HOST=root@2.29.204.82 bash deploy/deploy-hetzner.sh origin/main
```

Dit haalt `origin/main` op, bouwt de app- en sandbox-images lokaal uit die vastgelegde commit en stuurt de gecomprimeerde images via SSH naar de VPS. De VPS hoeft de images niet zelf te bouwen en heeft geen Git-toegang nodig. Broncode wordt in een nieuwe map onder `/opt/teambots/releases/` gezet; de bestaande checkout op de VPS wordt niet overschreven. De uitrol hergebruikt de bestaande `/opt/teambots/deploy/selfhost/.env` en vereist dat `TB_DATA_PATH` naar de bestaande absolute datamap wijst. Niet-gecommitte appwijzigingen worden niet meegenomen. Lokaal en op de VPS moet Docker dezelfde OS/CPU-architectuur gebruiken. Oude releases worden bewaard; er wordt geen data of release automatisch verwijderd. De scriptinstelling `TB_DEPLOY_HOST` kan ook een SSH-alias gebruiken als die op je werkplek bereikbaar is.

**Back-up**: de map `TB_DATA_PATH` (standaard `deploy/selfhost/data`: database en bestanden), `.env` (de `TB_SECRET_TEAMBOTS_SECRET_KEY` ontsleutelt opgeslagen tokens) en de Docker-volumes `tb-p<id>` (de werkmap van elke projectcomputer).

### Secrets opslaan en bijwerken

De echte instellingen staan **alleen op de VPS** in `/opt/teambots/deploy/selfhost/.env`. Het bestand en `.env.*`-back-ups worden door Git genegeerd; alleen `.env.example` wordt gedeeld. De installer zet de bestandsrechten op `0600` en bouwt images achter elkaar om piekgebruik van de schijf te beperken.

Open het bestand rechtstreeks via SSH, zonder secretwaarden in shellcommando's, chat of Git te zetten:

```sh
ssh root@100.69.211.62
chmod 600 /opt/teambots/deploy/selfhost/.env
vi /opt/teambots/deploy/selfhost/.env
```

Voor deze Hetzner-installatie zijn de niet-geheime instellingen:

```dotenv
COMPOSE_FILE=docker-compose.yml:compose.cloudflare-tunnel.yml
TB_DOMAIN=teamsbot.eu
TB_CADDY_ADDRESS=:80
TB_PUBLIC_URL=https://teamsbot.eu
TB_DATA_PATH=/mnt/HC_Volume_107481165/teambots-loginonly/data
TB_LOGIN_ONLY=1
TB_COPILOT_CLI=1
TB_GITHUB_HOSTS={"ictgroup.ghe.com": {}}
```

`TB_DATA_PATH` is de huidige database, niet een map om bij elke uitrol opnieuw aan te maken. Behoud dit pad en de bestaande sleutels bij updates. De eerdere installatie onder `/mnt/HC_Volume_107481165/teambots/data` is alleen een bewaarde kopie, geen automatisch geïmporteerde database; die versie heeft een ander schema.

Vul in dezelfde `.env` de waarden uit je beveiligde secretopslag in; de onderstaande namen zijn geen daadwerkelijke waarden:

| Doel | Variabelen |
|---|---|
| Google-login | `TB_SECRET_TEAMBOTS_GOOGLE_CLIENT_ID`, `TB_SECRET_TEAMBOTS_GOOGLE_CLIENT_SECRET` |
| Repo's via de bestaande GitHub App | `TB_SECRET_TEAMBOTS_GITHUB_CLIENT_ID`, `TB_SECRET_TEAMBOTS_GITHUB_CLIENT_SECRET`, `TB_SECRET_TEAMBOTS_GITHUB_APP_SLUG` |
| Beheer | `TB_SECRET_TEAMBOTS_ADMINS` (komma-gescheiden e-mailadressen) |
| Tokens versleutelen | `TB_SECRET_TEAMBOTS_SECRET_KEY` (bestaande waarde behouden) |
| MCP-sleutels | `TB_SECRET_TEAMBOTS_MCP_KEY_PEPPER` (bestaande waarde behouden) |
| Foundry later inschakelen | `TB_LLM_BASE_URL`, `TB_LLM_API_KEY`, `TB_MODELS`, daarna `TB_LOGIN_ONLY=0` |

De installer genereert de twee applicatiesleutels alleen als ze ontbreken. Bij herstel moeten juist de **oude** sleutels worden teruggezet, anders zijn bestaande tokens niet meer bruikbaar. De GitHub App-gegevens zijn niet dezelfde als `TB_SECRET_TEAMBOTS_GITHUB_LOGIN_*` voor GitHub als TeamBots-inlogprovider. Voeg voor de bestaande App `https://teamsbot.eu/auth/github/callback` toe zonder de Azure-callback te verwijderen; koppel daarna je GitHub-account opnieuw.

Bewaar een extra kopie van `.env` in een wachtwoordmanager of versleutelde back-up buiten de VPS. Een root-only bestand beschermt niet tegen verlies van de server; Docker-beheerders en root kunnen de containeromgeving lezen. Deel geen uitvoer van `docker compose config` of `docker inspect`: die kan secrets bevatten.

Alleen gewijzigde appinstellingen toepassen (geen build nodig):

```sh
cd /opt/teambots/deploy/selfhost
docker compose up -d --no-deps --no-build --wait --wait-timeout 180 app
curl -fsS https://teamsbot.eu/healthz
```

Voor gewijzigde broncode gebruik je `sh install.sh`. Dat wacht op gezonde services, maar controleert geen volledige OAuth-login: test Google-login, GitHub-repolijst en de persoonlijke Copilot-login daarna apart. Verwijder bij updates geen data, volumes of `.env`.

### Hetzner-volume en Docker-opslag

Eenmalige hostinrichting, **niet** onderdeel van `install.sh`: deze handelingen stoppen alle Docker-containers op de host. Plan onderhoud en maak eerst een consistente back-up/snapshot van database, appdata, Docker-volumes en secrets. Voer dit niet uit op een gedeelde host zonder akkoord van de andere gebruikers.

De huidige host gebruikt ext4 op `/dev/sdb`, gemount op `/mnt/HC_Volume_107481165`. Controleer altijd de eigen host:

```sh
findmnt /mnt/HC_Volume_107481165
lsblk -f
df -h / /mnt/HC_Volume_107481165
docker info --format '{{.DockerRootDir}}'
```

De mount moet persistent zijn in `/etc/fstab`, met het eigen volume-id. Op deze host:

```fstab
/dev/disk/by-id/scsi-0HC_Volume_107481165 /mnt/HC_Volume_107481165 ext4 discard,nofail,defaults 0 0
```

Alleen wanneer het **ext4-bestandssysteem** kleiner is dan het al vergrote blockdevice, kan root het online vergroten met `resize2fs /dev/sdb`. Dit vergroot het Hetzner-volume zelf niet en geldt niet voor andere bestandssystemen of apparaten.

Bij een nieuwe migratie: noteer eerst de bestaande Docker/containerd-roots. De opdrachten hieronder gelden alleen als die nog `/var/lib/docker` en `/var/lib/containerd` zijn en de bestemmingen leeg zijn. Als de roots al naar het volume wijzen, **niet opnieuw kopiëren**. Installeer zo nodig `rsync` en controleer vrije ruimte voordat je de services stopt:

```sh
systemctl stop docker.service docker.socket
systemctl stop containerd.service
systemctl is-active docker.service docker.socket containerd.service
# Ga alleen door als alle drie inactive zijn.
mkdir -p /mnt/HC_Volume_107481165/docker-store/docker
mkdir -p /mnt/HC_Volume_107481165/docker-store/containerd
rsync -aHAX --numeric-ids /var/lib/docker/ /mnt/HC_Volume_107481165/docker-store/docker/
rsync -aHAX --numeric-ids /var/lib/containerd/ /mnt/HC_Volume_107481165/docker-store/containerd/
```

Controleer de kopieën met dezelfde `rsync`-opdrachten plus `--dry-run --checksum --itemize-changes`; er mogen geen verschillen zijn. Back-up vervolgens `/etc/docker/daemon.json` en `/etc/containerd/config.toml` naar aparte root-only bestanden. Bewerk de configuratie met een editor, behoud alle overige instellingen en valideer de JSON/TOML voordat je start:

- `/etc/docker/daemon.json`: voeg `"data-root": "/mnt/HC_Volume_107481165/docker-store/docker"` toe aan het bestaande JSON-object.
- `/etc/containerd/config.toml`: zet de **top-level** `root = "/mnt/HC_Volume_107481165/docker-store/containerd"` (niet onder een pluginsectie). Behoud de bestaande runtime- en plugininstellingen.
- Maak voor **beide** services `/etc/systemd/system/docker.service.d/teambots-volume.conf` en `/etc/systemd/system/containerd.service.d/teambots-volume.conf` met:

```ini
[Unit]
RequiresMountsFor=/mnt/HC_Volume_107481165
```

Daarna:

```sh
systemctl daemon-reload
systemctl start containerd.service docker.service
systemctl is-active containerd.service docker.service
docker info --format '{{.DockerRootDir}}'
docker volume ls
cd /opt/teambots/deploy/selfhost
sh install.sh
curl -fsS https://teamsbot.eu/healthz
```

De nieuwe Docker-root moet naar het volume wijzen en de bestaande volumes moeten zichtbaar blijven. Laat de oorspronkelijke opslag staan tot de uitrol en back-up gecontroleerd zijn. Bij falen: services inclusief `docker.socket` stoppen, beide configuratieback-ups terugzetten, de nieuwe mount-drop-ins verwijderen en de services herstarten met de oude roots. Na nieuwe writes op het volume is teruggaan naar de oude kopie geen verliesvrije rollback.

Verwijder nooit projectvolumes om bouwruimte vrij te maken. Bekijk eerst `docker system df` en `df -h`; alleen als geen builds lopen kan `docker builder prune --all` ongebruikte buildcache opruimen (volgende builds kosten dan meer tijd en ruimte). De normale installer doet dit niet automatisch.

### Hetzner: configuratie en controle

Gebruik de bestaande `.env.example` en `install.sh`; een apart Hetzner-script of tweede env-template is niet nodig. Vul in `.env` je eigen domein, adminadres, modelendpoint, API-key en de **werkelijke deploymentnamen** in. `gpt-6.2-sol` en `claude-sonnet-5-5` zijn voorbeelden, geen deployments die de installer voor je aanmaakt.

Voor een tijdelijke installatie met alleen login is `TB_LOGIN_ONLY=1` toegestaan; het modelendpoint, de API-key en `TB_MODELS` mogen dan leeg of voorbeeldwaarden zijn. De app toont geen Foundry-modellen totdat je de modelinstellingen invult en `TB_LOGIN_ONLY=0` zet.

Voor Google of GitHub zijn dit de variabelen (laat de andere provider weg als je die niet gebruikt):

```dotenv
TB_SECRET_TEAMBOTS_GOOGLE_CLIENT_ID=<google-client-id>
TB_SECRET_TEAMBOTS_GOOGLE_CLIENT_SECRET=<google-client-secret>
TB_SECRET_TEAMBOTS_GITHUB_LOGIN_CLIENT_ID=<github-oauth-client-id>
TB_SECRET_TEAMBOTS_GITHUB_LOGIN_CLIENT_SECRET=<github-oauth-client-secret>
```

Registreer `https://<domein>/auth/login/google/callback` en `https://<domein>/auth/login/github/callback` bij de betreffende provider. Standaard krijgen alleen admins, bekende accounts en mensen met een geldige uitnodiging toegang; `TB_LOGIN_ALLOW=@jouwdomein.nl` kan dat uitbreiden. Gebruik `*` alleen als open registratie bewust gewenst is.

De GitHub App voor **repositorytoegang** is iets anders dan GitHub-login: daarvoor gebruik je `TB_SECRET_TEAMBOTS_GITHUB_CLIENT_ID`, `TB_SECRET_TEAMBOTS_GITHUB_CLIENT_SECRET` en `TB_SECRET_TEAMBOTS_GITHUB_APP_SLUG` (zie [github-app.md](github-app.md)).

Voer na de installatie deze checklist uit op de echte server. Dit is een acceptatiechecklist, geen bewijs dat een Hetzner-installatie al is getest:

- [ ] `docker compose ps` in `deploy/selfhost` toont de verwachte services; `curl -fsS https://<domein>/healthz` geeft `"ok"`.
- [ ] HTTPS heeft een geldig certificaat; de browser toont de app zonder certificaatwaarschuwing.
- [ ] Elke geconfigureerde loginprovider werkt, een niet-toegestaan nieuw account wordt geweigerd.
- [ ] Een projectbot kan in zijn projectcomputer een bestand maken en teruglezen.
- [ ] Een persoonlijke Copilot-bot werkt na de eigen device-login, op de juiste GitHub-host (zie hieronder).
- [ ] Zoeken en de resultatenpagina werken; na opnieuw draaien van `install.sh` blijven projecten en logins behouden.
- [ ] Back-up en herstel van de appdata, `.env`, projectvolumes en persoonlijke volumes zijn gecontroleerd.

### Copilot (persoonlijke bots)

De self-host-compose zet `TB_COPILOT_CLI=1` standaard aan; de CLI zit al in het sandbox-image. Met `TB_COPILOT_CLI=0` in `.env` en opnieuw draaien van `install.sh` zet je hem uit. Dat installeert geen Copilot-abonnement: elke gebruiker heeft een eigen geldig abonnement nodig.

1. Voor een enterprise-host zet je eerst bijvoorbeeld `TB_GITHUB_HOSTS={"ictgroup.ghe.com": {}}` in `.env` en herstart je de app via `install.sh`. Voor github.com is dat niet nodig.
2. Open in het project **Instellingen → Copilot** en log met de device-code in bij de gewenste GitHub-host.
3. Maak een **persoonlijke** bot en kies een model van diezelfde host. `copilot:<model>` gebruikt github.com; `copilot:ictgroup.ghe.com/<model>` gebruikt ictgroup.ghe.com. Een login bij de ene host geldt niet voor de andere. Gebruik de modellen die het eigen abonnement aanbiedt; de standaardlijst zonder login bewijst geen toegang.

De Copilot-login staat per persoon in diens eigen projectcomputer, niet in het gedeelde browserprofiel of als algemene app-secret. Bewaar bij een back-up ook de bijbehorende persoonlijke Docker-volumes naast de gedeelde projectvolumes; behandel die als secrets. Het vervangen van containers is geen reden om volumes te verwijderen.

Copilot-login, Google/GitHub-login op de app en GitHub-repokoppeling zijn drie aparte verbindingen. Voor zelfgehoste projectbots blijft de Foundry-configuratie uit `.env.example` nodig; Copilot-modellen horen niet in `TB_MODELS`.

## B. Self-host-PaaS en NAS

Bij een PaaS doet de PaaS-proxy HTTPS. Gebruik dan alleen `docker-compose.yml`, laat caddy op `:80` luisteren en stuur het domein naar service `caddy`, poort 80. Caddy blijft nodig: die routeert `/drawio/` naar de editor en de rest naar de app.

### Bestaande Cloudflare Tunnel op dezelfde host

Als `cloudflared` al op de host draait en de ingress naar `http://127.0.0.1:18080` wijst, laat die tunnel en DNS-records ongewijzigd. Gebruik:

```dotenv
COMPOSE_FILE=docker-compose.yml:compose.cloudflare-tunnel.yml
TB_CADDY_ADDRESS=:80
TB_PUBLIC_URL=https://<domein>
```

Cloudflare blijft HTTPS voor bezoekers afhandelen; de tunnel verbindt lokaal met Caddy via HTTP. De overlay stelt Caddy zelf op `:80` in. Gebruik in dit scenario niet `compose.https.yml`.

De bestaande tunnel draait op de huidige VPS via `teambots-tunnel.service`. Bewaar `/etc/cloudflared/config.yml` en het daarin genoemde credentialsbestand veilig; vervang ze niet bij een app-update. Voor herstel op een nieuwe host staan templates in [`cloudflared.config.example.yml`](../../deploy/selfhost/cloudflared.config.example.yml) en [`teambots-tunnel.service`](../../deploy/selfhost/teambots-tunnel.service):

1. Installeer `cloudflared` via de officiële Cloudflare-installatieroute. De unit verwacht `/usr/bin/cloudflared`; pas die aan als het uitvoerbare bestand elders staat.
2. Kopieer de configtemplate naar `/etc/cloudflared/config.yml`, vul het bestaande tunnel-UUID en domein in en herstel de tunnelcredentials naar het geconfigureerde pad. Beveilig de map met `0700` en de bestanden met `0600`, eigenaar root. Voeg eventueel een tweede ingressregel toe voor `www`; behoud altijd de laatste `http_status:404`-regel.
3. Kopieer de unit naar `/etc/systemd/system/teambots-tunnel.service`, voer `systemctl daemon-reload` en `systemctl enable --now teambots-tunnel.service` uit.
4. Controleer `systemctl status teambots-tunnel.service`, `curl -fsS http://127.0.0.1:18080/healthz` en `curl -fsS https://<domein>/healthz`. Alleen processtatus is geen bewijs dat de tunnel werkt.

Een bestaande tunnel kan een DNS-record hebben dat niet naar het publieke server-IP wijst. Zet de proxy niet uit en vervang die records niet door een A-record: behoud de tunnelroute. De tunnelcredentials zijn secrets en horen niet in Git.

### PaaS-proxy

Instellingen in de PaaS (of in `.env`):
```
COMPOSE_FILE=docker-compose.yml
TB_CADDY_ADDRESS=:80
TB_PUBLIC_URL=https://<domein>
```
plus de login-, admin- en modelwaarden uit `.env.example`, en zelf gegenereerde `TB_SECRET_TEAMBOTS_SECRET_KEY` en `TB_SECRET_TEAMBOTS_MCP_KEY_PEPPER` (`openssl rand -hex 32`).

Twee dingen gelden voor elke PaaS en NAS, omdat TeamBots zelf containers start:
- **De Docker-socket**: sandboxd mount `/var/run/docker.sock`. De PaaS moet dat toestaan (Coolify en Dokploy doen dat; de compose-projecten van Synology en Unraid ook).
- **Afscherming van het projectnetwerk**: de firewallregels in [`deploy/sandbox-net.sh`](../../deploy/sandbox-net.sh) zet de PaaS niet. Draai het één keer als root op de host na de eerste start, en bij elke boot (`install.sh` maakt daar op een gewone server de systemd-unit `teambots-net` voor). Zonder die regels kunnen projectcomputers de host en de app-containers bereiken.

**Coolify**: *New resource → Docker Compose* uit de Git-repo, *Base directory* `/deploy/selfhost`, compose-bestand `docker-compose.yml`. Zet de variabelen hierboven onder *Environment variables* en het domein bij service `caddy` (poort 80). Draai daarna `sandbox-net.sh` op de server.

**Dokploy**: *Create service → Compose*, provider Git, *Compose path* `./deploy/selfhost/docker-compose.yml`. Variabelen onder *Environment*, onder *Domains* het domein naar service `caddy`, poort 80. Daarna `sandbox-net.sh` op de server.

**CapRover**: niet geschikt. CapRover draait losse services in Docker Swarm, zonder compose-netwerken en zonder vaste bridge voor de projectcomputers. Gebruik daar route A op een aparte server.

**Synology (DSM 7.2+, Container Manager)**: zet de repo in bijvoorbeeld `/volume1/docker/teambots`, maak `.env` uit `.env.example` (met `TB_DATA_PATH=/volume1/docker/teambots/data`) en maak in Container Manager een *Project* met pad `deploy/selfhost`. Wil je HTTPS via de reverse proxy van DSM, gebruik dan de PaaS-instellingen en laat de proxy naar een gepubliceerde caddy-poort wijzen (voeg `ports: ["8080:80"]` toe in een eigen `compose.override.yml`). `sandbox-net.sh` als root via *Taakplanner → Opgestarte taak*. Alleen x86-64-modellen met minimaal 4 GB RAM.

**Unraid**: plugin *Docker Compose Manager*, een stack met de inhoud van `deploy/selfhost` (of de repo op de array en het pad ernaar), `.env` als hierboven. `sandbox-net.sh` via de plugin *User Scripts* bij *At Startup of Array*.

**Andere machines** (eigen server, laptop, Proxmox-VM): hetzelfde als A, maar zonder cloud-init: repo clonen, `.env` invullen, `install.sh`. Zonder publiek domein: `TB_DOMAIN=localhost` en `TB_PUBLIC_URL=https://localhost` (caddy gebruikt dan een eigen certificaat) en `http(s)://localhost/auth/callback` als redirect-URI.

## Lokaal met Docker

De hele stack (app, sandboxd met projectcomputers, drawio, caddy) op je eigen machine, zonder domein, HTTPS, Entra of modelkey. Voor ontwikkelen en uitproberen; zonder Docker kan het ook als Python-proces (README, "Running locally").

```sh
sh deploy/selfhost/local.sh up
```

Dat bouwt de images (de eerste keer 5 tot 15 minuten), start alles en doet de smoke-test: `/healthz`, de pagina, `/api/config` en een development-login met `/api/me`, alles via caddy. Daarna: open http://localhost:8080 en log in onder *ontwikkeling* met een willekeurig e-mailadres. `dev@localhost` is beheerder.

| Commando | Wat |
|---|---|
| `local.sh up` | bouwen, starten, wachten tot de smoke-test slaagt |
| `local.sh smoke` | alleen de smoke-test op een draaiende stack |
| `local.sh logs -f app` | elk ander `docker compose`-commando |
| `local.sh down` | stoppen; data blijft in `deploy/selfhost/data-local` |

Wat anders is dan op een server (`compose.local.yml`):
- Caddy luistert met gewone HTTP op `127.0.0.1:8080`, alleen bereikbaar vanaf je eigen machine. Andere poort: `TB_LOCAL_PORT=9000 sh deploy/selfhost/local.sh up`.
- `TB_DEV_LOGIN=1`: iedereen die de app bereikt kan als iedereen inloggen. Zet dit profiel daarom nooit op een server.
- Het nep-model `tests/mock_llm.py` draait als service `mock-llm`. Met `@bot TOOL:{"name":"run_command","arguments":{"command":"ls"}}` laat je het een tool aanroepen. Een echt model: zet `TB_LLM_BASE_URL`, `TB_LLM_API_KEY` en `TB_MODELS` in de shell bij `local.sh up`.
- Vaste ontwikkelsleutels, geen goedkeuringen (`TB_APPROVALS=0`), en geen firewallregels voor het projectnetwerk (`sandbox-net.sh`).

Werkt op Linux en Windows met WSL2 (Docker Engine in WSL). Docker Desktop op macOS/Windows: de app publiceert de bridge voor coding-bots op `172.30.0.1:8091`, het gateway-adres van `tb-sandbox`; lukt dat niet (`cannot assign requested address`), dan werken de chatbots wel maar de coding-bots niet. Het profiel deelt de netwerken `tb-app` en `tb-sandbox` met een self-host-installatie, dus draai ze niet tegelijk op één machine.

## Problemen

- `network tb-sandbox ... was not created by compose`: het netwerk bestond al (bijvoorbeeld door een eerdere `sandbox-net.sh`). Stop de projectcomputers (`docker rm -f $(docker ps -aq -f name=tb-p)`), `docker network rm tb-sandbox` en start opnieuw; volumes en data blijven.
- `bind 172.30.0.1:8091: cannot assign requested address`: het netwerk `tb-sandbox` heeft een ander subnet. Verwijder het zoals hierboven.
- Login geeft `AADSTS50011`: de redirect-URI in de app-registratie wijkt af van `TB_PUBLIC_URL/auth/callback`.
- Logs: `docker compose logs -f app sandboxd` in `deploy/selfhost`.
