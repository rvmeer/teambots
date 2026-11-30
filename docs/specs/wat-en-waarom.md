# TeamBots: wat het is en waarom

TeamBots is een webapp waarin een klein team in gedeelde projecten samenwerkt met AI-bots. Mensen praten in chats met elkaar en spreken bots aan met `@handle`. Elke bot werkt in de projectcomputer van dat project (een container met een gedeelde map `/workspace`) en kan, namens de persoon die hem aanspreekt, met Azure DevOps of GitHub werken. Deze spec is de ingang: hij beschrijft het doel, de begrippen en de ontwerpprincipes, en verwijst per onderdeel naar de uitgewerkte specs en besluiten.

## Waarom

Het team wilde AI-bots niet als persoonlijke assistent naast het werk gebruiken, maar als teamleden in het werk zelf: in dezelfde chat, met dezelfde bestanden en repo's, zichtbaar voor iedereen. Dat stelt een paar eisen die bestaande tools niet tegelijk invullen:

- **Gedeeld in plaats van persoonlijk.** Een gesprek met een bot is voor het hele projectteam te volgen, en een bot kan verder op wat een collega of een andere bot eerder deed. Daarom zijn alle chats van een project voor alle leden zichtbaar en delen de bots één projectcomputer.
- **Binnen ICT en Azure.** Inloggen gaat met het ICT Entra-account, de modellen komen uit de bestaande AI Foundry `tandi-openai`, geheimen staan in Key Vault en alles draait in een eigen resourcegroep (`rg-teambots`). Er gaan geen projectdata naar diensten buiten die omgeving, behalve wat een team zelf koppelt (bijvoorbeeld een GitHub-organisatie of een externe MCP-server).
- **Werk dat echt in de repo landt.** Een bot moet branches, commits, pull requests en werkitems kunnen maken, maar dan wel onder de naam en met de rechten van de persoon die het vraagt, zodat de bestaande rechten en de audit in DevOps en GitHub blijven kloppen ([besluit 004](../decisions/004-handelen-namens-de-aanspreker.md)).
- **De mens houdt de regie.** Een bot start alleen als iemand hem aanspreekt, en acties met gevolgen (schrijven in een repo, een push naar `main`) vragen om goedkeuring van de aanspreker ([besluit 005](../decisions/005-goedkeuringsniveaus.md)).
- **Klein beginnen, reproduceerbaar opbouwen.** De eerste versie draait op één VM met docker compose en SQLite. De hele omgeving staat als code in de repo (Bicep en een uitrolscript), zodat een nieuwe omgeving of een klantomgeving uit de repo is op te bouwen. Groei (Container Apps, AKS, meer providers) staat op de roadmap (Epic 333053 in Azure DevOps).

Het oorspronkelijke ontwerp van 20-11 staat in [../superpowers/specs/2026-11-20-teambots-azure-design.md](../superpowers/specs/2026-11-20-teambots-azure-design.md). Daarna is de app vooral gegroeid via de chats in het project Teambots zelf: de bots van TeamBots bouwen TeamBots, en elke ontwerpkeuze uit zo'n chat wordt een besluit in [../decisions/](../decisions/README.md).

## Begrippen

