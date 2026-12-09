# Bots

Een bot is een AI-teamlid van een project. Je spreekt hem aan met `@handle` in een gedeelde chat; hij werkt op de projectcomputer en in de repo's, altijd namens wie hem aanspreekt, en antwoordt in de chat. Er zijn twee soorten: **chat-bots** (de tool-loop van TeamBots met een model uit AI Foundry) en **coding-bots** (Claude Code op de projectcomputer, zie [coding-bots.md](coding-bots.md)). Deze spec beschrijft wat voor alle bots geldt en hoe een chat-bot werkt: wanneer hij start, welke tools hij heeft, wanneer hij om goedkeuring vraagt, en hoe bots mensen en elkaar inschakelen.

## Waarom

- **De loop draait in de app, niet in de container.** Zo blijven tokens en keys buiten de projectcomputer, kan een bot een goedkeuring niet omzeilen, mag de container uit als niemand werkt en is er één loop voor alle projecten (ontwerp 20-11; chat *azure to github?* [84]).
- **Een bot handelt namens wie hem aanspreekt** ([besluit 004](../decisions/004-handelen-namens-de-aanspreker.md)). DevOps- en GitHub-acties lopen met het token van die persoon, dus een bot kan nooit meer dan zij, en de audit trail toont de echte persoon. Een beurt die doorliep op het token van de opdrachtgever terwijl iemand anders antwoordde, bleef hangen of faalde; daarom handelt sinds 24-11 wie een vraag beantwoordt (chat *azure to github?* [950], [951], [1005]; commit `51705a9`).
- **Goedkeuringen in drie niveaus** ([besluit 005](../decisions/005-goedkeuringsniveaus.md)): lezen nooit, werken op de eigen projectcomputer tenzij de bot automatisch goedkeurt, schrijven naar DevOps/GitHub altijd door de persoon op wiens naam het gebeurt. "Commando's automatisch goedkeuren" kan dat laatste niet overrulen, omdat de bot-vlag door een ander gezet kan zijn dan wiens token gebruikt wordt (chat *concurrency* [745], [746]).
- **Goedkeuringen staan standaard uit in de code, aan in productie.** @koen vond dat de kaarten alleen in de weg zaten ("ik druk altijd op ok"); @opus stelde voor alleen nog te vragen bij een push naar `main`, een DELETE en het mergen van een PR; @ralf vond dat met versiebeheer de push-permissies weg konden, zeker als de DevOps-rechten van bots smaller worden; @koen liet daarop alles standaard toestaan (chat *permissies vragen* [2595], [2600], [2987], [3026]; PR 97681, commit `e4eef24`). Dezelfde dag zette @ralf ze in productie weer aan "tot het team daarover heeft besloten" (commit `7303345`). Dat besluit is er nog niet ([6421]; chat *azure to github?* [3576]).
- **Bots lezen en posten in andere chats en sturen elkaar aan** ([besluit 011](../decisions/011-bots-lezen-en-posten-in-andere-chats.md)). @opus stelde voor `post_chat` met goedkeuring, hooguit 5 berichten per beurt en zonder dat een `@bot` erin iets start; @koen koos zonder goedkeuring en zonder limiet, wel altijd zichtbaar wie het stuurt, zodat een overview-bot per chat een samenvatting kan plaatsen (chat *azure to github?* [3579], [3586]). Omdat bots elkaar in de tests eindeloos startten, kwam er wel een ketenlimiet van 5 ([3659]).
- **`@` alleen als een bot iets moet doen** ([besluit 023](../decisions/023-alleen-at-als-de-bot-iets-moet-doen.md)): bots schreven "gemaakt door @opus" en startten zo die bot (commit `dba6c53`).
- **Modellen uit de eigen AI Foundry**, aangeroepen met de managed identity van de VM: geen keys in de app. Claude kan daar alleen via de Anthropic Messages API, Sol-modellen accepteren tools alleen via de Responses API; de rest van de app spreekt het OpenAI-chatformaat en `app/llm.py` vertaalt (commits `2b0c3d3`, `3d9fa1b`).

