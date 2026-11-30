# Plan: een resultaat per chat (optioneel)

Status: voorstel (code, 30-11-2026), op vraag van Koen. Keuzes gemaakt door Koen (30-11-2026). **Stap 1 gebouwd** (zie [spec](../specs/chats-en-mentions.md)); stap 2–4 nog niet.


> **Vervolg loopt via [chat-instellingen.md](chat-instellingen.md)** (chat 60, besluiten Ralf 30-11-2026). Dat plan maakt resultaten meervoudig per chat, voegt de resultatenpagina en het periodiek bijwerken toe; stap 2–4 hieronder bouwen we daarom niet apart. Wat hier al gebouwd is en blijft: de pin met "bijgewerkt door … op …" (sha-detectie, `changed_*`), `deliverable_set`, **🎯 Aan chat hangen** vanuit Documenten/Bestanden en de 🎯-tag andersom (PR 97907). Bij meerdere resultaten: aan chat hangen *voegt toe* in plaats van te vervangen, en pin/tag lopen over de lijst.

## Waarom
Veel chats leveren iets op dat blijft en af en toe bijgewerkt moet worden: een kostenoverzicht, documentatie, een architectuurdiagram, een vergelijking. Nu zit dat ergens in `/workspace` of in een repo. De chat weet niet dat het er is, een nieuwe beurt weet niet dat hij het moet bijwerken, en wie later binnenkomt moet zoeken. Het resultaat is het **doel** van de chat; de berichten zijn de weg ernaartoe.

Werkitems (zie [chats-en-werkitems.md](chats-en-werkitems.md)) gaan over de *taak* en zijn klaar na de merge. Een resultaat is het *product*, en dat leeft door. Ze vullen elkaar aan; een chat kan beide hebben.

## Wat het is
Een chat heeft **nul of één** resultaat:

| Veld | Betekenis |
|---|---|
| `title` | "Kostenoverzicht Azure", "Architectuurdocumentatie" |
| `path` | bestand in `/workspace` (`.md`, `.drawio`, `.html`, `.csv`/`.xlsx`, `.png`); onder `repos/<repo>/` is het een repo-bestand (bv. `repos/teambots/docs/architecture/x.md`) |
| `brief` | wat erin moet staan en waar de gegevens vandaan komen (max ~2000 tekens); dit is de opdracht voor elke update |
| `bot_id` | welke bot het bijwerkt (standaard: de laatste die het bestand schreef) |
| `schedule_id` | optioneel: geplande opdracht die het periodiek bijwerkt |
| `updated_at`, `updated_turn_id`, `sha256` | laatste versie en welke beurt die maakte |

Datamodel: een tabel `ChatDeliverable` (1-op-1 met `Chat`, zodat later meerdere per chat kan zonder migratie van `Chat`).

## Hoe het werkt

### Instellen
- Chatmenu → **Resultaat instellen**: titel, bestand (kiezen in de Bestanden-boom of nieuw), opdracht.
- Of in de chat: "@code maak hier een kostenoverzicht van en houd dat bij". De bot gebruikt de tool `deliverable_set(title, path, brief)`; dat geeft een gewone goedkeuringskaart.
- Iedereen mag instellen en wijzigen (net als werkitems koppelen); de wijziging komt als systeemregel in de chat.

### Zien
- **Pin in de chatkop**, naast de werkitem-tags: `🎯 Kostenoverzicht · 2 dagen geleden bijgewerkt door code`. Klik opent het in het juiste venster: `.md` in Documenten, `.drawio` in de editor, de rest via Bestanden.
- Op brede schermen optioneel als **paneel naast de chat**, zodat je ziet wat er verandert terwijl de bot werkt.
- **Projectoverzicht → Resultaten**: alle resultaten van het project met chat, leeftijd en bot. Dit is meteen de inhoudsopgave van "wat heeft dit project opgeleverd". Resultaten van gearchiveerde chats blijven daar staan (alleen lezen).

### Bijwerken
- **Bot weet het**: elke beurt in de chat krijgt in de systeemprompt: *"Deze chat heeft als resultaat `<title>` in `<path>`. Opdracht: `<brief>`. Raakt je werk dit, werk het dan bij en zeg in je antwoord wat er veranderde."*
- **Knop Bijwerken** in de pin: plaatst `@bot werk het resultaat bij` met de opdracht, als bericht van wie klikt (dus diens rechten, gewone goedkeuringen).
- **Periodiek**: "Elke maandag bijwerken" maakt een gewone [geplande opdracht](../../app/schedules.py) met dezelfde tekst. Voorbeeld: het kostenoverzicht wekelijks uit `usage`.
- **Detectie**: na elke beurt vergelijkt de app de `sha256` van het bestand; veranderd → `updated_at`/`updated_turn_id` bij en een kleine regel in de chat "🎯 Resultaat bijgewerkt (diff)". Zo telt ook een handmatige wijziging in Documenten of draw.io mee.

### Versies
- Bestand in `/workspace` (buiten repos): de app bewaart bij elke wijziging een kopie in `/workspace/.deliverables/chat-<id>/<tijd>-<naam>` (laatste 20). In de pin: **Geschiedenis** met diff (Documenten heeft al een diff-weergave) en *Terugzetten*.
- Bestand in een repo: geen eigen versies; de bot werkt het bij via branch + PR zoals nu, en de pin toont de versie op `main` plus "open PR #… wijzigt dit". Geschiedenis = git.

## Voorbeelden
- **Kostenoverzicht**: `/workspace/reports/kosten.md`, opdracht "per bot en model, laatste 4 weken, uit de usage-gegevens; bijzonderheden bovenaan", wekelijks.
- **Documentatie**: `repo:teambots/docs/specs/werkitems.md`, opdracht "houd gelijk met de implementatie op main", bijwerken bij elke PR in deze chat.
- **Diagram**: `/workspace/diagrams/azure.drawio`, opdracht "toont de productie-inrichting in rg-teambots".

## Stappen
1. **Basis** (gebouwd): `ChatDeliverable`, API (`PUT`/`DELETE /api/chats/{id}/deliverable`, in de chatlijst als `deliverable`), pin in de chatkop die het bestand opent, dialoog *Resultaat…* in het chatmenu, blok in de systeemprompt van chat- en codingbots, tool `deliverable_set`. Daarna (30-11-2026, op vraag van Koen) uit stap 2 de sha-detectie: "bijgewerkt door … op …" in de pin, na elke botbeurt en na opslaan in Documenten/draw.io; nog zonder chatregel.
2. **Bijwerken**: knop Bijwerken, sha-detectie na elke beurt met chatregel, koppeling aan een geplande opdracht.
3. **Versies en overzicht**: snapshots + geschiedenis/terugzetten voor `/workspace`-bestanden, PR-status voor repo-bestanden, tab Resultaten in het projectoverzicht.
4. Later, als er vraag naar is: meerdere resultaten per chat; MCP/API (`GET /api/v1/chats/{id}/deliverable`) zodat buiten TeamBots het actuele resultaat op te halen is.

## Keuzes (Koen, 30-11-2026)
1. **Eén resultaat per chat** om te beginnen; meerdere eventueel in stap 4.
2. **Repo-bestanden via een PR**, met de PR in de pin.
3. **Bots mogen zelf een resultaat voorstellen** als ze zien dat een chat er een oplevert; dat gaat via `deliverable_set` met een goedkeuringskaart.
4. **Naam in de UI: Resultaat.** "Doel" klinkt als een bedoeling of taak (dat dekken werkitems al), terwijl dit een concreet bestand is dat je opent en dat bijgewerkt wordt. In de code heet het `deliverable`.
