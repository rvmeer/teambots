# Voorstel: geplande opdrachten (cron)

Status: **goedgekeurd** door Koen (27-11-2026). Er is nog niets gebouwd; de bouw start na het mergen van `feature/web-worker`.

## Aanleiding
Een beurt start nu alleen als iemand een bericht met `@bot` post (`agent.on_human_message` → `_start_turn`). Teams willen ook terugkerend werk laten doen, zoals "elke werkdag om 8:00: @code vat de PR's van gisteren samen" of "elke maandag: @assistent maak de weekstatus".

## Uitgangspunten
- **Een geplande opdracht is gewoon een bericht.** Op het geplande moment post de app het bericht in de chat, namens wie de opdracht aanmaakte, en start de beurt via de bestaande route. Wachtrij, locks, goedkeuringen, SCM-tokens, hervatten na een herstart (021) en bot-ketens werken dan zonder aanpassingen.
- **Wie de opdracht aanmaakt, handelt.** `Turn.requested_by` is de maker (004). Een geplande opdracht krijgt nooit meer rechten dan die persoon zelf heeft.
- **Zichtbaar in de chat.** Iedereen ziet wat er gepland is en wanneer het liep. Een gepland bericht krijgt een klokje en "gepland · elke werkdag 08:00".
- **Liever een run overslaan dan dubbel draaien.** Na een storing haalt de app geen gemiste runs in.

## Plan
1. **Tabel `Schedule`** in `app/db.py`:
   `id, project_id, chat_id, bot_id, created_by (user), cron (5 velden, leeg bij eenmalig), run_at (alleen bij eenmalig), timezone (standaard config.TIMEZONE), content (de opdracht), enabled, next_run_at (UTC), last_run_at, last_turn_id, failures, paused_reason, created_at, deleted_at`.
   Een eenmalige opdracht ("morgen om 9:00") heeft `run_at` in plaats van `cron`. Na de run zet de app `enabled = false`.
   Het bericht dat op het geplande moment gepost wordt: `content` met `@handle` van de bot ervoor, en `Message.meta["schedule_id"]`.
2. **Planner** in nieuw `app/scheduler.py`, een lus van 30 s, op dezelfde manier als `_idle_loop` in `main.py`. Na de splitsing web/worker (`feature/web-worker`) draait hij alleen in de worker. Per ronde:
   - Kies opdrachten met `enabled` en `next_run_at <= nu`.
   - **Claimen:** `UPDATE schedule SET next_run_at = <volgende> WHERE id = ? AND next_run_at = <oude>`. Alleen wie één rij bijwerkt, voert de opdracht uit. Zo start een opdracht nooit twee keer, ook niet met twee processen of tijdens een uitrol.
   - **Overlap:** staat de vorige beurt (`last_turn_id`) nog op `queued` of `running`, dan wordt deze run overgeslagen. Dat komt met één stap-regel in de chat.
   - **Gemist** (app lag plat): ligt het moment minder dan 1 uur terug, dan draait de opdracht één keer. Ligt het verder terug, dan wordt het overgeslagen en schuift `next_run_at` door.
   - Daarna `agent.add_message(...)` als de maker en `_start_turn(...)`.
   - `next_run_at` berekenen met `croniter` (nieuwe dependency) in de tijdzone van de opdracht. Zomer- en wintertijd gaan zo goed: 08:00 blijft 08:00 lokale tijd.
3. **Automatisch pauzeren.** Bij deze gevallen zet de app `enabled = false`, vult `paused_reason` en plaatst een melding in de chat:
   - de maker is geen lid meer (`access.remove_member`);
   - de bot is verwijderd;
   - de chat of het project is gearchiveerd of verwijderd (016);
   - 3 runs achter elkaar eindigen in `error`, bijvoorbeeld omdat het DevOps-token van de maker verlopen is en `relogin` nodig is.
   Hervatten kan via de UI.
4. **Grenzen** (in `config.py`):
   - minimale interval 15 min (`TB_SCHEDULE_MIN_MINUTES`);
   - max 20 actieve opdrachten per project;
   - opdrachten tellen mee voor de bestaande limiet op coding-runs per project (008).
   Een cron die vaker vuurt dan het minimum wordt bij het opslaan geweigerd.
5. **Aanmaken en beheren:**
   - **UI:** per chat een paneel "Gepland", met een lijst, aan/uit, bewerken, verwijderen en "nu draaien". Het formulier vraagt om bot, opdracht en moment. Het moment kies je uit presets (elk uur, dagelijks, werkdagen, wekelijks) of als vrije cron, en de volgende 3 tijden zie je vooraf.
   - **REST:** `GET/POST/PATCH/DELETE /api/projects/{id}/schedules`. Ook toegevoegd aan de read-only `v1` (012) en de MCP-server (022).
   - **Via een bot:** chat-tool en MCP-tool `schedule_create`, `schedule_list`, `schedule_delete`. Zeg je "@assistent plan elke werkdag om 8 uur een PR-samenvatting door @code", dan zet de bot dat om naar cron. `schedule_create` heeft goedkeuringsniveau `always` (005): de maker ziet cron, tijden en tekst en keurt goed. De maker is altijd de aanspreker, nooit de bot.
   - **Rechten:** elk lid mag opdrachten aanmaken die namens hemzelf draaien. Opdrachten van anderen pauzeren of verwijderen mag alleen een eigenaar.
6. **Goedkeuringen zonder iemand achter het scherm.** Een geplande beurt vraagt goedkeuring aan de maker, zoals nu. De maker krijgt een melding (mention-notificatie). Antwoordt niemand op tijd, dan verloopt de kaart en meldt de bot dat in de chat. Er komt geen automatisch goedkeuren speciaal voor geplande opdrachten. Wie dat wil, gebruikt het bestaande `auto_approve` of "altijd toestaan" (`AlwaysAllow`).
7. **Zichtbaarheid:**
   - een klokje en het label op het geplande bericht;
   - in het paneel de laatste run (status en link naar het bericht) en de volgende run;
   - OTel-span `schedule.fire` met `schedule_id`, `skipped_reason` en `turn_id` (015).
8. **Tests:**
   - unit-tests voor de cron-validatie, de minimale interval, het claimen (twee planners tegelijk), overlap, inhalen of overslaan, zomertijd en het automatisch pauzeren;
   - een integratietest met `mock_llm`: de tijd vooruit zetten en controleren dat er een bericht en een beurt komen.

## Uitvoering
Door de code-bot, op een eigen branch met een PR naar `main`. Pas na het mergen van `feature/web-worker`, omdat de planner in de worker hoort. Volgorde:
1. Tabel en planner, aanmaken via REST, en tests.
2. Het paneel in de UI.
3. Chat- en MCP-tools en het automatisch pauzeren.
4. v1-API en OTel.

## Besluiten (Koen, 27-11-2026)
1. **Alle runs komen in dezelfde chat.** Zo ziet de bot de vorige runs in zijn geschiedenis.
2. **Bots mogen opdrachten aanmaken**, via `schedule_create` met goedkeuring door de maker (stap 5).
3. **De minimale interval is 15 minuten.**
4. **Eenmalige opdrachten horen erbij**, met `run_at` in dezelfde tabel (stap 1).