## Wat het doet

### Persoonlijke bots (achter vlag)

Met `TB_GITHUB_MODELS=1` kan een lid naast de projectbots een **persoonlijke bot** maken ([besluit 031](../decisions/031-persoonlijke-bots.md), [plan](../plans/persoonlijke-bots.md)). Die draait op GitHub-modellen (`github:<publisher>/<model>`) van het eigen GitHub-account van de eigenaar ([besluit 030](../decisions/030-github-models-op-eigen-account.md)), dus het project betaalt er niet voor.
- Alleen de eigenaar ziet hem in de lijst, stelt hem in en verwijdert hem; voor anderen geeft de API 404.
- Alleen de eigenaar zet hem aan het werk: een `@handle` van een ander start niets, ook niet via een andere bot of een open vraag, tenzij de eigenaar die keten begon. Automatische mentions en spraak bieden hem ook alleen de eigenaar aan.
- Iedereen ziet zijn antwoorden in de chat, met van wie hij is.
- Projectbots kunnen geen GitHub-model kiezen. Persoonlijke bots kunnen ook de Copilot CLI van de eigenaar gebruiken, met de modellen van het eigen Copilot-abonnement (zie [coding-bots](coding-bots.md)).

### Wanneer een bot start

Een bot werkt alleen in een **beurt**, en een beurt start alleen door een bericht in een chat:

| Aanleiding | Wie handelt in de beurt |
|---|---|
| Een lid typt een bericht dat de bot noemt met `@handle` (ook een bericht via de MCP-server, `chat_post`, of een opmerking in de documenteditor) | de schrijver |
| Een lid antwoordt zonder `@` op een open vraag van de bot (zie *Vragen aan mensen*) | de antwoorder; de taak blijft van de vraagsteller |
| Automatische @mention: het routermodel zet een `@handle` voor een bericht zonder `@`, of de schrijver kiest een voorgestelde ontvanger ([besluit 009](../decisions/009-automatische-mention.md)) | de schrijver |
| Een andere bot noemt hem met `@handle` in zijn eindantwoord of in een `post_chat`-bericht | dezelfde persoon als in de beurt van die bot |
| Een geplande opdracht (bericht van de maker) ([geplande-opdrachten.md](geplande-opdrachten.md)) | de maker |
| Een lid vult een `request_secret`-kaart in of wijst hem af: de app plaatst namens dat lid "@bot Geheim ... is gezet" of "... vul ik niet in" | dat lid |
| Spraak: wat iemand zegt wordt diens bericht `@bot ...` ([spraak.md](spraak.md)) | de spreker |

Een bot start zichzelf niet. Verwijderde bots worden niet gestart. Mentions worden in de ruwe tekst gezocht (`(?<![\w@.])@handle`), ook in code en citaten.

### Wachtrij en volgorde

- Per bot per chat is er één lock: beurten van een bot in één chat lopen na elkaar, in verschillende chats en voor verschillende bots naast elkaar ([besluit 008](../decisions/008-parallel-per-chat-en-worktrees.md)). Een beurt staat `queued` tot hij aan de beurt is, daarna `running`, en eindigt als `done`, `stopped` of `error`.
- Coding-bots wachten daarnaast op een vrije coding-plek in het project ([coding-bots.md](coding-bots.md)).
- Elke beurt zet `Project.last_used_at`; daar rekent de idle-stop van de projectcomputer mee ([projectcomputer.md](projectcomputer.md)).

### Wat een chat-bot meekrijgt

