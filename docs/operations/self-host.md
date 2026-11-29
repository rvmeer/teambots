# Self-host: TeamBots op een eigen server

TeamBots draait op elke Linux-machine met Docker, zonder Azure-VM, Key Vault of managed identity. De bestanden staan in [`deploy/selfhost/`](../../deploy/selfhost):

| Bestand | Wat |
|---|---|
| `docker-compose.yml` | sandbox-image, sandboxd, app, drawio, caddy. Bouwt de images uit de repo en maakt het netwerk `tb-sandbox` voor de projectcomputers |
| `compose.https.yml` | Caddy op poort 80/443 met een Let's Encrypt-certificaat (eigen server) |
| `.env.example` | Alle instellingen en secrets; `install.sh` maakt er `.env` van |
| `install.sh` | Installeren en bijwerken: sleutels genereren, controleren, bouwen, starten, projectnetwerk afschermen |
| `cloud-init.yaml` | Een kale Ubuntu-VPS in één keer inrichten |

Het verschil met de Azure-VM ([uitrollen.md](uitrollen.md)): secrets staan als `TB_SECRET_*` in `.env` in plaats van in Key Vault, de images worden op de machine zelf gebouwd in plaats van in ACR, en de modellen lopen via een API-key (`TB_LLM_*`) in plaats van managed identity.

## Wat je nodig hebt

- Linux met Docker en de compose-plugin, x86-64. Minimaal 2 vCPU, 4 GB RAM en 40 GB schijf; reken met 1 GB RAM per actieve projectcomputer (Chromium voor Scherm).
- Een domeinnaam met een A-record naar de server (voor het certificaat).
- **Login**: een Entra-app-registratie, in een willekeurige tenant. Redirect-URI `https://<domein>/auth/callback`, met een client secret. Andere loginproviders (Google, GitHub, OIDC) komen later.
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
   De eerste build duurt 5 tot 15 minuten (het projectimage bevat Chromium en Claude Code).
4. Open `https://<domein>` en log in met een adres uit `TB_SECRET_TEAMBOTS_ADMINS`.

Alleen poort 22, 80 en 443 hoeven open. De bridge voor coding-bots (8091) luistert alleen op het projectnetwerk.

**Bijwerken**: `cd /opt/teambots && git pull && sudo sh deploy/selfhost/install.sh`. Lopende beurten worden na de herstart hervat, net als op de VM.

**Back-up**: de map `TB_DATA_PATH` (standaard `deploy/selfhost/data`: database en bestanden), `.env` (de `TB_SECRET_TEAMBOTS_SECRET_KEY` ontsleutelt opgeslagen tokens) en de Docker-volumes `tb-p<id>` (de werkmap van elke projectcomputer).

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

## Problemen

- `network tb-sandbox ... was not created by compose`: het netwerk bestond al (bijvoorbeeld door een eerdere `sandbox-net.sh`). Stop de projectcomputers (`docker rm -f $(docker ps -aq -f name=tb-p)`), `docker network rm tb-sandbox` en start opnieuw; volumes en data blijven.
- `bind 172.30.0.1:8091: cannot assign requested address`: het netwerk `tb-sandbox` heeft een ander subnet. Verwijder het zoals hierboven.
- Login geeft `AADSTS50011`: de redirect-URI in de app-registratie wijkt af van `TB_PUBLIC_URL/auth/callback`.
- Logs: `docker compose logs -f app sandboxd` in `deploy/selfhost`.
