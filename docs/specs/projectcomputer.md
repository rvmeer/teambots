# Projectcomputer

Elk project heeft een eigen computer: een Docker-container `tb-p<id>` met een blijvende map `/workspace`. Alle bots van het project werken erop (terminal, bestanden, repo's, browser), en mensen kijken mee via de app (Bestanden, Scherm) en straks via SSH vanuit VS Code. Deze spec is voor wie wil weten wat er op die computer draait, wie erbij kan en wanneer hij start en stopt.

## Waarom

- **De agent-loop draait in de app, het werk in de container.** Credentials blijven zo buiten de container, goedkeuringen kunnen niet omzeild worden en de container mag uit als niemand werkt (ontwerp 20-11; chat *azure to github?* [84]). Alleen coding-bots draaien hun agent (Claude Code) in de container zelf, en die bereikt model en tools alleen via de bridge van de app ([besluit 007](../decisions/007-coding-bot-via-bridge.md)).
- **Een computer per project, niet per bot of per chat.** Bots van een project moeten elkaars werk kunnen zien (clones, uploads, diagrammen). De grens die telt is die tussen projecten: daar mag niets doorheen (geen verkeer tussen containers, eigen volume, eigen browserprofiel). Binnen een project is alles gedeeld, ook logins in de browser ("de computer is van het project", @koen, chat *computer display* [5958]).
- **Alleen sandboxd heeft de Docker-socket.** Wie de socket heeft, is root op de VM. Daarom draait de app zonder socket en vraagt zij een klein proces zonder netwerk (sandboxd) om containers te starten, commando's te draaien en bestanden te lezen. sandboxd neemt image, limieten, netwerk en runtime uit zijn eigen omgeving, nooit uit een verzoek.
- **Tokens nooit in de container.** DevOps- en GitHub-tokens gaan alleen naar een kortlevende git-worker in een eigen container (commit `ef70ffa`); de Foundry-identiteit is vanuit de container onbereikbaar (`deploy/sandbox-net.sh`). Projectgeheimen die het team bewust aan de bots geeft, staan wel in de container, in een eigen bestand ([besluit 024](../decisions/024-projectgeheimen.md)).
- **Geheugen is schaars.** De VM heeft 16 GB voor alle projecten samen. Daarom kiest een admin per project 2, 4 of 8 GB, gaan CPU's mee met het geheugen, staat het scherm standaard uit en stopt een computer na stilte.
- **Afgewezen of nog open:**
  - *Tailscale op de VM* en *een geneste container met eigen Docker* zijn afgewezen; gekozen is een project-pod van losse containers zonder nesting, nog niet gebouwd ([besluit 001](../decisions/001-project-pod.md), chat *Tailscale* [3701]).
  - *Website en containers op aparte machines* (sandbox-VM die uitgaat, of Hetzner) is een voorstel waarvoor keuzes van @koen ontbreken ([besluit 019](../decisions/019-compute-loskoppelen.md), chat *Vps* [2625], [2629], [4509]).
  - *Een scherm per chat* is afgewezen wegens geheugen (300 tot 500 MB per scherm); *een browsersessie per chat* is afgewezen omdat logins juist gedeeld moeten zijn. Gekozen: één scherm per project waarop je kiest welke chat je ziet (chat *computer display* [5957], [5958]).
  - *`code tunnel` in de container* (token in de agent-container) en *SSH naar de VM met "Attach to container"* (toegang tot alle projecten) zijn afgewezen voor VS Code ([besluit 028](../decisions/028-vscode-via-ssh.md)).

## Wat het doet

### Starten, stoppen en image

1. **Starten op aanvraag.** Elke actie op de computer (commando, bestand, git, browser) roept eerst `ensure` aan. Bestaat de container niet, dan maakt sandboxd hem met `docker run`; staat hij stil, dan `docker start`. Een gestopte container met een ouder image of zonder `--init` wordt eerst verwijderd en opnieuw gemaakt; het volume blijft. Een draaiende container wordt 10 seconden onthouden, zodat niet elke actie een `docker inspect` kost. Per project draait maar één `ensure` tegelijk (commit `1ff9abf`).
2. **Stoppen bij stilte.** Elke 10 minuten stopt de app de computers van projecten waarvan de laatste bot-beurt langer dan `TB_IDLE_MINUTES` (standaard 120) geleden begon. Een ingelogde SSH-sessie telt als gebruik: de computer blijft dan aan en de tijd telt opnieuw. Bestanden blijven; de terminals van de bots beginnen bij het volgende gebruik leeg.
3. **Nieuw image.** Na een uitrol met een gewijzigde `sandbox/` draait een computer nog op het oude image. Dezelfde lus van 10 minuten stopt zo'n computer zodra er in het project geen beurt `queued` of `running` is en niemand via SSH is ingelogd; bij het volgende gebruik start hij op het nieuwe image (commit `755e54a`). Onder **Instellingen > Projectcomputer** ziet elk lid of er een nieuwere versie klaarstaat, met de knop **Herstarten**: die stopt alle lopende beurten van het project, stopt de computer en start hem direct weer (na een bevestiging als er een bot bezig is).
4. **Archiveren** van een project stopt de beurten en de computer.

### Wat erin zit

| Onderdeel | Inhoud |
|---|---|
| Image (`sandbox/Dockerfile`) | Debian (python:3.12-slim), git, curl, jq, tmux, nodejs/npm, Claude Code, `tb-worktree`, Chromium via Playwright (eigen venv), Xvfb, x11vnc, de draw.io-viewer, openssh-server met `tb-sshd`. Gebruiker `bot` (uid 1000), werkmap `/workspace`. Geen credentials in het image. |
| Volume `tb-p<id>` op `/workspace` | `repos/<repo>` (clones), `work/chat-<id>/<repo>` (worktrees van coding-bots), `uploads/`, `.secrets/<naam>.env`, `.teambots/claude` (staat van Claude Code), `.tb-browser/profile` (browserprofiel), `screenshots/`, en wat bots en mensen verder maken. |
| Volume `tb-p<id>-ssh` op `/etc/tb-ssh` (read-only) | `authorized_keys` van de leden en de host key van het project. |
| Volume `tb-p<id>-vscode` op `/home/bot/.vscode-server` | De VS Code-server, zodat die een nieuw image overleeft. |

### Een terminal per bot per chat

- Elke bot heeft per chat een eigen tmux-sessie `bot<id>-c<chat>` (op tmux-socket `tb-p<id>`, 200x50, `bash --noprofile --norc`, start in `/workspace`). Een bot die in twee chats werkt heeft dus twee shells die elkaar niet raken (commit `54b85b3`).
- `run_command` zet het commando in een bestand en *sourcet* dat in die shell. De werkmap en geexporteerde variabelen blijven daardoor tussen commando's staan. De app geeft de git-identiteit mee van wie in de beurt handelt (`GIT_AUTHOR_NAME/EMAIL`, `GIT_COMMITTER_NAME/EMAIL`).
- Time-out per commando: standaard 60 s, maximaal 600 s. Bij een time-out stuurt de app Ctrl-C en meldt "(gestopt na N s)". De bot krijgt de laatste 16 000 tekens uitvoer en de exitcode.
- De Stop-knop van een beurt stuurt Ctrl-C naar de sessie van die bot in die chat; zijn shells in andere chats lopen door.
- Bestanden lezen en schrijven gaat niet via de shell maar via een klein Python-script in de container dat symlinks oplost en alles buiten `/workspace` weigert (`clean_path` weigert al absolute paden en `..`).

### Git met het token van een persoon

`scm_clone`, `scm_fetch` en `scm_push` draaien in een **git-worker**: een eenmalige container (`docker run --rm`, gebruiker 1000, `cap-drop ALL`, 1 GB, 1 CPU, pids 256, zelfde netwerk) met alleen het projectvolume. Het token komt via stdin en alleen het ene netwerk-git-proces krijgt het. De worker negeert globale en systeemconfig en hooks, werkt voor de netwerkstap altijd in een verse repo en brengt het resultaat lokaal over. sandboxd accepteert alleen `https://`-URL's uit `TB_SCM_URL_PREFIXES` (standaard Azure DevOps en GitHub). Zie [repos.md](repos.md).

### Netwerk

Projectcomputers zitten op het Docker-netwerk `tb-sandbox` (172.30.0.0/16, bridge `br-tbsandbox`). `deploy/sandbox-net.sh` draait bij het booten en bij elke uitrol:

| Bestemming | Toegestaan |
|---|---|
| Internet | ja (pakketten, docs, websites in de browser) |
| Andere projectcomputers | nee (`enable_icc=false`) |
| Azure instance metadata 169.254.169.254 (managed identity) | nee |
| Azure WireServer 168.63.129.16 | alleen DNS (udp/tcp 53) |
| App-netwerk `tb-app` 172.31.0.0/16 | alleen tcp/8091, de bridge voor coding-bots |
| VNet 10.60.0.0/16 en de VM zelf | nee |

Er is geen egress-allowlist: wat op internet staat, is bereikbaar.

### Browser en scherm

- In elke computer draait op verzoek een daemon `tb-browser` met één Chromium (Playwright) en één profiel per project in `/workspace/.tb-browser/profile`. Een login die iemand daar maakt (mens of bot), is van het hele project. Een banner in de app en de welkomstpagina van het scherm zeggen dat.
- Elke bot heeft per chat een eigen tabblad (`bot<id>-c<chat>`); een screenshot van een URL gebruikt een kortlevend tabblad. De daemon voert één actie tegelijk uit; chats die tegelijk de browser gebruiken, wachten op elkaar.
- De bots hebben tools om te kijken (`browser_screenshot`, `drawio_render`, `browser_snapshot`) en te bedienen (`browser_open/click/type/press`, `screen`); zie [bots.md](bots.md).
- Het **scherm** (Xvfb op `:99`, 1280x800, met x11vnc alleen op 127.0.0.1:5900 in de container) staat standaard uit. Een lid zet het aan met **Scherm** in de app, of een bot met de tool `screen`. De browser herstart dan zichtbaar op dat scherm. Leden kijken mee en bedienen via noVNC: browser naar app (websocket, alleen eigen origin en alleen leden), app naar sandboxd (`/vnc/{id}`), sandboxd naar de container (`docker exec ... tb-browser vnc-pipe`).
- Er is één scherm per project. Het volgt het tabblad dat het laatst iets deed, tenzij een lid in de schermbalk een chat kiest (`POST /api/projects/{id}/screen/show`); geopend vanuit een chat toont het het tabblad van die chat als niemand al koos.
- Zonder aanroepen en zonder kijkers gaat het scherm na 30 minuten uit; zonder aanroepen en met het scherm uit stopt de daemon na 10 minuten.

### Geheimen en SSH

- **Projectgeheimen** ([besluit 024](../decisions/024-projectgeheimen.md)): de app schrijft `/workspace/.secrets/<naam>.env` (map 700, bestand 600, atomisch, weigert als `.secrets` een symlink is) en bewaart de waarden versleuteld in de database. Elk lid zet, wijzigt en verwijdert ze onder **Instellingen > Geheimen**; een bot vraagt erom met `request_secret`. Bekende waarden van 6 tekens of meer worden `[geheim]` in alles wat bots in de chat zetten.
- **SSH voor VS Code** ([besluit 028](../decisions/028-vscode-via-ssh.md)): elk lid zet onder **Instellingen > SSH (VS Code)** tot 5 publieke sleutels. sandboxd schrijft de sleutels van de huidige leden plus een host key per project in volume `tb-p<id>-ssh`, via een losse root-container zonder netwerk met alleen CHOWN, FOWNER en DAC_OVERRIDE. In de computer is dat volume read-only, dus een bot kan geen sleutel toevoegen. sshd draait als `bot` op poort 2222 (alleen sleutels, geen agent- of X11-forwarding, geen remote forwarding of tunnels; wel local forwarding en sftp voor VS Code), maar alleen als sandboxd `TB_SSH_LISTEN` heeft. Een sleutel of lid weg: `authorized_keys` opnieuw en alle open sessies dicht. Bij het opstarten schrijft de app de sleutels van alle projecten opnieuw.

## Regels en randgevallen

- **Limieten per container:** geheugen 2, 4 of 8 GB (`--memory` en `--memory-swap` gelijk, dus geen swap), CPU's 2 bij 2 en 4 GB en 4 bij 8 GB, pids 1024, `--cap-drop ALL`, `no-new-privileges`, `--init` (tini ruimt zombies op; zonder liep de pids-limiet vol en crashte Claude Code, commit `8fe5921`), `--restart no`. Een admin die het geheugen wijzigt, past een bestaande container direct aan met `docker update`.
- **Geheugen vol:** een proces dat door de limiet wordt gedood eindigt met exit 137. Voor coding-runs meldt de app dat in de chat met het advies minder runs tegelijk te zetten of meer geheugen te vragen ([coding-bots.md](coding-bots.md)). Chromium kost ongeveer 0,4 tot 1 GB; met 2 GB wordt het krap als het scherm aan staat (chat *computer display* [5025], [5957]).
- **sandboxd herstart:** sandboxd heeft een eigen image-tag en herstart alleen als zijn eigen code verandert ([besluit 021](../decisions/021-beurten-overleven-een-herstart.md)). Tijdens zo'n herstart probeert de app een verbinding tot 90 s opnieuw; er was nog niets verstuurd, dus dat is veilig (commit `6cf94f2`). sandboxd onthoudt niets: na zijn start stuurt de app het geheugen van elk project dat niet 2 GB heeft opnieuw.
- **Herstart van de app:** containers blijven draaien; claude-processen van coding-bots ook ([besluit 021](../decisions/021-beurten-overleven-een-herstart.md)).
- **Wat de idle-stop niet ziet:** de klok loopt vanaf de start van de laatste bot-beurt (`Project.last_used_at`). Iemand die alleen het scherm of de Bestanden-pagina gebruikt, houdt de computer niet aan. De idle-stop kijkt ook niet of er nog een beurt loopt; zie Open punten.
- **Chat verwijderd:** de app ruimt op de achtergrond de worktrees van die chat op (`work/chat-<id>`, `git worktree remove` zonder `--force`, dus met niet-gecommitte wijzigingen blijft een worktree staan); de branches blijven. Dat kan de computer starten.
- **Lokale backend:** met `TB_SANDBOX=local` (standaard in de code, voor ontwikkeling en tests) is de workspace een map onder `TB_DATA_DIR/workspaces/p<id>` en draaien commando's als gewone processen met tmux, zonder isolatie, zonder geheugenlimiet en zonder scherm-viewer of SSH.
- **Rechten:** elk lid gebruikt Scherm, Bestanden en Herstarten; alleen een TeamBots-admin wijzigt het geheugen; elk lid beheert geheimen en zijn eigen SSH-sleutels, een eigenaar verwijdert elke SSH-sleutel.

## Configuratie

| Instelling | Waar | Standaard | Effect |
|---|---|---|---|
| Geheugen (`Project.memory_gb`) | Beheer (admins), `PATCH /api/admin/projects/{id}` | 2 | 2, 4 of 8 GB; CPU's volgen |
| `TB_SANDBOX` | app | `local` (compose: `docker`) | backend |
| `TB_SANDBOXD_SOCKET` | app | leeg (compose: `/run/teambots/sandboxd.sock`) | Unix-socket naar sandboxd |
| `TB_IDLE_MINUTES` | app | 120 | stilte voor de idle-stop |
| `TB_SANDBOX_IMAGE` | sandboxd | `teambots-sandbox:latest` | image van de projectcomputers |
| `TB_SANDBOX_NETWORK` | sandboxd | `tb-sandbox` | Docker-netwerk |
| `TB_SANDBOX_RUNTIME` | sandboxd | leeg | bijvoorbeeld `runsc` (gVisor); niet getest met de pod-opzet |
| `TB_SSH_LISTEN` | sandboxd | leeg (sshd uit) | adres voor sshd op 2222 |
| `TB_SCM_URL_PREFIXES` | sandboxd | Azure DevOps en GitHub | git-hosts waar een token heen mag |
| `TB_BRIDGE`, `TB_BRIDGE_PORT` | app | compose: `1`, 8091 | bridge voor coding-bots |

## Waar in de code

- `app/sandbox/base.py`: `Sandbox`-interface, `SandboxBase` (tmux-sessies, `exec_in_session`, `interrupt`, bestandsscript `_FILE_OP`, `GIT_WORKER`, `clean_path`, `cpus_for_memory`, `SSH_KEY_LINE`).
- `app/sandbox/docker.py`: `DockerDirectSandbox` (in sandboxd: `_run_args`, `ensure`, `set_memory`, `outdated`, `stop`, `_git_worker`, `set_ssh_keys`, `ssh_sessions`) en `DockerSandbox` (de kant van de app, met `CONNECT_RETRY_SECONDS`).
- `app/sandbox/local.py`: lokale backend. `app/sandbox/__init__.py`: `get_sandbox`.
- `app/sandboxd.py`: endpoints `/health`, `/ensure`, `/memory`, `/ssh_keys`, `/ssh_sessions`, `/stop`, `/outdated`, `/interrupt`, `/exec_session`, `/run`, `/git`, `/read`, `/write`, `/list`, `/delete`, websocket `/vnc/{project_id}`.
- `app/idle.py`: `stop_idle_projects`, `refresh_outdated_projects`, `ssh_in_use`; `app/main.py`: `_idle_loop` (elke 600 s), `_send_memory_settings`, `_resync_ssh_keys`.
- `app/browser.py` (tools), `app/api/screen.py` (`GET/POST /api/projects/{id}/screen`, `POST .../screen/show`, websocket `.../screen/ws`, `GET .../computer`, `POST .../computer/restart`), `sandbox/tb-browser`.
- `app/project_secrets.py`, `app/api/project_secrets.py`; `app/ssh_keys.py`, `app/api/ssh_keys.py`, `sandbox/tb-sshd`, `sandbox/sshd_config`.
- `sandbox/Dockerfile`, `sandbox/tb-worktree`, `deploy/sandbox-net.sh`, `docker-compose.yml`.
- Database: `Project.memory_gb`, `last_used_at`, `max_parallel_coding`, `ssh_host_key`; tabellen `ProjectSecret`, `SshKey`.

## Geschiedenis en bronnen

| Commit | Datum | Onderwerp |
|---|---|---|
| `0d8eb41` | 20-11 | sandbox-interface en terminal-sessie per bot |
| `851c3fe` | 20-11 | sandboxd, Docker-backend en sandbox-image |
| `ef70ffa` | 20-11 | git met token in een aparte worker zonder bot-config |
| `a42f3d5` | 23-11 | geheugen per project (2/4/8 GB, admins) |
| `74078a3` | 23-11 | Claude Code in het image, netwerk voor de bridge, oud image bij start opnieuw maken |
| `8fe5921` | 23-11 | containers met `--init` |
| `49e337f` | 23-11 | sandbox-image alleen bouwen als `sandbox/` veranderde |
| `54b85b3` | 23-11 | terminal per bot per chat, CPU's volgen geheugen, pids 1024 |
| `6120169` | 27-11 | browser en scherm (work item 333069) |
| `755e54a` | 27-11 | projectcomputer naar nieuw image, automatisch en met knop |
| `6cf94f2` | 27-11 | wachten op een herstartende sandboxd |
| `f01d6ee` | 27-11 | kiezen welke chat het scherm laat zien |
| `2ca33e6`, `8f599b1`, `b450a75` | 27-11 | projectgeheimen, elk lid, `request_secret` |
| `a12757e` | 29-11 | SSH voor VS Code (route B, deel 1) |
| `a9d317d` | 30-11 | oude images opruimen voor de pull (schijf liep vol) |

Chats: *azure to github?* [84], [97] (ontwerp en isolatie); *computer display* [3700], [3817], [5025], [5778], [5794], [5957], [5958], [6365]; *Vps* [2625], [2629], [4509], [4971]; *Tailscale* [2052], [2464], [3701]; *VS Code* [8440], [8452], [8560]; *secret editor* [6500], [6523], [6664], [7151].

## Open punten

- **Idle-stop tijdens een beurt.** De stop kijkt alleen naar `last_used_at` (start van de laatste beurt) en SSH, niet naar lopende beurten. Een chat-bot-beurt die langer dan `TB_IDLE_MINUTES` loopt (bijvoorbeeld wachtend op een goedkeuring), kan zijn computer onder zich zien stoppen; de volgende actie start hem weer, met een lege terminal. Niet in de praktijk geverifieerd.
- **Meekijken telt niet als gebruik.** Iemand die alleen het scherm gebruikt, houdt de computer niet aan.
- **Geen herstel van geheimen uit de database.** De waarden staan versleuteld in de database, maar de code schrijft ze niet opnieuw naar `/workspace/.secrets` als het volume verloren gaat; het voorstel noemde dat wel als reden (chat *secret editor* [6500]). Open vraag van @koen of geheimen in de container moeten staan ([7151]).
- **Netwerk naar internet is open.** Een egress-allowlist is genoemd maar niet gebouwd (chat *azure to github?* [166]).
- **Project-pod en Tailscale** ([besluit 001](../decisions/001-project-pod.md)) zijn niet gebouwd; daarmee is SSH van buitenaf nog niet bereikbaar (`TB_SSH_LISTEN` leeg) en ontbreekt deel 2 van [besluit 028](../decisions/028-vscode-via-ssh.md) (knop "Open in VS Code", worktree per mens).
- **Restrisico SSH:** sshd draait als dezelfde gebruiker als de bots; een bot kan sshd stoppen, de host key lezen of een eigen sshd starten ([besluit 028](../decisions/028-vscode-via-ssh.md)).
- **Losse sandbox-host:** branch `bot/code/remote-sandboxd` (sandboxd via TLS en token op een andere server) is niet gemerged (chat *Vps* [4971]); keuzes uit [besluit 019](../decisions/019-compute-loskoppelen.md) staan open.
- **Scherm:** het startscherm-tabblad (niet van een bot) staat niet in de keuzelijst ([6365]). Er is één browserdaemon die één actie tegelijk doet.
- **Kennisbank en hooks:** in project 1 staan Claude Code-hooks en een kennisbank in `/workspace/.teambots/claude` en `/workspace/knowledge`. Die zitten niet in de repo en zijn alleen uit de chats bekend (niet geverifieerd), zie [coding-bots.md](coding-bots.md).
