# Besluit 030: skills centraal per project, per bot te kiezen

- **Status:** gebouwd (Ralf, chat over skills support, 30-11)
- **Code:** `app/skills.py`, `app/api/skills.py`, `BotSkill` en `Bot.skills_pending_all` in `app/db.py`, `renderSkills`/`skillDialog`/`fillSkillPick` in `app/static/app.js`
- **Spec:** [../specs/skills.md](../specs/skills.md)

## Context
Skills (stappenplannen voor taken die terugkomen) bestonden alleen voor de coding-bot: Claude Code las ze via een symlink in `/workspace/.teambots/claude/skills` naar de kennisbank `/workspace/knowledge`. Chatbots zagen ze niet, en per bot kiezen kon niet. Ralf wil bij de bot-instellingen kiezen welke skills een bot heeft, met de skills centraal zodat bots dezelfde skill kunnen delen. Skills zijn projectspecifiek; skills over projecten heen komen later.

## Besluit
- **Opslag: de kennisbank op de projectcomputer.** Een skill is `/workspace/knowledge/skills/<naam>/SKILL.md` (frontmatter `name` en `description`, daaronder de stappen), in de git-repo `/workspace/knowledge`. Eén bron per project, met historie.
- **Koppeling in de database:** `BotSkill(bot_id, skill_name)`. Hernoemen en verwijderen via de app of `skill_manage` passen de koppelingen mee aan.
- **Elke wijziging is een git-commit** met de juiste auteur: de persoon (naam en e-mail), of `<bot> (bot)` met `Requested-by: <persoon>`. Alles draait in één script op de projectcomputer onder één lock (`/workspace/.teambots/knowledge.lock`), zodat bots en mensen nooit door elkaar committen.
- **Conflictcontrole met een versie** (sha256 van het bestand). Wie wijzigt, stuurt de versie mee waarvan hij uitging; is het bestand intussen veranderd, dan volgt een weigering met de laatste auteur en de diff. In de UI kan een persoon dan bewust *Toch opslaan*; een bot moet opnieuw lezen.
- **Een nieuwe bot begint zonder skills.** Bestaande bots krijgen bij de migratie alle skills die het project op dat moment heeft. Omdat de app bij het starten niet in de projectcomputer kijkt, gebeurt dat lui: de kolom `skills_pending_all` is 1 voor bestaande bots, en de eerste keer dat de app de skills van het project leest, koppelt hij alles en zet de vlag uit.
- **Prompt, voor alle bots gelijk:** een sectie `## Skills` met alleen naam en beschrijving van de skills van de bot, en de tools `use_skill` (volledige tekst, alleen eigen skills) en `skill_manage` (maken, aanpassen, verwijderen). `@skill:NAAM` in het bericht dat de beurt start, geeft de volledige tekst direct mee, als de bot die skill heeft.
- **Bots mogen skills beheren:** een skill die een bot maakt, wordt aan hem gekoppeld; aanpassen en verwijderen alleen bij skills die hij heeft. `use_skill` zonder goedkeuring, `skill_manage` met goedkeuring zoals `write_file`.
- **Mensen** maken, bewerken, hernoemen en verwijderen skills onder Instellingen › Skills en kiezen per skill of per bot (bot-dialoog) welke bots hem hebben. Elk lid mag dat, zoals bij bots.
- **Coding-bots via de bridge,** net als de andere TeamBots-tools: `mcp__teambots__use_skill` en `mcp__teambots__skill_manage`, en dezelfde `## Skills`-sectie in de systeemprompt.

## Gevolgen
- De symlink `/workspace/.teambots/claude/skills` moet na de deploy weg, anders ziet Claude Code naast zijn eigen selectie nog alle skills. Dat is een handeling op de projectcomputer, geen code.
- Skills die buiten de app ontstaan (een mens of een hook die direct in `/workspace/knowledge/skills` schrijft) zijn aan geen bot gekoppeld tot iemand ze aanvinkt; de lijst toont *geen bot*.
- Kan de app de kennisbank niet lezen (projectcomputer start nog), dan krijgt de bot die beurt geen skills; de migratie wacht dan tot een volgende keer.
- Terugdraaien gaat met git (`git revert`); een knop daarvoor is er nog niet.
- Buiten scope: skills over projecten heen. Het model (naam per project) laat ruimte voor een gedeelde bibliotheek later.