| Begrip | Betekenis |
|---|---|
| **Project** | Werkruimte van een team: leden, bots, chats, een projectcomputer, gedeelde instructies (`AGENTS.md`) en optioneel een koppeling met Azure DevOps of GitHub. Iedereen kan een project maken; anderen komen erin via een uitnodigingslink. Een project kan meerdere, gelijke eigenaars hebben. |
| **Lid** | Een persoon in een project, met een eigen `@handle` (één naamruimte met de bots) en een rolbeschrijving die de bots meekrijgen. |
| **Admin** | Beheerder van de hele TeamBots-omgeving (lijst in Key Vault). Mag projecten archiveren en terugzetten en instellingen zoals het geheugen van een projectcomputer en spraak beheren. |
| **Chat** | Gesprek binnen een project, voor alle leden zichtbaar. Kan gearchiveerd (alleen-lezen) of verwijderd worden, en gekoppeld aan een werkitem of issue. |
| **Bot** | Een AI-teamlid met naam, `@handle`, instructies en model. Een **chat-bot** gebruikt de eigen tool-loop van TeamBots; een **coding-bot** draait Claude Code in de projectcomputer. |
| **Aanspreker** | De persoon wiens bericht een bot start. Zijn token wordt gebruikt voor DevOps en git, en hij keurt de acties goed. Beantwoordt een ander een vraag van de bot, dan handelt in die beurt degene die antwoordde. |
| **Beurt** (turn) | Eén run van een bot naar aanleiding van een bericht: van het lezen van de chat tot het eindantwoord, met de tool-aanroepen ertussen. |
| **Goedkeuring** | Een kaart in de chat waarmee de aanspreker een actie eenmalig of altijd toestaat, of weigert. Staat aan met `TB_APPROVALS=1`; sinds 30-11-2026 staat dat ook in productie uit. |
| **Projectcomputer** | De container `tb-p<id>` van een project met `/workspace`, een terminalsessie per bot per chat, een browser en scherm, en eventueel SSH voor VS Code. |
| **Bridge** | Het deel van de app dat alleen vanuit het sandbox-netwerk bereikbaar is: de modelproxy en MCP-server waarmee coding-bots modellen en TeamBots-tools gebruiken zonder zelf geheimen te hebben. |
| **Git-worker** | Een kortlevende container per git-actie die het token van de aanspreker via stdin krijgt, zodat tokens nooit in de projectcomputer komen. |
| **Worktree** | Een eigen werkmap en branch per chat per repo, zodat coding-bots in verschillende chats tegelijk kunnen werken zonder elkaars bestanden te raken. |
| **Mention** | Een `@handle` in een bericht. Bij een bot start het een beurt, bij een persoon geeft het een rode badge. |
| **Vraag** | Een bot die informatie mist, vraagt een persoon met `@handle`; het volgende bericht van die persoon in de chat gaat terug naar de bot. |

## Ontwerpprincipes

