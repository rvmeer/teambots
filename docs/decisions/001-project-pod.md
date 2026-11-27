# Besluit 001: project-pod zonder nesting (harness, netwerk en agent als losse containers)

- **Status:** genomen (26-11-2026)
- **Besloten door:** Koen van Wijk
- **Context-chat:** vergelijking Tailscale / NVIDIA Brev en netwerk voor projectcomputers
- **Gerelateerd:** `voorstel-compute-loskoppelen.md`, `vergelijking-teambots-openshell.md`, repo `teambots` (`app/sandbox/docker.py`, `deploy/sandbox-net.sh`)

## Aanleiding

We willen dat bots vanuit een projectcomputer machines in een privénetwerk kunnen gebruiken, bijvoorbeeld:

1. **Lokale GPU's**: een model-server (Ollama of vLLM) op een eigen GPU-machine of Jetson.
2. **Apparaten in huis**: via een gateway zoals Home Assistant.

Daarvoor is een mesh-VPN nodig (Tailscale of Brev). Daarbij gelden deze eisen:

- Tailscale of Brev komt **niet op de VM zelf**. Anders zit de hele host in het tailnet en zijn de projecten via het netwerk niet meer van elkaar gescheiden.
- De **agent mag de sleutel niet hebben**: geen auth key, geen node-state en geen mogelijkheid om het netwerk om te bouwen. Het netwerk gebruiken mag wel.
- Elk project moet zijn eigen netwerktoegang krijgen, gescheiden van andere projecten.

## Overwogen opties

| | A. Sidecar | B. Genest | C. Project-pod (gekozen) |
|---|---|---|---|
| **Opzet** | Netwerkcontainer naast `tb-p<id>`, harness blijft in de centrale app | Per project een buitencontainer met harness en Tailscale, met daarin een eigen Docker die de agent draait | Losse containers naast elkaar die één netwerkomgeving delen (zoals een Kubernetes-pod) |
| **Eén eenheid per project** | Nee | Ja | Ja |
| **Sleutel buiten de agent** | Ja | Ja | Ja |
| **Isolatie van de host** | Goed | **Zwak**: de buitencontainer moet `--privileged` zijn of Sysbox gebruiken. Breekt de agent uit, dan zit hij bij de sleutels en een Docker-daemon | Goed |
| **Draait ook elders** (GPU-node, laptop, AKS) | Nee | Ja | Ja, met compose of een pod-spec |
| **Complexiteit** | Laag | Hoog: Docker-in-Docker, image-cache per project, iptables dubbel, lastig debuggen | Gemiddeld |
| **Resources** | Licht | Een Docker-daemon per project | Licht |
| **Grens voor geheimen** | App ↔ project | Harness en agent in één omgeving | Harness in een eigen container, keys komen niet in de agent |

## Besluit

We kiezen **C: een project-pod zonder nesting**.

Per project draait sandboxd een groep van drie containers die één netwerkomgeving delen (`--network container:...`):

| Container | Rol | Rechten | Geheimen |
|---|---|---|---|
| `tb-p<id>-net` | Tailscale (of later Brev): maakt de interface `tailscale0` aan in de gedeelde netwerkomgeving | `NET_ADMIN`, `/dev/net/tun` | Eenmalige ephemeral auth key; state op eigen volume `tb-p<id>-ts-state` |
| `tb-p<id>-harness` | Agent-loop en bridge naar de app | Geen extra capabilities | LLM-keys, token voor de app |
| `tb-p<id>` | De agent / projectcomputer (`/workspace`) | `--cap-drop ALL`, `no-new-privileges` | Geen |

Er wordt **niet genest**. Er komt geen Docker-daemon in een container en geen `--privileged`.

## Gevolgen en afspraken

**Sleutels**
- De app maakt bij elke start van de pod via een OAuth-client van Tailscale een eenmalige, pre-authorized, ephemeral auth key met tag `tag:tb-p<id>`. Het geheim van de OAuth-client staat in Key Vault.
- sandboxd geeft de key alleen aan `-net`. De state en de LocalAPI-socket staan niet in de agent-container, dus `tailscale up/down` werkt daar niet.

**Netwerk**
- De **ACL's van Tailscale zijn de grens** voor verkeer in het tailnet: standaard is alles dicht en elk project mag alleen bij de machines en poorten die eraan gekoppeld zijn. Niemand mag naar `tag:tb-p*`.
- In `-net` gelden `--shields-up`, `--accept-routes=false` en geen exit node. Zo kan de agent via het tailnet niet bij de VNet (`10.60.0.0/16`) of de app.
- De gedeelde localhost blijft schoon: in `-net` en `-harness` geen proxy-, metrics-, healthcheck- of webpoorten die de agent kan misbruiken.
- De iptables-regels uit `deploy/sandbox-net.sh` gaan per pod gelden.
- DNS: we testen `--dns 100.100.100.100` op de agent-container. Werkt dat niet, dan gebruiken we `--add-host` met vaste 100.x-adressen.

**Levenscyclus**
- sandboxd start en stopt de pod als één geheel, in een vaste volgorde: eerst `tb-p<id>`, dan `-net`, dan `-harness`.
- Idle-stop (`TB_IDLE_MINUTES`) geldt voor de hele pod. Omdat de node ephemeral is, verdwijnt hij vanzelf uit het tailnet.
- `-net` start alleen als de projectinstelling **"Netwerk"** aan staat.

**Draagbaarheid**
- De pod-definitie is zo opgezet dat hij ook op een GPU-node, een laptop of in AKS kan draaien.
- Moet een projectomgeving ooit toch genest draaien (bijvoorbeeld op een Jetson thuis), dan alleen met **Sysbox** en nooit met `--privileged`.

**Runtime**
- Dit is getest met runc. Als `TB_SANDBOX_RUNTIME=runsc` (gVisor) aangaat, moet de opzet opnieuw getest worden.

## Nog open

1. **Harness per project of centraal?** Gaat de agent-loop echt naar `tb-p<id>-harness`, of blijft hij voorlopig in de centrale app? In dat geval begint de pod met alleen `-net` en `tb-p<id>`, en schuift de harness later in.
2. **Tailscale SaaS of Headscale?** Een tailnet van ICT, of self-hosted Headscale in ons eigen Azure.
3. **Brev naast Tailscale?** De Brev-tests moeten nog gebeuren:
   - Kan een node automatisch worden aangemeld en weer weggehaald?
   - Kan één node in meerdere organisaties zitten?
   - Botsen de adresreeksen met `100.64.0.0/10`?

## Uitvoering

Uitvoering door **@code**:

1. Pod-definitie en `ensure`/`stop` in sandboxd voor de drie containers.
2. `NetworkProvider`-interface met een implementatie `TailscaleNetwork` (keys via OAuth-client).
3. ACL-template per project.
4. Projectinstelling "Netwerk" in de UI.
5. Tests:
   - de agent ziet geen keys of state;
   - `tailscale up` faalt vanuit de agent;
   - de localhost-poorten van `-net` en `-harness` zijn dicht;
   - project A kan project B niet bereiken;
   - de VNet en de app zijn onbereikbaar via het tailnet.
6. Proof of concept: een bot roept vanuit `tb-p<id>` Ollama op een GPU-node aan via `tailscale0`.