1. **Werkregels** (`WORKING_RULES`): antwoord in de taal van de aanspreker, kort; liever doen dan vragen; `@bot` alleen als die bot moet werken; de gedeelde projectcomputer en `/workspace/uploads`; geheimen uit `/workspace/.secrets/<naam>.env` laden zonder ze te printen, en `request_secret` gebruiken in plaats van de chat; alleen deze chat zien, andere via `list_chats`/`read_chat`; afbeeldingen tonen met `![...](/workspace/...)`; eigen werk checken met `browser_screenshot` en `drawio_render`; diagrammen als `.drawio` met een PNG ernaast; het antwoord afstemmen op de rol van de aanspreker; bij gebrek aan informatie de juiste persoon met `@handle` vragen en daar stoppen. Met `TB_APPROVALS=1` komt erbij dat sommige acties op goedkeuring wachten.
2. **Het team**: alle leden met `@handle` en rolbeschrijving. Als de beurt doorgaat na een antwoord: wiens taak het is en dat de antwoorder nu goedkeurt en handelt.
3. **De instructies van de bot** en **`AGENTS.md` van het project** (ingekort tot 12 000 tekens).
4. **Repo-uitleg** van de provider als "Repo's gebruiken" aan staat en het project gekoppeld is ([repos.md](repos.md)), en **gekoppelde werkitems** van de chat ([werkitems.md](werkitems.md)).
5. **Datum en tijd** in `TB_TIMEZONE`.
6. Na een herstart: de stappen die de beurt al deed, met de opdracht niets dubbel te doen ([besluit 021](../decisions/021-beurten-overleven-een-herstart.md)).
7. **De chatgeschiedenis**: de laatste 200 tekstberichten tot en met het startbericht, de nieuwste eerst behouden tot het budget op is (contextgrootte van het model min 8192 tokens voor het antwoord min de instructies; een token wordt geschat als 4 tekens). Eigen berichten zijn `assistant`; die van andere bots "Naam (bot): ..."; die van mensen "Naam: ..." met "(via Grok)" of "(via spraak)" als het bericht via de MCP-server of spraak kwam. Stappen, kaarten en tool-uitvoer van eerdere beurten zitten er niet in.

De bot ziet de naam van de chat niet en onthoudt niets tussen chats; gedeeld zijn alleen `/workspace` en de repo's.

### De tool-loop

1. De runbalk toont "denkt na…"; de app roept het model aan met de berichten en alle tools die de bot mag gebruiken.
2. Geeft het model geen tool-aanroepen, dan is de tekst het **eindantwoord**: dat komt in de chat, personen die het noemt hebben een open vraag, en bots die het noemt starten.
3. Anders wordt een eventuele tussentekst de notitie in de runbalk (max 500 tekens), en per tool-aanroep:
   - de runbalk toont de tool en een samenvatting van de argumenten;
   - is goedkeuring nodig, dan verschijnt een kaart en wacht de bot;
   - de tool draait; tekstuitvoer gaat door het maskeren van projectgeheimen voordat het model of de chat hem ziet;
   - er komt een **stap** in de chat met tool, argumenten en uitvoer, en een regel in de trace ([besluit 029](../decisions/029-herleidbaarheid.md));
   - een afbeelding uit `view_image`, `browser_screenshot` of `drawio_render` gaat als afbeelding naar het model.
4. Na `TB_MAX_STEPS` (40) model-aanroepen zonder eindantwoord: "Gestopt na 40 stappen zonder eindantwoord."
5. Een fout in de beurt (bijvoorbeeld van het model) wordt een foutbericht "Er ging iets mis: ..." en status `error`.

### Modellen en providers

- De keuzelijst toont de deployments van de Foundry-resource (`TB_FOUNDRY_RESOURCE_ID`) met chat-capaciteit, opgehaald via Azure Resource Manager en 10 minuten bewaard. Een bot moet een bestaande deployment hebben; een coding-bot een Claude-deployment.
- Per deployment kiest `app/llm.py` de API:

