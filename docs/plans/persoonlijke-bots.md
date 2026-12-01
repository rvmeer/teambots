# Plan: persoonlijke bots (eigen account, eigen kosten)

- **Status:** stap 1-4 gebouwd (besluit [031](../decisions/031-persoonlijke-bots.md)); stap 5-6 (container, Copilot-engine) volgen. Antwoorden Ralf (30-11): alle chats ja, delen nee, geen Foundry ja (inloggen GitHub/ghe.com via de browser), volgorde ja.
- **Raakt:** `app/db.py` (`Bot.owner_user_id`), `app/agent.py` (wie mag starten), `app/api/bots.py`, `app/coding.py` (Copilot-engine), `app/sandbox/*` + `app/sandboxd.py` (persoonlijke container), `app/static/app.js`
- **Bouwt voort op:** [030](../decisions/030-github-models-op-eigen-account.md) (GitHub-modellen, tokens per host), spike Copilot CLI in `/workspace/plans/copilot-models-per-user.md`

## Ontwerp (Ralf)
- **Projectbots** zijn van iedereen: het project betaalt (AI Foundry), iedereen stelt ze in (model, instructies, skills) en iedereen zet ze aan het werk. Zoals nu.
- **Persoonlijke bots** voeg je zelf toe aan een project. Alleen jij ziet en stelt ze in, ze draaien op jouw kosten met jouw GitHub-/Copilot-account.
- Ze draaien in een **eigen container** per persoon, niet in de gedeelde projectcomputer: andere bots en mensen kunnen jouw token daar niet uitlezen.
- Projectleden zien de antwoorden van jouw bot in de chat, met zichtbaar van wie hij is ("Dev van Koen"), maar kunnen hem **niet aan het werk zetten**: hij reageert alleen op jou.

## Uitwerking
1. **Model:** `Bot.owner_user_id` (leeg = projectbot). Lijst en instellingen van een persoonlijke bot alleen voor de eigenaar (`bot_out` per persoon gefilterd; PATCH/DELETE alleen eigenaar). In de chat toont de UI een label "van <naam>" bij zijn berichten.
2. **Starten:** een `@handle` van een persoonlijke bot start hem alleen als de schrijver de eigenaar is. Van een ander: geen beurt, geen foutmelding in de chat (de schrijver ziet in de @-suggesties al dat de bot niet van hem is; de suggesties tonen alleen eigen persoonlijke bots). Een bot-keten (bot noemt bot) start hem alleen als de keten door de eigenaar begon (`task_owner`).
3. **Handle-namespace:** persoonlijke bots delen de @namen van het project (geen botsing met mensen/projectbots); de UI raadt een naam als `dev-koen` aan.
4. **Modellen:** persoonlijke chatbots gebruiken `github:`-modellen (besluit 030), persoonlijke coding-bots de Copilot CLI (`copilot:<model>`) of Claude Code op het eigen Claude-abonnement (`claude:opus` / `claude:sonnet`, besluit 038). Projectbots blijven op de Foundry. Persoonlijke modellen verdwijnen uit de keuze voor projectbots; `fallback_model` is niet meer nodig.
5. **Persoonlijke container:** per (project, persoon) een container met hetzelfde image, het projectvolume (zelfde repos en bestanden) en eigen `/tmp`; het token alleen in die container (`--env-file`, 0600 op de host, direct weg). Start/stop via sandboxd zoals de projectcomputer (idle-stop, `Herstarten`). Ziet geen processen of localhost van de projectcomputer.
6. **Copilot-engine** in `coding.py`: zelfde loop als Claude (JSONL meelezen, stappen, hervatten na herstart), goedkeuring via een `preToolUse`-hook naar de bridge (timeout > wachttijd, anders voert de CLI uit). Inloggen: github.com via de app als de CLI dat accepteert; ghe.com via **device login van de Copilot CLI** in de eigen container (TeamBots toont de code). Persoonlijke chatbots op ghe.com lopen ook via de CLI in die container (Ralf, 30-11), zodat geen app-registratie op ghe.com nodig is.
   **Eigen Claude-abonnement:** de bestaande Claude-runner in de persoonlijke container, zonder Foundry-authenticatie. Inloggen via de browser of een lokaal gemaakt `claude setup-token` plakken bij Instellingen → Claude (AB#333634). Token en sessies blijven in het persoonlijke Claude-volume, buiten de gedeelde projectbestanden; geen API-kostenschatting als projectverbruik.
7. **Docs:** besluit "Persoonlijke bots", specs `bots.md`, `coding-bots.md`, `chats-en-mentions.md`.

## Open vragen
- Ziet een persoonlijke bot alle chats van het project (`read_chat`, `post_chat`), of alleen die waar de eigenaar in zit? Voorstel: zoals de eigenaar, dus alle chats van het project.
- Mag de eigenaar een persoonlijke bot "delen" (bv. met één collega)? Voorstel: nee, eerst niet.
- Mag een persoonlijke bot ook een Foundry-model gebruiken? Voorstel: nee, anders betaalt het project voor iets dat maar één persoon ziet.
- Volgorde: eerst stap 1-4 met de bestaande `github:`-chatmodellen (klein, geen container nodig: de modelaanroep gaat vanuit de app), dan stap 5-6 voor coding.
