# Chats en mentions

Een **chat** is een gedeeld gesprek binnen een project waarin mensen en bots samen werken. Met `@handle` spreek je een bot aan (die gaat dan aan het werk) of een persoon (die krijgt een melding). Deze spec beschrijft chats maken, archiveren en verwijderen, de opmaak van berichten (markdown, afbeeldingen, links, emoticons), mentions en badges, vragen van bots aan mensen, de automatische @mention met keuzebalk, en hoe alles live bijwerkt. Voor alle gebruikers en voor wie aan de chat werkt.

## Waarom

- **Alles is zichtbaar voor het hele team.** Een chat is van het project, niet van een persoon. Elke bot en elk lid ziet dezelfde geschiedenis; daardoor kunnen bots ook andere chats lezen ([besluit 011](../decisions/011-bots-lezen-en-posten-in-andere-chats.md)).
- **Een bot reageert alleen als hij genoemd wordt.** Zo praten mensen onderling zonder dat bots ongevraagd werk starten en tokens kosten. Het nadeel, "ik vergeet `@` en zie later dat niemand reageerde" (chat #27 *jev model voor automatische mentions*, bericht 2735), is opgevangen met de automatische @mention en de keuzebalk.
- **Badges zoals in WhatsApp** (chat #9 *notificaties*, bericht 370): wie ingelogd is, moet zien in welke chat hij genoemd is. Later uitgebreid met goedkeuringskaarten: "dit soort popups moeten ook leiden tot een notificatie" (chat #1, bericht 1036; commit `3312d51`).
- **Vragen van bots gaan naar de juiste persoon.** Een bot die informatie mist, vraagt het aan wie de passende rol heeft. Het antwoord moet zonder `@bot` terugkomen, anders vergeet men dat. Wie antwoordt, handelt in de vervolgbeurt (goedkeuren, DevOps), niet wie de taak gaf ([besluit 004](../decisions/004-handelen-namens-de-aanspreker.md), commit `51705a9`).
- **Automatische @mention met een beslismodel** ([besluit 009](../decisions/009-automatische-mention.md), chat #27). Gekozen is Microsoft-Decision via `systemone`, omdat dat geen tekst genereert maar een kans per ontvanger geeft; daarmee is een drempel te zetten. Afwegingen:
  - Strenger dan de gesuggereerde 70 %: 0,75 voor een persoon en 0,85 voor een bot, "want een bot start meteen werk" en kost tokens (bericht 2160 en het antwoord daarop).
  - Standaard uit, per project aan door een eigenaar, als beta ("standaard moeten ze uitstaan", bericht 2173).
  - Het bericht wacht nooit langer dan 3 seconden; bij een fout gaat het gewoon zonder mention.
  - **Keuzebalk bij twijfel** (bericht 2735: "als je twijfelt dat je dan een optie aan de gebruiker geeft... wel snel"), en **altijd bij het eerste bericht** van een chat, omdat het model zonder gesprek bijna altijd "voor iedereen" kiest en dan niemand reageert (chat #64 *geen selectie, mention*, berichten 7608 en 7654).
- **Archiveren is de veilige standaard, verwijderen is beperkt** ([besluit 016](../decisions/016-archiveren-en-verwijderen.md), chat #5). Iedereen mag archiveren en terughalen omdat het terug te draaien is ("iedereen mag archiveren en terugzetten", bericht 608). Verwijderen mag alleen wie de chat toevoegde en de eigenaar(s) (bericht 258).
- **Markdown voor mensen en bots** (chat #4 *markdown formattering*, bericht 202): bots antwoorden vaak met tabellen en lijsten; die moeten netjes in de chat staan, en mensen moeten dezelfde opmaak kunnen gebruiken.
- **Emoticons al tijdens het typen omzetten** (chat #34 *render van copy/paste en emoys*, berichten 4408 en 4494): eerst gebeurde het alleen bij tonen, "zodat het bericht dat bots krijgen niet verandert". Op verzoek is het nu zoals in WhatsApp of Teams; bots krijgen dan het emoji-teken.

## Wat het doet

### Chats in de zijbalk
- Onder **Chats** staan de actieve chats van het project, op volgorde van aanmaken, met `#` ervoor. Een lange naam wordt afgekapt; de volledige naam staat in de tooltip.
- Achter een chat staan:
  - een **groen, langzaam pulserend bolletje** als er een bot bezig is of in de wachtrij staat ([app-en-ui.md](app-en-ui.md));
  - een **rode badge** met het aantal ongelezen meldingen voor jou;
  - een **⋯**-knop met het chatmenu.
- Gearchiveerde chats staan apart onder de kop **Gearchiveerd (n)** (kleiner en grijs), in te klappen met ▸/▾; de chats zelf hebben grijze tekst.

### Chat maken
- **+** naast Chats opent **Nieuwe chat** met een naam. Elk lid mag een chat maken. De maker wordt vastgelegd (`created_by`).
- Is het project aan Azure DevOps of GitHub gekoppeld, dan kan de chat ook **vanuit een werkitem** gemaakt worden ([werkitems.md](werkitems.md)).

### Chatmenu ⋯
In de zijbalk en rechtsboven in een open chat:

| Optie | Wie | Wat |
|---|---|---|
| Resultaten ↗ | elk lid | De resultatenpagina van de chat in een nieuwe tab, zie *Resultaten van een chat* |
| Instellingen… | elk lid | Naam, intentie, notities, info, resultaten, werkitems, geplande opdrachten en verwijderen, zie hieronder |
| Archiveren / Terughalen | elk lid | Zie hieronder |

### Chat-instellingen
*Instellingen…* in het chatmenu opent een venster met ([plan](../plans/chat-instellingen.md), `app/chat_notes.py`):
- **Naam** (niet leeg): elke bot-beurt krijgt de chatnaam in de prompt en mag de chat hernoemen met `chat_rename` (zonder goedkeuring, maximaal 100 tekens).
- **Intentie:** waar de chat voor is en wat hij oplevert. Alleen mensen wijzigen hem.
- **Notities** van mensen en bots. Een bot voegt regels toe met `chat_notes_append` (zonder goedkeuring); alles vervangen met `chat_notes_set` vraagt een kaart. Een gemergede PR van een bot komt er automatisch in.
- **Info:** aangemaakt door en op, laatste bericht, aantal berichten.
- **Resultaten:** toevoegen, wijzigen, weghalen (zie hieronder).
- **Werkitems** of **Issues**, alleen met een repo-koppeling ([werkitems.md](werkitems.md)).
- **Gepland:** geplande opdrachten in deze chat ([besluit 025](../decisions/025-geplande-opdrachten.md)), met de snelknop *Resultaten periodiek bijwerken…* (kies een bot en een moment; dat wordt een gewone geplande opdracht).
- **Verwijderen:** wie de chat toevoegde, en eigenaars; alleen bij een gearchiveerde chat.

Elke botbeurt krijgt de intentie en de nieuwste notities in de prompt. Assistenten lezen intentie, notities en resultaten via `GET /api/v1/projects/{id}/chats/{cid}/info` of de MCP-tool `chat_info`.

### Bericht schrijven
- Het tekstvak onderaan: **Enter** verstuurt, **Shift+Enter** geeft een nieuwe regel. De hint eronder zegt "Bots reageren alleen op @naam", of, met automatische @mention aan, "Zonder @ kiest TeamBots zelf een ontvanger als het zeker genoeg is".
- **`@` typen** opent een lijst met bots en mensen (niet jezelf) die op handle of naam passen; pijltjes en Enter of Tab kiezen, Escape sluit.
- **Niet verstuurde tekst** blijft per chat bewaard in de browser (`localStorage`), ook na verversen of een deploy.
- **Bestanden**: 📎, slepen of plakken uploadt naar `/workspace/uploads` op de projectcomputer (max 25 MB).
  - Een afbeelding (PNG, JPG, GIF, WebP) verschijnt als **thumbnail** boven het tekstvak, met × om te verwijderen. Bij versturen komt `![naam](/workspace/uploads/...)` achter de tekst, dus bots krijgen dezelfde verwijzing.
  - Een geplakte afbeelding krijgt de naam `plak-<datum>-<tijd>.<ext>`.
  - Een ander bestand komt als pad (`/workspace/uploads/naam`) in de tekst.
- **Emoticons** worden emoji zodra je direct erna een spatie of leesteken typt (`;-)` wordt 😉), alleen als los woord en niet binnen `code`. Ctrl+Z draait het terug waar de browser dat ondersteunt.

### Opmaak van berichten
Berichten van mensen en bots gaan door dezelfde markdown-weergave:

| Opmaak | Gedrag |
|---|---|
| Codeblokken met ``` | Letterlijk, zonder verdere opmaak |
| Koppen `#` t/m `######` | Twee niveaus kleiner (`#` wordt een h3), zodat ze in een chat niet te groot zijn |
| Lijsten | Opsomming en genummerd, ook genest; een genummerde lijst houdt zijn startnummer |
| Tabellen | Ook zonder lege regel ervoor; uitlijning met `:--`, `:-:`, `--:`; een `\|` in `code` of als `\|` splitst de cel niet; brede tabellen scrollen horizontaal |
| Citaten, scheidingslijnen | `>` en `---` |
| Inline | `code`, **vet**, *cursief*, ~~doorgehaald~~; `snake_case_woorden` worden niet cursief |
| Links | `[tekst](https://...)` en losse URL's worden klikbaar en openen in een nieuw tabblad |
| `@handle` | Gemarkeerd; jouw eigen handle valt extra op |
| Emoticons | `:-)` `:)` `;)` `:D` `xD` `:(` `:'(` `:P` `:O` `:-/` `:|` `8-)` `:-*` `<3` `^^` en varianten worden emoji, alleen als los woord |

Een bericht dat jou noemt (van iemand anders) krijgt een gekleurde streep aan de linkerkant.

### Afbeeldingen en bestandslinks
| In een bericht | Wordt |
|---|---|
| `![tekst](/workspace/pad.png)` | Afbeelding van de projectcomputer (PNG, JPG, GIF, WebP), alleen te laden door leden; een klik opent de afbeelding in een nieuw tabblad |
| `[naam](/workspace/pad.drawio)` | Knop ✏️ die de draw.io-editor opent |
| `[naam](/workspace/pad)`, ander bestand of map | 📄-link die het bestand of de map op de pagina **Bestanden** opent |
| `docs/plan.md` of `docs/plan.md:12` als tekst of `code` | Link naar het document in **Documenten**, eventueel op die regel. Staat een relatief pad niet in `/workspace`, dan zoekt de app in de worktrees van die chat en daarna in `repos/*/` (`GET /doc/resolve`), want bots noemen bestanden relatief aan hun repo |
| `![..](https://...)` | Blijft tekst; alleen afbeeldingen uit `/workspace` worden getoond |

Zie ook [app-en-ui.md](app-en-ui.md) en [bestanden-en-diagrammen.md](bestanden-en-diagrammen.md).

### Werk van een bot in de chat
De stappen van een bot-beurt staan ingeklapt onder **Stappen** bij de naam van de bot (open zolang de beurt loopt). Een uitgeklapte stap blijft open en op dezelfde scrollpositie als er een nieuwe stap bijkomt (commit `5ccea99`). Geeft een tool een afbeelding terug (in de uitvoer als `[Image: source: /workspace/...png]`), dan staat die afbeelding onder de uitvoer (commit `002079f`). Goedkeuringskaarten, kaarten voor opnieuw inloggen en verzoeken om een geheim staan altijd buiten de ingeklapte stappen. Grijze **meldingen** (berichtsoort `notice`, bijvoorbeeld bij werkitems) staan tussen de berichten; bots zien ze niet.

### Mentions en badges
1. Een tekstbericht met `@handle` van een lid (behalve de schrijver zelf) maakt voor dat lid een ongelezen melding in die chat. Dat geldt voor berichten van mensen en van bots.
2. Een **goedkeuringskaart** maakt een melding voor wie de bot aansprak, want alleen die kan beslissen.
3. De badge staat:
   - op de chat in de zijbalk;
   - op de projectkiezer (som van je andere projecten) en per project in de lijst;
   - in de tabtitel als `(n) TeamBots`, en als rode stip op ☰ op een telefoon.
4. Open je de chat (en is het tabblad zichtbaar), dan worden je meldingen daar gelezen. Ook je andere tabbladen wissen dan de badge.
5. Voor het open project komt een melding live binnen. Andere projecten worden elke minuut opgevraagd.

### Een bot aanspreken
- `@bot` in een bericht van een persoon start een beurt van elke genoemde bot (behalve verwijderde bots). De schrijver handelt in die beurt: keurt goed en werkt met zijn eigen DevOps- of GitHub-token.
- `@persoon` start geen bot; het geeft alleen een melding.
- Bots die elkaar met `@` noemen, worden ook gestart, tot een keten van 5 ([besluit 011](../decisions/011-bots-lezen-en-posten-in-andere-chats.md), [023](../decisions/023-alleen-at-als-de-bot-iets-moet-doen.md)).
- In de chat staat `@handle`; de herkenning vereist dat ervoor geen letter, cijfer, `@` of punt staat, dus een e-mailadres is geen mention.

### Vragen van bots aan mensen
1. Noemt een bot in zijn **eindantwoord** een lid met `@handle`, dan heeft dat lid een **open vraag** van die bot in die chat. De bot krijgt de instructie zijn antwoord daar te eindigen.
2. Het volgende bericht van dat lid in die chat **zonder `@bot` en zonder `@persoon`**, binnen 72 uur, gaat terug naar de bot die het laatst vroeg. Alle open vragen aan die persoon in die chat zijn daarmee beantwoord.
3. In de vervolgbeurt handelt **wie antwoordde** (goedkeuringen, tokens). De bot weet dat hij nog werkt aan de taak van wie de opdracht gaf, en krijgt dat in zijn instructies.
4. Noemt het antwoord een andere persoon, dan is het geen antwoord: de vraag blijft open.
5. Noemt het lid de bot met `@`, dan is dat een nieuwe taak; de open vragen van die bot aan dat lid vervallen, zodat een later bericht zonder `@` de oude taak niet terugbrengt (commit `6141330`).

### Automatische @mention (beta)
Alleen als de server `TB_ROUTER_MODEL` heeft en een eigenaar het in Instellingen → **Automatische @mention** heeft aangezet. Voor elk bericht van een persoon dat geen enkele `@handle` bevat, en waarbij die persoon geen open vraag van een bot in die chat heeft:

1. TeamBots stuurt het beslismodel: de deelnemers (leden met handle en rol, bots met hun instructies, elk ingekort tot 300 tekens), de laatste 12 tekstberichten van de chat (elk tot 600 tekens) en het nieuwe bericht. De vraag is een keuze uit alle handles behalve de schrijver, plus `_algemeen` ("aan de hele groep of onduidelijk").
2. Het antwoord geeft een kans per optie. Er komt automatisch een mention als:
   - de keuze een echte deelnemer is (niet `_algemeen`);
   - de kans minstens 0,75 is voor een persoon of 0,85 voor een bot;
   - de keuze minstens 0,2 voor ligt op nummer twee.

   Dan wordt `@handle ` voor het bericht gezet en gaat het verder alsof de schrijver dat had getypt. De mention is **gestippeld**, met als tooltip "Automatisch toegevoegd (87% zeker)".
3. Is het model niet zeker genoeg, dan ziet **alleen de schrijver** onder zijn eigen bericht de **keuzebalk**: "Je noemde niemand, dus niemand reageert. Bedoelde je:" met maximaal 3 knoppen (`@handle`, naam, "(bot)"), de meest waarschijnlijke eerst, en **Niemand**.
   - Op de knoppen staan alle deelnemers met minstens 25 % kans.
   - Denkt het model voor 50 % of meer "voor iedereen", dan komt er geen balk.
4. **Eerste bericht van een chat** (nog geen tekstberichten): de balk komt altijd, met de 3 meest waarschijnlijke ontvangers, zonder drempel en ook als het model `_algemeen` kiest. Antwoordt het model niet op tijd, dan staan eerst de bots en daarna de mensen in de balk; de tooltip zegt dan "Nog geen gesprek om op af te gaan".
5. **Een knop kiezen** zet `@handle ` voor het bericht en start de bot of geeft de persoon een melding, alsof het zo getypt was. **Niemand** haalt de balk weg.
6. Bij een fout of na 3 seconden zonder antwoord gaat het bericht zonder mention (en, behalve bij het eerste bericht, zonder balk).

Ook berichten die via de MCP-tool `chat_post` binnenkomen, gaan door deze stap ([mcp.md](mcp.md)).

### Archiveren en verwijderen
| | Archiveren | Verwijderen |
|---|---|---|
| Wie | elk lid | wie de chat toevoegde, en eigenaars |
| Bevestiging | ja | ja (rode knop) |
| Lopende en wachtende beurten | gestopt | gestopt |
| Zichtbaarheid | leesbaar onder *Gearchiveerd (n)*; titel "(gearchiveerd)" | weg voor iedereen; berichten blijven in de database |
| Nieuwe berichten | niet mogelijk; in plaats van het tekstvak staat "Deze chat is gearchiveerd en alleen nog te lezen" met **Terughalen** | n.v.t. |
| Bots | kunnen hem nog lezen met `read_chat`, niet erin posten | niet meer te lezen |
| Worktrees op de projectcomputer | blijven staan | opgeruimd, behalve worktrees met niet-gecommitte wijzigingen |
| Gekoppelde werkitems | blijven gevolgd; melding als er nog een open staat | worden niet meer gevolgd |
| Terug te draaien | ja, **Terughalen** (elk lid) | nee, niet via de app |

Verwijderen kan alleen bij een **gearchiveerde** chat (commit `9bc67f1`, 30-11): eerst archiveren, dan verwijderen. De archieflijst in de zijbalk klapt in en uit zonder te verspringen.

Wie in een chat zit die een ander verwijdert, gaat naar de eerste actieve chat.

### Resultaten van een chat
Een chat kan **resultaten** hebben, maximaal 20: de bestanden die de chat oplevert en bijhoudt, zoals een kostenoverzicht, documentatie of een diagram, of een link naar een app ([plan resultaat](../plans/chat-resultaat.md), PR's 97886, 97907 en 97914, 30-11). Chats met één resultaat van voor stap 2 zijn bij het starten omgezet.
- Een resultaat heeft een titel, een pad in `/workspace` (of een link) en een opdracht: wat erin moet en waar de gegevens vandaan komen.
- **Pin:** elk resultaat staat als 🎯-pin in de chatkop met wie het bestand het laatst wijzigde en wanneer (`🎯 Kosten · code · 2 uur geleden`); gestippeld als het bestand nog niet bestaat. De pin opent zoals een link in de chat: `.drawio` in de editor, `.md` in Documenten, de rest in Bestanden.
- **Wie wijzigde:** de app vergelijkt de sha256 van het bestand na elke botbeurt in het project (de bot krijgt de wijziging op zijn naam) en na opslaan in Documenten of draw.io (de persoon). Wat er al stond bij het instellen telt niet. Repo-bestanden worden niet gevolgd; die wijzigen via PR's. Een document of bestand dat resultaat is, toont andersom een tag `🎯 # chat` naar die chat.
- **Instellen:** via *Instellingen…* > Resultaten (elk lid; het padveld zoekt in .md-bestanden en bestaande resultaten en vult de titel), via **🎯 Aan chat hangen** bij een document in Documenten of een bestand in Bestanden (voegt een resultaat toe), of door een bot met `deliverable_set` (toevoegen, of wijzigen op nummer). Een bot mag dat ook ongevraagd doen; dat geeft een goedkeuringskaart, tenzij de bot automatisch goedkeurt.
- **Resultatenpagina** (*Resultaten ↗*): elk resultaat als kaart. Markdown opgemaakt, csv als tabel, plaatjes en `.drawio` als afbeelding, een link met *Openen ↗*, en HTML in een iframe met `sandbox="allow-scripts"` zonder `allow-same-origin` (ook als CSP-header). Die HTML mag externe scripts laden, zoals Chart.js, maar kan niet bij de sessie of de API van de kijker.
- Elke botbeurt in de chat krijgt titel, pad en opdracht in de prompt en werkt een resultaat bij als zijn werk het raakt; een bestand onder `repos/<repo>/` via branch en PR.
- **Nog niet gebouwd:** bij een repo-bestand toont de pagina de versie in de gedeelde checkout; een open PR die het bestand wijzigt, staat er niet bij.

### Live bijwerken
De browser houdt per open project een live-verbinding (Server-Sent Events) open. Nieuwe berichten, gewijzigde berichten (een goedkeuring, een gekozen ontvanger), voortgang van beurten, mentions, gelezen-meldingen en wijzigingen aan chats, bots, leden en het project komen direct binnen. De server stuurt elke 20 seconden een hartslag, zodat Azure de verbinding niet na 4 minuten stilte sluit. Na herverbinden, of als een slapende telefoon of laptop weer wakker wordt, haalt de pagina de stand opnieuw op, want events die tijdens de onderbreking kwamen, zijn verloren. Een verwijderd lid of een gearchiveerd project sluit de stroom.

## Regels en randgevallen

| Situatie | Code | Melding |
|---|---|---|
| Bericht in een gearchiveerde chat | 409 | Deze chat is gearchiveerd |
| Leeg bericht, lege chatnaam | 400 | Leeg bericht / Naam is verplicht |
| Verwijderen van een chat die niet gearchiveerd is | 409 | Archiveer de chat eerst; alleen een gearchiveerde chat kan verwijderd worden |
| Verwijderen door een ander lid | 403 | Alleen wie de chat heeft toegevoegd of een eigenaar van het project mag deze chat verwijderen |
| Verwijderde chat openen | 404 | Chat niet gevonden |
| Ontvanger kiezen door een ander dan de schrijver | 403 | Alleen wie het bericht schreef kan kiezen voor wie het is |
| Ontvanger kiezen als er al gekozen is | 409 | Er is al gekozen |
| Ontvanger die niet werd voorgesteld | 400 | Kies een van de voorgestelde ontvangers |
| Ontvanger kiezen nadat de chat gearchiveerd is | 409 | Deze chat is gearchiveerd |
| Automatische mention aanzetten als lid | 403 | Alleen een eigenaar van het project mag automatische mentions aan- of uitzetten |
| Aanzetten zonder routermodel | 400 | Automatische mentions zijn op deze server niet ingesteld (TB_ROUTER_MODEL) |
| Goedkeuring door een ander dan de aanspreker | 403 | Alleen wie de bot aansprak kan dit goedkeuren |

- **Chats van voor 23-11** hebben geen `created_by`; alleen een eigenaar kan ze verwijderen (ook *algemeen* in oudere projecten).
- **Elke `@`** blokkeert de automatische mention, ook een handle die niet bestaat.
- **Bots en vragen.** Alleen het eindantwoord van een bot opent vragen; een bericht via `post_chat` niet. Een verwijderde bot gaat niet verder op een antwoord.
- **Goedkeuringskaarten** verschijnen alleen als de server `TB_APPROVALS=1` heeft (standaard uit sinds commit `e4eef24`; sinds 30-11-2026 ook in productie uit, PR 97887). Zonder kaarten zijn er ook geen goedkeuringsbadges.
- **Lengte van de chat in beeld.** Bij openen laadt de pagina de laatste 200 berichten. Een link naar een ouder bericht geeft de melding "Dat bericht staat niet (meer) in de laatste 200 berichten van deze chat". De API geeft per keer maximaal 200 berichten, oudere met `before`.

## Configuratie

| Variabele | Standaard | Betekenis |
|---|---|---|
| `TB_ROUTER_MODEL` | leeg | Deployment van het beslismodel (in productie `router-decision`, Microsoft-Decision-1.1). Leeg: automatische mention overal uit |
| `TB_ROUTER_THRESHOLD_HUMAN` | 0,75 | Minimale kans voor een persoon |
| `TB_ROUTER_THRESHOLD_BOT` | 0,85 | Minimale kans voor een bot |
| `TB_ROUTER_MARGIN` | 0,2 | Minimale voorsprong op nummer twee |
| `TB_ROUTER_TIMEOUT` | 3 | Seconden; daarna gaat het bericht zonder mention |
| `TB_FOUNDRY_ENDPOINT` | `tandi-openai` | Foundry-resource voor `/providers/microsoft/v1/systemone` (managed identity) |
| `TB_MAX_UPLOAD_MB` | 25 | Maximale grootte van een upload |
| `TB_APPROVALS` | uit | Goedkeuringskaarten (en hun badges) aan |

De drempels zijn te ijken met `python -m app.eval_router` (haalt de `@` uit bestaande berichten en meet per drempel hoe vaak het model goed raadt) en `--smoke` (één aanroep met een verzonnen gesprek).

## Waar in de code

- `app/api/chats.py`: `list_chats`, `create_chat`, `rename_chat`, `delete_chat` (+ `_remove_worktrees`), `archive_chat`, `unarchive_chat`, `mark_read`, `list_messages`, `post_message` → `post_text` (automatische mention), `pick_mention`, `decide` (goedkeuring), `stop_turn`, `can_delete`, `unread_mentions`, `live_turns`.
- `app/agent.py`: `_MENTION`, `parse_mentions`, `add_message`, `_record_mentions`, `_notify`, `on_human_message`, `on_bot_message`, `MAX_BOT_CHAIN`, `_record_questions`, `has_open_question`, `QUESTION_HOURS`, `stop_chat_turns`, `WORKING_RULES`.
- `app/router.py`: `suggest`, `build_request`, `decide`, `options`, `SUGGEST_MIN`, `HISTORY_MESSAGES`, `GENERAL`. `app/decision.py`: `choose`. `app/eval_router.py`.
- `app/events.py`, `app/api/events.py`: `GET /api/projects/{id}/events` (SSE), `HEARTBEAT_SECONDS = 20`.
- `app/coding.py`: `REMOVE_WORKTREES`, `remove_worktrees`.
- `app/deliverables.py`: resultaten per chat; `app/chat_notes.py`: intentie en notities.
- `app/db.py`: `Chat` (`created_by`, `archived_at`, `deleted_at`), `Message` (`kind`: text, step, approval, error, relogin, notice, secret_request; `meta.auto_mention`, `meta.mention_options`), `Mention` (`read_at`), `Question` (`user_id`, `requester_id`, `answered_at`), `Project.auto_mention`.
- `app/static/app.js`: `md`, `mdBlocks`, `mdRow`, `inline`, `EMOTICONS`, `wsImage`, `wsDiagram`, `wsFile`, `docLink`, `renderComposer` (thumbnails, `@`-lijst, `emojify`, drafts), `renderMessages`, `renderStep`, `renderMessage`, `mentionPicker`, `markAutoMention`, `chatMenu`, `archiveChatDialog`, `deleteChatDialog`, `onEvent`, `connectEvents`, `resync`, `syncUnread`, `markRead`, `renderAutoMention`.
- Endpoints: `GET/POST /api/projects/{id}/chats`, `PATCH/DELETE /api/chats/{id}`, `POST/DELETE /api/chats/{id}/archive`, `POST /api/chats/{id}/read`, `GET/POST /api/chats/{id}/messages`, `POST /api/messages/{id}/mention`, `GET /api/chats/{id}/turns`, `POST /api/approvals/{id}`, `POST /api/turns/{id}/stop`.

## Geschiedenis en bronnen

| Commit | Datum | Onderwerp |
|---|---|---|
| `7ad47c2` | 20-11 | Bots, gedeelde chats en agent-loop |
| `bc3cd48` | 23-11 | Afbeeldingen in de chat |
| `3eaf45b` | 23-11 | Bots stellen vragen aan mensen met `@naam` |
| `6714eb8` | 23-11 | Markdown in de chat (tabellen, koppen, lijsten, citaten) |
| `aba81de`, `60db7fe` | 23-11 | Chats verwijderen; alleen toevoeger of eigenaar |
| `8a0d24e` | 23-11 | Rode badges voor ongelezen mentions (PR 97419) |
| `8138072` | 23-11 | Chats archiveren en terughalen (PR 97420) |
| `8060bb7` | 23-11 | Vraagroutering, hartslag in de live-verbinding, concepten per chat |
| `f73328b` | 24-11 | Een bericht aan een persoon is geen antwoord op een vraag |
| `51705a9` | 24-11 | Wie een vraag beantwoordt, keurt goed en werkt in DevOps |
| `6141330` | 24-11 | `@bot` sluit de open vragen van die bot aan die persoon |
| `3312d51` | 24-11 | Goedkeuringskaart geeft een rode badge |
| `ce8113f`, `f553722` | 25-11 | Automatische @mention, beta en standaard uit (PR 97549) |
| `7a5d934`, `ecd6ccc` | 25-11 | Thumbnails in de composer; emoticons als emoji (PR 97677) |
| `63f7837` | 26-11 | Keuzebalk bij twijfel (PR 97640) |
| `4540be5` | 26-11 | `[naam](/workspace/...)` opent het bestand |
| `c800a0a` | 27-11 | Emoticons al tijdens het typen (PR 97724) |
| `dba6c53` | 27-11 | Bots noemen een andere bot alleen met `@` als die moet handelen |
| `5ccea99` | 27-11 | Uitgeklapte stappen blijven open (PR 97753) |
| `002079f` | 28-11 | Afbeeldingen uit tooluitvoer in de stapdetails (PR 97816) |
| `8c02604` | 28-11 | Eerste bericht van een chat biedt altijd ontvangers aan (PR 97818) |

Chats: #4 *markdown formattering* (201 tot 224), #5 *chats (channels) verwijderen* (225 tot 616, 9056, 9061), #9 *notificaties* (370, 430), #1 *azure to github?* (1036, 1099), #27 *jev model voor automatische mentions* (2083 tot 2180, 2735, 2791), #34 *render van copy/paste en emoys* (2506 tot 4706), #48 *inklappende details* (5221, 5318), #63 *render links naar plaatjes* (7424, 7562), #64 *geen selectie, mention* (7606 tot 7654), #29 *status* (2977, 2978, 3874).

## Open punten

- **Verwijderen alleen bij gearchiveerde chats** (voorstel 30-11, chat #5, berichten 9056 en 9061, nog niet gebouwd): `DELETE` zou een 409 geven voor een actieve chat, en het ⋯-menu van een actieve chat zou geen **Verwijderen** meer tonen. In de code mag verwijderen nu ook bij een actieve chat.
- **Inklappen van Gearchiveerd werkt niet altijd** (zelfde bericht 9061): staat de open chat in het archief, dan blijft de lijst altijd open (`renderSide`), zodat een klik niets lijkt te doen. Voorgesteld: alleen de klik bepaalt open/dicht, de keuze per project onthouden, een duidelijker pijl (SVG) en gearchiveerde chats in een kleinere letter. Nog niet gebouwd; ook de vraag of de lijst standaard dicht staat, is open.
- **Tabtitel en badge.** `syncUnread` zet de titel op `(n) TeamBots`, maar bij elke weergave zet `syncUrl` hem daarna op `# chat · project · TeamBots`. Het aantal in de tabtitel verdwijnt dus bij navigeren en komt terug bij de volgende melding. Volgt uit de code, niet in de browser geverifieerd.
- **Browsermeldingen en pushmeldingen** (Notifications API, voorstel in chat #1 bericht 1099; push in de PWA, [besluit 017](../decisions/017-pwa-zonder-offline-cache.md)) zijn niet gebouwd. Wie TeamBots niet open heeft, krijgt geen melding.
- **Geen melding zonder model.** Faalt het routermodel na het eerste bericht, dan krijgt de schrijver geen balk. Een eenvoudige melding "Je noemde niemand" los van het model is aangeboden (chat #27, bericht 2791) maar niet gebouwd.
- **Geen ongelezen-markering voor gewone berichten**: alleen mentions tellen. "Ik zit nu wel eens 3x hetzelfde bericht te lezen" (chat #29, bericht 3874).
- **Beschrijving en deliverables per chat** (chat #29, berichten 2977 en 2978) en een bot die zijn eigen laatste bericht bijwerkt (3020): idee, niet gebouwd ([voorstellen.md](voorstellen.md)).
- **Meerdere ontvangers** in één bericht (een ja/nee-vraag per deelnemer in plaats van één keuze) is in chat #27 genoemd (bericht 2094), niet gebouwd.
- **Oudere berichten** dan de laatste 200 zijn in de app niet te zien; de API kan ze wel per pagina geven.
- **Kosten van de router** worden niet geteld in het projectoverzicht ([projectoverzicht.md](projectoverzicht.md)).
