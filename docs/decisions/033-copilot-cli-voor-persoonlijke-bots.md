# Besluit 033: persoonlijke bots op de eigen GitHub Copilot CLI, in een eigen computer

- **Status:** gebouwd achter `TB_COPILOT_CLI=1` (werkitem 333501; ontwerp Ralf 30-11). Aan in productie sinds 30-11 (Ralf), met `ictgroup.ghe.com` als host, om de eerste echte login en run te testen.
- **Code:** `app/copilot.py`, `app/coding.py` (`_run_copilot`), `app/api/copilot_login.py`, `app/bridge.py` (`/copilot/permission`), `app/sandbox/*` + `app/sandboxd.py` (`run_personal`), `sandbox/Dockerfile`, `app/static/app.js`
- **Bouwt voort op:** [031](031-persoonlijke-bots.md) (persoonlijke bots), [030](030-github-models-op-eigen-account.md) (GitHub-modellen, hosts)

## Context
Persoonlijke bots draaien op het eigen GitHub-account van de eigenaar. GitHub Models werkt niet op ictgroup.ghe.com (403) en een eigen app-registratie daar willen we niet. De officiële Copilot CLI werkt wel op ghe.com, met zijn eigen device login. Maar de CLI moet de login van de eigenaar zelf hebben, en in de gedeelde projectcomputer kan elke bot die uitlezen (alles draait als dezelfde gebruiker).

## Besluit
- **Eigen computer per persoon per project** (`tb-p<project>-u<persoon>`): hetzelfde image en dezelfde workspace als de projectcomputer, eigen processen, geen SSH. De Copilot-login staat alleen daar, in een volume per persoon (`tb-u<persoon>-copilot` op `/home/bot/.copilot`), dus één login per host geldt voor al je projecten. Stopt de projectcomputer, dan stoppen de persoonlijke mee.
- **Inloggen** per GitHub-host (github.com en de hosts uit `TB_GITHUB_HOSTS`) in Instellingen → Copilot: TeamBots start `copilot login --device-code` in je eigen computer en toont de code; je voert hem in op `<host>/login/device`. TeamBots ziet geen wachtwoord of token. Geen eigen app-registratie, ook niet op ghe.com.
- **Modellen** `copilot:<model>` (github.com) en `copilot:<host>/<model>`, alleen voor persoonlijke bots. Een persoonlijke **coding-bot** draait altijd op de CLI; een persoonlijke **chatbot** kan dat ook (nodig op ghe.com) en werkt dan als een coding-bot. Ze tellen niet mee voor de coding-runs van de projectcomputer.
- **De run** werkt als Claude Code ([007](007-coding-bot-via-bridge.md)): `copilot -p … --output-format json` op de achtergrond, JSONL meelezen als stappen, hervatten (`--resume`) en een herstart van de app overleven. De TeamBots-tools via de MCP-server van de bridge. Systeemtekst staat vóór de prompt (de CLI heeft daar geen vlag voor).
- **Goedkeuring** via een `preToolUse`-hook die de bridge vraagt (`/copilot/permission`): dezelfde regels en kaart als bij andere bots. Timeout van de hook langer dan elke wachttijd (een hook die verloopt laat de actie door); een hook die faalt weigert. Dezelfde hook weigert lang wachten in shell-commando's ([032](032-bots-wachten-niet-op-builds.md)).
- **Login verlopen of geweigerd**: de bot zegt "log opnieuw in" en TeamBots vergeet de login.
- De CLI-versie staat vast in het image (1.0.117): de events en hooks zijn wat `copilot.py` leest.

## Gevolgen
- Het project-image wordt groter (Copilot CLI, ~230 MB).
- Een persoonlijke computer gebruikt extra geheugen op de VM (2 GB limiet per stuk) zolang de projectcomputer draait.
- Copilot-gebruik (premium requests) gaat op de licentie van de eigenaar; TeamBots legt het aantal per beurt vast in de trace.
- Eerst testen met een echte login (Koen of Ralf, github.com en ictgroup.ghe.com) voordat de vlag aangaat.
