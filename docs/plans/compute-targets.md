# Plan: projectcomputers op een andere host (Azure, Hetzner of anders)

Status: voorbereiding gebouwd (branch `bot/code/remote-sandboxd`). Er draait nog niets elders: zonder extra
instellingen blijft alles op de huidige VM.

## Waarom
Nu draaien de website, sandboxd en alle projectcontainers op één VM die altijd aan staat. Door de containers op
een of meer losse hosts te zetten wordt de website klein, en kiest een admin per project waar het draait. Zo kan
een goedkope server bij Hetzner voor projecten waarvan de data dat toelaat, terwijl Azure de standaard blijft.

## Wat er nu is
- **sandboxd op een eigen host** (`python -m app.sandboxd`, `docker-compose.sandbox-host.yml`):
  - luistert alleen op een privé-adres (nooit 0.0.0.0), alleen over TLS;
  - elke call en de VNC-websocket vragen `Authorization: Bearer <token>`. Zonder token of TLS start sandboxd niet.
- **Rekenomgevingen (`compute_target`)**, een projecteigenschap die alleen admins instellen (Beheer):
  - `local` is de huidige sandboxd (Unix-socket, of `TB_SANDBOXD_URL`).
  - Extra hosts staan in het Key Vault-geheim `teambots-compute-targets` (JSON met `url`, `token`, `ca`,
    `bridge_url`, `label` en `provider`), zie `app/sandbox/targets.py`.
  - De app stuurt elke call via `TargetRouter` naar de sandboxd van het project.
  - De keuzelijst verschijnt pas als er meer dan één host is.
  - Wisselen kan alleen als er geen bot bezig is: de container op de oude host stopt.
- **Bridge voor coding bots:** de web-VM publiceert hem ook op `TB_BRIDGE_PRIVATE_IP`. Containers op een andere
  host bereiken hem via de `bridge_url` van hun host. `deploy/sandbox-net.sh` laat daar alleen tcp/8091 naar de
  web-VM toe (`TB_BRIDGE_HOST`) en blokkeert `TB_SANDBOX_DENY_NETS`.
- **Een host inrichten** met `scripts/sandbox-host-setup.sh` (Ubuntu, voor elke provider): Docker,
  netwerkisolatie, token, een eigen CA met certificaat, en het starten van sandboxd. Het script drukt het item af
  voor `teambots-compute-targets`.

## Een host toevoegen
1. **Server maken.**
   - *Azure:* een VM in de VNet `10.60/16`, een eigen subnet, zonder publiek IP. In de NSG mag tcp/8443 alleen
     vanaf de web-VM binnenkomen.
   - *Hetzner (of een andere provider):* een server in de EU. Leg een WireGuard-tunnel naar de web-VM
     (bijvoorbeeld 10.99.0.1 voor de web-VM en 10.99.0.2 voor de server). Van buiten staat alleen de
     WireGuard-poort open; zet de firewall van de provider zo. Images haalt de server met een ACR-token met
     alleen pull-rechten (`ACR_USER`/`ACR_PASSWORD`).
2. **Inrichten** op de server, vanuit een checkout van de repo:
   `LISTEN_IP=<privé-IP> BRIDGE_HOST=<privé-IP web-VM> DENY_NETS="<tunnel/provider-netten>" ACR=... SANDBOXD_TAG=... SANDBOX_TAG=... sh scripts/sandbox-host-setup.sh`
3. **Web-VM:**
   - zet `ca.crt` van de host neer als `/etc/teambots/tls/ca-<naam>.crt`;
   - zet `TB_BRIDGE_PRIVATE_IP` in `/opt/teambots/.env`;
   - voeg het afgedrukte item toe aan `teambots-compute-targets` en herstart de app.
4. **Beheer:** kies voor een project de nieuwe host.

## Nog te doen
1. **Bestanden verhuizen bij wisselen.** Nu start een project op een nieuwe host met een lege `/workspace`; de
   bestanden blijven op de oude host staan. Plan: `/export` en `/import` in sandboxd (tar van het volume, gestreamd
   via de app) terwijl het project stilstaat.
2. **Infra (Bicep):** de sandbox-VM in `infra/main.bicep`, de web-VM kleiner maken, en `deploy.sh` die sandbox-hosts
   bijwerkt bij een nieuwe sandboxd- of sandbox-image. Nu gaat dat met de hand (`sandbox-host-setup.sh` opnieuw
   draaien met de nieuwe tags).
3. **Containers sneller stoppen** (fase 2): `TB_IDLE_MINUTES` naar ongeveer 5, behalve tijdens een turn of een
   openstaande goedkeuring van een coding bot (maximaal 30 minuten).
4. **HostProvider:** de host zelf starten en stoppen (Azure deallocate, Hetzner aanmaken en verwijderen) voor hosts
   die niet altijd aan staan. Het veld `provider` in het geheim is daarvoor al aanwezig.
5. **SSH voor VS Code** (`TB_SSH_LISTEN`) op een remote host: de poort staat dan op die host, niet op de web-VM.
6. **Monitoring en backup** van remote hosts: de health-check per target in het statusoverzicht, en een nachtelijke
   backup van de volumes.

## Beslissingen
- Hetzner of een andere provider alleen voor projecten waarvan de data dat toelaat. Admins kiezen dat per project.
- Voor elke host hetzelfde sandboxd-image en dezelfde isolatie; alleen het adres verschilt.
