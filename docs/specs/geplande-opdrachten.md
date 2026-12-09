# Geplande opdrachten

Een geplande opdracht laat een bot op vaste momenten (cron) of één keer op een later tijdstip werken, zonder dat iemand op dat moment een bericht typt. Voor leden die terugkerend werk willen uitbesteden ("elke werkdag om 8:00 de PR's van gisteren samenvatten") en voor bots die zelf iets inplannen. Het besluit en de afwegingen staan in [besluit 025](../decisions/025-geplande-opdrachten.md); deze spec beschrijft het gedrag.

## Waarom

- Een bot startte alleen op een bericht met `@bot`. Een bot kan zichzelf niet later wekken; daar was een planner voor nodig (chat *azure to github?* [3801]). @koen vroeg om cron-ondersteuning (chat *cron support* [5483]).
- **Een run is een gewoon bericht.** Door de opdracht op het geplande moment als bericht van de maker in de chat te zetten, werken wachtrij, locks, goedkeuringen, DevOps-token, hervatten na een herstart ([besluit 021](../decisions/021-beurten-overleven-een-herstart.md)) en bot-ketens zonder aparte code. Het belangrijkste gevolg: een run krijgt nooit meer rechten dan de maker zelf ([besluit 004](../decisions/004-handelen-namens-de-aanspreker.md)).
- **Keuzes van @koen** ([5606]): alle runs in dezelfde chat (de bot ziet zo zijn vorige runs in de geschiedenis), bots mogen opdrachten aanmaken, minimaal 15 minuten tussen runs, en ook eenmalige opdrachten.
- **Geen apart automatisch goedkeuren** voor geplande runs: een kaart in een run wacht op de maker zoals bij een getypt bericht ([5520]).
- **Overslaan in plaats van inhalen:** na een storing of bij een run die nog loopt, liever een moment missen dan een stapel runs tegelijk.

## Wat het doet

### Plannen in de app

1. In een chat kies je in het menu ⋯ **Gepland**. Je ziet de opdrachten van die chat: bot, wanneer, de tekst (ingekort tot 160 tekens), wie hem maakte, de volgende momenten, de laatste run met status, en een notitie als een moment werd overgeslagen of de opdracht gepauzeerd is.
2. Onder **Nieuwe opdracht** kies je een bot, typ je de opdracht en kies je wanneer:

   | Keuze | Cron |
   |---|---|
   | Elke werkdag | `m h * * 1-5` |
   | Elke dag | `m h * * *` |
   | Elke maandag / vrijdag | `m h * * 1` / `m h * * 5` |
   | Elk uur (werkdagen 8-18) | `m 8-18 * * 1-5` (de minuut uit het tijdveld) |
   | Eenmalig | een datum en tijd (`run_at`) |
   | Eigen cron | vijf velden: minuut uur dag maand weekdag |

   Bij een cron toont het formulier de volgende drie momenten (`GET /api/schedules/preview`) of de reden waarom de cron niet mag. In een gearchiveerde chat of zonder bots is er geen formulier.
3. Per opdracht zijn er knoppen **Uitzetten/Aanzetten**, **Nu draaien** en **Verwijderen**, afhankelijk van je rechten (zie hieronder). De tekst of het moment wijzigen kan alleen via de API (`PATCH /api/schedules/{id}`), niet in het paneel.

### Een bot plant

- `schedule_create(text, cron | run_at, timezone?, bot?, chat?)`: standaard de bot zelf en de huidige chat. De persoon voor wie de bot in die beurt werkt, keurt het altijd goed (niveau `always`) en wordt de maker. Een bot kan ook een andere bot van het project inplannen of een andere chat kiezen.
- `schedule_list(chat?)`: zonder goedkeuring.
- `schedule_delete(id)`: goedkeuring volgens de standaardregel (`default`); alleen als de persoon voor wie de bot werkt de maker of een eigenaar is.
- Coding-bots krijgen dezelfde tools via de bridge ([coding-bots.md](coding-bots.md)).

### Een run

