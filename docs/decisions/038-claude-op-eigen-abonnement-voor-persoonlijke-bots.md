# Besluit 038: persoonlijke bots op Claude Code met het eigen Claude-abonnement

- **Status:** gebouwd achter `TB_CLAUDE_PERSONAL=1` (vraag Ralf 30-11: "zoals de Copilot-bot, maar Claude, zonder AI Foundry, inloggen via de browser"). `deploy.sh` zet de vlag aan zodat Ralf de eerste echte login kan testen.
- **Code:** `app/claude_personal.py`, `app/api/claude_login.py`, `app/coding.py` (`run`, `own_claude`), `app/api/bots.py`, `app/bridge.py` (`/anthropic` weigert persoonlijke bots), `app/sandbox/docker.py` (volume), `sandbox/Dockerfile`, `app/static/app.js` (Instellingen → Claude)
- **Bouwt voort op:** [033](033-copilot-cli-voor-persoonlijke-bots.md) (eigen computer per persoon), [031](031-persoonlijke-bots.md) (persoonlijke bots)

## Context
Persoonlijke bots draaien op het account en de kosten van de eigenaar. Met de Copilot CLI ([033](033-copilot-cli-voor-persoonlijke-bots.md)) kan dat al op GitHub Copilot. Wie een eigen Claude Pro- of Max-abonnement heeft, wil daarop Claude Code gebruiken, zonder de AI Foundry van het project (en de kosten daarvan).

## Besluit
- **Zelfde opzet als Copilot:** de bot draait in de eigen computer van de eigenaar (`tb-p<project>-u<persoon>`, `run_personal`). De login staat alleen daar, in een volume per persoon (`tb-u<persoon>-claude` op `/home/bot/.claude-personal`), dus één login geldt voor al je projecten. Telt niet mee voor de coding-runs van de projectcomputer.
- **Inloggen via de browser** in Instellingen → Claude: TeamBots start `claude setup-token` in een pseudo-terminal in je eigen computer en toont de link naar claude.ai. Je logt daar in met je eigen account, kopieert de code die claude.ai toont en plakt hem in TeamBots, dat hem in de CLI typt. De CLI maakt een OAuth-token (1 jaar geldig) dat in `oauth-token` (0600) in je eigen volume komt; het wordt uit de uitvoer van de login gefilterd. TeamBots ziet geen wachtwoord en bewaart het token niet in zijn database.
- **Bestaand setup-token plakken** (Koen, AB#333634): voer `claude setup-token` uit op je eigen computer en plak het resultaat bij **Instellingen → Claude → Eigen Claude setup-token**. Opslaan/vervangen schrijft het via stdin en atomair met rechten 0600 naar dezelfde persoonlijke opslag als de browserlogin; de API geeft het token nooit terug. Tijdens een browserlogin is deze optie niet beschikbaar om twee logins niet te laten botsen. De CLI controleert de geldigheid bij de eerste beurt; Uitloggen verwijdert het token voor al je projecten. Nooit in de chat of bij de gedeelde projectgeheimen plakken.
- **Modellen** `claude:opus`, `claude:sonnet`, `claude:haiku` (de namen van Claude Code), alleen voor persoonlijke bots, chat en coding. Een persoonlijke chatbot op een `claude:`-model werkt als een coding-bot.
- **De run** is die van een coding-bot ([007](007-coding-bot-via-bridge.md)): `claude -p … --output-format stream-json`, stappen, goedkeuringen en TeamBots-tools via de MCP-server van de bridge, hervatten. Verschil: geen Foundry-variabelen, maar `CLAUDE_CODE_OAUTH_TOKEN` uit het eigen volume, en de sessies (`CLAUDE_CONFIG_DIR`) staan in het eigen volume in plaats van de gedeelde workspace. De Foundry-proxy van de bridge weigert beurten van persoonlijke bots.
- **Geen login, of login verlopen/geweigerd:** de bot draait niets en zegt "log in via Instellingen → Claude"; bij een geweigerd token vergeet TeamBots de login.
- Gebruik gaat op het abonnement van de eigenaar en wordt niet als projectkosten geteld.
- Een bereikte abonnementslimiet krijgt een gerichte melding met de resetinformatie als de CLI die geeft. OAuth-tokens worden ook uit stappen, traces en eindantwoorden van persoonlijke Claude-runs gefilterd.

## Gevolgen
- Geen groter image: Claude Code zit er al in voor projectbots.
- Een persoonlijke computer gebruikt extra geheugen op de VM (2 GB per stuk) zolang de projectcomputer draait.
- De login hangt af van de uitvoer van `claude setup-token` (link, code-prompt, tokenformaat `sk-ant-oat…`); een nieuwe versie van Claude Code kan dat veranderen.
- De voorwaarden van Anthropic voor het gebruik van een persoonlijk abonnement gelden voor de eigenaar.
