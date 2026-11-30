# Besluit 032: bots wachten niet op builds, TeamBots wekt ze

- **Status:** genomen en gebouwd (Ralf, 30-11-2026)
- **Code:**
  - `app/coding.py`: de regel in de systeemprompt en de PreToolUse-hook `NO_WAIT_HOOK`;
  - `app/prwatch.py`: PR's volgen en de bot wekken;
  - `app/scm/tools.py`: elke `scm_api`-call gaat langs `prwatch.note_api_call`;
  - `app/db.py`: `PrWatch`;
  - `app/main.py`: de lus;
  - `app/static/app.js`: het label 🔔 *PR*.

## Probleem
Een coding-bot zette autocomplete op een PR en draaide daarna in zijn beurt `sleep 290` en `sleep 420` (op de achtergrond) om op de build te wachten. De PR was allang gemerged. Voor het team leek de bot te hangen, en een nieuw bericht aan de bot brak die beurt af. Onze eigen teamgeheugen-notitie raadde dit wachten zelfs aan.

## Besluit
1. **Niet wachten.** De systeemprompt van coding-bots verbiedt wachten op builds, pipelines, deploys en autocomplete. Geen `sleep` en geen polling langer dan 30 s (`MAX_WAIT_SECONDS`), ook niet op de achtergrond. De bot meldt dat autocomplete aan staat en beëindigt zijn beurt.
2. **Afdwingen met een hook.** Elke run krijgt `--settings <run>/settings.json` met een PreToolUse-hook op Bash. Die weigert `sleep` boven de grens en `tail -f /dev/null`, en geeft de bot de reden mee. Hooks uit de projectconfig blijven werken, want Claude Code voegt de instellingen samen.
3. **Wekken bij een gebeurtenis.**
   - **Volgen:** een `scm_api`-POST/PATCH/PUT die een open PR aanmaakt of wijzigt (bijvoorbeeld autocomplete aanzetten) maakt een `PrWatch` voor die bot en chat. Per PR is er één watch; de laatste bot die de PR aanraakte, wordt gewekt.
   - **Controleren:** elke 60 s bekijkt TeamBots de open watches, met het token van de persoon voor wie de bot werkte (004).
   - **Gebeurtenissen:**
     - *Gemerged:* één wekbericht, daarna wordt de PR niet meer gevolgd.
     - *Mislukte build:* één wekbericht per build. Bij Azure DevOps telt de laatste build van `refs/pull/<id>/merge`, bij GitHub een mislukte check-run op de head-commit. Na 5 keer stopt het wekken.
     - *Afgebroken PR of 7 dagen oud:* de PR wordt niet meer gevolgd, zonder wekbericht.
   - **Het wekbericht** werkt zoals een geplande opdracht (029). Het is een bericht van die persoon met `@bot` ervoor en het label 🔔 *PR*. De bot ziet het als "automatisch bericht van TeamBots". Loopt de bot in die chat nog, dan schuift het wekbericht naar een volgende ronde, zodat het de lopende beurt niet afbreekt.

## Niet gekozen
- **Wachten op de deploy na de merge:** dat is projectspecifiek, want het hangt van de pipeline af. De bot hoort dat bij de merge en kan erover rapporteren.
- **Service hooks van Azure DevOps of GitHub-webhooks:** daarvoor zijn een publiek endpoint en per-project configuratie nodig. Pollen met het token van de persoon past bij de werkitem-sync (026).

## Nog open
Een vangnet voor een beurt die lang alleen wacht, en een stopknop per lopende beurt (punten 4 en 5 uit de chat van 30-11).