| Formaat / model | API | Bijzonderheden |
|---|---|---|
| Anthropic (Claude) | `/anthropic/v1/messages` | systeem apart; twee cache-breakpoints (tools en systeem, en de conversatie tot het nieuwste bericht), zodat volgende stappen uit de cache lezen; ondertekende thinking-blocks gaan ongewijzigd terug |
| OpenAI, naam eindigt op `-sol` | `/openai/v1/responses` | stateless (`store: false`), versleutelde redenering gaat ongewijzigd mee tussen stappen |
| Overig OpenAI | chat completions (`api-version 2024-10-21`) | `max_completion_tokens` of `max_tokens`; redeneermodellen zonder temperatuur |

- Antwoordlimiet 8192 tokens per aanroep. Contextgrootte per modelfamilie: gpt-4o 128k, gpt-4.1 1M, gpt-5 400k, o1/o3/o4 200k, Claude 200k, anders 128k.
- Bij HTTP 429 wacht de app wat de server vraagt (1 tot 65 s) en probeert hij tot 4 keer opnieuw; daarna "model ... krijgt te veel aanvragen (quotum per minuut van de AI Foundry)". Het quotum voor niet-gecachete invoer was de reden voor de cache-breakpoints (commit `1cc0081`).
- Tokens en geschatte kosten per aanroep gaan naar tabel `Usage` (projectoverzicht) en naar Application Insights.

### Tools en goedkeuringsniveaus

| Tool | Wat | Niveau |
|---|---|---|
| `run_command` | Shell in de eigen tmux-sessie van de bot in deze chat; werkmap en variabelen blijven staan; time-out standaard 60 s, max 600 s | default |
| `read_file`, `list_files` | Lezen in `/workspace` (bestand tot 20 000 tekens) | never |
| `view_image` | PNG, JPG, GIF of WebP bekijken (max 3,75 MB) | never |
| `write_file` | Bestand maken of overschrijven in `/workspace` | default |
| `use_skill`, `skill_manage` | Eigen skills laden; skills maken, aanpassen, verwijderen ([skills.md](skills.md)) | use never, manage default |
| `list_chats`, `read_chat` | Andere chats van het project lezen | never |
| `post_chat` | Bericht in een andere chat van het project | never |
| `request_secret` | Om een geheim vragen met een kaart ([besluit 024](../decisions/024-projectgeheimen.md)) | never |
| `schedule_create` | Opdracht inplannen ([geplande-opdrachten.md](geplande-opdrachten.md)) | always |
| `schedule_list` | Geplande opdrachten tonen | never |
| `schedule_delete` | Geplande opdracht verwijderen (maker of eigenaar) | default |
| `browser_screenshot` | Screenshot van een URL (verse tab) of van de eigen pagina | never zonder `url`, default met `url` |
| `drawio_render` | `.drawio` naar PNG renderen en bekijken | never |
| `browser_open`, `browser_click`, `browser_type`, `browser_press` | Een site bedienen in de eigen tab (per bot per chat) | default |
| `browser_snapshot` | URL, titel en toegankelijkheidsboom van de eigen tab | never |
| `screen` | Scherm van de projectcomputer aan, uit of status | default |
| `scm_api` | REST-API van Azure DevOps of GitHub als de aanspreker | never bij GET, always bij POST/PUT/PATCH/DELETE |
| `scm_clone`, `scm_fetch` | Repo clonen naar `repos/<repo>`, branches ophalen | never |
| `scm_push` | Lokale branch pushen | always; naar `main`/`master` altijd een kaart, zonder "Altijd toestaan" |
| `link_work_item`, `work_item_report` | Chat aan een werkitem koppelen; wekelijkse controle ([werkitems.md](werkitems.md)) | never |
| `work_item_note` | Korte notitie bij het gekoppelde werkitem | default |
| `mcp__<server>__<tool>` | Tool van een externe MCP-server die de handelende persoon mag gebruiken ([mcp-client.md](mcp-client.md)) | never als het team hem als *lezen* markeerde, anders default |

De `scm_*`- en werkitem-tools bestaan alleen voor een bot met "Repo's gebruiken" in een project met een repo-koppeling. De browser deelt logins met het hele project ([projectcomputer.md](projectcomputer.md)).

