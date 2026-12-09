# Plan: het standaardimage als devcontainer, één TeamBots-laag voor alle computers

Status: besluiten Ralf (01-12-2026) verwerkt, nog niet gebouwd. Bouwt voort op besluit 034 (projectcomputer uit de devcontainer.json van een repo) en 033 (Copilot CLI voor persoonlijke bots).

## Besluiten (Ralf, 01-12-2026)
1. **Basisimage van de standaard:** het beste; zie de keuze onder stap 3 (`mcr.microsoft.com/devcontainers/python:1-3.12-bookworm`).
2. **Claude Code:** het kanaal `stable` van npm, niet `latest`. `stable` loopt een paar releases achter (01-12: `stable` 2.1.330, `latest` 2.1.333).
3. **Node voor bots in het standaardimage:** mag als devcontainer-feature.
4. **Limieten van de persoonlijke computer** volgen die van de projectcomputer. TeamBots schat in hoeveel geheugen een project nodig heeft en toont dat als advies in *Beheer*.

## Doel
Eén model voor elke computer waarin bots werken:

| Laag | Wat | Eigenaar | Waar beschreven |
|---|---|---|---|
| 1. Toolchain | basisimage, .NET/Java/Node-versie, ... | het project | `devcontainer.json` van de repo; zonder repo `sandbox/devcontainer.json` (het standaardimage) |
| 2. Agent-tools | gebruiker `bot`, Claude Code, Copilot CLI, OpenCode, tmux, git, python3, browser, draw.io-viewer, tb-worktree, sshd | TeamBots | `sandbox/layer.sh` + `sandbox/versions.env` (de enige plek) |
| 3. Hoe het draait | geheugen/cpu, `--cap-drop ALL`, no-new-privileges, netwerk, volumes, SSH, login-volume | sandboxd | `app/sandbox/docker.py` (nooit in een image of devcontainer.json) |

Per project is er één image (laag 1 + 2). De projectcomputer en de persoonlijke computers van dat project draaien er allebei op, met hetzelfde geheugen; ze verschillen alleen in volumes en SSH. Welke engine een bot gebruikt (Claude Code, OpenCode of Copilot CLI) is een instelling van de bot, geen ander image.

## Hoe het nu zit (en wat daar mis aan is)
1. **Twee definities van laag 2.** `sandbox/Dockerfile` (standaardimage op `python:3.12-slim`) en de stap `tools` van `app/devcontainer_layer.sh` (bovenop een devcontainer-image). Er staat "Keep the tools step in line with sandbox/Dockerfile" bij. Ze lopen nu al uit elkaar: **de laag installeert geen Copilot CLI en geen OpenCode**. Een project met een eigen devcontainer kan dus geen Copilot- of OpenCode-bots draaien.
2. **De laag staat buiten `sandbox/`.** `scripts/deploy.sh` tagt het sandbox-image met `git log -- sandbox`. Een wijziging in `app/devcontainer_layer.sh` geeft daardoor geen nieuw standaardimage (maar via `layer_hash()` wel nieuwe devcontainer-images).
3. **Versies op verschillende plekken.** Playwright en draw.io staan in `sandbox/Dockerfile` en worden door `_layer_versions()` met regexen daaruit gelezen. Copilot (`1.0.117`) en OpenCode (`1.19.6`) staan alleen in de Dockerfile. Claude Code heeft nergens een vaste versie: elke build neemt `latest`, en welke versie een computer heeft hangt af van wanneer hij gebouwd is.
4. **De persoonlijke computer draait altijd op het standaardimage, met vast 2 GB / 2 cpu.** `_personal_args()` gebruikt `_image()`, ook als het project een devcontainer-image heeft. Hij deelt `/workspace` met de projectcomputer, maar mist dan de toolchain van het project. Een Copilot-bot kan zo een .NET-project niet bouwen. De docstring van `app/copilot.py` zegt "same image and workspace", maar dat klopt dan niet.
5. **Alleen Copilot-bots gebruiken de persoonlijke computer** (`coding.py`, `_sh`). Persoonlijke bots met Claude Code of OpenCode werken in de projectcomputer. Dat blijft zo.
6. **Geheugen kiezen is gokken.** Een admin kiest 2/4/8 GB in *Beheer* (`MEMORY_CHOICES`), zonder te zien wat een project gebruikt. Alleen het aantal coding-runs tegelijk heeft een advies (`coding_advice`, voor eigenaren).

