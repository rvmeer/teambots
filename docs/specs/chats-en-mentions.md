# Chats en mentions

## Chats
- Elke chat is volledig zichtbaar voor alle leden. Chats kunnen gearchiveerd en verwijderd worden (worktrees worden dan opgeruimd, behalve met niet-gecommitte wijzigingen).
- **Markdown** voor mensen en bots: koppen, lijsten, tabellen, citaten, codeblokken, vet/cursief/doorhalen, links. Plakken van tekst en emoji wordt goed weergegeven.
- **Afbeeldingen**: `![beschrijving](/workspace/pad.png)` toont PNG/JPG/GIF/WebP van de projectcomputer, alleen voor leden. Plakken of slepen uploadt en voegt de verwijzing in.
- **Links naar bestanden**: `[naam](/workspace/pad.drawio)` opent draw.io; andere `/workspace`-links worden een 📄-link naar de Bestanden-pagina (PR 97709); zie [app-en-ui.md](app-en-ui.md).
- **Archiveren** mag iedereen, **verwijderen** alleen toevoeger en eigenaar: [besluit 016](../decisions/016-archiveren-en-verwijderen.md).

## Mentions
- `@bot` (van een persoon of een bot) start een beurt van die bot. `@persoon` start geen bot maar markeert het bericht.
- **Badges**: een mention of een goedkeuringskaart voor jou geeft een rode badge met aantal op de chat, op het project in de projectkiezer en in de tabtitel, tot je de chat opent. Live voor het open project, andere projecten elke minuut.
- **Vragen**: een bot die informatie mist vraagt `@persoon` met de passende rol. Diens volgende bericht in die chat (binnen 72 uur) gaat terug naar de bot, tenzij het een andere bot of persoon noemt. Zie [besluit 004](../decisions/004-handelen-namens-de-aanspreker.md).
- **Automatische @mention (beta)**: zie [besluit 009](../decisions/009-automatische-mention.md). Standaard uit; een eigenaar zet het per project aan. Automatisch toegevoegde mentions zijn gestippeld met de zekerheid als tooltip; bij twijfel een keuzebalk "Bedoelde je @…?".
