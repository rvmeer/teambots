# Plan: herleidbaarheid van chat → beurt → toolcalls → commits → PR → uitkomst

Status: keuzes gemaakt door Koen (28-11-2026), akkoord van Ralf (30-11-2026). **Stap 1 gebouwd** (zie [besluit 029](../decisions/029-herleidbaarheid.md)); stap 2–4 nog niet.

## Keuzes (Koen, 28-11-2026)
1. **Prompts worden bewaard**: de volledige LLM-request en -response per modelaanroep, niet alleen hashes.
2. **Bewaartermijn 1 week** voor alle inhoud: prompts, args en output van toolcalls, transcripts. Metadata (wie, wanneer, welk model, status, duur, koppelingen, uitkomst) blijft.
3. **Periodiek opvragen** van Azure DevOps, geen service hooks (geen projectbeheerrechten nodig).

Doel: later kunnen terugvinden **waarom** iets goed of fout ging. Vanuit een PR (of fout, of chatbericht) in één klik de hele keten zien: wie vroeg wat, welke bot met welk model en welke instructies, welke toolcalls met welke uitkomst, welke goedkeuringen, welke commits/PR, en hoe het afliep (merged, abandoned, pipeline rood, teruggedraaid, 👍/👎).

## Wat er al is (repo `teambots`, main 93a0923)
- `Message.turn_id`, `Turn.trigger_message_id`, `Turn.requested_by/task_by/bot_depth`, `Turn.status`.
- Chatbots: elke toolcall wordt een `Message(kind="step")` met `meta={tool, args, output}` (`app/agent.py:657`).
- Codingbots: tool_use uit `/tmp/tb-cc/<turn>/out.jsonl` wordt ook een step-bericht (`app/coding.py`), maar het ruwe transcript staat in `/tmp` en verdwijnt.
- `Approval` per tool met besluit en wie besliste.
- OpenTelemetry (besluit 015): spans `turn`, `chat <model>`, `execute_tool`, bewust **zonder inhoud**.

## Gaten
1. Geen koppeling beurt → branch / commit / PR / pipeline-run. Een PR weet niet uit welke chat hij komt.
2. Geen ouder-beurt bij bot→bot (`bot_depth` telt alleen).
3. Niet vastgelegd: model, versie/hash van de bot-instructies en AGENTS.md, tokens, duur, fout/ok per toolcall.
4. Claude Code-transcript is vluchtig.
5. Geen uitkomst-signalen (merge, review-commentaar, pipeline, revert, feedback van mensen).
6. Geen weergave die dit samen toont.

## Voorstel

### 1. Datamodel (SQLModel + migratie)
- `Turn` erbij: `parent_turn_id`, `model`, `instructions_hash`, `agents_md_hash`, `otel_trace_id`, `tokens_in/out`, `error`.
- Nieuwe tabel **`ToolCall`**: `turn_id, seq, tool, args (geredigeerd), output (afgekapt, +sha256 van volledige output), content_expires_at, status ok|error|denied|stopped, approval_id, started_at, duration_ms, message_id` (het step-bericht blijft voor de UI).
- Nieuwe tabel **`TurnLink`**: `turn_id, kind (branch|commit|pr|work_item|pipeline_run|file), ref, url, repo, created_at`.
- Nieuwe tabel **`LlmCall`**: `turn_id, seq, model, request (geredigeerd, gzip), response (gzip), tokens_in/out, duration_ms, error, content_expires_at`. De systeemprompt en AGENTS.md herhalen zich elke ronde; die gaan één keer in **`PromptBlob(sha256, content)`** en `LlmCall` verwijst ernaar, zodat de opslag beperkt blijft.
- Nieuwe tabel **`Outcome`**: `subject (turn|pr), subject_id, kind (merged|abandoned|pipeline_failed|pipeline_ok|reverted|review_comment|feedback_up|feedback_down), detail, by, at`.