### Goedkeuringen

Of een tool-aanroep een kaart krijgt (`tools.needs_approval`):

1. `TB_APPROVALS` uit, of de beurt startte via spraak (`Turn.voice`): **nooit**.
2. Niveau `never`: nooit.
3. Een push naar `main` of `master` (ook `refs/heads/main`): **altijd**.
4. `scm_push` naar een andere branch, en de handelende persoon heeft voor deze bot "Mijn pushes naar feature-branches automatisch toestaan" aan (`PushAllow`): geen kaart.
5. Iemand koos eerder "Altijd toestaan" voor deze tool bij deze bot in deze chat: geen kaart. Bij niveau `always` geldt dat alleen als dezelfde persoon het koos; bij `default` geldt het voor iedereen die de bot in die chat aanspreekt.
6. Niveau `always`: kaart. Niveau `default`: kaart, tenzij de bot "Commando's automatisch goedkeuren" aan heeft.

De kaart staat in de chat ("<bot> wil <tool> uitvoeren", met de argumenten) en geeft de handelende persoon een rode badge. **Alleen die persoon** kan beslissen: *Een keer*, *Altijd toestaan* (niet bij een push naar `main`/`master`) of *Weigeren*. Bij weigeren krijgt het model "Geweigerd door <naam>; voer dit niet uit." en gaat het verder. Een kaart verloopt als de beurt eindigt of stopt, en bij het opstarten van de app; een "ja" in de chat telt niet als goedkeuring.

### Vragen aan mensen

- Noemt het eindantwoord van een bot een lid met `@handle`, dan heeft dat lid een **open vraag** van die bot in die chat.
- Het volgende bericht van dat lid in die chat zonder `@` gaat terug naar de bot, binnen 72 uur. Eén antwoord sluit alle open vragen van dat lid in die chat; alleen de bot die het laatst vroeg gaat verder.
- In die beurt **handelt de antwoorder** (goedkeuringen, DevOps en git met diens token); de bot werkt nog aan de taak van wie hem de opdracht gaf (`Turn.task_by`) en krijgt dat in zijn instructies. Een volgende vraag hoort weer bij de opdrachtgever.
- Een bericht dat een ander lid met `@` noemt, is geen antwoord: de vraag blijft open. Een bericht dat de bot zelf met `@` noemt, is een nieuwe taak en sluit de open vragen van die bot aan de schrijver.

### Bots die elkaar inschakelen

- Noemt een bot in zijn eindantwoord of in een `post_chat`-bericht een andere bot met `@handle`, dan start die bot in de chat van dat bericht. Hij werkt voor **dezelfde persoon** (goedkeuringen en tokens) en dezelfde taak; `Turn.parent_turn_id` legt vast welke beurt hem startte.
- Een keten stopt nadat bots elkaar 5 keer gestart hebben (`MAX_BOT_CHAIN`, `Turn.bot_depth`): de zesde vermelding start niets meer. Een bot start zichzelf niet.
- De werkregels zeggen: schrijf `@bot` alleen als die bot moet werken, anders de naam zonder `@`.
- Een bot die een andere bot start, geeft niet door dat zijn beurt via spraak startte: de gestarte beurt vraagt gewoon om goedkeuring.

### Andere chats lezen en posten

- `list_chats`: alle niet-verwijderde chats van het eigen project (id, naam, gearchiveerd, tijd van het laatste bericht).
- `read_chat(chat, limit, before_id)`: alleen tekstberichten (geen stappen, kaarten of tool-uitvoer), oudste eerst; standaard 40, max 200 berichten; elk bericht max 4000 tekens, het hele antwoord max 60 000. `chat` is een id of de exacte naam (bij een dubbele naam: het id).
- `post_chat(chat, text)`: hooguit 20 000 tekens, niet in een gearchiveerde chat. Het bericht staat op naam van de bot met de kop "*<bot>, namens <persoon>, vanuit #<id> <chat>*" en `meta` met herkomst. Een `@bot` erin start die bot (zie hierboven).
- Grens: alleen het eigen project. Elk lid ziet alle chats van het project al, dus lezen toont niets wat de aanspreker niet kan zien.

