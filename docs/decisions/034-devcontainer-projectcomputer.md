# Besluit 034: de projectcomputer uit de devcontainer.json van een repo

- **Status:** gebouwd (Ralf, 30-11-2026); deel B werkt pas na een volledige `scripts/deploy.sh` door een Owner (rol op de ACR)
- **Code:**
  - `.devcontainer/`: devcontainer voor de repo teambots zelf (deel A);
  - `app/devcontainer.py`: devcontainer.json lezen, features ophalen, bouwen met ACR Tasks, status en meldingen;
  - `app/devcontainer_layer.sh`: de vaste TeamBots-laag;
  - `app/sandbox/docker.py`, `app/sandboxd.py`: image per project (`/image`), pull met token, terugvallen;
  - `app/api/admin.py`, `app/static/app.js`: de instelling in *Beheer*;
  - `infra/main.bicep`, `scripts/deploy.sh`, `docker-compose.yml`, `Dockerfile`: rol, ACR-gegevens, prefix, scripts.

## Probleem
Alle projecten draaien op `teambots-sandbox` (Python, Node, git, Claude Code, browser). Heeft een project .NET, Java of een bepaalde Node-versie nodig, dan installeert de bot dat na elke nieuwe container opnieuw. Alles in het standaardimage stoppen maakt het voor iedereen groter.

## Besluit
1. **Per project één repo**, ingesteld door een TeamBots-admin in *Beheer → Devcontainer* (zoals geheugen en spraak). Leeg is uit: het standaardimage.
2. **Bron:** `.devcontainer/devcontainer.json` (of `.devcontainer.json`) op de standaardbranch (`origin/HEAD`, `origin/main`, `origin/master`) van de clone in `/workspace/repos/<repo>`. TeamBots leest de gecommitte versie, niet de werkmap. Is er nog geen clone, dan meldt TeamBots dat in de chat.
3. **Alleen `image` of `build` (`dockerfile`, `context`, `args`, `target`) en `features`.** Al het andere wordt genegeerd (privileged, runArgs, mounts, capAdd, securityOpt, containerEnv, lifecycle-scripts, ...) en in de melding genoemd. sandboxd start elke projectcomputer met dezelfde grenzen (`--cap-drop ALL`, no-new-privileges, eigen netwerk); een repo kan daar niets aan veranderen. Paden moeten in de repo blijven; build-args en image-namen hebben een beperkte tekenset (ze komen in de ACR-taak). Docker Compose wordt niet ondersteund.
4. **Features** haalt de app zelf op (OCI, alleen van `TB_DEVCONTAINER_FEATURE_REGISTRIES`, standaard `ghcr.io,mcr.microsoft.com`, met controle van de digest) of uit de repo (`./map`). Opties gaan als omgevingsvariabelen naar `install.sh`, met de standaardwaarden uit `devcontainer-feature.json`; `containerEnv` van een feature wordt `ENV`. Volgorde: zoals in devcontainer.json (`installsAfter`/`dependsOn` worden niet gevolgd).
5. **Vaste TeamBots-laag** erbovenop: gebruiker `bot` (uid 1000; een bestaande uid 1000 zoals `vscode` of `node` wordt hernoemd), tmux, git, python3, Claude Code op een eigen Node in `/opt/tb-node` (de Node van het project blijft vooraan op PATH), tb-worktree, tb-browser (zelfde Playwright- en draw.io-versie als `sandbox/Dockerfile`), tb-sshd. Alleen Debian of Ubuntu; een ander image laat de bouw mislukken.
6. **Bouwen met ACR Tasks** (`listBuildSourceUploadUrl` + `scheduleRun`), met de managed identity van de VM (rol *Container Registry Tasks Contributor* op de ACR). Een repo-Dockerfile draait dus nooit op de VM, en niet bij de VM-identiteit. Image: `<acr>/tb-devcontainer/p<project>:<repo>-<hash>`; de hash dekt de `.devcontainer`-boom, de build context, lokale features, de TeamBots-laag en de reponaam. Alleen een verandering daarin bouwt opnieuw; *Opnieuw bouwen* forceert het (bijv. een nieuwe versie van een feature of basisimage). Past ook bij sandboxd op een eigen host of AKS (019, 333058/333059): alleen het image staat in de ACR.
7. **Controle:** bij het instellen, en daarna elke 10 minuten voor projecten die in gebruik zijn (de idle-lus).
8. **sandboxd** draait alleen images onder `TB_DEVCONTAINER_PREFIX` van dát project. De app geeft het image en een ACR-token (3 uur) door via `/image`; sandboxd pullt meteen, met een eigen tijdelijke Docker-config. Na een herstart van sandboxd houdt een bestaande container zijn devcontainer-image tot de app het opnieuw stuurt (bij de start en elke 10 minuten).
9. **Overstappen:** een draaiende computer op een ander image geldt als verouderd en wordt herstart zodra geen bot werkt en niemand via SSH is ingelogd (zoals bij een nieuw standaardimage). `/workspace` blijft.
10. **Mislukt het bouwen** (of de pull of start), dan blijft het project op het laatste goede image, of start het met het standaardimage. De meest recente chat van het project krijgt een melding met het einde van de bouwlog; *Beheer* toont alleen de reden (admins zien geen projectinhoud).

## Niet gekozen
- **Bouwen met `docker build` op de VM:** een Dockerfile uit een repo zou dan op de VM draaien, met netwerk en mogelijk bij de managed identity (IMDS).
- **De devcontainer CLI:** die voert ook `runArgs`, mounts en lifecycle-scripts uit en heeft Docker nodig op de plek waar hij draait.
- **Projecteigenaren laten instellen:** bouwen kost ACR-tijd en een groter image kost schijf op de VM; zoals geheugen eerst alleen admins. Kan later naar de eigenaar.

## Nog open
- `containerEnv`/`remoteEnv` en `postCreateCommand` uit devcontainer.json (bewust nog niet).
- Oude devcontainer-images opruimen in de ACR (retentie of een purge-taak).
- Een registry-ABAC-ACR heeft extra rollen nodig voor de taakidentiteit.