### 2. Vastleggen
- `agent.py`/`llm.py`: elke `llm.chat()`-ronde als `LlmCall` (request en response door `project_secrets.mask`).
- `agent.py`: rond `tools.execute` een `ToolCall` schrijven (duur, status, geweigerd). Model/hashes/tokens op de `Turn`.
- Codingbots: elke modelaanroep van Claude Code via de bridge als `LlmCall` (stream teruggebouwd tot één bericht).
- `coding.py`: tool_use/tool_result-paren uit out.jsonl ook als `ToolCall`; bij einde beurt `out.jsonl` gecomprimeerd bewaren (`data/transcripts/<turn>.jsonl.gz` of blob), 1 week bewaard.
- Bot→bot: bij het starten van een beurt door een bot-@mention `parent_turn_id` zetten.
- Links automatisch:
  - `scm_push` → `TurnLink(branch)` + commits (`git rev-list`).
  - `scm_api` POST `.../pullrequests` → `TurnLink(pr)`; ook work items en pipeline-runs uit de response.
  - Codingbot: commit-msg hook in de worktree (`tb-worktree`) die trailers toevoegt: `TeamBots-Turn: <id>`, `TeamBots-Chat: <url>`.
  - PR-beschrijving krijgt een voettekst met link naar chat en beurt.
- Uitkomst via **periodiek opvragen** (achtergrondtaak, elke 10 minuten): alleen PR's met een `TurnLink` die nog open zijn of minder dan 7 dagen geleden gesloten.
  - PR-status: merged / abandoned → `Outcome`.
  - Pipeline-runs op de PR-branch en de merge-commit → `pipeline_ok` / `pipeline_failed`.
  - Review-threads → `review_comment`.
  - Reverts: commits op main met `Revert` + PR-nummer of hash → `reverted`.
  - Opvragen gebeurt met het SCM-token van wie de beurt startte (`Turn.requested_by`, besluit 004). Is dat token er niet meer, dan stopt het volgen van die PR en staat dat in de herleiding. 👍/👎-knop op botberichten → `Outcome`.

### 3. Terugvinden
- Pagina **"Herleiding"** per beurt en per PR: tijdlijn trigger → (ouderbeurten) → LLM-rondes → toolcalls (uitklapbaar, rood bij fout/geweigerd) → goedkeuringen → commits → PR → pipeline → uitkomst. Knop "Herleiding" bij elk botbericht en zoeken op PR-nummer/commit.
- API v1: `GET /v1/turns/{id}/trace`, `GET /v1/projects/{pid}/trace?pr=<id>|commit=<sha>`; dezelfde als MCP-tool, zodat een bot zelf een post-mortem kan maken ("waarom ging PR 97779 mis?").
- Link vanuit de trace naar de OTel-trace in App Insights (`otel_trace_id`) voor duur/performance.

### 4. Privacy en beheer
- Inhoud blijft in de eigen database, niet in App Insights (besluit 015 blijft staan).
- Prompts, args en output door `project_secrets.mask` (waarden uit Instellingen → Geheimen maskeren) vóór opslaan.
- Zichtbaar voor projectleden, zoals de chat. Bewaartermijn: metadata altijd; prompts, toolcall-args/output en transcripts **7 dagen**. Een dagelijkse opruimtaak leegt de inhoud na `content_expires_at` en laat hashes en metadata staan.
- Nieuw besluit `docs/decisions/029-herleidbaarheid.md` (024 is al projectgeheimen).

### 5. Fasering
1. ✅ Datamodel + `LlmCall`/`PromptBlob` + `ToolCall` + `parent_turn_id` + model/hashes (chat- en codingbots) + opruimtaak na 7 dagen.
2. `TurnLink` voor push/PR/work items + commit-trailers + PR-voettekst; transcripts bewaren.
3. Herleidingspagina + API v1/MCP.
4. Uitkomsten via periodiek opvragen + 👍/👎.

### Tests
- Unit: ToolCall bij ok/fout/geweigerd/gestopt; LlmCall met gedeelde PromptBlob; redactie; parent_turn_id bij bot→bot; opruimtaak wist inhoud na 7 dagen, metadata blijft.
- Integratie: nep-ADO-respons van PR-create → TurnLink; nep-ADO-respons bij opvragen (merged, pipeline rood, revert) → Outcome.
- Trace-endpoint: toegang alleen voor leden; PR-nummer leidt naar de juiste beurt.

## Open punten voor Ralf
- Akkoord met prompts bewaren in de eigen database (meer gevoelige inhoud, wel maar 7 dagen)?
- Opvragen met het token van de aanvrager, of liever een vaste projectidentiteit?
- Opslag: prompts en transcripts in de database (gzip) of in blob storage?