1. De planner kijkt elke 30 seconden welke actieve opdrachten een `next_run_at` in het verleden hebben, oudste eerst.
2. Eerst controleert hij of de opdracht nog kan draaien. Zo niet, dan **pauzeert** hij hem (zie Regels) en zet hij een melding in de chat: "Geplande opdracht N (...) is gepauzeerd: <reden>. Zet hem weer aan onder Gepland."
3. Dan **claimt** hij het moment met een voorwaardelijke `UPDATE` op `next_run_at`: alleen wie de oude waarde nog ziet, verschuift hem naar het volgende moment en voert de run uit. Een eenmalige opdracht zet zich bij die claim uit. Zo draait een moment één keer, ook met twee processen of tijdens een uitrol.
4. Hij **slaat het moment over** (met een notitie in `note`) als de vorige run van deze opdracht nog `queued` of `running` is ("overgeslagen: de vorige run liep nog") of als het moment meer dan een uur geleden is ("overgeslagen: TeamBots draaide toen niet"). Een overgeslagen moment wordt niet ingehaald.
5. Hij telt de **fouten**: eindigde de vorige run in `error`, dan gaat de teller omhoog, anders terug naar 0. Bij 3 op rij pauzeert de opdracht.
6. Hij **post de opdracht** als bericht van de maker in de chat, met `@handle` van de bot ervoor als de tekst die bot nog niet noemt, en een label 🕒 *gepland* (`meta.schedule`). Het bericht gaat door `agent.on_human_message`, precies als een getypt bericht: de bot start, de maker handelt (goedkeuringskaarten met een rode badge voor de maker, DevOps- en git-acties met diens token).
7. `last_run_at` en `last_turn_id` worden bijgewerkt; de bot ziet in volgende runs de vorige runs in de chatgeschiedenis.

**Nu draaien** post de opdracht direct op dezelfde manier, buiten het plan om. Het plan zelf verandert niet. Het weigert als de opdracht niet kan draaien of als de vorige run nog loopt.

## Regels en randgevallen

- **Rechten:**
  - Elk lid plant opdrachten in chats van het project.
  - Alleen de maker wijzigt een opdracht, zet hem aan of laat hem nu draaien, omdat hij namens de maker draait.
  - De maker of een eigenaar zet een opdracht uit of verwijdert hem.
- **Grenzen:**
  - Een cron mag niet vaker dan eens per `TB_SCHEDULE_MIN_MINUTES` (15) vallen; de planner controleert de eerstvolgende 60 momenten.
  - Een cron die nooit meer valt, en een `run_at` in het verleden, worden geweigerd. Cron en `run_at` tegelijk, of geen van beide, ook.
  - Hooguit `TB_SCHEDULE_MAX_PER_PROJECT` (20) actieve opdrachten per project; ook bij opnieuw aanzetten.
  - De opdrachttekst is 1 tot 20 000 tekens.
- **Tijden:** lokaal in de tijdzone van de opdracht, standaard `TB_TIMEZONE` (Europe/Amsterdam); 08:00 blijft 08:00 over zomer- en wintertijd heen. In de cron zijn 0 en 7 zondag, zoals in gewone cron; `schedules.py` vertaalt dat voor APScheduler, dat vanaf maandag telt. Een `run_at` zonder offset is lokale tijd. Het paneel stuurt geen tijdzone mee; de API en `schedule_create` accepteren een IANA-zone.
- **Pauzeren** gebeurt als het project gearchiveerd is, de chat verwijderd of gearchiveerd is, de bot verwijderd is, de maker geen lid meer is, of 3 runs op rij in een fout eindigden. Opnieuw aanzetten controleert chat, bot en het maximum, zet de foutenteller op 0 en wist de notitie; een opdracht zonder volgend moment (een verlopen eenmalige) kan niet aan.
- **Verwijderen** is zacht (`deleted_at`); de opdracht verdwijnt uit lijsten en draait niet meer.
- **Herstart en uitrol:** tijdens het afsluiten start de planner niets. Na een herstart draait een moment dat minder dan een uur gemist is alsnog één keer; een run die liep, wordt hervat zoals elke beurt ([besluit 021](../decisions/021-beurten-overleven-een-herstart.md)).
- **Goedkeuringen in een run** gaan naar de maker. Reageert die niet, dan blijft de beurt wachten tot de kaart verloopt (bij het einde van de beurt of een herstart). `auto_approve`, "Altijd toestaan" en "Mijn pushes automatisch toestaan" gelden zoals altijd. Met `TB_APPROVALS` uit zijn er geen kaarten ([bots.md](bots.md)).
- **Verlopen login:** is het DevOps- of GitHub-token van de maker verlopen, dan zet de tool een kaart "log opnieuw in" in de chat en krijgt de bot dat als resultaat. De beurt eindigt daarna meestal gewoon (`done`), niet als fout; alleen beurten met status `error` tellen mee voor het pauzeren. Zie Open punten.
- **Bijwerkingen van "gewoon bericht":** noemt de tekst ook andere bots met `@`, dan starten die ook. Het bericht sluit, net als een getypt `@bot`-bericht, de open vragen die die bot aan de maker had in die chat.
- **"Nu draaien" telt mee** voor de foutenteller: de volgende geplande run kijkt naar de status van de laatste run, ook als die met de knop startte.

