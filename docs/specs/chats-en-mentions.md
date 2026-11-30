# Chats en mentions

## Chats
- Elke chat is volledig zichtbaar voor alle leden. Chats kunnen gearchiveerd en verwijderd worden. Archiveren stopt lopende beurten; verwijderen ruimt ook de worktrees op, behalve die met niet-gecommitte wijzigingen.
- **Markdown** voor mensen en bots: koppen, lijsten, tabellen, citaten, codeblokken, vet/cursief/doorhalen, links. Plakken van tekst en emoji wordt goed weergegeven.
- **Afbeeldingen**: `![beschrijving](/workspace/pad.png)` toont PNG/JPG/GIF/WebP van de projectcomputer, alleen voor leden. Plakken of slepen uploadt en voegt de verwijzing in.
- **Links naar bestanden**: `[naam](/workspace/pad.drawio)` opent draw.io; `.md`-links (en `docs/x.md:12` als tekst) openen **Documenten**; andere `/workspace`-links worden een 📄-link naar de Bestanden-pagina (PR 97709); zie [app-en-ui.md](app-en-ui.md).
- **Resultaat** (optioneel, één per chat): het bestand dat de chat oplevert en bijhoudt, zoals een kostenoverzicht, documentatie of een diagram. Titel, pad in `/workspace` en een opdracht (wat erin moet, waar de gegevens vandaan komen). Staat als 🎯-pin in de chatkop en opent zoals een link in de chat (`.drawio` in de editor, `.md` in Documenten, de rest in Bestanden). Instellen via het chatmenu → *Resultaat…* (elk lid) of door een bot met `deliverable_set`, ook ongevraagd als hij ziet dat de chat iets oplevert (goedkeuringskaart tenzij de bot auto-approve heeft). Elke botbeurt in de chat krijgt titel, pad en opdracht in de prompt en werkt het bij als zijn werk het raakt; een bestand onder `repos/<repo>/` via branch en PR. Code: `app/deliverables.py`; plan: [chat-resultaat.md](../plans/chat-resultaat.md).
- **Archiveren** mag iedereen, **verwijderen** alleen toevoeger en eigenaar: [besluit 016](../decisions/016-archiveren-en-verwijderen.md).

## Mentions
- `@bot` (van een persoon of een bot) start een beurt van die bot. `@persoon` start geen bot maar markeert het bericht.
- **Badges**: een mention of een goedkeuringskaart voor jou geeft een rode badge met aantal op de chat, op het project in de projectkiezer en in de tabtitel, tot je de chat opent. Live voor het open project, andere projecten elke minuut.
- **Vragen**: een bot die informatie mist vraagt `@persoon` met de passende rol. Diens volgende bericht in die chat (binnen 72 uur) gaat terug naar de bot, tenzij het een andere bot of persoon noemt. Zie [besluit 004](../decisions/004-handelen-namens-de-aanspreker.md).
- **Automatische @mention (beta)**: zie [besluit 009](../decisions/009-automatische-mention.md). Standaard uit; werkt alleen als de server `TB_ROUTER_MODEL` heeft, en een eigenaar zet het per project aan. Overgeslagen als de auteur een open vraag van een bot in die chat heeft. Automatisch toegevoegde mentions zijn gestippeld met de zekerheid als tooltip; bij twijfel een keuzebalk "Bedoelde je @…?". Bij het eerste bericht van een chat komt die keuzebalk altijd (3 opties, zonder drempel).
