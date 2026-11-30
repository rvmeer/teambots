# Werkitems en issues bij chats

Een chat kan gekoppeld worden aan een Azure DevOps-werkitem of een GitHub-issue. De chat blijft de plek van het overleg; het item zegt kort wat er gebouwd wordt en hoe ver het is. TeamBots houdt de status van het item zelf bij aan de hand van de pull requests, zet bij een besluit of merge een korte notitie bij het item, en maakt wekelijks een rapport van wat achterloopt. Voor teams met een gekoppelde repo die hun roadmap in DevOps of GitHub bijhouden. Ontwerpkeuzes: [besluit 026](../decisions/026-chats-en-werkitems.md).

## Waarom

De aanleiding (chat #62 *chats versus work items in azure of issue in github*, berichten 7259 en 7272): de werkitems liepen achter. Het werk gebeurt in de chats en op `main`, de items werden daarna met de hand bijgewerkt. Van de 19 items onder het roadmap-Epic stonden er 13 op New, en de roadmap stond op twee plekken (README en DevOps) die met de hand gelijk moesten worden gezet.

Gekozen is **niet kiezen tussen chat en item, maar ze koppelen en het systeem de status laten bijhouden**:

| | Chat | Werkitem / issue |
|---|---|---|
| Waarvoor | overleg, uitzoeken, besluiten, bots aan het werk zetten | wat er gebouwd wordt en waarom, de status, de roadmap |
| Hoe gedetailleerd | alles | kort: doel, besluiten, links |
| Wie werkt het bij | mensen en bots | TeamBots, aan de hand van de PR's |

Besluiten van de productowner (@koen, bericht 7325):
- **Direct naar Done na de merge**, zonder tussenstap waarin een mens het item afsluit.
- **Niet elke chat krijgt een item.** Kleine vragen (zoals "Menu kwijt") zijn te klein voor een eigen item.
- **OKR-items vallen buiten TeamBots** en worden niet aangeraakt.

Verdere afwegingen ([besluit 026](../decisions/026-chats-en-werkitems.md)):
- **Alleen precieze verwijzingen tellen.** In Azure DevOps telt een losse `#123` niet, want dat is in TeamBots vaak een chatnummer; alleen `AB#123` of de PR-koppeling van het item.
- **Periodiek opvragen, geen service hooks**: service hooks vragen projectbeheerrechten. Dezelfde keuze als bij de herleidbaarheid ([besluit 029](../decisions/029-herleidbaarheid.md)).
- **Met het token van wie koppelde** ([besluit 004](../decisions/004-handelen-namens-de-aanspreker.md)): TeamBots ziet en wijzigt alleen wat die persoon mag.
- **Eén roadmap**, alleen in Azure DevOps (Epic 333053, tag `TeamBots`).
- **Besluiten terugschrijven, kort**: het item krijgt een samenvatting met een link naar de chat; het hele verhaal blijft in de chat.

## Wat het doet

### Koppelen vanuit een chat
1. In het chatmenu **⋯** > **Instellingen…** staat **Werkitems** (GitHub: **Issues**), alleen als het project een repo-koppeling heeft.
2. Het venster toont de gekoppelde items met titel, staat, PR's en eventuele fout, elk met **Ontkoppelen**.
3. In het veld typ je het item:

| Provider | Geldige invoer | Opgeslagen als |
|---|---|---|
| Azure DevOps | `AB#123`, `#123`, `123`, of een link met `_workitems/edit/123` | `123` |
| GitHub | `repo#12`, `owner/repo#12`, `#12` of `12` (alleen bij één gekoppelde repo), of de link naar het issue | `repo#12` |

4. TeamBots leest het item met jouw token. Kun je het niet zien, dan kun je het niet koppelen. Een GitHub pull request is geen issue en wordt geweigerd.
5. In de chat verschijnt een grijze melding "<naam> koppelde [AB#123 titel](link) aan deze chat." (bij een bot: "<bot> namens <persoon> koppelde ...").

### Een chat openen vanuit een item
In **Nieuwe chat** staat het veld **Of vanuit een werkitem** (GitHub: issue). Is er al een (niet verwijderde) chat aan dat item gekoppeld, dan opent die (de oudste). Anders maakt TeamBots een chat met de naam `AB#123 <titel>` (GitHub: `repo#12 <titel>`, max 80 tekens) en koppelt die.

### In de chat
- In de chatkop staat per item een chip `AB#123 · Committed`. Groen als het item klaar is, oranje als bijwerken mislukte. De tooltip toont titel, staat, de PR's (open, gemerged, afgebroken) en de fout. Een klik opent het item.
- Koppelen, ontkoppelen, statuswijzigingen, notities en "niet meer gevolgd" verschijnen als grijze melding (berichtsoort `notice`). Bots zien die meldingen niet in hun geschiedenis.

### Status bijwerken
Elke 10 minuten bekijkt TeamBots alle gekoppelde items die nog gevolgd worden, met het token van wie koppelde.

**Azure DevOps**
1. Het item wordt gelezen met zijn relaties, plus de laatste 100 PR's van het DevOps-project en de staten van het werkitemtype (met hun categorie).
2. Een PR telt mee als hij aan het item gekoppeld is (relatie `ArtifactLink` naar `PullRequestId`) of `AB#<id>` noemt in titel, beschrijving of branchnaam.
3. Daarna:

| Situatie | Wat TeamBots doet |
|---|---|
| Item staat al in categorie *Completed* of *Removed* | Niet meer volgen |
| Minstens één PR gemerged en geen PR meer open | Naar de eerste staat in categorie *Completed* (Scrum: Done); daarna niet meer volgen |
| Een PR open en het item in categorie *Proposed* | Naar de eerste staat in categorie *InProgress* (Scrum: Committed) |
| Anders | Alleen de PR-lijst bijwerken |

4. Bij een statuswijziging krijgt het item in de geschiedenis (`System.History`) de regel "TeamBots: status naar X, PR n gemerged. Chat: <link>", en de chat een melding "[AB#123 titel] staat nu op **Done**: PR n gemerged."

**GitHub**
1. Het issue wordt gelezen, plus per gekoppelde repo de laatste 100 PR's.
2. Een PR telt mee als titel of beschrijving `#12` noemt (in dezelfde repo) of `repo#12`.
3. Is het issue al dicht, dan wordt het niet meer gevolgd. Is minstens één PR gemerged en geen meer open, dan krijgt het issue een comment ("TeamBots: gesloten, PR n gemerged. Chat: ...") en gaat het dicht met `state_reason: completed`. GitHub kent geen "in behandeling"; een open PR verandert dus niets aan het issue.

### Notities bij het item
Bots met repo-toegang hebben de tool `work_item_note`. Na een besluit of een merge schrijven ze daarmee een korte samenvatting (max 4000 tekens) bij de gekoppelde items van de chat, of met `ref` bij één item:
- Azure DevOps: in de geschiedenis (`System.History`; de tekst wordt ge-escaped, regeleinden worden `<br>`), met "<bot> namens <persoon>, chat #id naam" als link.
- GitHub: een comment met dezelfde ondertekening.

In de chat komt "<bot> namens <persoon> schreef een notitie bij AB#123." De notitie gaat op naam van wie de bot aansprak.

### Instructies voor bots
Bots met repo-toegang krijgen in hun instructies:
- zonder gekoppeld item: "When it is about one, link it with link_work_item ... Small questions need none";
- met items: de lijst met staat, en de opdracht om `AB#<id>` in commits en PR-beschrijving te zetten en het item bij het maken van de PR te koppelen (`workItemRefs`), of op GitHub `Closes #<n>` in de PR. De status zetten ze niet zelf. Na een besluit of merge schrijven ze een notitie met `work_item_note`.

De tool `link_work_item` koppelt namens de aanspreker en geeft de instructies voor dat item meteen terug.

### Archiveren
Wordt een chat gearchiveerd terwijl een gekoppeld item nog openstaat, dan zet TeamBots meteen een melding in de chat: "Gearchiveerd terwijl [AB#123 ...] (Committed) nog openstaat. Is het klaar, sluit het dan; anders ontkoppelen of de chat terughalen." Het item blijft gevolgd: een latere merge zet het nog steeds op Done.

### Wekelijks rapport
De tool `work_item_report` (`days`, standaard 7, tussen 1 en 90; `tag`, alleen Azure DevOps) geeft een markdown-rapport over het hele project, gelezen met het token van wie de bot aanspreekt. Secties, elk met maximaal 20 regels:

1. **Koppelingen die niet bijgewerkt konden worden**, met de fout.
2. **Gearchiveerde chats met een open item** (sluiten of ontkoppelen?).
3. **Gemergde PR's (laatste n dagen) met een open item**: Azure DevOps via PR-koppeling of `AB#<id>` (max 50 PR's bekeken); GitHub via `#n`.
4. **Open items die 30 dagen niet veranderden**: de gekoppelde items, en in Azure DevOps ook de items met de opgegeven tag.
5. **Drukke chats zonder item**: niet-gearchiveerde chats zonder koppeling met 15 of meer tekstberichten in de periode, alleen als suggestie.

