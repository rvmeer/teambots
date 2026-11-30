# Besluit 034: kennisbank per project bewaard in één repo, branch per project

- **Status:** gebouwd (Ralf en Koen, chat over Vibe-context, 30-11)
- **Code:** `app/knowledge.py`, aanroepen in `app/agent.py` (`_run_started`) en `app/api/skills.py`, `Project.knowledge_branch` in `app/db.py`, `TB_KNOWLEDGE_REPO` in `app/config.py` en `scripts/deploy.sh`
- **Spec:** [../specs/skills.md](../specs/skills.md#back-up-van-de-kennisbank)

## Context
De kennisbank `/workspace/knowledge` (skills, `memory/`, `users/`, `AGENTS.md`) staat alleen op de schijf van de projectcomputer. Een git-repo zonder remote: gaat de schijf verloren, dan zijn de skills en het geheugen weg. Een eigen remote per project wordt te veel repo's.

## Besluit
- **Eén repo per TeamBots-installatie** (`TB_KNOWLEDGE_REPO`, `<org>/<project>/<repo>` in Azure DevOps; voor ICT Group `ictnv/Center of Innovation/teambots-knowledge`), met **per project een branch** `project/<id>-<slug>`. De naam wordt bij de eerste sync vastgelegd in `Project.knowledge_branch`, zodat hernoemen van het project hem niet verandert.
- **Herstel bij het starten:** voor de eerste beurt van een project (per proces), en altijd als `/workspace/knowledge/.git` ontbreekt, haalt TeamBots de projectbranch op en zet hem in `/workspace/knowledge`. Bestaat de branch nog niet, dan maakt TeamBots hem aan met wat de projectcomputer heeft. Bestanden die een nieuwe computer al had, blijven staan en gaan mee in de volgende commit.
- **Back-up na elke wijziging:** na elke beurt van een bot en na elke skill-wijziging in de app plant TeamBots een sync (debounce 20 s, dus wijzigingen kort na elkaar worden één push). De sync legt wat nog niet vastgelegd is vast als commit van *TeamBots*, voegt een nieuwere remote branch samen (nooit force-push) en pusht naar de projectbranch. Mislukt het, dan logt TeamBots dat en probeert het na 5 minuten opnieuw (max. 3 keer; daarna bij de volgende beurt). Een bot wacht nooit op een push.
- **TeamBots doet de git, niet de projectcomputer.** TeamBots kiest de branch (gecontroleerd: `project/<eigen id>…`), en geeft het DevOps-token van de persoon wiens beurt of wijziging het was alleen via stdin aan de netwerkcommando's. Die draaien in een verse tijdelijke repo, nooit in de kennisbank zelf (waarvan een bot `.git/config` kan aanpassen). Er staat geen remote en geen token op de projectcomputer. Een project komt dus nooit bij de branch van een ander project, en een bot kan de remote niet zelf benaderen.
- **Geen gedeelde skills** (een `shared`-branch) en geen skills over projecten heen: bewust uitgesteld.
- **Leeg `TB_KNOWLEDGE_REPO`:** geen sync (tests, zelf gehoste installaties zonder DevOps).

## Gevolgen
- Wie een beurt start of een skill wijzigt, heeft schrijfrechten op de repo nodig. Zonder rechten (of zonder DevOps-login, bijv. alleen GitHub) mislukt die sync stil; de volgende beurt van iemand anders neemt de wijzigingen mee.
- Iedereen met leesrechten op de repo ziet alle projectbranches. Geef die rechten dus alleen aan beheerders; leden van een project zien hun kennisbank via de app.
- Twee plekken die tegelijk dezelfde regel van hetzelfde bestand wijzigen, geven een merge-conflict: de sync stopt dan (lokaal blijft alles staan) en logt het. Dat is zeldzaam, want alleen de eigen projectcomputer schrijft naar de branch.
- Herstel na een verloren schijf: niets te doen; de eerste beurt zet alles terug, met historie.