### Stoppen, archiveren, herstart

- **Stop** in de runbalk: een wachtende beurt eindigt meteen; een lopende krijgt een stopsignaal, de app stuurt Ctrl-C naar de terminal van de bot in die chat en de beurt eindigt als `stopped`. Een openstaande kaart verloopt.
- Een chat verwijderen of archiveren, of het project archiveren, stopt de wachtende en lopende beurten daarin.
- Bij een uitrol neemt de app geen nieuwe beurten meer in behandeling en hervat de nieuwe app ze; een chat-bot begint opnieuw vanaf de chat met een lijst van zijn eerdere stappen. Na 3 herstarts: "Onderbroken door herstarts van TeamBots; vraag het opnieuw." ([besluit 021](../decisions/021-beurten-overleven-een-herstart.md)).

## Regels en randgevallen

- **Rechten op bots:** elk lid maakt, wijzigt en verwijdert bots van het project. Een verwijderde bot (zacht verwijderd) start niet meer; zijn berichten blijven staan. Beurten die al liepen, worden bij het verwijderen niet gestopt.
- **Namen:** de `@handle` volgt uit de naam, is uniek binnen het project en mag niet gelijk zijn aan de handle van een lid.
- **Limieten:** 40 model-aanroepen per beurt (`TB_MAX_STEPS`), `run_command` max 600 s en 16 000 tekens uitvoer, `read_file` 20 000 tekens, afbeeldingen 3,75 MB, `post_chat` 20 000 tekens, `read_chat` 200 berichten, ketenlimiet 5, open vragen 72 uur, `AGENTS.md` 12 000 tekens, browseractie 90 s.
- **Fouten van tools** komen als tekst ("fout: ...") terug bij het model, dat verder kan. Een verlopen DevOps/GitHub-login geeft een kaart "log opnieuw in" voor de handelende persoon.
- **AI Foundry dicht:** een TeamBots-admin kan in Beheer > AI Foundry de Foundry dichtzetten voor alle projecten, om kosten te besparen (`AppSetting` `foundry_blocked`, `app/settings.py`). Een projectbot (chat, Claude Code, OpenCode) start dan niet maar meldt dat in de chat; elke andere Foundry-aanroep (bridge, keuzevragen, spraak) wordt ook geweigerd, dus een lopende run stopt bij de volgende modelaanroep. Persoonlijke bots op een eigen GitHub-, Copilot- of Claude-account blijven werken.
- **Herhaalde stappen na een herstart:** een chat-bot die midden in een tool-aanroep stopte, kan die stap opnieuw doen; zijn instructies zeggen dat hij eerst moet controleren.

## Configuratie

Per bot (bot-scherm, elk lid):

| Instelling | Veld | Betekenis |
|---|---|---|
| Naam | `Bot.name`, `Bot.handle` | aanspreken met `@handle` |
| Soort | `Bot.kind`, `Bot.engine` | chat of coding; vast na aanmaken |
| Model | `Bot.model` | deployment in AI Foundry |
| Instructies | `Bot.instructions` | extra instructies in elke beurt |
| Commando's automatisch goedkeuren | `Bot.auto_approve` | geen kaart voor niveau `default` |
| Repo's gebruiken | `Bot.scm_enabled` | `scm_*`- en werkitem-tools; standaard aan als het project een repo-koppeling heeft ([besluit 002](../decisions/002-scm-provider-bij-project.md)) |
| Mijn pushes naar feature-branches automatisch toestaan | `PushAllow` (per persoon per bot) | geen kaart voor jouw pushes naar andere branches dan `main`/`master` |

Omgevingsvariabelen (app):