Een geplande opdracht ([besluit 025](../decisions/025-geplande-opdrachten.md)) vraagt in het Teambots-project elke maandag om 09:00 een bot om dit rapport, met `days=7` en `tag=TeamBots`, en maximaal drie voorstellen zonder zelf items te wijzigen (chat #62, berichten 7729 en 8612).

## Regels en randgevallen

- **Wie mag**: elk lid koppelt en ontkoppelt. Koppelen kan niet in een gearchiveerde chat (409 "Deze chat is gearchiveerd"; in het venster is het veld uitgeschakeld). Ontkoppelen kan wel.
- **Zonder repo-koppeling**: het menu-item ontbreekt; de API geeft 400 "dit project is niet aan Azure DevOps of GitHub gekoppeld".
- **Ongeldige invoer** (400): "geen Azure DevOps-werkitem: … (gebruik AB#123, 123 of de link)", "geen GitHub-issue: … (gebruik repo#12 of de link)", "welke repo? Schrijf repo#12; gekoppeld: …", "x hoort niet bij dit project".
- **Geen toegang** (400): "niet gevonden, of je hebt er geen toegang toe" of "geen toegang met jouw account". Is je token verlopen, dan 401 en moet je opnieuw inloggen.
- **Dubbel koppelen** van hetzelfde item aan dezelfde chat geeft de bestaande koppeling terug. Hetzelfde item kan wel aan meerdere chats hangen.
- **Fouten bij bijwerken** (token verlopen, geen rechten, overgang geweigerd) komen op de koppeling (`sync_error`, oranje chip). Het item blijft gevolgd; bij een verlopen token tot de persoon die koppelde opnieuw inlogt.
- **Meerdere PR's**: het item gaat naar Done zodra er minstens één gemerged is en er geen meer open staat. Komt er daarna nog een PR, dan moet iemand het item met de hand terugzetten.
- **Verwijderde chat** of gewijzigde repo-koppeling van het project: de koppeling wordt niet meer gevolgd, met de fout "chat of projectkoppeling bestaat niet meer".
- **Twee app-processen tijdens een uitrol**: een item dat in de laatste 5 minuten bijgewerkt is, wordt overgeslagen (`CLAIM_SECONDS`), zodat het niet dubbel gebeurt.
- **Goedkeuring**: `link_work_item` en `work_item_report` lezen alleen en vragen geen goedkeuring. `work_item_note` schrijft en vraagt goedkeuring, tenzij de bot "Commando's automatisch goedkeuren" aan heeft (niveau `default`); alleen als de server `TB_APPROVALS=1` heeft.

## Waar in de code

- `app/workitems.py`: `parse_ref`, `fetch_item`, `link`, `unlink`, `find_chat`, `notice`, `archived_notice`, `add_note` (`NOTE_MAX`), `prompt`, `sync_item`, `sync_all`, `sync_loop` (`SYNC_SECONDS = 600`), `_claim` (`CLAIM_SECONDS = 300`), `PR_SCAN = 100`, `_mentions`.
- `app/workitem_report.py`: `report`, `STALE_DAYS = 30`, `BUSY_MESSAGES = 15`, `MAX_PRS = 50`, `MAX_LINES = 20`.
- `app/scm/tools.py`: tools `link_work_item`, `work_item_note`, `work_item_report`; `scm_approval_policy`.
- `app/api/chats.py`: `POST /api/chats/{id}/work-items` `{ref}`, `DELETE /api/chats/{id}/work-items/{item_id}`, `POST /api/projects/{id}/work-item-chat` `{ref}`; `chat_out` geeft per chat `work_items` (`id, ref, label, title, state, url, done, prs, error`).
- `app/db.py`: `ChatWorkItem` (`project_id`, `chat_id`, `provider`, `ref`, `title`, `state`, `url`, `prs`, `linked_by`, `synced_at`, `sync_error`, `done_at`).
- `app/main.py`: start van `workitems.sync_loop`.
- `app/static/app.js`: `workItemChips`, `workItemsDialog`, `newChatDialog`, `chatMenu`.
- Plan: [../plans/chats-en-werkitems.md](../plans/chats-en-werkitems.md).

## Geschiedenis en bronnen

| Commit | Datum | Onderwerp |
|---|---|---|
| `fe55d73` | 28-11 | Chats koppelen aan werkitems/issues; status volgt de PR's (stap 1 en 2, PR 97817) |
| `e0d5175` | 28-11 | Notities, wekelijks rapport, roadmap alleen in DevOps (stap 3 t/m 5, PR 97819) |

Chats: #62 *chats versus work items in azure of issue in github* (7259, 7272, 7325, 7647, 7729, 8612, 8616), #60 *Chat en pr en berichten en agent relateren* (6972, 7152; de herleidbaarheid waar stap 6 op wacht), #13 *roadmap* (roadmap met de hand gelijkgezet, PR 97773).

## Open punten

- **PR's die alleen documentatie wijzigen tellen mee.** Het eerste weekrapport (30-11, chat #62 bericht 8616) meldde een gemergde PR 97773 bij twee items die nog niet af zijn; die PR raakte alleen de README. Voorgesteld: zulke PR's niet laten meetellen voor de status, anders gaan items onterecht naar Done. Niet gebouwd; wacht op een besluit.
- **Stap 6 van het plan**: de koppeling opnemen in `TurnLink` zodra de herleidbaarheid (stap 2 van [besluit 029](../decisions/029-herleidbaarheid.md)) er is, zodat beurt → PR → item te volgen is. Niet gebouwd.
- **Item aanmaken vanuit een chat** stond in het advies (bericht 7272: "of vanuit een chat een item aanmaken"). Er is geen knop; een bot kan het item maken met `scm_api` en daarna `link_work_item` gebruiken.
- **Alleen de laatste 100 PR's** per DevOps-project of GitHub-repo worden per ronde bekeken (plus de PR's die aan het item gekoppeld zijn). Een verwijzing in een oudere PR wordt gemist.
- **Status terug** na een latere PR gebeurt niet automatisch; een Done-item wordt niet meer gevolgd.
- **Nummering besluit**: het bestand heet `026-chats-en-werkitems.md` maar de kop zegt "Besluit 029", en 029 is ook de herleidbaarheid. De vorige versie van deze spec linkte als "besluit 029" naar 026. Hier is 026 aangehouden, volgens de bestandsnaam en de README van de besluiten.
