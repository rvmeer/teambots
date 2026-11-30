# Besluit 029: chats gekoppeld aan werkitems, status volgt de PR's

- **Status:** gebouwd, stap 1 t/m 5 van het plan (Koen, chat #62, 28-11)
- **Code:** `app/workitems.py`, `app/workitem_report.py`, `ChatWorkItem` in `app/db.py`, endpoints in `app/api/chats.py`, tool `link_work_item` in `app/scm/tools.py`, `workItemChips`/`workItemsDialog` in `app/static/app.js`
- **Spec:** [../specs/werkitems.md](../specs/werkitems.md)

## Context
Werkitems in Azure DevOps (en issues op GitHub) liepen achter: het werk gebeurt in de chats en op `main`, de items werden met de hand bijgewerkt. Van de 19 roadmap-items stonden er 13 op New.

## Besluit
- **Chat en werkitem doen elk iets anders.** De chat is het overleg; het item zegt kort wat er gebouwd wordt en hoe ver het is. Een koppeling verbindt ze, in beide richtingen: vanuit een chat een item koppelen, of vanuit een item een chat openen.
- **Niet elke chat krijgt een item** (Koen). Kleine vragen hebben er geen nodig.
- **De status volgt automatisch uit de PR's**, niemand hoeft hem bij te houden. Een open PR die naar het item verwijst zet het op de eerste staat van categorie *InProgress* (Scrum: Committed); is minstens één PR gemerged en geen meer open, dan gaat het **direct naar Done** (eerste staat van categorie *Completed*; Koen: geen tussenstap). GitHub-issues gaan dicht.
- **Alleen precieze verwijzingen tellen:** in Azure DevOps de PR-koppeling van het item en `AB#123` in titel, beschrijving of branch; op GitHub `#12` of `repo#12` in titel of body van een PR in dezelfde repo. Een losse `#123` telt in Azure DevOps niet, die is vaak een chatnummer.
- **Periodiek opvragen** (elke 10 minuten), geen service hooks: die vragen projectbeheerrechten. Dezelfde keuze als bij de herleidbaarheid.
- **Met het token van wie koppelde** (besluit 004). Is dat verlopen, dan staat de fout op de koppeling (oranje chip) en stopt het bijwerken tot die persoon weer inlogt.
- Elke statuswijziging krijgt een regel in de geschiedenis van het item (GitHub: een comment) met een link naar de chat, en een melding in de chat.
- Een item dat Done, Removed of gesloten is, wordt niet meer gevolgd.

## Gevolgen
- Bots met repo-toegang krijgen in hun instructies welke items bij de chat horen en dat ze `AB#<id>` in commits en PR-beschrijving zetten (en `workItemRefs` bij het maken van de PR), of `Closes #<n>` op GitHub. Ze zetten de status niet zelf.
- Een item met meerdere PR's gaat pas naar Done als er geen PR meer open is. Wie nog een PR verwacht nadat de eerste gemerged is, moet het item zelf terugzetten.
- De OKR-items vallen buiten TeamBots en worden niet aangeraakt (Koen).
- **Besluiten terugschrijven:** bots zetten na een besluit of merge een korte notitie bij het item (`work_item_note`), met link naar de chat. Het item blijft kort, het verhaal staat in de chat.
- **Eén roadmap:** alleen in Azure DevOps (Epic 333053). De README en `docs/specs/voorstellen.md` verwijzen ernaar, zonder eigen lijst of statustabel.
- **Wekelijkse controle:** een geplande opdracht laat een bot elke maandag `work_item_report` draaien: mislukte koppelingen, gearchiveerde chats met open item, gemergde PR's met open item, items die 30 dagen stil liggen, drukke chats zonder item. Een gearchiveerde chat met open item meldt dat ook direct.
- Nog niet gebouwd: de koppeling in `TurnLink` opnemen zodra de herleidbaarheid er is (stap 6 van [../plans/chats-en-werkitems.md](../plans/chats-en-werkitems.md)).
