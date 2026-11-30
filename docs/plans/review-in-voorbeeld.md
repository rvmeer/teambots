# Review in het Voorbeeld: selecteren, rechtermuisknop, opmerking met @persoon en @bot

Datum: 2026-11-30
Status: gebouwd (akkoord Koen 2026-11-30: draden onder het blok, bots na elkaar, geen mail)

## Waarom

Opmerkingen kunnen nu alleen in **Bron**: `+` in de kantlijn per regel (shift-klik voor een bereik), met één
bot uit een dropdown. Een document review je liever in **Voorbeeld**, zoals in Word of Google Docs: tekst
selecteren, rechtermuisknop, *Opmerking*. En in de opmerking zelf bepalen wie er iets mee moet:
`@ruud kijk jij hiernaar, @code maak dit korter`.

## Gebruikerservaring

### 1. Selecteren en opmerking maken

- Selecteer in Voorbeeld een stuk tekst (een woord, een zin, of over meerdere alinea's heen).
- **Rechtermuisknop** op de selectie toont een klein eigen menu: **💬 Opmerking** en **Kopiëren**.
  Zonder selectie verschijnt het gewone browsermenu.
- Op telefoon en tablet bestaat geen rechtermuisknop: na het selecteren zweeft er een knopje **💬** bij de
  selectie. Sneltoets op desktop: **Ctrl+Alt+M**.
- Het opmerkingenvak opent direct onder het blok (alinea, lijstpunt, tabelrij) waar de selectie eindigt,
  met de geselecteerde tekst als citaat erboven: *"Wat al klaar is"*.

### 2. @persoon en @bot door elkaar

- Het vak heeft **@-aanvulling**: typ `@` en kies uit mensen én bots van het project (zelfde lijst, bots met
  een bot-icoon). De bot-dropdown en de knop *Vraag aan bot* vervallen; er is één knop **Plaatsen**
  (Ctrl+Enter). Wat er gebeurt hangt af van wie je noemt:
  - **Geen @**: een notitie voor het team, zoals nu *Opmerking*.
  - **@persoon**: die persoon krijgt een melding (rode badge) en de opmerking staat in de documentchat met
    een link die het document op die plek opent.
  - **@bot**: de bot verwerkt de opmerking direct in het bestand, zoals nu *Vraag aan bot* (snapshot,
    documentchat, goedkeuringen, antwoord en *Ongedaan maken* onder de opmerking).
  - **Gemengd** (`@ruud @code ...`): beide. De bot krijgt de hele opmerking, dus ook dat Ruud meekijkt.
- Bij meerdere bots in één opmerking werken ze **na elkaar** (de tweede wacht tot de eerste klaar is), zodat
  ze niet tegelijk hetzelfde bestand bewerken. Elke bot krijgt een eigen snapshot en eigen *Ongedaan maken*.
- In een reactie in een bestaande draad werkt hetzelfde: `@code doe toch maar de kortere versie`.
- Bij alleen-lezen bestanden (repos zonder worktree) mag je wel opmerkingen en @personen plaatsen; een @bot
  krijgt de melding "bewerk in een worktree" met de knop *Bewerken in worktree*.

### 3. Opmerkingen zien in Voorbeeld

- De geselecteerde tekst krijgt een gele markering; open opmerkingen tonen een 💬-teller in de rechterkantlijn
  van het blok. Klik op de markering of teller: de draad klapt open onder het blok (zelfde draad-weergave als
  in Bron, dus antwoord van de bot, goedkeuren, afronden, heropenen).
- Bron en Voorbeeld tonen dezelfde opmerkingen; een opmerking uit Bron (hele regels) markeert in Voorbeeld het
  hele blok.
- Verouderde en afgeronde opmerkingen staan zoals nu onderaan.

## Hoe het werkt

### Van selectie naar regels

`md()` weet nu niet uit welke bronregels een blok komt. We geven `mdBlocks` een optie `{ lines: true }`
(alleen gebruikt door Documenten, chat blijft gelijk) die elk blok een `data-ls`/`data-le` (eerste en laatste
bronregel) geeft: koppen, alinea's, lijstpunten, tabelrijen, citaten en codeblokken. `md()` houdt daarvoor de
regelverschuiving bij over de fenced-code-splitsing heen.

Bij een selectie zoeken we via `Range.startContainer`/`endContainer` het dichtstbijzijnde blok met `data-ls`,
en zo `line_start`/`line_end`. Daarmee past de opmerking in het bestaande model en blijft het meebewegen met
de tekst (`docAnchor` op `quote`) gewoon werken.

### Het precieze stuk tekst

Nieuw veld `excerpt` op `DocComment` (de geselecteerde tekst, max 1000 tekens). Gebruikt voor:

- de markering in Voorbeeld: binnen de blokken van de opmerking zoeken we `excerpt` in de tekst en markeren
  met de CSS Custom Highlight API (`CSS.highlights`), dus zonder de HTML te verbouwen; niet gevonden → het hele
  blok markeren;
- de prompt voor de bot: "Het gaat om: *Wat al klaar is*" naast de bronregels, zodat de bot niet de hele
  alinea herschrijft als je één zin bedoelt.

### Mentions op de server

- `add_comment` en `reply` lezen de `@handles` uit de tekst (bestaande `parse_mentions` voor bots en
  `people.team` voor mensen). `bot_id` in de API blijft werken voor oude clients.
- **Personen**: één bericht in de documentchat, auteur = wie de opmerking plaatst, bv.
  `@ruud opmerking bij docs/plan.md:42 — "Wat al klaar is": kijk jij hiernaar`, met
  `meta.doc_comment` (pad + draad). `record_mentions` geeft de badge; het pad is al klikbaar en opent de
  regel. Zo'n bericht noemt een persoon, dus `on_human_message` start geen bot (en sluit geen open vraag).
- **Bots**: per bot `_ask_bot`, in volgorde; de tweede wordt pas gestart als de beurt van de eerste klaar is
  (wachtrij per draad, of simpel: dezelfde documentchat, waar beurten al na elkaar lopen; uitzoeken bij bouw).
- Personen + bots gemengd: geen apart persoonsbericht; het bot-prompt-bericht noemt de persoon al
  (`record_mentions` loopt daar al op).

### Front-end

- `docs.js`: `contextmenu`- en `selectionchange`-handler op `.dpreview`, klein menu-element, zwevende 💬-knop;
  `docDecorate` krijgt een Voorbeeld-variant die op `[data-ls]` werkt in plaats van `.dl[data-line]`.
- `docComposer`: @-aanvulling (mensen uit `S.project` leden + `S.bots`), dropdown en *Vraag aan bot* weg.
  De @-aanvulling is los te gebruiken en kan later ook in het gewone chatvak.

## Fasen

1. Regelmapping in `md()` + selectie/rechtermuisknop/💬 in Voorbeeld + draden onder het blok (met de huidige
   composer). Direct bruikbaar.
2. Eén composer met @-aanvulling, mentions op de server (personen melden, meerdere bots na elkaar).
3. `excerpt` + precieze markering, en het excerpt in de bot-prompt.

Tests: unit voor regelmapping (`md` met `lines`), API-tests voor mentions (persoon krijgt `Mention`, twee bots →
twee asks, geen auto-start bij alleen @persoon), UI-test met jsdom via `teambots-local-ui-test`.

## Besluiten (Koen, 2026-11-30)

1. Draden onder het blok; geen kantlijnkolom.
2. Meerdere bots in één opmerking na elkaar.
3. Een @persoon krijgt de melding in de documentchat, geen mail; zo kan een bot de opmerking later terugvinden.

## Zoals gebouwd

- Een klik op de markering klapt niets open: de draden staan altijd open onder het blok, zoals in Bron.
- Het bericht aan de bot noemt alleen die bot (de turn wordt direct voor die bot gestart), zodat een opmerking met
  `@code @opus` niet beide tegelijk start via de tekst. Een extra bot staat als eigen rij zonder tekst in de draad
  (`waiting` tot de bot ervoor klaar is); na een herstart pakt `resume_waiting_asks` ze weer op.
- Een opmerking met alleen @personen komt als bericht in de documentchat; met ook een @bot noemt het bericht aan
  de bot de persoon al, dus komt er geen apart bericht.
- Bij een alleen-lezen bestand (repo zonder worktree) weigert de server een opmerking die een bot noemt (403).
- `mentionAuto()` in app.js is de @-aanvulling van het chatvak, nu ook gebruikt in de opmerkingen.