## Stappen
Elke stap is een eigen PR en kan los uitgerold worden. Stap 1 lost het concrete gat (Copilot/OpenCode bij devcontainer-projecten) al op.

### Stap 1: de laag compleet en de enige bron
- `app/devcontainer_layer.sh` → **`sandbox/layer.sh`** (via `git mv`). Dan valt hij onder `SANDBOX_TAG` en staat hij naast de scripts die hij installeert. Pad aanpassen in `app/devcontainer.py` (`LAYER`).
- **`sandbox/versions.env`** (nieuw), shell-syntax, ook door Python te lezen:
  ```sh
  OPENCODE_VERSION=1.19.6
  COPILOT_VERSION=1.0.117
  PLAYWRIGHT_VERSION=1.65.2
  DRAWIO_VERSION=v32.7.7
  DRAWIO_VIEWER_SHA256=96a2186c…
  NODE_MAJOR=22
  ```
  `_layer_versions()` leest dit bestand in plaats van regexen op de Dockerfile.
- **Claude Code `stable`, vastgezet per deploy.** Als `layer.sh` zelf `@stable` installeert, krijgt elke build een andere versie, en het standaardimage en de devcontainer-images lopen uit elkaar. Daarom:
  - `scripts/deploy.sh` vraagt eenmaal `npm view @anthropic-ai/claude-code dist-tags.stable` op (zonder npm: `https://registry.npmjs.org/-/package/@anthropic-ai/claude-code/dist-tags`) en geeft de versie door als build-arg `CLAUDE_CODE_VERSION` aan het standaardimage, en als `TB_CLAUDE_CODE_VERSION` in `app.env` aan de app;
  - `SANDBOX_TAG` wordt `<laatste commit van sandbox/>-cc<versie>`. Een nieuwe `stable` geeft bij de volgende deploy dus een nieuw standaardimage, ook zonder commit;
  - `app/devcontainer.py` geeft dezelfde versie mee aan de laag, en `layer_hash()` neemt hem mee. De devcontainer-projecten worden dan bij dezelfde deploy opnieuw gebouwd (bij hun eerstvolgende controle);
  - selfhost: `TB_CLAUDE_CODE_VERSION` in `.env`; leeg = `stable` op het moment van bouwen.
- De stap `tools` van `layer.sh` krijgt erbij, allemaal op de eigen Node in `/opt/tb-node` en met wrappers in `/usr/local/bin`, zoals `claude` nu:
  - `copilot` (`@github/copilot@$COPILOT_VERSION`);
  - `opencode` (`opencode-ai@$OPENCODE_VERSION`) plus de plugin in `/opt/tb-opencode` (`@opencode-ai/plugin@$OPENCODE_VERSION`, `--save-exact`);
  - `claude` op `$CLAUDE_CODE_VERSION`;
  - de map `/home/bot/.copilot` met eigenaar `bot` (nodig voor het login-volume, besluit 033; staat nu alleen in de Dockerfile).
- De stap `tools` controleert aan het eind `claude --version && opencode --version && copilot --version`.
- **Tests** (`tests/test_devcontainer.py`):
  - `_layer_versions()` leest `versions.env` en faalt duidelijk als er een sleutel ontbreekt;
  - een andere `TB_CLAUDE_CODE_VERSION` of een gewijzigd `versions.env` verandert `layer_hash()`.

### Stap 2: `sandbox/Dockerfile` wordt "basisimage + features + laag", gegenereerd
- `dockerfile(container_env)` in `app/devcontainer.py` wordt de enige template, voor projecten én voor de standaard.
- **`python -m app.devcontainer render-default`** maakt uit `sandbox/devcontainer.json`:
  - `sandbox/Dockerfile`: `FROM <image>`, `layer.sh user`, de features, `layer.sh tools`;
  - `sandbox/features/NN/`: de features, opgehaald met dezelfde code als voor projecten (`fetch_feature`, allowlist, digest-controle) en gecommit (vendoring);
  - `sandbox/devcontainer-lock.json`: per feature de digest, in het formaat van de devcontainer-spec. Een tag zoals `:1` verandert zo niet stilletjes, en `SANDBOX_TAG` blijft reproduceerbaar. Bijwerken = `render-default --upgrade` en committen.