## Configuratie

| Variabele | Standaard | Betekenis |
|---|---|---|
| `TB_SCHEDULE_MIN_MINUTES` | 15 | minimale tijd tussen twee runs van een cron |
| `TB_SCHEDULE_MAX_PER_PROJECT` | 20 | actieve opdrachten per project |
| `TB_TIMEZONE` | Europe/Amsterdam | standaardtijdzone |

Vaste waarden in `app/schedules.py`: `CHECK_SECONDS` 30, `MISSED_GRACE` 1 uur, `MAX_FAILURES` 3, `CONTENT_LIMIT` 20 000.

## Waar in de code

- `app/schedules.py`: regels en planner (`check_cron`, `next_times`, `parse_run_at`, `create`, `change`, `delete`, `_blocked`, `_pause`, `_claim`, `fire`, `run_now`, `fire_due`, `loop`).
- `app/api/schedules.py`: `GET /api/projects/{id}/schedules?chat_id=`, `GET /api/schedules/preview?cron=&timezone=`, `POST /api/chats/{id}/schedules`, `PATCH /api/schedules/{id}`, `DELETE /api/schedules/{id}`, `POST /api/schedules/{id}/run`.
- `app/chat_tools.py`: `schedule_create`, `schedule_list`, `schedule_delete`; `app/tools.py` (`APPROVAL`): niveaus `always`, `never`, `default`.
- `app/main.py`: de planner start in het app-proces (`planner_loop`).
- `app/static/app.js`: `schedulesDialog`, `SCHEDULE_PRESETS`, label 🕒 *gepland*.
- Database: tabel `Schedule` (`project_id`, `chat_id`, `bot_id`, `created_by`, `cron`, `run_at`, `timezone`, `content`, `enabled`, `next_run_at`, `last_run_at`, `last_turn_id`, `failures`, `note`, `deleted_at`); `Message.meta.schedule`.

## Geschiedenis en bronnen

- `347ceee` (28-11): geplande opdrachten (cron en eenmalig), PR 97814.
- Chat *cron support*: voorstel [5520], keuzes van @koen [5606], plan op `main` [5673], wachten op de web-worker [5732], opdracht om te bouwen [6330], oplevering [7525].
- Chat *azure to github?* [3801] (bot kan zichzelf niet wekken).

## Open punten

- **Planner in het web-proces.** Het voorstel zette de planner in een apart worker-proces; die scheiding (PR 97757) is niet gemerged, dus de planner draait in de app. Door de claim kan dubbel draaien geen kwaad ([7525]).
- **Niet gebouwd:** geplande opdrachten in de read-only API (`v1`) en de MCP-server voor assistenten; een OTel-span per run; wijzigen in het paneel.
- **Spraak en plannen:** een `schedule_create` in een beurt die via spraak startte, vraagt geen goedkeuring, omdat spraakbeurten nooit om goedkeuring vragen ([spraak.md](spraak.md)). Niet expliciet besloten.
- **Verlopen token pauzeert niet vanzelf.** [Besluit 025](../decisions/025-geplande-opdrachten.md) zegt dat runs met een verlopen token mislukken en de opdracht na 3 runs pauzeert. In de code geeft een verlopen login geen fout maar een kaart en een gewoon antwoord van de bot (`app/scm/tools.py`, `_relogin`), dus de teller loopt dan niet op. Niet in productie geverifieerd.
- **Kopnummer:** het bestand [025](../decisions/025-geplande-opdrachten.md) heeft als kop "Besluit 029"; in de besluitenlijst is het 025 en 029 is herleidbaarheid.
