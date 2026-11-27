# Projectcomputers, sandbox en netwerk

## Nu
- **Eén projectcomputer per project** (`tb-p<id>`) met volume `/workspace` (`repos/`, `work/`, `uploads/`), gebruiker `bot`, `cap-drop ALL`, `no-new-privileges`, pids-limiet 1024. Geheugen 2/4/8 GB (gekozen door admins), CPU's gaan mee. Stopt na `TB_IDLE_MINUTES` (120) zonder gebruik.
- **sandboxd** is het enige proces met de Docker-socket; de app praat ermee via een Unix-socket.
- **Aparte sandbox-host (optioneel):** sandboxd kan ook op een eigen host draaien (aparte Azure-VM in de VNet, of Hetzner via WireGuard) met `docker-compose.sandbox-host.yml`. Dan luistert hij alleen op het private adres, over TLS, en vraagt hij bij elke call een token (`TB_SANDBOXD_TOKEN`); zonder token of TLS start hij niet. De app gebruikt `TB_SANDBOXD_URL`. `sandbox-net.sh` laat met `TB_BRIDGE_HOST` alleen tcp/8091 naar de web-VM toe. Dit is fase 1 van het voorstel om website en projectcomputers los te koppelen.
- **Netwerk `tb-sandbox` (172.30/16)**, afgeschermd met iptables (`deploy/sandbox-net.sh`): geen verkeer tussen projectcomputers, geen Azure-metadata (managed identity), geen toegang tot `tb-app`, de VNet of de VM — behalve de bridge (tcp/8091). Internet mag wel (pakketten, docs).
- **git-worker**: per git-actie een `docker run --rm` met het token via stdin; het DevOps/GitHub-token komt nooit in de projectcomputer.
- **Worktrees**: `tb-worktree <repo> [branch]` geeft elke chat een eigen werkmap en branch.
- `TB_SANDBOX=local` draait alles als gewone processen met tmux (alleen ontwikkeling).

## Doelbeeld: project-pod ([besluit 001](../decisions/001-project-pod.md))

![Project-pod](../diagrams/project-pod.png)

Diagram bewerken: [project-pod.drawio](../diagrams/project-pod.drawio)

Drie losse containers in één netwerk-namespace — netwerk (Tailscale/Brev), harness en agent — zodat projecten lokale GPU's en apparaten kunnen gebruiken zonder dat de agent een sleutel ziet en zonder nesting. Zie ook de [vergelijking met OpenShell](../vergelijking-teambots-openshell.md).
