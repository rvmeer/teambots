# Herleidbaarheid: chat, bericht, beurt, commit en PR

Als een bot iets fout doet (een kapotte PR, een verkeerde push), wil het team later kunnen terugvinden waarom: wie vroeg wat, welke bot met welk model en welke instructies, wat het model zag en antwoordde, welke tools het riep en met welke uitkomst, welke commits en PR daaruit kwamen en hoe het afliep. Deze spec beschrijft hoe chat, bericht, beurt, toolcall, commit, PR en werkitem nu met elkaar verbonden zijn, wat er sinds stap 1 van [besluit 029](../decisions/029-herleidbaarheid.md) per beurt wordt vastgelegd, en wat nog ontbreekt. Voor wie een fout van een bot wil uitzoeken en voor wie de volgende stappen bouwt.

## Waarom

- **Terugvinden waarom iets goed of fout ging.** @koen vroeg om een voorstel "die bijhoudt welke chats, PR's, berichten, agent-berichten en toolcalls bij elkaar horen" (chat *Chat en pr en berichten en agent relateren*, [6972]). De analyse ([6985]) liet zien wat er al was (elk bericht weet bij welke beurt het hoort, toolcalls zijn stap-berichten, goedkeuringen worden bewaard) en wat ontbrak: een PR weet niet uit welke chat of beurt hij komt, bot-start-bot werd alleen geteld, model en instructieversie werden niet bewaard, het transcript van Claude Code stond in `/tmp` en verdween, en de afloop (gemerged, pipeline rood, teruggedraaid) was onbekend.
- **Prompts wel bewaren, maar kort.** Drie keuzes van @koen ([7152]), met akkoord van @ralf (30-11, [8688]):
  - de volledige prompts per modelaanroep worden bewaard, niet alleen hashes, want zonder de echte invoer is een fout niet na te spelen;
  - inhoud blijft één week; metadata (wie, wanneer, model, status, duur, koppelingen, uitkomst) blijft;
  - uitkomsten van PR's komen via periodiek opvragen, niet via service hooks van Azure DevOps (daarvoor zijn projectbeheerrechten nodig).
- **Niet in App Insights.** [Besluit 015](../decisions/015-observability-otel-app-insights.md) houdt chatinhoud bewust buiten Application Insights. De trace-inhoud staat daarom in de eigen database, gemaskeerd voor projectgeheimen; alleen het OTel-trace-id verbindt een beurt met de spans in App Insights.
- **Opslag klein houden.** Systeemprompt en tooldefinities komen elke modelronde terug; die staan één keer in de database, en een aanroep bewaart alleen de berichten die nieuw zijn ten opzichte van de vorige aanroep van hetzelfde gesprek.
- **Chats en werkitems naast elkaar.** Uit de vraag waarom werkitems achterlopen (chat *chats versus work items in azure of issue in github*, [7272]) kwam de rolverdeling: de chat is overleg en het hele verhaal, het werkitem is kort (doel, besluiten, links) en wordt door het systeem bijgewerkt aan de hand van PR's. Dat is de eerste gebouwde koppeling tussen chat en PR ([besluit 026](../decisions/026-chats-en-werkitems.md), [werkitems.md](werkitems.md)).

## Wat het doet

### De keten zoals die nu in de database staat

