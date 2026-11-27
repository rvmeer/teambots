# Besluit 024: GitHub-modellen op het eigen GitHub-account van de aanspreker

- **Status:** gebouwd achter een vlag (`TB_GITHUB_MODELS=1`, standaard uit); wacht op akkoord van Ralf (architect). Koen, 27-11.
- **Code:** `app/llm.py` (`_chat_github`, `github_models`, `models_for`), `app/agent.py`, `app/api/models.py`, `app/api/bots.py`
- **Vervangt deels:** "geen Copilot" in de non-goals van `docs/superpowers/specs/2026-11-20-teambots-azure-design.md`

## Context
Chat-bots draaien op Claude en GPT uit de AI Foundry, betaald door ICT. Wie zelf GitHub Copilot of GitHub Models heeft (ook via een GHE-/organisatie-account), wil die modellen ook in TeamBots gebruiken, op eigen rekening en binnen de eigen limieten. TeamBots heeft al per persoon een GitHub-token via de GitHub App ([003](003-github-app-tokens-per-persoon.md)), en bots handelen namens wie ze aanspreekt ([004](004-handelen-namens-de-aanspreker.md)).

## Besluit
- Chat-bots kunnen een model uit de **GitHub Models**-catalogus gebruiken, als `github/<catalogus-id>` (bv. `github/openai/gpt-4.1`). Alleen modellen met tool calling.
- De aanroep gaat naar `https://models.github.ai/inference/chat/completions` (OpenAI-formaat) met het GitHub-token van **de persoon die de bot aanspreekt**. Hun abonnement bepaalt toegang, limieten en kosten. Met `TB_GITHUB_MODELS_ORG` gaat het via `/orgs/<org>/inference` en betaalt die organisatie.
- Het modellijstje toont GitHub-modellen alleen aan wie GitHub heeft gekoppeld (catalogus per persoon, 10 minuten gecachet). Een bot instellen op een GitHub-model kan alleen wie dat model zelf kan gebruiken.
- Geen toegang = een duidelijke foutmelding in de chat, **geen** terugval op een Foundry-model: niet gekoppeld ("koppel GitHub"), 401 (opnieuw koppelen), 403 (geen Copilot/Models-toegang of de app mist de Models-toestemming), 429 (limiet van je abonnement; een lange `retry-after` wordt niet afgewacht).
- Coding-bots blijven op Claude uit de Foundry. Copilot CLI/SDK als coding-engine is een apart vervolg ([006](006-chat-en-coding-bots-apart.md)).
- `api.githubcopilot.com` direct aanroepen doen we niet: onofficieel en tegen de voorwaarden.

## Gevolgen
- De GitHub App heeft de account-permissie **Models: read** nodig; wie al gekoppeld is, keurt die eenmalig goed op GitHub ([github-app.md](../operations/github-app.md)).
- Een bot met een GitHub-model werkt voor de één wel en voor de ander niet; dat is bedoeld (ieder op eigen abonnement). Voor een gedeelde bot die altijd moet werken blijft een Foundry-model de keuze.
- Welke modellen er zijn hangt af van de GitHub-catalogus; Claude staat daar niet altijd in.
- Open vragen voor Ralf: mag "geen Copilot" uit het ontwerp, en wil je toch een terugval op een Foundry-model in plaats van een fout?
