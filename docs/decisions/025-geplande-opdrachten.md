# Besluit 029: geplande opdrachten als gewone berichten

- **Status:** genomen en gebouwd (Koen, #50 cron support, 27-11; gebouwd 28-11)
- **Code:**
  - `app/schedules.py`: regels en planner;
  - `app/api/schedules.py`: REST;
  - `app/chat_tools.py`: de `schedule_*`-tools;
  - `app/db.py`: `Schedule`;
  - `app/main.py`: de lus;
  - `app/static/app.js`: Gepland, via het chat-menu ⋯.

## Probleem
Een bot startte alleen als iemand een bericht met `@bot` postte. Teams willen ook terugkerend werk laten doen, bijvoorbeeld "elke werkdag om 8:00 de PR's van gisteren samenvatten", of één keer op een later moment.

## Besluit
1. **Een run is een gewoon bericht.**
   - Op het geplande moment post de app de opdracht in de chat. Afzender is wie de opdracht maakte, met `@bot` ervoor en een 🕒 *gepland*-label.
   - De bot start via `agent.on_human_message`, zoals bij een getypt bericht. Wachtrij, goedkeuringen, DevOps-token, hervatten na een herstart (021) en bot-ketens werken daardoor zoals altijd.
   - De maker handelt in elke run (004). Een run krijgt nooit meer rechten dan de maker zelf heeft.
2. **Twee soorten:**
   - **Terugkerend:** een cron met 5 velden. `0` en `7` zijn zondag, zoals in gewone cron (APScheduler telt vanaf maandag; `schedules.py` vertaalt de dagnummers).
   - **Eenmalig:** `run_at`. Na de run zet de opdracht zich uit.
   - Tijden gelden lokaal, standaard in `TB_TIMEZONE` (Europe/Amsterdam). 08:00 blijft 08:00, ook bij zomertijd.
3. **Grenzen:**
   - hooguit één run per 15 minuten (`TB_SCHEDULE_MIN_MINUTES`);
   - hooguit 20 actieve opdrachten per project (`TB_SCHEDULE_MAX_PER_PROJECT`);
   - de opdrachttekst is hooguit 20 000 tekens (`CONTENT_LIMIT`).
4. **De planner** controleert elke 30 seconden welke opdrachten aan de beurt zijn:
   - **Claimen:** een opdracht wordt pas uitgevoerd na een voorwaardelijke `UPDATE` op `next_run_at`. Een moment draait zo maar één keer, ook met twee processen of tijdens een uitrol. De planner hoort daarom ook in de worker, zodra web en worker gescheiden zijn.
   - **Overslaan in plaats van inhalen:** een moment wordt overgeslagen als de vorige run nog loopt, of als het meer dan een uur geleden is omdat de app plat lag. De reden staat dan in `note`.
   - **Pauzeren:** een opdracht zet zich uit, met een melding in de chat, als:
     - de maker geen lid meer is;
     - de bot verwijderd is;
     - de chat of het project weg of gearchiveerd is;
     - 3 runs achter elkaar in een fout eindigden.
5. **Rechten:**
   - Elk lid mag opdrachten plannen.
   - Alleen de maker mag een opdracht wijzigen, aanzetten of nu laten draaien, omdat die namens hem draait.
   - De maker of een eigenaar mag een opdracht uitzetten of verwijderen.
6. **Bots plannen ook:**
   - `schedule_create` vraagt altijd goedkeuring van de persoon voor wie de bot werkt, en die persoon wordt de maker.
   - `schedule_list` heeft geen goedkeuring nodig.
   - `schedule_delete` volgt de standaardregel.
   - Coding-bots krijgen deze tools via de bridge.
7. **Alle runs komen in dezelfde chat.** Zo ziet de bot de vorige runs in zijn geschiedenis.

## Gevolgen
- Een goedkeuringskaart in een geplande run wacht op de maker, die een melding krijgt. Is die er niet, dan verloopt de kaart. Er komt geen apart automatisch goedkeuren; `auto_approve` en "altijd toestaan" gelden zoals altijd.
- Is het DevOps-token van de maker verlopen, dan mislukken de runs. Na 3 runs pauzeert de opdracht.
- **Nog niet gedaan:**
  - geplande opdrachten in de read-only API (`v1`) en de MCP-server voor assistenten;
  - een OTel-span per run.