| Van | Naar | Hoe |
|---|---|---|
| Project | Chat | `Chat.project_id` |
| Chat | Bericht | `Message.chat_id`; soorten `text`, `step`, `approval`, `relogin`, `secret_request`, `notice`, `error` |
| Bericht van een mens | Beurt | `Turn.trigger_message_id`; `Turn.requested_by` is wie het bericht schreef en dus handelt (token, goedkeuring), `Turn.task_by` wie de taak gaf als een antwoord op een vraag de beurt voortzet |
| Beurt | Berichten van de bot | `Message.turn_id`: het antwoord, de stappen (één `step`-bericht per toolcall met samenvatting en uitvoer) en goedkeuringskaarten |
| Beurt | Beurt die hem startte | `Turn.parent_turn_id` als een bot met `@handle` een andere bot startte; `Turn.bot_depth` telt de keten (max 5) |
| Beurt | Goedkeuring | `Approval.turn_id`, `Approval.message_id`, het besluit en wie besliste |
| Beurt | Vraag aan een persoon | `Question` (bot, gevraagde persoon, opdrachtgever, bericht) |
| Beurt | Modelaanroepen | `LlmCall.turn_id` (sinds stap 1) |
| Beurt | Toolcalls | `ToolCall.turn_id`, met `message_id` (het step-bericht) en `approval_id` (sinds stap 1) |
| Chat | Worktree en branch | pad `work/chat-<id>/<repo>`; branch `bot/<handle>/<wat-het-doet>` ([besluit 014](../decisions/014-beschrijvende-branchnamen.md)), terugval `bot/<handle>/chat-<id>`, of `docs/<handle>/chat-<id>` voor een documentchat |
| Beurt | Commit en push | alleen indirect: chatbots committen met naam en e-mail van `requested_by`; een push loopt met diens token, dus de provider toont die persoon als pusher |
| Chat | Werkitem of issue | `ChatWorkItem` (chat, provider, ref, status, `linked_by`) |
| Werkitem | PR's | `ChatWorkItem.prs`: PR's die naar het item verwijzen (DevOps: gekoppeld of `AB#<id>` in titel, beschrijving of branch; GitHub: `#<n>` of `repo#<n>`), elke 10 minuten bijgewerkt |
| Werkitem | Chat | een notitie in de geschiedenis van het item of een comment, met een link naar de chat |

Er is geen opgeslagen koppeling van een beurt of chat naar een commit of PR. Een PR is alleen terug te vinden via een gekoppeld werkitem, via de branchnaam (chat-id in de terugvalnaam of in een documentbranch) of door in de chat te zoeken.

### Wat er per beurt wordt vastgelegd (stap 1)

**Bij de start van de beurt** (chat- en coding-bots): `Turn.model`, `instructions_hash` (sha256 van de instructies van de bot op dat moment), `agents_md_hash` (sha256 van AGENTS.md van het project) en `otel_trace_id` (de trace in App Insights). Bij een fout komt de foutmelding in `Turn.error` (max 2000 tekens).

**Elke modelaanroep** wordt een `LlmCall`:

| Veld | Inhoud |
|---|---|
| `model`, `api` | het model en `openai`, `anthropic` of `responses` |
| `system_sha`, `tools_sha` | verwijzing naar `PromptBlob` (systeemprompt, tooldefinities), één keer opgeslagen per sha256 |
| `base_call_id`, `base_count`, `message_count` | de vorige aanroep van hetzelfde gesprek en hoeveel berichten deze aanroep daarmee deelt; `request` bevat alleen de berichten daarna |
| `request`, `response` | gzip-JSON, gemaskeerd voor projectgeheimen; afbeeldingen (base64 of `data:` langer dan 512 tekens) vervangen door hun grootte |
| `input_tokens`, `output_tokens`, `duration_ms`, `error` | metadata |
| `content_expires_at` | wanneer de inhoud gewist wordt; `null` als dat al gebeurd is |

- Chatbots: vastgelegd in `llm.chat`, ook als de aanroep mislukt of gestopt wordt.
- Coding-bots: elke aanroep van Claude Code via de bridge (`/anthropic/v1/messages`); het gestreamde antwoord wordt teruggebouwd tot één bericht (tot 2 MB). Per beurt onthoudt de app tot 8 gesprekken tegelijk, omdat Claude Code sub-agents draait.
- Aanroepen buiten een beurt (zoals de modelselector) worden niet vastgelegd.

**Elke toolcall** wordt een `ToolCall`:

| Veld | Inhoud |
|---|---|
| `tool`, `args` | naam en argumenten, gemaskeerd, afbeeldingen vervangen door hun grootte |
| `output`, `output_sha256`, `output_chars` | de eerste 100.000 tekens, plus hash en lengte van de hele uitvoer |
| `status` | `ok`, `error` (uitvoer begint met `fout:` of `onbekende tool:`), `denied` (goedkeuring geweigerd), `stopped` (beurt gestopt) of `running` |
| `approval_id`, `message_id` | de goedkeuring en het step-bericht in de chat |
| `started_at`, `duration_ms` | tijd |
| `tool_use_id` | coding-bots: het id van Claude Code, om resultaat en aanroep te koppelen |

- Chatbots: na afloop van de tool in één keer vastgelegd.
- Coding-bots: bij elk `tool_use` uit de uitvoer van Claude Code gestart en bij het bijbehorende `tool_result` afgerond; wat bij het einde van de beurt nog open staat, wordt `stopped`.

