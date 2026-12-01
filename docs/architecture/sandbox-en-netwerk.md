# Projectcomputers, sandbox en netwerk

## Nu
- **Eén projectcomputer per project** (`tb-p<id>`) met volume `/workspace` (`repos/`, `work/`, `uploads/`), gebruiker `bot`, `cap-drop ALL`, `no-new-privileges`, pids-limiet 1024. Geheugen 2/4/8 GB (gekozen door admins), CPU's gaan mee. Stopt na `TB_IDLE_MINUTES` (120) zonder gebruik.
- **Persoonlijke computer** (`tb-p<id>-u<persoon>`): zelfde image en workspace, eigen processen, geen SSH; de Copilot-login staat in volume `tb-u<persoon>-copilot` ([033](../decisions/033-copilot-cli-voor-persoonlijke-bots.md)).
- **Image per project**: standaard het sandbox-image, of gebouwd uit de `devcontainer.json` van een repo met ACR Tasks ([034](../decisions/034-devcontainer-projectcomputer.md)).
- **sandboxd** is het enige proces met de Docker-socket; de app praat ermee via een Unix-socket.
- **Rekenomgevingen (`compute_target`, optioneel):** sandboxd kan ook op een eigen host draaien (Azure-VM in de VNet, Hetzner via WireGuard, of een andere provider), met `docker-compose.sandbox-host.yml` en `scripts/sandbox-host-setup.sh`. Daar luistert hij alleen op het privé-adres, over TLS, en vraagt hij bij elke call en websocket een token; zonder token of TLS start hij niet. Admins kiezen per project de host; de hosts staan in het geheim `teambots-compute-targets` (`app/sandbox/targets.py`). `sandbox-net.sh` laat op zo'n host met `TB_BRIDGE_HOST` alleen tcp/8091 naar de web-VM toe. Zie [plan compute-targets](../plans/compute-targets.md).
- **Netwerk `tb-sandbox` (172.30/16)**, afgeschermd met iptables (`deploy/sandbox-net.sh`): geen verkeer tussen projectcomputers, geen Azure-metadata (managed identity), geen Azure WireServer (168.63.129.16, behalve DNS), geen toegang tot `tb-app` (172.31/16), de VNet (10.60/16) of de VM — behalve de bridge (tcp/8091). Internet mag wel (pakketten, docs).
- **git-worker**: per git-actie een `docker run --rm` met het token via stdin (gebruiker 1000, `cap-drop ALL`, 1 GB, 1 CPU, pids 256), alleen naar `https://`-URL's in `TB_SCM_URL_PREFIXES`; het DevOps/GitHub-token komt nooit in de projectcomputer.
- **Worktrees**: `tb-worktree <repo> [branch]` geeft elke chat een eigen werkmap en branch.
- **Browser en scherm**: Chromium (Playwright) en een scherm (Xvfb + x11vnc, standaard uit). VNC luistert alleen in de container; de app bereikt het via sandboxd (`/vnc/{id}`, `docker exec`) en toont het met noVNC.
- **Projectgeheimen** in `/workspace/.secrets/<naam>.env` (map 700, bestand 600), zie [024](../decisions/024-projectgeheimen.md).
- **SSH voor mensen (VS Code)**, zie [028](../decisions/028-vscode-via-ssh.md):
  - sshd draait als `bot` op poort 2222, maar alleen als sandboxd `TB_SSH_LISTEN` heeft.
  - De sleutels van de leden en de host key staan in volume `tb-p<id>-ssh`, read-only gemount op `/etc/tb-ssh`.
  - `~/.vscode-server` staat op volume `tb-p<id>-vscode`.
  - Een open SSH-sessie telt als gebruik voor de idle-stop.
  - Bereikbaar wordt het pas via Tailscale (pod).
- **Nieuw image**: na een nieuw sandbox-image stopt de app de computer zodra geen bot bezig is; bij het volgende gebruik start hij op het nieuwe image.
- `TB_SANDBOX=local` draait alles als gewone processen met tmux (alleen ontwikkeling).

## Doelbeeld: project-pod ([besluit 001](../decisions/001-project-pod.md))

![Project-pod](../diagrams/project-pod.png)

Diagram bewerken: [project-pod.drawio](../diagrams/project-pod.drawio)

Drie losse containers in één netwerk-namespace — netwerk (Tailscale/Brev), harness en agent — zodat projecten lokale GPU's en apparaten kunnen gebruiken zonder dat de agent een sleutel ziet en zonder nesting. Zie ook de [vergelijking met OpenShell](../vergelijking-teambots-openshell.md).
