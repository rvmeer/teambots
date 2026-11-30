# Self-host: TeamBots op een eigen server

TeamBots draait op elke Linux-machine met Docker, zonder Azure-VM, Key Vault of managed identity. De bestanden staan in [`deploy/selfhost/`](../../deploy/selfhost):

| Bestand | Wat |
|---|---|
| `docker-compose.yml` | sandbox-image, sandboxd, app, drawio, caddy. Bouwt de images uit de repo en maakt het netwerk `tb-sandbox` voor de projectcomputers |
| `compose.https.yml` | Caddy op poort 80/443 met een Let's Encrypt-certificaat (eigen server) |
| `.env.example` | Alle instellingen en secrets; `install.sh` maakt er `.env` van |
| `install.sh` | Installeren en bijwerken: sleutels genereren, controleren, bouwen, starten, projectnetwerk afschermen |
| `cloud-init.yaml` | Een kale Ubuntu-VPS in één keer inrichten |
| `compose.local.yml`, `local.env`, `local.sh` | Lokaal met Docker: alles op `http://localhost:8080`, met development-login en nep-model |

Het verschil met de Azure-VM ([uitrollen.md](uitrollen.md)): secrets staan als `TB_SECRET_*` in `.env` in plaats van in Key Vault, de images worden op de machine zelf gebouwd in plaats van in ACR, en de modellen lopen via een API-key (`TB_LLM_*`) in plaats van managed identity.

## Wat je nodig hebt

- Linux met Docker en de compose-plugin, x86-64. Minimaal 2 vCPU, 4 GB RAM en 40 GB schijf; reken met 1 GB RAM per actieve projectcomputer (Chromium voor Scherm).
- Een domeinnaam met een A-record naar de server (voor het certificaat).
- **Login**: minstens één volledig ingestelde provider: Entra (tenant-id, client-id en secret), Google of GitHub (client-id en secret). Entra gebruikt `https://<domein>/auth/callback`; Google en GitHub hebben eigen callbacks. Zie [inloggen-google-github.md](inloggen-google-github.md). Een Google/GitHub-login levert geen Azure DevOps-token.
- **Modellen**: een Azure AI Foundry- of Azure OpenAI-resource met een API-key. `TB_MODELS` noemt de deployments; namen die met `claude` beginnen gaan via de Anthropic-API, ook voor de coding-bots. OpenAI of Anthropic rechtstreeks werkt nog niet: de app gebruikt de Azure-paden (`/openai/deployments/...`).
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

**Bijwerken**: `cd /opt/teambots && git pull && sudo sh deploy/selfhost/install.sh`. Lopende beurten worden na de herstart hervat, net als op de VM.

**Back-up**: de map `TB_DATA_PATH` (standaard `deploy/selfhost/data`: database en bestanden), `.env` (de `TB_SECRET_TEAMBOTS_SECRET_KEY` ontsleutelt opgeslagen tokens) en de Docker-volumes `tb-p<id>` (de werkmap van elke projectcomputer).

### Hetzner: configuratie en controle

Gebruik de bestaande `.env.example` en `install.sh`; een apart Hetzner-script of tweede env-template is niet nodig. Vul in `.env` je eigen domein, adminadres, modelendpoint, API-key en de **werkelijke deploymentnamen** in. `gpt-6.2-sol` en `claude-sonnet-5-5` zijn voorbeelden, geen deployments die de installer voor je aanmaakt.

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