**Bewaren.** Elke 10 minuten (de idle-lus van de app) wist `trace.purge_expired` de inhoud (`request`, `response`, `args`, `output`) van rijen waarvan `content_expires_at` voorbij is, standaard 7 dagen na het vastleggen (`TB_TRACE_DAYS`). Metadata blijft. Een `PromptBlob` waar geen aanroep met inhoud meer naar verwijst, wordt verwijderd.

**Nooit ten koste van de beurt.** Vastleggen mag een beurt niet breken: fouten bij het opslaan worden gelogd en genegeerd.

### Wat een mens nu kan

- In de chat: de stappen per beurt uitklappen (samenvatting en uitvoer van elke toolcall), goedkeuringskaarten met hun besluit, en de chip van een gekoppeld werkitem met zijn PR's.
- In de projectcomputer: de worktree van de chat met branch en laatste commit ([bestanden-en-diagrammen.md](bestanden-en-diagrammen.md)).
- De trace-tabellen (`LlmCall`, `ToolCall`, `PromptBlob`, de nieuwe `Turn`-velden) zijn er nog niet via de app, de API of MCP; alleen wie bij de database kan, kan ze lezen.

## Regels en randgevallen

- **Privacy.** Inhoud staat alleen in de eigen database, gemaskeerd voor de waarden uit Instellingen > Geheimen. Andere geheimen die in een prompt of uitvoer staan (bijvoorbeeld een token dat iemand in de chat plakte) worden niet gemaskeerd. Na 7 dagen is de inhoud weg; de step-berichten in de chat houden hun eigen samenvatting en uitvoer zolang de chat bestaat.
- **Wie mag het zien.** Nu niemand via de app. Het plan wil het zichtbaar maken voor projectleden, net als de chat.
- **Groei.** De database groeit met een week aan beurten; delta-opslag en gzip houden dat beperkt. Na een week productie kijken ([besluit 029](../decisions/029-herleidbaarheid.md)).
- **Herstart.** Delta-opslag gebruikt een geheugen per beurt; na een herstart begint een voortgezette beurt met een volledige aanroep.
- **Hashes, geen kopieen.** Op de beurt staat van instructies en AGENTS.md alleen de hash. De tekst zelf zit in de systeemprompt (`PromptBlob`) zolang die bewaard is; daarna kan de hash alleen bevestigen of een bekende versie gebruikt is.

## Configuratie

| Wat | Waar | Betekenis |
|---|---|---|
| `TB_TRACE_DAYS` | omgeving | dagen dat inhoud van modelaanroepen en toolcalls bewaard blijft (7) |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | omgeving | zonder deze is `otel_trace_id` leeg of verwijst naar niets in App Insights |

## Waar in de code

| Bestand | Wat |
|---|---|
| `app/trace.py` | `start_turn`, `record_llm_call`, `start_tool_call`, `finish_tool_call`, `record_tool_call`, `tool_status`, `anthropic_stream`, `anthropic_request`, `strip_inline_data`, `purge_expired`; `OUTPUT_LIMIT`, `RESPONSE_LIMIT`, `INLINE_DATA_LIMIT` |
| `app/llm.py` | vastleggen van elke aanroep van chatbots |
| `app/bridge.py` | vastleggen van elke aanroep van Claude Code |
| `app/agent.py` | `trace.start_turn`, `record_tool_call` per toolcall, `parent_turn_id` in `on_bot_message`, `Turn.error` |
| `app/coding.py` | `ToolCall` uit `tool_use`/`tool_result`, `Turn.error` |
| `app/main.py` | `purge_expired` in de idle-lus (elke 600 s) |
| `app/db.py` | `Turn` (velden `parent_turn_id`, `model`, `instructions_hash`, `agents_md_hash`, `otel_trace_id`, `error`), `LlmCall`, `PromptBlob`, `ToolCall`, `ChatWorkItem`, `Message.turn_id`, `Approval`, `Question` |
| `app/workitems.py` | koppeling chat, werkitem en PR's |
| `sandbox/tb-worktree` | worktree en branch per chat |
| Plan | [../plans/herleidbaarheid.md](../plans/herleidbaarheid.md) |
| Tests | `tests/test_trace.py` |

## Geschiedenis en bronnen