- Met `--check` (in CI/pytest) faalt het als de Dockerfile, features of lock niet bij `devcontainer.json` passen.
- **Waarom gecommit:**
  - `scripts/deploy.sh` (`az acr build $SRC/sandbox`) en `deploy/selfhost/docker-compose.yml` (`build: context: ../../sandbox`) blijven ongewijzigd;
  - bouwen heeft geen Python nodig en geen verbinding met ghcr.io (alleen de `install.sh` van de feature haalt Node op, zoals bij projecten).
- **Test:** golden test `render-default --check` (offline: vergelijkt met de lock, haalt niets op).

### Stap 3: `sandbox/devcontainer.json` als bron van het standaardimage
- Nieuw bestand:
  ```jsonc
  // Het standaardimage van een projectcomputer: zoals een project zonder eigen devcontainer.
  // Alleen `image` en `features`; de TeamBots-laag (layer.sh) komt erbovenop. Na een wijziging:
  // python -m app.devcontainer render-default (zie docs/plans/sandbox-als-devcontainer.md).
  {
    "image": "mcr.microsoft.com/devcontainers/python:1-3.12-bookworm",
    "features": { "ghcr.io/devcontainers/features/node:1": { "version": "22" } }
  }
  ```
- **Keuze van het image** (besluit 1, "het beste"): `devcontainers/python:1-3.12-bookworm`.
  - Het is hetzelfde als `.devcontainer/` van deze repo.
  - Bots houden Python 3.12, zoals nu met `python:3.12-slim`; `devcontainers/base:bookworm` geeft alleen de 3.11 van Debian.
  - Het komt van MCR: geen Docker Hub-rate-limit, dus de truc met `BASE_ARG` / `<acr>/base/python:3.12-slim` in `deploy.sh` is voor de sandbox niet meer nodig (voor het app-image blijft hij).
  - Het brengt al git, pip en pipx mee.
  - Nadeel: groter dan slim, maar de browser (Chromium met afhankelijkheden) blijft het grootste deel van het image.
- **Node als feature** (besluit 3): Node 22 staat bij bots op PATH, zoals nu met `nodejs`/`npm` van Debian (nu 18 of 20, afhankelijk van de Debian-versie van `python:3.12-slim`). De CLI's blijven op `/opt/tb-node`, zodat een project zijn Node vrij kan kiezen.
- `uid 1000`: de devcontainers-images hebben `vscode` op uid 1000; `layer.sh user` hernoemt die al naar `bot` (besluit 034, punt 5).
- `scripts/deploy.sh`: `BASE_ARG` niet meer meegeven aan de sandbox-build.

### Stap 4: de persoonlijke computer op het image en de limieten van het project
- `app/sandbox/docker.py`:
  - `_personal_args(project_id, user_id, image)` krijgt het image mee in plaats van `_image()` te gebruiken;
  - het geheugen en de cpu's worden die van de projectcomputer (`_memory_gb`, `cpus_for_memory`), niet meer vast 2 GB / 2 cpu. `--pids-limit` gaat van 512 naar 1024, zoals de projectcomputer;
  - `set_memory()` past ook draaiende persoonlijke computers van het project aan (`docker update`, label `tb-personal-of=tb-p<id>`);
  - `_ensure_personal()` bepaalt het gewenste image zoals de projectcomputer dat doet: `_wanted(project_id, <image van tb-p<id>>)`. Is dat een devcontainer-image, dan eerst `_pull()`; lukt dat niet, dan het standaardimage (zelfde terugval als `ensure`);
  - een gestopte persoonlijke computer op een ander image wordt opnieuw gemaakt (dat bestaat al, maar vergelijkt nu met `_image()`). De volumes `tb-p<id>` en `tb-u<person>-copilot` blijven;
  - een **draaiende** persoonlijke computer op een verouderd image: meenemen in de bestaande idle-lus (`is_stale` / herstart als geen bot werkt), net als de projectcomputer.
- **Let op het VM-budget:** een persoonlijke computer kan nu evenveel geheugen krijgen als de projectcomputer. Het overzicht in *Beheer* telt ze daarom mee (stap 5).
- **Tests** (`tests/test_sandboxd.py`):
  - een project met devcontainer-image → de persoonlijke computer start op dat image;
  - bij een mislukte pull → het standaardimage;
  - de persoonlijke computer krijgt het geheugen van het project, en `set_memory` past hem aan;
  - na een image-wissel wordt een gestopte persoonlijke computer opnieuw gemaakt.