| Variabele | Standaard | Betekenis |
|---|---|---|
| `TB_APPROVALS` | uit (sinds 30-11-2026 ook in productie) | goedkeuringskaarten aan |
| `TB_GITHUB_MODELS` | uit | persoonlijke bots op GitHub-modellen ([031](../decisions/031-persoonlijke-bots.md), [030](../decisions/030-github-models-op-eigen-account.md)) |
| `TB_MAX_STEPS` | 40 | model-aanroepen per beurt van een chat-bot |
| `TB_FOUNDRY_ENDPOINT`, `TB_FOUNDRY_RESOURCE_ID` | `tandi-openai` | Foundry-resource en de ARM-id voor de modellijst |
| `TB_MODELS` | leeg | vaste modellijst in plaats van ARM (tests, lokaal) |
| `TB_LLM_BASE_URL`, `TB_LLM_API_KEY` | leeg | andere modelserver met api-key (tests, demo's) |
| `TB_TIMEZONE` | Europe/Amsterdam | datum en tijd in de instructies |
| `TB_TRACE_DAYS` | 7 | bewaartermijn van prompts en tool-uitvoer in de trace |

## Waar in de code

- `app/agent.py`: `on_human_message`, `on_bot_message`, `_start_turn`, `_run_turn`, `_loop`, `_system_prompt`, `WORKING_RULES`, `_history`, `_ask_approval`, `decide`, `_expire_approvals`, `stop`, `_record_questions`, `resume_unfinished_turns`, `MAX_BOT_CHAIN`, `QUESTION_HOURS`, `AGENTS_MD_LIMIT`.
- `app/tools.py`: `BASE_TOOLS`, `APPROVAL`, `approval_policy`, `needs_approval`, `can_always_allow`, `execute`, `TurnContext`.
- `app/chat_tools.py` (chat-, geheim- en plantools), `app/browser.py` (browser en scherm), `app/scm/tools.py` (repo- en werkitem-tools, `PROTECTED_BRANCHES`, `scm_approval_policy`), `app/mcp_client.py` (`approval_policy`).
- `app/llm.py`: `chat`, `_chat_anthropic`, `_chat_responses`, `_chat_completions`, `model_params`, `list_deployments`.
- `app/people.py`: `continuation_note`, `team`.
- Endpoints: `GET/PUT /api/admin/settings` (Foundry dichtzetten), `GET/POST /api/projects/{id}/bots`, `PATCH/DELETE /api/bots/{id}`, `PUT /api/bots/{id}/push-auto`, `GET /api/models`, `POST /api/approvals/{id}`, `GET /api/chats/{id}/turns`.
- Database: `Bot`, `Turn` (`requested_by`, `task_by`, `bot_depth`, `parent_turn_id`, `voice`, `resumes`, `status`, `progress`), `Approval`, `AlwaysAllow` (`user_id` alleen bij niveau `always`), `PushAllow`, `Question`, `Message` (`kind`: text, step, approval, error, relogin, secret_request).

## Geschiedenis en bronnen

| Commit | Datum | Onderwerp |
|---|---|---|
| `7ad47c2` | 20-11 | bots, gedeelde chats en agent-loop met goedkeuring |
| `6cee249`, `ea5625a` | 20-11 | Azure OpenAI-client en modellijst; model moet een Foundry-deployment zijn |
| `59ba558` | 20-11 | "Altijd toestaan" voor DevOps-schrijfacties per aanspreker |
| `2b0c3d3`, `3d9fa1b` | 23-11 | Claude via de Messages API; Sol-modellen via de Responses API |
| `1cc0081` | 23-11 | prompt caching voor Claude en wachten bij HTTP 429 |
| `3eaf45b` | 23-11 | bots stellen vragen aan mensen met `@naam` |
| `6c74be8` | 23-11 | pushes naar feature-branches zonder goedkeuring, per persoon per bot |
| `51705a9`, `6141330`, `f73328b` | 24-11 | wie antwoordt handelt; `@bot` sluit open vragen; bericht aan een persoon is geen antwoord |
| `e4eef24`, `7303345` | 26-11 | `TB_APPROVALS` standaard uit; in productie aan via de uitrol |
| PR 97887 | 30-11 | `TB_APPROVALS` ook in productie uit (besluit Koen: de kaarten voor `scm_api`-schrijfacties hielden het werk op) |
| `589ca35`, `2f8a365` | 28/30-11 | Achter `TB_GITHUB_MODELS`: GitHub-modellen en persoonlijke bots |
| `2955893` | 30-11 | Tool `deliverable_set`: resultaat per chat ([chats-en-mentions.md](chats-en-mentions.md)) |
| `13455ec`, `59e9f5d` | 26-11 | `list_chats`/`read_chat`; `post_chat` en bots die elkaar starten |
| `dba6c53` | 27-11 | `@` alleen als de bot iets moet doen |
| `c19246e` | 27-11 | beurten overleven een herstart |
| `6120169`, `b450a75`, `347ceee`, `bc4b93b` | 27-29-11 | browser- en schermtools; `request_secret`; `schedule_*`; externe MCP-servers |

Chats: *azure to github?* [84], [361], [950], [951], [1005], [3370], [3371], [3576], [3579], [3586], [3659], [4212]; *concurrency* [740], [745], [746], [747]; *permissies vragen* [2595], [2600], [2987], [3026], [3179], [6421]; *mcp + oauth* [3311], [3316]; *voice 2 voice model* [6212].

## Open punten

- **Standaard voor `TB_APPROVALS`.** Sinds 30-11-2026 uit, ook in productie (PR 97887, [besluit 005](../decisions/005-goedkeuringsniveaus.md)). Aanzetten kan met `TB_APPROVALS=1 ./scripts/deploy.sh`. Het voorstel van @opus (alleen nog vragen bij een push naar `main`/`master`, een DELETE en het mergen van een PR, `auto_approve`/"Altijd toestaan"/PushAllow weg) is niet gebouwd ([2600]).
- **Uitleg bij "Commando's automatisch goedkeuren"** noemt alleen terminal-commando's en bestanden. In werkelijkheid geldt het voor alle tools van niveau `default`: ook de browsertools, `screen`, `schedule_delete`, `work_item_note`, schrijvende tools van externe MCP-servers en alle tools van Claude Code. Met `TB_APPROVALS` uit doet het vinkje niets.
- **"Altijd toestaan" bij niveau `default`** geldt daarna voor iedereen die de bot in die chat aanspreekt, niet alleen voor wie klikte.
- **Spraak en ketens:** een beurt die via spraak startte vraagt niets, maar een bot die hij start wel; een `schedule_create` in een spraakbeurt gaat zonder kaart ([spraak.md](spraak.md)).
- **Mentions in code en citaten** starten ook een bot; voorgesteld is backticks, codeblokken en citaten over te slaan (chat *azure to github?* [4212]). Niet gebouwd.
- **Niet gebouwd uit het voorstel voor bots-sturen-bots** (chat *mcp + oauth* [3316]): `ask_bot` (een bot bevraagt een andere en wacht op het antwoord) en "de keten stopt als je de eerste beurt stopt". Stop werkt per beurt.
- **Rechten op bots:** een bot heeft geen eigenaar; elk lid kan hem wijzigen, ook zijn instructies en "automatisch goedkeuren". Of dat alleen de maker of een eigenaar moet mogen, staat open (chat *azure to github?* [7983]).
- **Verwijderde bot:** lopende beurten lopen door; alleen nieuwe starten niet.
- **De bot ziet de chatnaam niet** (chat *@code 4/4* [3150]).
- **Automatische modelselector** is geparkeerd ([besluit 020](../decisions/020-automatische-modelselector.md)).
- **Verouderde tekst in de code:** de docstring van `app/agent.py` zegt nog dat berichten van bots nooit een beurt starten; sinds `59e9f5d` doen ze dat wel.
