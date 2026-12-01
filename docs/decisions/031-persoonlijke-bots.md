# Besluit 031: persoonlijke bots

- **Status:** chat-bots gebouwd achter `TB_GITHUB_MODELS=1`; coding-bots en ghe.com via de Copilot CLI in [033](033-copilot-cli-voor-persoonlijke-bots.md), en op het eigen Claude-abonnement in [038](038-claude-op-eigen-abonnement-voor-persoonlijke-bots.md) (ontwerp Ralf, 30-11); persoonlijke coding-bots (Copilot CLI, eigen container) volgen. Plan: [persoonlijke-bots.md](../plans/persoonlijke-bots.md).
- **Code:** `app/db.py` (`Bot.owner_user_id`), `app/access.py` (`may_use_bot`), `app/agent.py` (`_may_start`, `message_out`), `app/router.py`, `app/api/bots.py`, `app/api/voice.py`, `app/static/app.js`

## Context
Projectbots zijn van iedereen: het project betaalt (AI Foundry) en iedereen stelt ze in en zet ze aan het werk. Wie een eigen GitHub Copilot- of GitHub Models-abonnement heeft, wil daarmee ook bots in een project gebruiken, op eigen kosten. Een token van één persoon mag dan niet gebruikt worden door anderen, en niet uitleesbaar zijn voor andere bots in de gedeelde projectcomputer.

## Besluit
- Naast projectbots zijn er **persoonlijke bots** (`Bot.owner_user_id`). Alleen de eigenaar ziet ze in de lijst, stelt ze in en verwijdert ze; voor anderen bestaan ze niet in de API (404).
- Ze draaien op het **eigen GitHub-account** van de eigenaar: chat-bots op GitHub-modellen ([030](030-github-models-op-eigen-account.md)), later coding-bots op de Copilot CLI. Geen Foundry-modellen: het project betaalt niet voor iets dat één persoon gebruikt. Projectbots kunnen geen GitHub-model kiezen.
- **Alleen de eigenaar zet hem aan het werk:** een `@handle` van een ander start niets, ook niet via een andere bot of een openstaande vraag, tenzij de eigenaar die keten begon. Ook automatische mentions en spraak bieden hem alleen de eigenaar aan.
- Iedereen ziet zijn antwoorden in de chat, met **van wie hij is** ("van Koen"). Hij leest en post in alle chats van het project, net als de eigenaar.
- Niet delen met anderen, voorlopig.
- Persoonlijke coding-bots krijgen een **eigen container per persoon** (zelfde image en projectvolume), zodat het token van de eigenaar niet in de gedeelde projectcomputer staat.

## Gevolgen
- Handles van persoonlijke bots delen de naamruimte van het project; een bezette naam zegt dus dat er een bot met die naam is, ook als je hem niet ziet.
- Inloggen bij GitHub en ghe.com gaat via de browser (Ralf, 30-11). github.com: de bestaande GitHub App. **ghe.com: device login van de officiële Copilot CLI** (`copilot login --device-code` met `GH_HOST=<host>`, getest op ictgroup.ghe.com 30-11) in de eigen container van de persoon; TeamBots toont de code, de token blijft in die container. Daarom lopen persoonlijke bots op ghe.com, ook chatbots, via de Copilot CLI in die container; er komt geen eigen app-registratie op ghe.com (Ralf, 30-11). Het geplakte token voor ghe.com blijft tot dan de tussenoplossing.
