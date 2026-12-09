# Coding-bots

Een coding-bot is een bot van de soort *coding*: in plaats van de tool-loop van TeamBots draait elke beurt een coding-agent, nu Claude Code, op de projectcomputer. Hij werkt zelfstandig in `/workspace` (repo's, builds, tests) en bereikt het model, de goedkeuringen en de TeamBots-tools alleen via de bridge van de app. Voor teams die bots code laten schrijven, testen en pushen. Gedrag dat voor alle bots geldt (aanspreken, namens wie, ketens, goedkeuringsniveaus) staat in [bots.md](bots.md).

## Waarom

- **Claude Code in plaats van een eigen coding-loop.** @ralf wilde een soort bot "coding" met Claude Code, later andere engines (chat *claude code (coding bots)* [167]). Claude Code kan met omgevingsvariabelen met AI Foundry praten.
- **Achter een bridge, zonder key in de container** ([besluit 007](../decisions/007-coding-bot-via-bridge.md), [181]): een Foundry-key in de projectcomputer is voor elk lid leesbaar en geeft toegang tot heel `tandi-openai`, en de container kan de managed identity niet bereiken. Daarom zet de app een proxy neer die het token van de app-identiteit toevoegt, en krijgt de container alleen een token dat voor één beurt geldt. Bijkomend voordeel: gebruik per bot en project is meetbaar.
- **Goedkeuringen via dezelfde kaart.** Claude Code heeft eigen permissies; met `--permission-prompt-tool` vraagt het de bridge, die dezelfde kaart en regels gebruikt als bij chat-bots ([181]).
- **Chat- en coding-bots apart** ([besluit 006](../decisions/006-chat-en-coding-bots-apart.md)): @koen wilde niet hoeven kiezen, maar @ralf hield de soorten gescheiden omdat er meer engines komen (Claude Code, opencode, Copilot CLI) en de keuze voor een engine zichtbaar moet blijven (chat *azure to github?* [361], [2976]).
- **Parallel per chat, met een worktree per chat** ([besluit 008](../decisions/008-parallel-per-chat-en-worktrees.md), chat *concurrency* [424]): met één lock per bot deed een bot maar één ding tegelijk; zonder lock zouden runs in dezelfde clone werken, één terminal delen en de container (2 GB) overbelasten. Daarom een lock per bot per chat, een eigen git worktree per chat, een terminal per chat en een plafond per project. @ralf: het plafond instelbaar per project met een advies op basis van geheugen, en alleen de eigenaar wijzigt het ([458], [508]).
- **Beschrijvende branchnamen** ([besluit 014](../decisions/014-beschrijvende-branchnamen.md)): `bot/code/chat-38` zei niemand iets in DevOps (@koen, chat *branch names* [2642]).
- **Pushes naar feature-branches zonder kaart, per persoon.** "Commando's automatisch goedkeuren" gold niet voor pushes, omdat die op naam van de aanspreker lopen. Na vragen van @ralf ([740]) kwam een keuze per persoon per bot; `main` en `master` blijven altijd vragen ([746], [747], commit `6c74be8`).
- **Live voortgang.** Je zag alleen "code is bezig"; Claude Code geeft veel meer (tussenteksten, denken, takenlijst). Die worden nu de voortgang in de runbalk (chat *code bot streaming* [394], [413]).
- **Lange time-out voor MCP-aanroepen.** Pushes en PR's mislukten omdat Claude Code een aanroep die op een kaart wachtte na korte tijd afbrak ([722], [734]; chat *branch names* [3102], [3146]). Alleen de kaart telt als goedkeuring, niet een "ja push" in de chat.

## Wat het doet

### Aanmaken

- In het bot-scherm kies je bij **Soort** *Coding-bot (Claude Code)*; de soort ligt daarna vast. Alleen Claude-deployments (formaat Anthropic) zijn te kiezen; de API weigert andere (`Een coding-bot (Claude Code) heeft een Claude-model nodig`). `Bot.engine` wordt `claude-code`.
- Verder dezelfde instellingen als een chat-bot: naam/`@handle`, instructies, "Commando's automatisch goedkeuren", "Repo's gebruiken" en per persoon "Mijn pushes naar feature-branches automatisch toestaan" ([bots.md](bots.md)).

**Eigen Claude-abonnement:** kies Persoonlijke bot en bijvoorbeeld `claude:opus` of `claude:sonnet` ([besluit 038](../decisions/038-claude-op-eigen-abonnement-voor-persoonlijke-bots.md)). Bij **Instellingen → Claude → Eigen Claude setup-token** plak je een token uit `claude setup-token` op je eigen computer, of gebruik je de bestaande browserlogin. Het token wordt via stdin en atomair opgeslagen in je persoonlijke Claude-volume (0600), nooit in de gedeelde projectgeheimen of in API-antwoorden. De CLI controleert de geldigheid bij de eerste beurt. Je kunt het vervangen of met Uitloggen verwijderen voor al je projecten. Azure-projectbots en persoonlijke Copilot-bots houden hun eigen authenticatie. Een abonnementslimiet krijgt een gerichte melding met de resetinformatie als die beschikbaar is; OAuth-tokens worden uit stappen, traces en antwoorden gefilterd.

### Een beurt

1. **Wachten op een plek.** De beurt staat eerst `queued` achter de lock van deze bot in deze chat. Daarna wacht hij op een vrije coding-plek in het project. Zolang alle plekken bezet zijn toont de runbalk "wacht op vrije plek (n/m bezig)" (`waiting_for = "slot"`). Wie het langst wacht, gaat eerst. Het plafond wordt elke 0,5 s opnieuw gelezen, dus een verhoging laat wachtende beurten direct starten.
2. **Voorbereiden.** De app maakt een bridge-token voor deze beurt en een map `/tmp/tb-cc/<turn>` (rechten 700) met:
   - `system.txt`: werkregels voor coding-bots (taal, korte eindantwoorden, worktree per chat met beschrijvende branch, vragen aan mensen met `@handle`, DevOps alleen via de `scm_*`-tools, geheimen laden zonder te printen, andere chats via `list_chats`/`read_chat`/`post_chat`, eigen werk checken met browser en `drawio_render`, een takenlijst bijhouden), het team met rollen, eventueel wie de taak gaf, de instructies van de bot, `AGENTS.md` van het project (voluit), gekoppelde werkitems en de datum en tijd;
   - `prompt.txt`: de chatberichten sinds de vorige beurt van deze bot in deze chat (tekst, hooguit 20), of bij een nieuwe sessie de laatste 20 berichten inclusief eigen eerdere antwoorden ("jij (eerder): ...");
   - `mcp.json`: de MCP-server `teambots` op de bridge met het token;
   - `run.sh`: de omgeving en het commando.
3. **Starten.** `claude -p "<prompt>" --append-system-prompt "<system>" --output-format stream-json --verbose --model <deployment> --mcp-config mcp.json`, plus:
   - `--resume <sessie>` als deze bot in deze chat een eerdere sessie heeft die Claude Code nog kent;
   - `--dangerously-skip-permissions` als de bot "automatisch goedkeuren" aan heeft, als `TB_APPROVALS` uit staat, of als de beurt via spraak startte; anders `--permission-prompt-tool mcp__teambots__approve`.

   Claude Code draait in een eigen proces-sessie op de achtergrond en schrijft naar `out.jsonl` en `err.log`; de app onthoudt het pid.
4. **Volgen.** Elke seconde leest de app het nieuwe deel van `out.jsonl`:
   - een tool-aanroep wordt een stap in de chat ("Bash: pytest ..."), met de uitvoer (max 4000 tekens, geheimen gemaskeerd) zodra het resultaat komt; een afbeelding die een tool teruggaf staat onder de uitvoer in de stapdetails;
   - een tussentekst wordt de notitie in de runbalk (max 500 tekens) en een eigen stap zodra er nog een tool-aanroep volgt;
   - denken, tool-heartbeats en de takenlijst (`TaskCreate`/`TaskUpdate`, of `TodoWrite` in oudere versies) worden de voortgang: activiteit, sinds wanneer, aantal stappen, notitie en takenlijst;
   - elke aanroep komt ook in de trace van de beurt ([besluit 029](../decisions/029-herleidbaarheid.md)).

   De positie in de uitvoer (`Turn.cc_offset`) wordt bewaard, zodat een nieuwe app verder kan lezen.
5. **Afronden.** Het `result`-event is het eindantwoord en komt als bericht van de bot in de chat. Het sessie-id wordt per bot en chat bewaard (`CodingSession`). Noemt het antwoord een persoon met `@`, dan is dat een open vraag; noemt het een andere bot, dan start die ([bots.md](bots.md)). Daarna trekt de app het token in, beeindigt hij alle processen in de sessie van claude (ook achtergrondtaken in een eigen procesgroep, commit `a6f5eb2`) en wist hij `/tmp/tb-cc/<turn>`.

### De bridge

De bridge is een tweede HTTP-server in het app-proces (poort 8091), alleen bereikbaar vanaf het projectnetwerk (`172.30.0.1:8091`; zie [projectcomputer.md](projectcomputer.md)).

- **`POST /anthropic/v1/messages`**: streaming proxy naar AI Foundry met het token van de app-identiteit. Alleen deployments met formaat Anthropic; een ander model krijgt 403. De headers `anthropic-version` en `anthropic-beta` gaan mee; time-out 900 s. Elke aanroep komt in de trace van de beurt.
- **`POST /mcp`**: een MCP-server (JSON over HTTP) met:
  - `approve`, de permission prompt van Claude Code: tools van de server zelf (`mcp__teambots__*`) zijn hier altijd toegestaan, omdat ze hun eigen goedkeuring doen; voor de andere tools van Claude Code (Bash, Edit, Write, ...) gelden de regels van niveau `default` en verschijnt zo nodig de gewone kaart;
  - de TeamBots-tools: browser en scherm, `list_chats`, `read_chat`, `post_chat`, `request_secret`, `schedule_create/list/delete`, de `scm_*`- en werkitem-tools als "Repo's gebruiken" aan staat, en de tools van externe MCP-servers die de handelende persoon mag gebruiken ([mcp-client.md](mcp-client.md)). Ze draaien in de app met de context van de beurt (wie handelt, welke chat) en met dezelfde goedkeuringsregels als bij chat-bots. Een screenshot of gerenderd diagram komt als afbeelding terug.
- **Token per beurt:** `tbt_` plus 32 willekeurige bytes; de app bewaart alleen de sha256. Het geldt hooguit 6 uur en wordt ingetrokken zodra de beurt eindigt en claude echt gestopt is. Zonder geldig token: 401.

### Branches en worktrees

- Een coding-bot werkt niet direct in `/workspace/repos/<repo>` maar in een worktree van de chat: `cd "$(tb-worktree <repo> <branch>)"`. De worktree staat in `/workspace/work/chat-<id>/<repo>`.
- De bot kiest een branchnaam die zegt wat het werk doet, bijvoorbeeld `bot/code/fix-login-timeout`. Zonder branch valt `tb-worktree` terug op `bot/<handle>/chat-<id>`.
- Een nieuwe branch begint bij de standaardbranch van origin (anders `origin/main`, `origin/master` of `HEAD`). Een bestaande lokale branch wordt uitgecheckt; een branch die alleen op origin staat krijgt een lokale tracking-branch.
- Git weigert een branch die al in een andere worktree (een andere chat) staat; `tb-worktree` meldt dat en verandert niets. Bestaat de worktree van deze chat en repo al op een andere branch, dan weigert het ook; de bot wisselt daar zelf van branch.
- Commits in de worktree staan ook in `repos/<repo>` (gedeelde objecten en refs), dus `scm_push` en `scm_fetch` op die repo werken gewoon. Pushen gaat altijd via `scm_push` met het token van wie handelt; de bot heeft geen eigen git-credentials.

### Niet wachten op builds

Een coding-bot wacht niet op builds, pipelines, deploys of autocomplete ([besluit 032](../decisions/032-bots-wachten-niet-op-builds.md), 30-11). Aanleiding: een bot draaide `sleep 290` en `sleep 420` om op een build te wachten, terwijl de PR al gemerged was; voor het team leek hij te hangen.
- De systeemprompt verbiedt `sleep` en polling langer dan 30 s (`MAX_WAIT_SECONDS`). Een PreToolUse-hook op Bash (`NO_WAIT_HOOK`, via `--settings`) weigert zo'n commando en `tail -f /dev/null`, met de reden erbij. Hooks uit de projectconfig blijven werken.
- De bot meldt dat autocomplete aan staat en beeindigt zijn beurt.
- **Wekken:** een schrijvende `scm_api`-call die een open PR aanmaakt of wijzigt, maakt een `PrWatch` voor die bot en chat (`app/prwatch.py`). Elke 60 s kijkt TeamBots met het token van de aanspreker naar de PR. Bij een merge komt één wekbericht; bij een mislukte build één per build, max 5 keer. Een afgebroken PR of een watch van 7 dagen oud stopt zonder bericht.
- Het wekbericht is een bericht van die persoon met `@bot` en het label 🔔 *PR*, zoals bij een geplande opdracht. Loopt de bot in die chat nog, dan wacht het wekbericht tot de beurt klaar is.

### Goedkeuringen

| Situatie | Claude Code-tools (Bash, Edit, ...) | TeamBots-tools via MCP |
|---|---|---|
| `TB_APPROVALS` uit (standaard in de code) | geen kaart (`--dangerously-skip-permissions`) | geen kaart |
| Beurt via spraak | geen kaart | geen kaart |
| `TB_APPROVALS=1`, bot met automatisch goedkeuren | geen kaart | `never` en `default`: geen kaart; `always` (`scm_push`, schrijvende `scm_api`, `schedule_create`): kaart, tenzij "Altijd toestaan" of PushAllow geldt; push naar `main`/`master`: altijd een kaart |
| `TB_APPROVALS=1`, bot zonder automatisch goedkeuren | kaart (niveau `default`), tenzij "Altijd toestaan" voor die tool in deze chat | `default` en `always`: kaart, met dezelfde uitzonderingen |

De kaart gaat naar wie in de beurt handelt. Een aanroep die op een kaart wacht, blijft open tot iemand beslist, de beurt stopt of `MAX_MINUTES` (90 min) verstrijkt (`MCP_TOOL_TIMEOUT` en `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT`).

## Regels en randgevallen

- **Plafond:** "Coding-runs tegelijk" (`Project.max_parallel_coding`, 1 t/m 6, leeg = advies) geldt voor alle chats van het project samen. Het advies is `min((geheugen - 1 GB) / 1,5 GB, CPU's)`, minstens 1: 2 GB geeft 1, 4 GB geeft 2, 8 GB geeft 4. Alleen een eigenaar wijzigt het; boven het advies toont de app een waarschuwing. Chat-bots tellen niet mee.
- **Maximale duur:** na `MAX_MINUTES` (90) stopt de app claude (TERM, na 1 s KILL op de hele procesgroep) en plaatst "Gestopt na 90 minuten zonder eindantwoord."; de plek komt dan vrij.
- **Stop-knop:** stopt claude en alles wat het startte, alleen voor de beurt in die chat; de beurt eindigt als `stopped` zonder antwoord. Een goedkeuringskaart die openstond, verloopt.
- **Geheugen vol:** eindigt claude met exit 137, dan plaatst de app: "Claude Code is gestopt door geheugentekort ... Zet bij Instellingen minder runs tegelijk of vraag een admin om meer geheugen."
- **Fouten:** een `result` met fout en zonder tekst wordt "Claude Code stopte met een fout." met de laatste 1500 tekens van `err.log`; zonder `result` "Claude Code stopte zonder antwoord." met dezelfde log.
- **Sessies:** de staat van Claude Code staat op het volume (`CLAUDE_CONFIG_DIR=/workspace/.teambots/claude`), zodat sessies een nieuwe container overleven (commit `fb0027f`). Is de bewaarde sessie toch weg, dan start een nieuwe sessie met de laatste 20 berichten als context. Claude Code vat lange sessies zelf samen.
- **Herstart van de app** ([besluit 021](../decisions/021-beurten-overleven-een-herstart.md)): bij het afsluiten laat de app claude draaien en het token geldig (in de nieuwe app via de hash, `Turn.bridge_key`). De nieuwe app neemt claude over als die nog draait of al klaar is, en leest verder vanaf `cc_offset`. Is claude weg, dan start een nieuwe run met in de instructies welke stappen al gedaan zijn. Na 3 herstarts geeft de beurt op. Open kaarten verlopen; de bot vraagt het zo nodig opnieuw.
- **Plekken na een herstart:** de bezetting van plekken staat in het geheugen van het app-proces en begint na een herstart leeg; hervatte beurten nemen opnieuw een plek.
- **Opruimen:** per beurt de processen en `/tmp/tb-cc/<turn>`; bij het verwijderen van een chat de worktrees van die chat (`git worktree remove` zonder `--force`: een worktree met niet-gecommitte wijzigingen blijft staan, branches blijven bestaan). Gearchiveerde chats houden hun worktrees.
- **Wat de bot in andere chats ziet:** geen sessie-overstijgend geheugen; per chat een eigen Claude Code-sessie. Gedeeld zijn alleen de bestanden en repo's op de projectcomputer.
- **Gebruik en kosten:** per run de totalen van Claude Code (`total_cost_usd`, tokens) in tabel `Usage` (projectoverzicht) en als attributen `teambots.coding.*` op de trace in Application Insights ([observability](../operations/observability.md)). De bridge telt de gestreamde aanroepen niet apart.

## Configuratie

| Instelling | Waar | Standaard |
|---|---|---|
| Soort en model | bot-scherm | soort vast na aanmaken; alleen Claude-deployments |
| Automatisch goedkeuren, Repo's gebruiken, Mijn pushes automatisch toestaan | bot-scherm | zie [bots.md](bots.md) |
| Coding-runs tegelijk | Instellingen (eigenaar) | advies op basis van geheugen |
| Geheugen | Beheer (admins) | 2 GB |
| `TB_APPROVALS` | app | uit, sinds 30-11-2026 ook in productie |
| `TB_BRIDGE`, `TB_BRIDGE_PORT`, `TB_BRIDGE_URL` | app | compose: `1`, 8091, `http://172.30.0.1:8091` |

Omgeving van claude (`app/coding.py`): `CLAUDE_CONFIG_DIR`, `CLAUDE_CODE_USE_FOUNDRY=1`, `ANTHROPIC_FOUNDRY_BASE_URL=<bridge>/anthropic`, `ANTHROPIC_FOUNDRY_API_KEY=<token van de beurt>`, `ANTHROPIC_MODEL` en de drie `ANTHROPIC_DEFAULT_*_MODEL` op het model van de bot, `MCP_TOOL_TIMEOUT` en `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT` op 90 minuten, `DISABLE_AUTOUPDATER`, `DISABLE_TELEMETRY`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, `CLAUDE_CODE_ENABLE_TODO_TOOLS`, en voor `tb-worktree` `TB_WORKSPACE`, `TB_CHAT_ID`, `TB_BOT_HANDLE`.

## Waar in de code

- `app/coding.py`: `run`, `CODING_RULES`, `_system`, `_prompt`, `Progress`, `coding_advice`, `coding_limit`, `try_slot`, `release_slot`, `remove_worktrees`, `KILL_SESSION`, `MAX_MINUTES`, `FIRST_TURN_MESSAGES`.
- `app/bridge.py`: `issue`, `adopt`, `drop`, `/anthropic/v1/messages`, `/mcp`, `APPROVE_TOOL`, `_approval`, `_definitions`.
- `app/agent.py`: `_wait_for_slot`, `_run_locked`, `stop`, `resume_unfinished_turns`, `resume_note`.
- `sandbox/tb-worktree`, `sandbox/Dockerfile` (Claude Code via npm).
- `app/api/projects.py` (`max_parallel_coding`, alleen eigenaar), `app/api/bots.py` (`_check_model`, `push-auto`), `app/api/chats.py` (`_remove_worktrees`).
- Database: `Bot.kind`, `Bot.engine`, `Project.max_parallel_coding`, `Turn.waiting_for`, `Turn.progress`, `Turn.bridge_key`, `Turn.cc_offset`, `Turn.resumes`, tabellen `CodingSession`, `PushAllow`.

## Geschiedenis en bronnen

| Commit | Datum | Onderwerp |
|---|---|---|
| `a42f3d5` | 23-11 | botsoort chat/coding, geheugen per project, tabel `CodingSession` |
| `e392330` | 23-11 | bridge voor coding-agents (Foundry-proxy en MCP) |
| `ceef606` | 23-11 | runner voor coding-bots (Claude Code) |
| `74078a3` | 23-11 | Claude Code in het image, netwerk voor de bridge |
| `a6f5eb2` | 23-11 | achtergebleven processen van een beurt opruimen |
| `fb0027f` | 23-11 | sessie op het volume; nieuwe sessie als de oude weg is |
| `dc8f2f6` | 23-11 | live voortgang in de runbalk |
| `54b85b3` | 23-11 | meerdere coding-runs tegelijk, worktree per chat (fase 1) |
| `6c74be8` | 23-11 | pushes naar feature-branches zonder goedkeuring, per persoon per bot |
| `64b97f7`, `0012e3a` | 26-11 | beschrijvende branchnamen; MCP-aanroepen niet na 5 min stilte afbreken |
| `e4eef24` | 26-11 | `TB_APPROVALS`, standaard uit; Claude Code dan zonder permissies |
| `c19246e` | 27-11 | beurten overleven een herstart (claude overnemen) |
| `002079f` | 28-11 | afbeeldingen uit tool-uitvoer in de stapdetails |

Chats: *claude code (coding bots)* [167], [181], [200]; *concurrency* [416], [424], [458], [465], [508], [716], [734], [740], [746], [747]; *code bot streaming* [394], [413], [537]; *branch names* [2642], [2666], [3146]; *@code 4/4 waarom zit ik ergens op te wachten ?* [4073], [4081]; *permissies vragen* [3179]; *azure to github?* [361], [2976]; *Learning* [7709], [7726]; *Skills* [4527].

## Open punten

- **Vangnet en stopknop** ([besluit 032](../decisions/032-bots-wachten-niet-op-builds.md)): een vangnet voor een beurt die lang alleen wacht, en een stopknop per lopende beurt, zijn nog niet gebouwd.

- **Duidelijkere wachttekst** ("4 van 4 bezig, max. 4 in dit project") en links naar de runs die de plekken bezetten zijn bedacht maar op verzoek van @koen niet gebouwd ([4073], [4081]).
- **Doortypen tijdens een beurt** (fase 2 van [besluit 008](../decisions/008-parallel-per-chat-en-worktrees.md)): een klein model bepaalt of een nieuw bericht *stop*, *toevoegen* of *erna* betekent (idee @koen, chat *concurrency* [313]). Niet gebouwd.
- **Andere engines.** Voor projectbots is de engine Claude Code of [OpenCode](../decisions/035-opencode-als-coding-engine.md). Persoonlijke bots kunnen de GitHub Copilot CLI van de eigenaar gebruiken, in een eigen computer per persoon (`tb-p<project>-u<persoon>`), met een device login per GitHub-host in Instellingen > Copilot ([besluit 033](../decisions/033-copilot-cli-voor-persoonlijke-bots.md), PR 97911). Dat staat achter `TB_COPILOT_CLI=1` en staat in productie aan voor github.com en ictgroup.ghe.com (PR 97919). De modellen (`copilot:<model>` of `copilot:<host>/<model>`) komen na het inloggen uit het eigen Copilot-abonnement: in de eigen computer vraagt TeamBots de Copilot API van de host om de chatmodellen die het abonnement toestaat, het token blijft daar. Zonder login geldt een vaste lijst bij CLI 1.0.117. Een model buiten het abonnement wordt geweigerd bij het aanmaken van de bot. Het beleid van ictgroup.ghe.com laadt alleen MCP-servers uit een eigen register, dus de CLI laat de teambots-server vallen. Een lokale aanroep mag wel: een Copilot-bot roept de teambots-tools rechtstreeks aan bij de bridge met `$TB_TURN_DIR/tb_mcp.py` (list, schema, call), en zijn instructies zeggen dat dit de enige weg is. Persoonlijke bots kunnen ook Claude Code op het eigen Claude-abonnement (Pro/Max) van de eigenaar gebruiken (`claude:opus`, `claude:sonnet`, `claude:haiku`), in dezelfde eigen computer en zonder AI Foundry of de proxy van de bridge ([besluit 038](../decisions/038-claude-op-eigen-abonnement-voor-persoonlijke-bots.md)). Inloggen via de browser in Instellingen > Claude: TeamBots start `claude setup-token`, toont de link naar claude.ai en typt de code die je daar krijgt in de CLI. Dat staat achter `TB_CLAUDE_PERSONAL=1`.
- **Learning en skills buiten de repo.** In project 1 draait een learning review via Claude Code-hooks (`/workspace/.teambots/claude/hooks/kb.py`, kennisbank in `/workspace/knowledge`): na 8 beurten of na 6 of meer tool-aanroepen, via een wachtrij omdat het bridge-token alleen tijdens een beurt geldt (chat *Learning* [7709], [7726]; chat *Skills* [4527]). Dat staat niet in de app-code en is hier niet geverifieerd. Skills per bot (PR 97855) zijn niet gemerged.
- **Ongemaskeerde uitvoer in de sessie.** Geheimen worden gemaskeerd in wat in de chat komt, maar Claude Code ziet tool-uitvoer in zijn eigen sessie ongemaskeerd ([besluit 024](../decisions/024-projectgeheimen.md)).
- **"Commando's automatisch goedkeuren" doet niets** zolang `TB_APPROVALS` uit staat, maar staat wel in het bot-scherm (chat *permissies vragen* [3179]).
- **Plafond en meerdere processen.** De telling van plekken staat in het geheugen van één app-proces. Als web en worker gescheiden worden (PR 97757, niet gemerged), moet die telling mee naar de worker.
- **Een vastgelopen claude** geeft zijn plek pas na 90 minuten vrij; er is geen aparte bewaking.