1. **Namens de aanspreker.** Tokens, rechten en goedkeuringen horen bij de persoon die de bot aanspreekt, niet bij de bot. Een bot kan in DevOps of GitHub nooit meer dan die persoon zelf ([004](../decisions/004-handelen-namens-de-aanspreker.md), [003](../decisions/003-github-app-tokens-per-persoon.md)).
2. **Geen platformgeheimen in de projectcomputer.** De bots draaien code die ze zelf schrijven, dus de container mag niets bevatten wat het platform openzet. Modellen lopen via de bridge, git via de git-worker. Alleen geheimen die het team zelf invoert, staan in `/workspace/.secrets` ([007](../decisions/007-coding-bot-via-bridge.md), [024](../decisions/024-projectgeheimen.md)).
3. **Alles is zichtbaar voor het team.** Elke chat is voor alle leden; een bot ziet en doet niets wat de aanspreker niet zou kunnen zien. Daarom mogen bots andere chats van het project lezen ([011](../decisions/011-bots-lezen-en-posten-in-andere-chats.md)).
4. **Een bot werkt alleen als hij wordt aangesproken.** Een `@handle` van een persoon, een andere bot of een geplande opdracht start een beurt; er is geen bot die uit zichzelf meeleest en reageert. Bots schrijven `@handle` alleen als de andere bot iets moet doen, en een keten van bots stopt na 5 stappen ([023](../decisions/023-alleen-at-als-de-bot-iets-moet-doen.md), [025](../decisions/025-geplande-opdrachten.md)).
5. **Providers achter interfaces.** Repo's (`ScmProvider`), de sandbox (`Sandbox`) en de modelprotocollen zitten achter een interface, zodat een nieuwe provider (Bitbucket, een andere sandbox, een ander model) één implementatie is en de tools, goedkeuringen en UI gelijk blijven ([002](../decisions/002-scm-provider-bij-project.md), [001](../decisions/001-project-pod.md)).
6. **Eenvoudig te beheren.** Eén VM, docker compose, SQLite en een uitrol via één script of de pipeline. Een wijziging aan de infra stopt de automatische uitrol tot een Owner de volledige uitrol draait ([013](../decisions/013-infra-wijziging-stopt-pipeline.md)).
7. **Herleidbaar.** Wat een bot deed (prompts, tool-aanroepen, commits, PR's) is per beurt terug te vinden ([029](../decisions/029-herleidbaarheid.md), [015](../decisions/015-observability-otel-app-insights.md)).

## Hoe een beurt verloopt

1. Een lid schrijft in een chat `@bot ...`. Staat automatische @mention aan en noemt het bericht niemand, dan kiest een beslismodel eventueel de bot ([009](../decisions/009-automatische-mention.md)).
2. De app maakt een beurt aan voor die bot, met de schrijver als aanspreker. Coding-beurten wachten op een vrije plek als alle parallelle plekken van het project bezet zijn ([008](../decisions/008-parallel-per-chat-en-worktrees.md)).
3. De bot krijgt zijn instructies, de projectinstructies, het team met rollen en de chatgeschiedenis, en werkt met tools in de projectcomputer en via de repo-provider.
4. Acties die goedkeuring vragen, verschijnen als kaart voor de aanspreker. Mist de bot informatie, dan stelt hij een vraag aan de persoon wiens rol past.
5. Het eindantwoord komt in de chat. Noemt het een andere bot met `@`, dan start die voor dezelfde aanspreker.

Uitgewerkt in [bots.md](bots.md), [coding-bots.md](coding-bots.md) en [../architecture/beurt.md](../architecture/beurt.md).

## Kaart van de specs

| Onderwerp | Spec | Belangrijkste besluiten |
|---|---|---|
| Inloggen, admins, projecten, leden, eigenaars | [projecten-en-leden.md](projecten-en-leden.md) | [010](../decisions/010-meerdere-eigenaars.md) |
| Chats, markdown, mentions, badges, vragen, auto-mention | [chats-en-mentions.md](chats-en-mentions.md) | [009](../decisions/009-automatische-mention.md), [016](../decisions/016-archiveren-en-verwijderen.md), [023](../decisions/023-alleen-at-als-de-bot-iets-moet-doen.md) |
| Bots, modellen, tools, goedkeuringen | [bots.md](bots.md) | [004](../decisions/004-handelen-namens-de-aanspreker.md), [005](../decisions/005-goedkeuringsniveaus.md), [006](../decisions/006-chat-en-coding-bots-apart.md), [011](../decisions/011-bots-lezen-en-posten-in-andere-chats.md), [021](../decisions/021-beurten-overleven-een-herstart.md) |
| Coding-bots (Claude Code) | [coding-bots.md](coding-bots.md) | [007](../decisions/007-coding-bot-via-bridge.md), [008](../decisions/008-parallel-per-chat-en-worktrees.md), [014](../decisions/014-beschrijvende-branchnamen.md) |
| Projectcomputer, scherm, geheimen, VS Code | [projectcomputer.md](projectcomputer.md) | [001](../decisions/001-project-pod.md), [024](../decisions/024-projectgeheimen.md), [028](../decisions/028-vscode-via-ssh.md) |
| Geplande opdrachten | [geplande-opdrachten.md](geplande-opdrachten.md) | [025](../decisions/025-geplande-opdrachten.md) |
| Spraak (beta) | [spraak.md](spraak.md) | |
| Repo's: Azure DevOps en GitHub | [repos.md](repos.md) | [002](../decisions/002-scm-provider-bij-project.md), [003](../decisions/003-github-app-tokens-per-persoon.md) |
| Werkitems en issues bij chats | [werkitems.md](werkitems.md) | [026](../decisions/026-chats-en-werkitems.md) |
| Bestanden, documenten en diagrammen | [bestanden-en-diagrammen.md](bestanden-en-diagrammen.md) | |
| Projectoverzicht en kosten | [projectoverzicht.md](projectoverzicht.md) | |
| App, PWA en UI | [app-en-ui.md](app-en-ui.md) | [017](../decisions/017-pwa-zonder-offline-cache.md), [018](../decisions/018-deploy-overlay.md) |
| Read-only API | [api-v1.md](api-v1.md) | [012](../decisions/012-read-only-api-v1.md) |
| MCP-server en externe MCP-servers | [mcp.md](mcp.md), [mcp-client.md](mcp-client.md) | [022](../decisions/022-mcp-server-met-api-keys.md), [027](../decisions/027-mcp-client.md) |
| Herleidbaarheid | [herleidbaarheid.md](herleidbaarheid.md) | [029](../decisions/029-herleidbaarheid.md) |
| Uitrollen, configuratie, observability | [../operations/](../operations/README.md) | [013](../decisions/013-infra-wijziging-stopt-pipeline.md), [015](../decisions/015-observability-otel-app-insights.md) |
| Voorstellen en roadmap | [voorstellen.md](voorstellen.md) | [019](../decisions/019-compute-loskoppelen.md), [020](../decisions/020-automatische-modelselector.md) |

## Hoe TeamBots zelf wordt ontwikkeld

- Het werk gebeurt grotendeels in chats van het project Teambots: een lid vraagt een bot om een plan of een wijziging, de coding-bot bouwt het in een worktree op een eigen branch, en een mens maakt of keurt de PR naar `main` goed.
- `main` heeft een branch policy: elke wijziging gaat via een PR met een build die de tests draait. Na een merge rolt de pipeline de app uit; verandert `infra/`, dan stopt de uitrol tot een Owner de volledige uitrol draait ([../operations/uitrollen.md](../operations/uitrollen.md)).
- Een ontwerpkeuze uit een chat wordt een besluit in `docs/decisions/`, een nieuwe of gewijzigde feature krijgt of wijzigt een spec in `docs/specs/`. Een voorstel dat nog niet gebouwd is, staat in [voorstellen.md](voorstellen.md) of `docs/plans/`.

## Bewust (nog) niet

Uit het oorspronkelijke ontwerp en de roadmap, en nog niet gebouwd of bewust anders gekozen:

- **Prive-chats en een persoonlijke Overview-bot.** Alles is nu teamwerk in gedeelde chats.
- **Bots die zelf bepalen of ze reageren.** Alleen de automatische @mention (beta) kiest een bot als niemand genoemd is, en alleen als het beslismodel zeker genoeg is.
- **Eén soort bot.** Chat- en coding-bots blijven apart, omdat er meer coding-engines bijkomen (zoals opencode en Copilot CLI) en de keuze voor een engine dan expliciet moet blijven ([006](../decisions/006-chat-en-coding-bots-apart.md)).
- **Beperktere DevOps-scopes.** Eén keer geprobeerd en teruggedraaid, omdat de app-registratie alleen admin consent heeft voor `user_impersonation`.
- **Container Apps of AKS, Bitbucket, budgetten, een activiteitenfeed, Entra-app-rollen en een groepsfilter.** Staan op de roadmap (Epic 333053).

## Bronnen

- Ontwerp en bouwplannen: `docs/superpowers/`.
- De chats in het project Teambots (onder andere *algemeen*, *roadmap*, *claude code (coding bots)*, *concurrency*), met de verwijzingen per spec onder "Geschiedenis en bronnen".
- De commitgeschiedenis van `main` en de besluiten in [../decisions/](../decisions/README.md).
