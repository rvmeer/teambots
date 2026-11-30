# Werkitems en issues bij chats

Een chat kan gekoppeld zijn aan een Azure DevOps-werkitem of een GitHub-issue; de status van het item volgt dan de pull requests. Ontwerpkeuzes: [besluit 029](../decisions/026-chats-en-werkitems.md).

## Koppelen
- **Chatmenu ⋯ → Instellingen… → Werkitems** (GitHub: Issues): lijst met gekoppelde items (status, PR's, fout) en een veld om te koppelen: `AB#123`, `123`, of de link; op GitHub `repo#12`, `#12` (bij één repo) of de link. Ontkoppelen kan daar ook. Elk lid mag het; niet in een gearchiveerde chat.
- **Nieuwe chat → Of vanuit een werkitem**: opent de chat die al aan dat item hangt, of maakt een chat met de naam `AB#123 <titel>` en koppelt die.
- **Bots** met repo-toegang hebben de tool `link_work_item` (geen goedkeuring: leest alleen, met het token van de aanspreker).
- Het item wordt bij het koppelen gelezen met het token van wie koppelt; wat je niet kunt zien, kun je niet koppelen.
- In de chatkop staat per item een chip `AB#123 · Committed` (groen als klaar, oranje bij een fout; tooltip met titel, PR's en fout). Koppelen en statuswijzigingen verschijnen als grijze melding in de chat (berichtsoort `notice`; bots zien die niet).

## Status bijwerken
Elke 10 minuten (`workitems.sync_loop`) voor alle items die nog niet klaar zijn, met het token van wie koppelde:
- **Azure DevOps**: het item met relaties, de laatste 100 PR's van het project, de staten van het werkitemtype. PR's tellen als ze aan het item gekoppeld zijn (ArtifactLink) of `AB#<id>` noemen in titel, beschrijving of branch.
  - Open PR en item in categorie *Proposed* → eerste staat in *InProgress*.
  - Geen open PR en minstens één gemerged → eerste staat in *Completed* (Done). Dan niet meer gevolgd.
  - Item zelf al in *Completed* of *Removed* → niet meer gevolgd.
  - Bij een wijziging: `System.History` krijgt "TeamBots: status naar X, PR n gemerged. Chat: <link>".
- **GitHub**: het issue en per gekoppelde repo de laatste 100 PR's; PR's in dezelfde repo met `#n`, of `repo#n`. Geen open PR en minstens één gemerged → comment en issue dicht (`state_reason: completed`). GitHub kent geen "in behandeling".
- Fouten (token verlopen, geen rechten, overgang geweigerd) komen op de koppeling (`sync_error`) en het item blijft gevolgd.

## Notities bij het item
De tool `work_item_note` (chat- en coding-bots met repo-toegang; niveau `default`: vraagt goedkeuring tenzij de bot "Commando's automatisch goedkeuren" aan heeft, anders dan `scm_api`-schrijfacties en `scm_push`, die altijd vragen; max 4000 tekens) zet een korte samenvatting bij de gekoppelde items van de chat: een besluit, of wat een merge opleverde. Azure DevOps: in de geschiedenis (`System.History`, tekst ge-escaped); GitHub: een comment. TeamBots voegt toe namens wie en een link naar de chat; het hele verhaal blijft in de chat. Optioneel `ref` voor één item. In de chat komt een melding.

## Archiveren
Wordt een chat gearchiveerd terwijl een gekoppeld item nog openstaat, dan meldt de chat dat (sluiten, ontkoppelen of terughalen). Het item blijft gevolgd: een latere merge zet het nog steeds op Done.

## Wekelijks rapport
De tool `work_item_report` (`app/workitem_report.py`, alleen lezen, geen goedkeuring) geeft een markdown-rapport over het hele project, met het token van wie de bot aanspreekt:
- koppelingen die niet bijgewerkt konden worden;
- gearchiveerde chats met een open item;
- PR's die in de periode (`days`, standaard 7) gemerged zijn en naar een item verwijzen dat nog openstaat (Azure DevOps: PR-koppeling of `AB#<id>`; GitHub: `#n`);
- open items die 30 dagen niet veranderden: de gekoppelde items en in Azure DevOps ook de items met `tag` (bijv. `TeamBots`);
- drukke chats (15+ berichten in de periode) zonder item, alleen als suggestie.

Een geplande opdracht ([geplande-opdrachten](../decisions/025-geplande-opdrachten.md)) vraagt een bot er elke maandag om, zodat het rapport in de chat komt.

## Instructies voor bots
Bots met repo-toegang krijgen een sectie *Work items of this chat* (of de tip om `link_work_item` te gebruiken als de chat over één feature of bug gaat): `AB#<id>` in commits en PR-beschrijving en `workItemRefs` bij het maken van de PR; op GitHub `Closes #<n>`. De status zetten ze niet zelf. Na een besluit of merge schrijven ze een korte notitie met `work_item_note`.

## Roadmap
De roadmap staat alleen in Azure DevOps (Epic 333053, tag `TeamBots`); de README en [voorstellen.md](voorstellen.md) verwijzen ernaar en houden geen eigen lijst bij.

## API
- `POST /api/chats/{id}/work-items` `{ref}` → het item; `DELETE /api/chats/{id}/work-items/{item_id}`.
- `POST /api/projects/{id}/work-item-chat` `{ref}` → de (nieuwe) chat.
- `GET /api/projects/{id}/chats` geeft per chat `work_items` (`label, title, state, url, done, prs, error`).
