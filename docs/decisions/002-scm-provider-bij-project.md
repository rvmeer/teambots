# Besluit 002: de repo-provider hoort bij het project, niet bij de bot

- **Status:** genomen (Ralf, 24-11-2026, chat #1 algemeen)
- **Code:** `app/scm/base.py`, `app/scm/tools.py`, PR 97496

## Context
Met GitHub naast Azure DevOps was de vraag of een bot moet kiezen welke provider hij gebruikt ("DevOps gebruiken" bij de bot).

## Besluit
- Een TeamBots-project heeft één **repo-koppeling** (`scm_provider`, `scm_org`, `scm_project`). Bij DevOps is dat een DevOps-project, bij GitHub een account/organisatie plus een lijst repo's.
- Een bot heeft alleen het vinkje **"Repo's gebruiken"** (`scm_enabled`). Dat is een keuze over *rechten* (mag deze bot bij de repo's), niet over techniek.
- Het vinkje staat **standaard aan** voor een nieuwe bot in een gekoppeld project, en wordt aangezet voor bestaande bots als een project zijn eerste koppeling krijgt. Zonder koppeling is het grijs.
- Alle teksten zijn provider-neutraal; de provider levert zijn eigen teksten.

## Gevolgen
- Een nieuwe provider (Bitbucket) is één subklasse van `ScmProvider` plus een eigen login.
- Meerdere koppelingen per project (bijv. DevOps-backend en GitHub-frontend) staat op de roadmap; dan krijgen de tools een `source`-parameter. De gebruiker stelt bij de bot nog steeds niets in.