### Stap 5: geheugenadvies per project in *Beheer*
Doel: een admin ziet per project hoeveel geheugen het nodig heeft, op basis van wat het werkelijk gebruikt, en kan dat met één keuze overnemen. Alleen getallen, geen projectinhoud (admins zien geen inhoud van projecten, besluit 034, punt 10).

**Meten** (sandboxd, cgroup v2, al beschikbaar in de containers):
- `memory.peak`: het hoogste geheugengebruik sinds de start van de container;
- `memory.events`: `oom_kill` (hoe vaak de kernel een proces doodde wegens geheugentekort).

Uitlezen:
- de idle-lus (`app/main.py`, `_idle_loop`, elke 10 minuten) vraagt die op voor elke draaiende projectcomputer en persoonlijke computer: nieuw endpoint `POST /stats` in `app/sandboxd.py`, met `docker exec <naam> cat /sys/fs/cgroup/memory.peak /sys/fs/cgroup/memory.events`;
- geen nieuwe rechten: sandboxd doet al `docker exec`.

**Bewaren** (`db.Project`, migratie zoals `memory_gb` in `db.py`), een rollend venster van 14 dagen:
- `memory_peak_mb`: de hoogste piek in het venster, projectcomputer en persoonlijke computers apart (`memory_peak_personal_mb`);
- `oom_kills`: het aantal in het venster (verschil met de vorige meting; bij een herstart begint de teller van de container opnieuw);
- `memory_measured_since`: het begin van het venster.

Het venster: per dag één regel in een nieuwe tabel `ProjectMemoryDay(project_id, day, peak_mb, peak_personal_mb, oom_kills)`. Het advies kijkt naar de laatste 14 regels; oudere regels worden opgeruimd.

**Advies** (`app/sandbox/base.py`, `memory_advice(...)` naast `cpus_for_memory`): de kleinste keuze uit `MEMORY_CHOICES` (2/4/8 GB) die voldoet aan:
1. **gemeten:** piek × 1,25 (marge) past erin; was er een `oom_kill` in het venster, dan minstens één stap boven de huidige keuze;
2. **coding-runs:** het geheugen dat nodig is voor `coding_limit(project)` runs tegelijk, de omgekeerde formule van `coding_advice` (`BASE_GB + runs × GB_PER_RUN`). Zet een eigenaar 3 runs tegelijk, dan adviseert TeamBots niet 2 GB;
3. **toolchain (zolang er nog weinig metingen zijn):** een minimum op basis van de devcontainer:
   - features of een basisimage met `dotnet`, `java`, `rust` of `cpp` → 4 GB;
   - anders → 2 GB.

   Dit minimum geldt alleen zolang er minder dan 3 dagen aan metingen is; daarna tellen de metingen.
4. **scherm:** staat het scherm (Xvfb + Chromium) vaak aan, dan zit dat al in de gemeten piek; geen aparte regel.

Uitkomst: `{advised_gb, reason, peak_mb, peak_personal_mb, oom_kills, days}`. `reason` is een korte zin, bijvoorbeeld:
- "piek 3,1 GB in 14 dagen";
- "2× geheugentekort";
- "3 coding-runs tegelijk ingesteld";
- "nog geen metingen; .NET-devcontainer".

**Tonen** (`app/api/admin.py`, `GET /api/admin/projects` + `app/static/app.js`, de rij met het keuzemenu "Geheugen van de projectcomputer"):
- naast het keuzemenu: *"Advies: 4 GB — piek 3,1 GB in 14 dagen"*. Bij een `oom_kill`: een waarschuwing in de stijl van `warnnote`, zoals bij de coding-runs;
- wijkt het advies af van de keuze, dan een knop **"Advies overnemen"**. Die doet dezelfde `PATCH` als het keuzemenu en past dus ook draaiende computers aan;
- bovenaan *Beheer*: het totaal van de gekozen geheugens (projectcomputers + de persoonlijke computers die nu draaien) tegenover 16 GB, zodat een admin ziet of alles samen nog past. Het advies zelf houdt geen rekening met het totaal: het zegt wat het project nodig heeft, de admin beslist;
- 8 GB is het maximum. Is de piek ook daarboven te hoog, dan zegt het advies dat: *"meer dan 8 GB nodig; overleg over een grotere VM of minder runs tegelijk"*.

