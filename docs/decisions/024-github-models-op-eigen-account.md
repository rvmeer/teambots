# Besluit 024: GitHub-modellen op het eigen GitHub-account van de aanspreker

- **Status:** gebouwd achter een vlag (`TB_GITHUB_MODELS=1`, standaard uit). Keuzes van Koen (28-11), plan `/workspace/plans/copilot-models-per-user.md`; akkoord van Ralf (architect) gevraagd.
- **Code:** `app/llm.py` (`_chat_github`, `github_models`, `github_hosts`), `app/github_auth.py` (token per host), `app/agent.py` (terugvalmodel), `app/api/bots.py`, `app/api/projects.py`, `app/static/app.js`
- **Vervangt deels:** "geen Copilot" in de non-goals van `docs/superpowers/specs/2026-11-20-teambots-azure-design.md`

## Context
Chat-bots draaien op Claude en GPT uit de AI Foundry, betaald door ICT. Wie zelf GitHub Copilot of GitHub Models heeft, wil die modellen ook in TeamBots gebruiken, op eigen rekening en binnen de eigen limieten. TeamBots heeft al per persoon een GitHub-token via de GitHub App ([003](003-github-app-tokens-per-persoon.md)), en bots handelen namens wie ze aanspreekt ([004](004-handelen-namens-de-aanspreker.md)).

## Besluit
- Chat-bots kunnen een model uit de **GitHub Models**-catalogus gebruiken: `github:<publisher>/<model>` (bv. `github:openai/gpt-4.1`). Alleen modellen met tool calling.
- De aanroep gaat naar `https://models.github.ai/inference/chat/completions` (OpenAI-formaat) met het GitHub-token van **de persoon die de bot aanspreekt**: hun abonnement bepaalt toegang, limieten en kosten. Nooit het token van iemand anders.
- **Project-instelling** "Betalende GitHub-organisatie" (`github_models_org`, alleen eigenaren): dan gaat het via `/orgs/<org>/inference`; de organisatie betaalt en haar beleid bepaalt de modellen.
- Het modellijstje toont GitHub-modellen alleen aan wie GitHub heeft gekoppeld (catalogus per persoon en host, 10 minuten gecachet), in een eigen groep. Een bot instellen op een GitHub-model kan alleen wie dat model zelf kan gebruiken.
- **Geen toegang = weigeren** met een duidelijke melding: niet gekoppeld ("koppel GitHub"), 401 (opnieuw koppelen), 403 (geen Copilot/Models-toegang of de app mist de Models-toestemming), 429 (limiet; een lange `retry-after` wordt niet afgewacht). **Opt-in per bot:** een terugvalmodel (`fallback_model`, een Foundry-deployment); dan gaat de beurt daarop verder en ziet de persoon dat in een stap.
- **Alleen chat-bots.** Coding-bots blijven op Claude uit de Foundry; Copilot CLI/SDK als coding-engine is een apart vervolg ([006](006-chat-en-coding-bots-apart.md)).
- **Hosts:** github.com via de bestaande GitHub App. GHE-hosts met data residency (`*.ghe.com`, bv. ictgroup.ghe.com) staan in `TB_GITHUB_HOSTS` en hebben **geen GitHub App**: ieder plakt in de projectinstellingen (GitHub-modellen) een eigen fine-grained token met *Models: Read-only*. TeamBots controleert het (`GET /user`, dan de Models-catalogus) en bewaart het versleuteld per host (`UserToken.host`). Bij een 401 vervalt het en vraagt de bot om een nieuw token. Model-id: `github:<host>/<publisher>/<model>`. GHE Server (self-hosted) valt af: daar draait GitHub Models niet.
- `api.githubcopilot.com` direct aanroepen doen we niet: onofficieel en tegen de voorwaarden.

## Gevolgen
- De GitHub App heeft de account-permissie **Models: read** nodig; wie al gekoppeld is, keurt die eenmalig goed op GitHub ([github-app.md](../operations/github-app.md)).
- Een bot met een GitHub-model werkt voor de één wel en voor de ander niet (tenzij er een terugvalmodel is); dat is bedoeld.
- Welke modellen er zijn hangt af van de GitHub-catalogus; Claude staat daar niet altijd in.
- Een geplakt token moet de persoon zelf vernieuwen als het verloopt; een admin kan het niet centraal intrekken. Een GitHub App op ghe.com blijft een latere optie als de enterprise tokens beperkt.
- **ictgroup.ghe.com (28-11):** token koppelen werkt (`koen-van-wijk`, Copilot Business), maar `models.ictgroup.ghe.com` geeft 403: GitHub Models staat daar uit. Zodra de enterprise-admin het aanzet, werkt het zonder codewijziging; het koppelscherm meldt tot die tijd "GitHub Models werkt nog niet".
