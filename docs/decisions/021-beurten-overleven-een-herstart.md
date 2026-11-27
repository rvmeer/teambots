# Besluit 021: beurten overleven een herstart van de app

- **Status:** genomen (Koen, #1 algemeen, 27-11): stap 1 en 2 van het voorstel van opus; stap 3 (web en worker scheiden) volgt apart
- **Code:** `app/agent.py` (`resume_unfinished_turns`, `begin_shutdown`), `app/coding.py`, `app/bridge.py` (`adopt`), `app/main.py`, `docker-compose.yml`, `Dockerfile`, `scripts/deploy.sh`

## Probleem
Bij elke uitrol herstart de app. Beurten die liepen of in de wachtrij stonden werden bij het opstarten op `error` gezet, zonder bericht. Claude Code draaide in de projectcomputer door, maar niemand las zijn antwoord nog uit.

## Besluit
1. **Hervatten in plaats van weggooien.** Bij het opstarten start de app beurten die `queued` of `running` waren opnieuw.
   - Een chat-bot begint opnieuw vanaf de chat, met in zijn instructies welke stappen hij al deed en de opdracht niets dubbel te doen.
   - Een coding-bot neemt zijn claude over als die nog draait of al klaar is: de uitvoer wordt verder gelezen vanaf waar de vorige app stopte (`Turn.cc_offset`) en het bridge-token van die claude wordt weer geaccepteerd (`Turn.bridge_key`, alleen de hash). Is claude weg, dan start een nieuwe run die weet wat al gedaan is.
   - Na `MAX_RESUMES` (3) herstarts geeft een beurt het op, met een melding in de chat.
   - Open goedkeuringskaarten verlopen nog steeds bij een herstart: de aanroep die erop wachtte is weg. De bot vraagt het zo nodig opnieuw.
2. **Netjes stoppen.** Bij SIGTERM neemt de app geen nieuwe beurten meer in behandeling (ze blijven `queued`) en laat hij claude-processen draaien. uvicorn wacht hooguit 5 s op open event-streams; compose geeft de app 30 s.
3. **sandboxd een eigen tag.** sandboxd draait uit het app-image, maar met tag `sandboxd-<commit>` van de laatste wijziging aan zijn eigen code. Een gewone uitrol herstart hem dus niet meer.

## Gevolgen
- Een uitrol onderbreekt beurten nog steeds een paar seconden, maar ze gaan daarna verder.
- Een chat-bot die midden in een tool-aanroep stopte, kan die stap opnieuw doen; zijn instructies zeggen dat hij eerst moet controleren.
- Stap 3 (web en worker scheiden, zodat een UI-wijziging de bots niet raakt) vraagt gebeurtenissen tussen processen en is een aparte stap.