**Tests:**
- `memory_advice` voor geen metingen (met en zonder zware toolchain), een piek die net wel en net niet past, een `oom_kill`, het minimum vanuit de coding-runs, en "boven 8 GB";
- het endpoint `/stats` met een nep-`docker exec`;
- het admin-endpoint geeft het advies mee.

### Stap 6: documentatie
- Besluit 034 bijwerken, of een kort nieuw besluit 036 dat naar dit plan verwijst:
  - de laag heet `sandbox/layer.sh` en bevat Copilot/OpenCode;
  - Claude Code `stable`, vastgezet per deploy;
  - de persoonlijke computer volgt het image en het geheugen van het project.
- `docs/specs/projectcomputer.md` en `docs/operations/self-host.md`:
  - het standaardimage komt uit `sandbox/devcontainer.json`, met het commando om te hergenereren;
  - `TB_CLAUDE_CODE_VERSION`.
- Beheerdocumentatie: het geheugenadvies en wat de getallen betekenen.
- `.devcontainer/devcontainer.json` (de devcontainer voor de repo teambots zelf): het commentaar verwijzen naar dit model.

## Ontwerpkeuzes in dit plan
- **A. De gegenereerde `sandbox/Dockerfile`, features en lock blijven gecommit.** Dan hoeven deploy en selfhost niets te renderen. Alternatief: renderen in `deploy.sh` en in een selfhost-script (één bron minder, maar twee bouwpaden die Python en ghcr.io nodig hebben).
- **B. Features in het standaardimage alleen via de lock** (digest per feature, gevendored). Wat bots altijd nodig hebben, hoort in de laag; Node is een uitzondering (besluit 3), omdat het een toolchain is die een project anders zelf kiest.
- **C. Geen aparte image per engine of per soort computer.** Dat zou betekenen: meer images, meer ACR-tijd, meer schijf, en uit elkaar lopende versies.
- **D. Laag 3 blijft volledig bij sandboxd.** `runArgs`, `mounts`, `capAdd`, `containerEnv`, `postCreateCommand`: genegeerd, zoals in besluit 034.
- **E. Het geheugenadvies is een advies, geen automatische aanpassing.** Het VM-budget is gedeeld; een admin beslist.

## Risico's en uitrol
- **Elke wijziging van de laag bouwt alle devcontainer-projecten opnieuw** (via `layer_hash()`). Met Claude Code `stable` per deploy gebeurt dat ook bij elke deploy na een nieuwe `stable` (dat gebeurt regelmatig). Dat kost ACR-tijd per devcontainer-project; acceptabel zolang dat er weinig zijn.
- **Nieuw standaardimage:** gestopte computers krijgen het bij de volgende start, draaiende computers bij de herstart als ze idle zijn. `/workspace` en de login-volumes blijven.
- **Python-versie:** blijft 3.12. Node voor bots gaat van de Debian-versie naar 22.
- **Image-grootte:** Copilot en OpenCode erbij maakt devcontainer-images groter, en het devcontainers-basisimage is groter dan slim. Dat valt weg tegen de browser. Meten bij de eerste build.
- **Geheugen persoonlijke computers:** met dezelfde limiet als het project kan het totaal op de VM boven 16 GB uitkomen als veel mensen tegelijk een Copilot-bot gebruiken. Docker reserveert niets vooraf (het is een maximum), dus het risico is druk op de VM, niet een computer die niet start. Het totaal in *Beheer* (stap 5) maakt dit zichtbaar.
- **Volgorde van uitrol:**
  - stap 1 → 2 → 3 kan in één release; stap 4 en 5 kunnen los;
  - stap 5 heeft na de uitrol een paar dagen metingen nodig voordat het advies meer is dan het minimum op basis van de toolchain;
  - na elke stap: `python -m pytest -q -p no:warnings` en een deploy op test met één project op het standaardimage en één met een devcontainer, met daarin een Claude-, OpenCode- en Copilot-bot.

## Buiten dit plan
- Claude Code en Copilot CLI in `.devcontainer/` van deze repo voor ontwikkelaars zelf (lokaal, eigen login, named volumes voor `~/.claude` en `~/.copilot`). Kan los en raakt de projectcomputers niet.
- De laag publiceren als devcontainer-feature, zodat iedereen lokaal de bot-omgeving kan nabouwen.
- Oude images opruimen in de ACR (staat al open in besluit 034).
- Projecteigenaren zelf het geheugen laten kiezen (nu alleen admins).
