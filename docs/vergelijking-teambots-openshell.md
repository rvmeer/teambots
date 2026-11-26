# TeamBots vs. OpenShell: uitgebreide vergelijking

*23-11-2026. Bronnen: `teambots` @ `1cc0081` (main) en de OpenShell-repo `ai-openshell/openshell` @ `c3f429b` (main, docs + `providers/`). Laatste stabiele OpenShell-release: v0.1.9. Er is niets met OpenShell uitgeprobeerd; alles over OpenShell komt uit de documentatie.*

## 1. In één zin

- **TeamBots** is een *teamchat-product*: mensen en bots in gedeelde chats, met een eigen agent-loop in de app en een eenvoudige Docker-sandbox ("projectcomputer") voor de tool-aanroepen.
- **OpenShell** is een *runtime/sandbox-platform*: het draait een bestaande agent (Claude Code, Codex, eigen code) ín een afgeschermde sandbox en bepaalt per verbinding, per bestand en per programma wat die agent mag.

Ze zijn dus geen alternatieven voor het hele product. OpenShell zou hooguit de onderste laag van TeamBots (sandboxd + projectcontainers) kunnen vervangen of aanvullen.

## 2. Architectuur naast elkaar

| | TeamBots | OpenShell |
|---|---|---|
| Waar draait de agent-loop | In de app-container (FastAPI, `app/agent.py`), buiten de sandbox | In de sandbox (het agentproces zelf, bv. `claude`) |
| Wat draait in de sandbox | Alleen tool-aanroepen: shellcommando's in een tmux-sessie per bot, bestanden lezen/schrijven | De hele agent plus alles wat hij start |
| Controlelaag | `sandboxd`: enige proces met de Docker-socket, zonder netwerk, smalle API via Unix-socket | Gateway (controlplane, gRPC, OIDC/RBAC) + per sandbox een *supervisor* aan de vertrouwde kant |
| Eenheid van isolatie | Eén container per project (`tb-p<id>`), gedeeld door alle bots van dat project | Eén sandbox per agent/workload, met eigen policy |
| Runtimes | Docker (optioneel andere runtime via `TB_SANDBOX_RUNTIME`, bv. gVisor; staat uit) | Docker, Podman, Kubernetes (Helm), MicroVM |
| Levensduur | Container stopt na 120 min zonder gebruik; volume blijft | Sandbox-levenscyclus via gateway; bij verlies van de supervisorverbinding wordt de agent bevroren (fail closed) |
| Taal / omvang | Python, ~2.300 regels app-code | Rust (+ SDK's voor Python, TS, Go, Rust), groot project |

## 3. Beveiliging per onderwerp

### 3.1 Netwerk
- **TeamBots:** vaste iptables-regels (`deploy/sandbox-net.sh`). Geblokkeerd: andere projectcontainers, Azure metadata (169.254.169.254), WireServer (behalve DNS), app-netwerk, VNet en de VM zelf. **De rest van internet staat open**, voor elk proces.
- **OpenShell:** *deny by default*. De workload heeft geen netwerk; elke TCP-verbinding en DNS-query wordt via seccomp onderschept en naar de supervisor gestuurd, die tegen de policy toetst. Regels zijn per bestemming **en per programma** (`binaries: [/usr/bin/curl]`) en kunnen op HTTP-niveau beperken (bv. alleen lezen). Netwerkregels kunnen tijdens het draaien wijzigen.
- **Verschil:** dit is het grootste gat aan onze kant. Bij ons kan een bot (of een prompt-injectie) data naar elke willekeurige host sturen; bij OpenShell alleen naar wat expliciet mag.

### 3.2 Bestandssysteem en processen
- **TeamBots:** container met `--cap-drop ALL`, `no-new-privileges`, user `bot` (uid 1000), 2 GB / 2 CPU / 512 pids. Binnen `/workspace` mag alles; bots van één project zien elkaars bestanden (bewust: gedeelde projectcomputer).
- **OpenShell:** zelfde soort container-hardening, plus Landlock (welke paden lezen/schrijven) en seccomp. Vastgelegd in `filesystem_policy` en `process` in de policy.
- **Verschil:** OpenShell is fijnmaziger; voor ons gebruik (gedeelde werkmap per project) levert dit minder extra op dan het netwerkdeel.

### 3.3 Credentials
- **TeamBots:** de sandbox krijgt nooit langlevende credentials. Model-aanroepen (managed identity naar AI Foundry) en DevOps-REST (gedelegeerd token van de aanspreker) gebeuren in de app. Voor git krijgt alleen één kortlevende git-worker-container het token, alleen naar `https://dev.azure.com/`, en hij negeert configs en hooks die bots kunnen schrijven.
- **OpenShell:** de agent krijgt een *placeholder* in een env-variabele; de supervisor vervangt die pas door de echte waarde bij een verzoek naar een toegestaan endpoint, vanuit een toegestaan programma. Ondersteunt token-refresh (`oauth2_refresh_token`, `oauth2_client_credentials` met Entra-tenant, Google SA, extern).
- **Verschil:** allebei houden de echte geheimen uit handen van de agent. Bij ons komt dat doordat de agent buiten de sandbox draait; bij OpenShell door injectie in de proxy. Dat laatste is wat je nodig hebt zodra de agent (Claude Code) *wél* in de sandbox draait.

### 3.4 Identiteit: wie is "de aanspreker"
- **TeamBots:** acties naar DevOps gebeuren **als de persoon die de bot aanspreekt** (gedelegeerd token per gebruiker). Commits krijgen de naam van die persoon. Meerdere mensen delen één project/bot.
- **OpenShell:** een *provider* is een credential die aan een sandbox gekoppeld wordt. Er is geen begrip van "wisselende aanspreker per chatbericht".
- **Verschil:** dit model past niet 1-op-1. Bij OpenShell zou je per persoon een sandbox/provider moeten hebben, of DevOps-acties juist buiten OpenShell laten (via de app, zoals nu).

### 3.5 Goedkeuring door mensen
- **TeamBots:** **per actie**. `needs_approval` in de app beoordeelt elke tool-aanroep. DevOps-schrijfacties (push, PR, work item) vragen altijd goedkeuring van de aanspreker; "Altijd toestaan" geldt per persoon, per chat, per tool. De bot kan dit niet omzeilen, want het draait buiten zijn bereik.
- **OpenShell:** **per toegang**. Wat binnen de policy valt, gebeurt zonder vraag. Als de agent een nieuwe bestemming nodig heeft, dient hij via de *policy advisor* een voorstel in; dat wacht op een mens (of wordt automatisch goedgekeurd als de *prover* niets riskants vindt). De prover (SMT-solver) controleert o.a. nieuwe bestemmingen voor credentials, nieuwe HTTP-methodes en metadata-adressen. Daarnaast is er een losse boundary-check (`openshell-prover`) voor CI.
- **Verschil:** onze goedkeuring is fijnmaziger per handeling ("mag deze push?"), die van OpenShell gaat over het speelveld ("mag deze sandbox naar die host?"). Ze vullen elkaar aan; geen van beide vervangt de ander. Een push naar DevOps blijft bij een OpenShell-opzet het beste via de app lopen.

### 3.6 Observability en audit
- **TeamBots:** chatgeschiedenis, tool-aanroepen en goedkeuringen in SQLite; geen aparte security-logging van netwerkverkeer.
- **OpenShell:** logs via de gateway (o.a. geweigerde verzoeken en policy-voorstellen) en een OpenTelemetry-trace-relay vanuit de sandbox.

## 4. Agent-ervaring

| | TeamBots | OpenShell |
|---|---|---|
| Agent | Eigen loop: systeemprompt + ingekorte geschiedenis, generieke tools, max. 40 stappen | Elke agent die je in een image stopt; profielen voor Claude Code, Codex, Copilot, Cursor e.a. |
| Codeerkracht | Beperkt: geen subagents, geen slimme edit-tools, geschiedenis wordt afgekapt | Volledig Claude Code-harnas (context-compactie, subagents, skills, hooks) |
| Multi-user chat | Kern van het product | Niet aanwezig; dat moet de laag erboven doen |
| Modeltoegang | AI Foundry via managed identity, OpenAI- en Claude-deployments, prompt caching | Agent roept de provider zelf aan; profielen voor Anthropic, OpenAI, Bedrock, Vertex, NVIDIA e.a. **Geen kant-en-klaar Azure AI Foundry-profiel**; zelf maken (API-key of Entra client credentials). Managed identity van de VM werkt niet zomaar in de sandbox (metadata-endpoint is juist dicht). |

## 5. Volwassenheid en beheer

- **OpenShell:** open source (Apache 2.0), wekelijkse stabiele releases, v0.1.x. Interfaces deels "Experimental"; N-1 ondersteuning. Extra componenten: gateway, supervisors, CLI, profielen en policies om te beheren. Linux amd64/arm64 wordt ondersteund, dus onze VM kan het draaien.
- **TeamBots:** klein, eigen code, volledig begrepen, maar alle beveiliging is zelfgebouwd en niet extern gereviewd.

## 6. Conclusie

1. **Voor de huidige chatbots** levert OpenShell vooral één ding op: *deny-by-default netwerk* per project. Dat is waardevol (exfiltratie via een prompt-injectie wordt veel lastiger), maar een volledige overstap is daarvoor zwaar. Een kleinere eigen stap (uitgaande proxy met allowlist per project) is een alternatief.
2. **Voor een coding bot met Claude Code** past OpenShell juist goed: de agent draait in de sandbox, de modelcredential komt nooit in de sandbox terecht, en netwerk is per programma te beperken. Dit is het deel dat we anders zelf zouden moeten bouwen.
3. **Wat bij TeamBots moet blijven:** de chat, de aanspreker-identiteit, en goedkeuring per actie voor DevOps-schrijfacties. Push en PR's dus via de app laten lopen, niet via een credential in OpenShell.
4. **Open punten:** Azure AI Foundry als provider zonder managed identity in de sandbox; hoe een coding bot zijn resultaat aan de chat teruggeeft; of de project-werkmap gedeeld kan worden tussen de huidige projectcomputer en een OpenShell-sandbox.

## 7. Voorstel: proef

- **Scope:** één project, één nieuwe bot-soort "coding bot".
- **Opzet:** OpenShell-gateway met Docker-driver op de VM. TeamBots maakt per opdracht een sandbox met Claude Code (`claude -p ...`), een eigen Foundry-provider-profiel en een policy die alleen de Foundry-endpoint, `dev.azure.com` (alleen clone/fetch; nog uitzoeken hoe dat met git-over-HTTP in de policy past) en eventueel PyPI/npm toestaat. Push/PR blijft via de bestaande `scm_*`-tools met goedkeuring.
- **Meten:** werkt Claude Code via Foundry in de sandbox, hoeveel beheer kost de policy, wat gebeurt er bij geblokkeerde verzoeken (advisor-voorstellen in de chat tonen?), prestaties en kosten.
- **Omvang:** grofweg 1 tot 2 weken voor een werkend prototype (schatting).