| Commit | Datum | Onderwerp |
|---|---|---|
| `54b85b3` | 23-11 | meerdere coding-runs tegelijk, worktree per chat |
| `64b97f7` | 26-11 | coding-bots kiezen een beschrijvende branchnaam |
| `59e9f5d` | 26-11 | bots plaatsen berichten in andere chats en sturen elkaar aan |
| `fe55d73` | 28-11 | chats koppelen aan werkitems en issues; status volgt de PR's (PR 97817) |
| `de546f2` | 28-11 | herleidbaarheid stap 1: prompts, toolcalls en beurtgegevens per beurt, 7 dagen bewaard (PR 97815) |
| `e0d5175` | 28-11 | werkitems: notities, wekelijks rapport |

Chat *Chat en pr en berichten en agent relateren*: vraag [6972]; voorstel [6985]; keuzes [7152]; plan in PR 97813 [7168]; bouwopdracht [7221]; stap 1 in PR 97815 [7556]; akkoord [8688]; gemerged, besluitnummer 029 [8841]. Chat *chats versus work items in azure of issue in github*: advies [7272], keuzes [7325]. Besluiten: [029](../decisions/029-herleidbaarheid.md), [015](../decisions/015-observability-otel-app-insights.md), [026](../decisions/026-chats-en-werkitems.md), [014](../decisions/014-beschrijvende-branchnamen.md), [004](../decisions/004-handelen-namens-de-aanspreker.md).

## Open punten

Nog niet gebouwd (stappen uit het [plan](../plans/herleidbaarheid.md)):
- **Stap 2, koppelingen**: een tabel `TurnLink` (branch, commit, PR, werkitem, pipeline-run, bestand) die automatisch gevuld wordt bij `scm_push` (branch en commits) en bij het aanmaken van een PR via `scm_api`; commit-trailers `TeamBots-Turn: <id>` en `TeamBots-Chat: <url>` via een commit-msg-hook in de worktree; een voettekst met link naar chat en beurt in elke PR-beschrijving; het transcript van Claude Code (`out.jsonl`) gecomprimeerd een week bewaren.
- **Stap 3, terugvinden**: een pagina *Herleiding* per beurt en per PR (tijdlijn van trigger tot uitkomst, knop bij elk botbericht, zoeken op PR-nummer of commit), `GET /api/v1/turns/{id}/trace` en `GET /api/v1/projects/{pid}/trace?pr=…|commit=…`, dezelfde als MCP-tool zodat een bot zelf een post-mortem kan maken, en een link naar de OTel-trace.
- **Stap 4, uitkomsten**: elke 10 minuten PR's met een `TurnLink` opvragen (open, of minder dan 7 dagen dicht): gemerged of afgebroken, pipeline op branch en merge-commit, reviewcommentaar, reverts op `main`, opgeslagen als `Outcome`; plus 👍/👎 op botberichten.
- **Tokens op de beurt** (`tokens_in`/`tokens_out` op `Turn`) stonden in het plan; tokens staan nu alleen per `LlmCall`.

Open vragen uit het plan, niet beantwoord in de code of de chat (niet geverifieerd of ze elders beslist zijn):
- Opvragen van uitkomsten met het token van wie de beurt startte (zoals in het plan) of met een vaste identiteit per project. Met het token van de aanvrager stopt het volgen als dat token verdwijnt.
- Prompts en transcripts in de database (nu) of in blob storage.

Verschillen en risico's:
- **Opruimritme**: het plan noemt een dagelijkse opruimtaak; de code ruimt elke 10 minuten op. Het besluit beschrijft de code.
- **Nummering**: de commit noemt "Besluit 025", de PR-beschrijving "besluit 026", het bestand is 029 (nummers werden intussen door andere chats gebruikt, [8841]). Het besluit noemt als bron "chat herleidbaarheid"; de chat heet *Chat en pr en berichten en agent relateren*.
- **Commit-auteur van coding-bots** (niet geverifieerd): chatbots krijgen `GIT_AUTHOR_*` van de aanspreker, maar de omgeving van Claude Code niet; een commit van een coding-bot is daardoor mogelijk niet aan de aanspreker te herleiden. Zie [repos.md](repos.md).
- **Gevoelige inhoud**: volledige prompts bevatten alles wat in chats en bestanden stond, ook wat geen projectgeheim is. Wie databasetoegang heeft, ziet een week aan inhoud van alle projecten.
