# Besluit 027: VS Code op de projectcomputer via SSH (route B)

- **Status:** deel 1 gebouwd (sleutels, sshd, VS Code-volume, idle). Deel 2 (bereikbaar via Tailscale) wacht op de project-pod van [001](001-project-pod.md).
- **Besloten door:** Koen van Wijk (chat over VS Code en projectcomputers, 29-11-2026)
- **Code:** `sandbox/tb-sshd`, `sandbox/sshd_config`, `app/ssh_keys.py`, `app/api/ssh_keys.py`, sandboxd `/ssh_keys` en `/ssh_sessions`, `renderSshKeys` in `app/static/app.js`

## Context
Mensen willen de projectcomputer (en een worktree daarop) openen in VS Code: Remote-SSH, remote agent-sessies, het Remote Environments-scherm. Op dit moment draait er geen sshd, en SSH naar de VM is dicht.

## Overwogen
| Route | Oordeel |
|---|---|
| A. SSH via Tailscale naar de VM, dan Dev Containers "Attach" | Strijdig met 001 (geen Tailscale op de VM). Via de Docker-socket kom je bij elk project. Alleen voor beheer. |
| **B. sshd in `tb-p<id>`, bereikbaar via `tailscale0` van de pod** | **Gekozen.** Elk project blijft gescheiden. Werkt met alles wat op Remote-SSH bouwt. |
| C. `code tunnel` in de container | Het tunneltoken komt dan in de agent-container. Afgeraden. |
| D. code-server in de browser | Geen desktop-VS Code. Kan later als extra. |

## Besluit
- **sshd als gebruiker `bot`** op poort 2222 (`tb-sshd`). Root is niet nodig, dus `cap-drop ALL` blijft. Alleen inloggen met een sleutel en alleen als `bot`.
  - Uit: agent forwarding, X11, remote forwarding, tunnels, user rc.
  - Aan: local forwarding en sftp, want die heeft VS Code nodig.
- **Sleutels:** elk lid zet onder Instellingen > SSH (VS Code) een of meer publieke sleutels, maximaal 5.
  - Iedereen ziet van wie welke sleutel is (label en fingerprint). Een lid verwijdert zijn eigen sleutels, een eigenaar die van iedereen.
  - De app laat sandboxd ze schrijven in volume `tb-p<id>-ssh`. Dat gebeurt in een losse container zonder netwerk die als root draait met alleen CHOWN, FOWNER en DAC_OVERRIDE.
  - De projectcomputer mount dat volume **read-only** op `/etc/tb-ssh`, dus een bot kan geen sleutel toevoegen.
  - Regels bevatten nooit opties zoals `command=` of `from=`. Zowel de app als sandboxd controleren dat.
- **Host key:** per project één ed25519-sleutel, gemaakt bij de eerste schrijfactie, in hetzelfde volume. De publieke kant staat in de instellingen (voor `known_hosts`).
- **Lid weg of sleutel weg:** authorized_keys wordt opnieuw geschreven. Daarbij sluit sshd alle open sessies; VS Code verbindt zelf opnieuw. Bij het starten van de app worden de sleutels van alle projecten opnieuw geschreven.
- **VS Code-server:** `~/.vscode-server` staat op volume `tb-p<id>-vscode`, zodat de server een nieuw image overleeft. De server downloadt zichzelf, want de projectcomputer heeft internet.
- **Idle-stop:** een ingelogde SSH-sessie telt als gebruik. De computer stopt dan niet en wordt ook niet naar een nieuw image herstart.
- **Aan/uit:** sshd start alleen als sandboxd `TB_SSH_LISTEN` heeft (en er sleutels zijn). Standaard staat dat leeg, dus sshd staat uit.

## Deel 2 (na de pod)
1. `TB_SSH_LISTEN` wordt het Tailscale-adres van de pod. Pas daarmee 001 aan: een ACL-regel `group:teambots-<project>-leden → tag:tb-p<id>:2222`, alle andere poorten blijven dicht. Tot dan geldt in 001 "niemand mag naar `tag:tb-p*`".
2. In de app een knop "Open in VS Code" (`vscode://vscode-remote/ssh-remote+tb-p<id>/<pad>`) en een `~/.ssh/config`-blok met `ForwardAgent no`.
3. Een eigen worktree per mens (`/workspace/work/human-<handle>/…`).

## Gevolgen en restrisico
- Testen vóór de pod: zet `TB_SSH_LISTEN=0.0.0.0` op sandboxd. Alleen de VM zelf bereikt dan `<container-ip>:2222`; tussen projectcomputers is verkeer dicht (`enable_icc=false`).
- sshd draait als dezelfde gebruiker als de bots. Een bot kan daardoor sshd stoppen, de host key lezen of een eigen sshd op 2222 starten. Hij kan geen sleutel in de echte authorized_keys zetten.
  - De grens is het netwerk: alleen leden mogen via de ACL naar 2222.
  - Een nagemaakte sshd kan wel agent forwarding aanzetten. Zet daarom in je eigen SSH-config `ForwardAgent no` voor `tb-p*`; VS Code: `remote.SSH.enableAgentForwarding: false`.
- Wie inlogt, werkt in dezelfde `/workspace` als de bots, met dezelfde rechten.
