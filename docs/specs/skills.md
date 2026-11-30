# Skills

Stappenplannen voor taken die terugkomen, centraal per project en per bot te kiezen. Ontwerp: [besluit 033](../decisions/033-skills-per-bot.md).

## Opslag
- `/workspace/knowledge/skills/<naam>/SKILL.md` op de projectcomputer, in de git-repo `/workspace/knowledge` (de app maakt die aan bij de eerste skill).
- Naam: kleine letters, cijfers en `-`, max 63 tekens. Het bestand begint met frontmatter:
  ```
  ---
  name: deploy-teambots
  description: Eén regel: wat de skill doet en wanneer je hem gebruikt (max 300 tekens)
  ---
  ```
  daaronder de stappen in markdown, samen max 20.000 tekens.
- Elke wijziging is een commit: auteur de persoon, of `<bot> (bot)` `<handle>@teambots.local` met `Requested-by: <persoon>`. Bericht bv. `Koen past skill deploy-teambots aan`.
- Versie = sha256 van het bestand. Aanpassen, hernoemen en verwijderen sturen de versie mee; bij een andere versie volgt 409 met `author`, `date` en `diff` van de laatste wijziging (of de niet-vastgelegde diff als iemand het bestand buiten git veranderde).

## Wie heeft welke skill
- `BotSkill(bot_id, skill_name)`. Een nieuwe bot heeft geen skills.
- Bestaande bots (van voor deze feature) krijgen eenmalig alle skills die het project dan heeft (`Bot.skills_pending_all`, uitgevoerd de eerste keer dat de app de skills van het project leest).
- Een skill die een bot maakt met `skill_manage`, wordt aan die bot gekoppeld. Hernoemen en verwijderen werken de koppelingen bij.

## Prompt en tools
- `## Skills` in de systeemprompt van elke bot (chat en coding): de regels (skills eerst, een fout in een skill meteen herstellen, `@skill:NAAM`) en per skill van de bot `- naam: beschrijving`. Zonder skills: "You have no skills yet."
- `@skill:NAAM` in het bericht dat de beurt start: de volledige tekst staat in die beurt in de prompt onder `## Skills requested in this message`, als de bot die skill heeft; anders een korte melding.
- `use_skill(name)`: de tekst met de versie, alleen voor eigen skills. Goedkeuring: never.
- `skill_manage(action, name, description, body, version)`: `create` (wordt van de bot), `update` (eigen skill, met versie; beschrijving blijft als die leeg is), `delete` (eigen skill, met versie). Goedkeuring: default, zoals `write_file`.
- Coding-bots krijgen beide via de bridge (`mcp__teambots__use_skill`, `mcp__teambots__skill_manage`).

## API
| Methode | Pad | Wat |
|---|---|---|
| GET | `/api/projects/{id}/skills` | alle skills: `name`, `description`, `version`, `valid`, `bots` |
| GET | `/api/projects/{id}/skills/{naam}` | `description`, `body`, `text`, `version`, `bots` |
| POST | `/api/projects/{id}/skills` | nieuwe skill: `name`, `description`, `body`, `bots` (ids) |
| PUT | `/api/projects/{id}/skills/{naam}` | `description`, `body`, `base_version`, `force` |
| DELETE | `/api/projects/{id}/skills/{naam}?base_version=` | verwijderen, koppelingen weg |
| POST | `/api/projects/{id}/skills/{naam}/rename` | `new_name`, `base_version` |
| GET | `/api/projects/{id}/skills/{naam}/history[/{sha}]` | commits; één commit met diff |
| GET/PUT | `/api/bots/{id}/skills` | de skills van een bot; PUT met `skills` (namen) |

Elk lid van het project mag alles hierboven. Wijzigingen sturen het event `skills`.

## UI
- **Instellingen › Skills:** lijst met naam, beschrijving en bots; *Bewerken* (beschrijving, stappen, bots met deze skill), *Historie* (commits en per commit de diff), ⋯ *Hernoemen* en *Verwijderen*, *Nieuwe skill*. Bij een conflict toont de app wie de skill veranderde en de diff, met *Toch opslaan*.
- **Bot-dialoog:** vinkjes per skill van het project.

## Back-up van de kennisbank
Besluit [034](../decisions/034-kennisbank-sync.md), code `app/knowledge.py`.
- **Remote:** `TB_KNOWLEDGE_REPO` = `<org>/<project>/<repo>` in Azure DevOps (productie: `ictnv/Center of Innovation/teambots-knowledge`). Leeg: geen sync.
- **Branch per project:** `project/<id>-<slug>`, vastgelegd in `Project.knowledge_branch` bij de eerste sync. TeamBots weigert een branch die niet met `project/<eigen id>` begint.
- **Herstel:** voor de eerste beurt van een project (per proces) en altijd als `/workspace/knowledge/.git` ontbreekt. Bestaat de branch niet, dan wordt hij aangemaakt met de inhoud van de projectcomputer.
- **Back-up:** na elke beurt en na elke skill-wijziging in de app, gebundeld (20 s). Losse wijzigingen worden een commit van *TeamBots*; een nieuwere remote branch wordt samengevoegd; daarna push (geen force). Fout: log, opnieuw na 5 min (max. 3 keer), daarna bij de volgende beurt.
- **Rechten:** git draait met het DevOps-token van wie de beurt of wijziging deed, alleen in een tijdelijke repo; op de projectcomputer staan geen remote en geen token.
