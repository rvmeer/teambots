# Plan: chatmenu met Instellingen en Resultaten

Status: akkoord Ralf (30-11-2026). **Alle vier stappen gebouwd** (stap 1: PR 97906; stap 2–4 samen in één PR). Bouwt voort op `docs/plans/chat-resultaat.md` (stap 1 gebouwd: `ChatDeliverable`, één per chat, menu *Resultaat…*).

## Besluiten (Ralf, 30-11-2026)
1. **Term "Resultaat"** in de UI (meervoud "Resultaten"). Bouwt voort op het bestaande `ChatDeliverable`; in code en API blijft de naam `deliverable(s)`, zodat `deliverable_set` en bestaande data blijven werken.
2. **Intentie**: alleen mensen wijzigen die. Bots krijgen hem wel in hun prompt, maar er is geen tool om hem te wijzigen.
3. **Notities**: bots voegen regels toe zonder goedkeuring (`chat_notes_append`); alles overschrijven (`chat_notes_set`) vraagt een goedkeuringskaart.
4. **HTML** op de resultatenpagina mag externe scripts laden (bv. Chart.js via CDN). Sandbox blijft: `allow-scripts` zonder `allow-same-origin`, en geen `script-src`-beperking in de CSP.

## 1. Chatmenu (`chatMenu` in `app/static/app.js`)
Nu: Hernoemen · Resultaat… · Werkitems… · Gepland · Archiveren · (Verwijderen).
Nieuw, drie keuzes:

| Keuze | Doet |
|---|---|
| **Resultaten ↗** | opent `/p/{project}/c/{chat}/resultaten` in een nieuwe tab |
| **Instellingen…** | opent het instellingenpaneel (zie 2) |
| **Archiveren** / Terughalen | zoals nu |

Hernoemen, Werkitems, Gepland en Verwijderen gaan naar Instellingen.

## 2. Chatinstellingen (paneel met secties)
1. **Algemeen**: naam (hernoemen) en **intentie**: wat de chat moet opleveren, inclusief welke resultaten. Alleen mensen wijzigen dit. Platte tekst/markdown, max. 4000 tekens.
2. **Notities**: markdownveld dat mensen en bots vullen, bijvoorbeeld opgeloste PR's of een samenvatting. Toont wie het laatst wijzigde en wanneer.
3. **Info** (alleen lezen): aangemaakt door, aangemaakt op, laatste bericht op (en door wie), aantal berichten.
4. **Resultaten**: lijst met toevoegen, wijzigen en verwijderen (vervangt de dialoog *Resultaat…*).
5. **Werkitems/Issues**: de bestaande lijst, hierheen verplaatst.
6. **Gepland**: de bestaande lijst en het formulier, hierheen verplaatst, plus de snelknop **"Resultaten periodiek bijwerken"**. Die maakt een geplande opdracht: *"@bot werk de resultaten van deze chat bij volgens de intentie"* (keuze voor bot en cron).
7. **Gevarenzone**: Verwijderen (alleen als `can_delete`).

## 3. Datamodel (`app/db.py`)
- `Chat`: extra velden `intent: str = ""`, `notes: str = ""`, `notes_updated_at`, `notes_updated_by` (user) / `notes_updated_by_bot`.
- `last_message_at` en `last_message_by` worden berekend in de chatlijst-query (max `Message.created_at`, kind `text`). Er komt geen extra kolom.
- `ChatDeliverable`: `unique` op `chat_id` vervalt, zodat een chat meerdere deliverables kan hebben. Nieuwe velden:
  - `kind`: `file` | `url`
  - `url`: voor een link naar een app
  - `sort`
  - `updated_turn_id`

  Bestaande rijen blijven staan als `kind=file`. De velden `path` en `brief` blijven bestaan.
- Migratie zoals de bestaande migraties in `db.py`.

## 4. API (`app/api/chats.py`)
- `PATCH /api/chats/{id}`: uitgebreid met `intent` en `notes`; ieder lid mag dit, net als bij hernoemen. Bot-tokens mogen `intent` niet wijzigen.
- `GET /api/chats/{id}/settings`: alles uit sectie 2 in één keer.
- `GET|POST /api/chats/{id}/deliverables`, `PUT|DELETE /api/chats/{id}/deliverables/{did}`. Het oude `PUT/DELETE …/deliverable` blijft één release werken.
- `GET /api/chats/{id}/deliverables/{did}/content`: de inhoud voor de pagina (zie 5).
- API v1 en MCP: alleen lezen voor intentie, notities en deliverables.

## 5. Resultatenpagina (nieuwe tab)
- Bovenaan staan de chatnaam, de intentie (ingeklapt), de laatste update en een link terug naar de chat.
- Per deliverable is er een kaart of tab, afhankelijk van het soort:
  - **URL** (app): knop Openen. (Geen iframe-voorbeeld: de meeste sites staan dat niet toe.)
  - **.md**: gerenderd met de bestaande markdown-renderer.
  - **.html** (bijvoorbeeld charts): in een `<iframe sandbox="allow-scripts">` **zonder** `allow-same-origin`. De content-endpoint stuurt daarbij `Content-Security-Policy: sandbox allow-scripts`; externe scripts (CDN) zijn toegestaan. Zo kan HTML van een bot geen sessie of API van de gebruiker misbruiken.
  - **.png/.svg/.drawio**: afbeelding (voor `.drawio` de PNG ernaast).
  - **.csv**: tabel.
- Een repobestand (`repos/<repo>/…`) toont de versie op `main` en, als die er is, een open PR die het bestand wijzigt.
- Toegang alleen voor projectleden, met dezelfde check als de chat.

## 6. Bots (`app/agent.py`, `app/coding.py`, `app/chat_tools.py`)
- Systeemprompt (chat- en codingbots) krijgt een blok **Chat**: de intentie, de lijst resultaten (titel, pad/url, opdracht) en de notities (ingekort tot ca. 2000 tekens, nieuwste eerst). Daarbij de regel: *"Houd rekening met de intentie; raakt je werk een resultaat, werk het bij. De intentie wijzig je niet."*
- Tools:
  - `chat_notes_append(text)`: zonder goedkeuring, laag risico. Een bot zet hier bijvoorbeeld "PR 97815 gemerged: herleidbaarheid stap 1".
  - `chat_notes_set(text)`: met goedkeuringskaart.
  - `deliverable_set(...)`: uitgebreid met `kind`/`url` en een optionele `id` om een bestaande deliverable te wijzigen.
- Bij een PR-merge (prwatch) voegt de bot automatisch een regel toe aan de notities.

### Zo gebouwd in stap 1
- **Resultaten ↗** staat alleen in het menu als de chat een resultaat heeft. Tot stap 3 opent het dat ene resultaat in een nieuwe tab: markdown in Documenten, andere bestanden in Bestanden.
- Instellingen toont resultaat, werkitems en Gepland als korte samenvatting, met een knop **Wijzigen…/Beheren…** die de bestaande dialoog opent. In stap 2 komt de resultatenlijst direct in het paneel.
- `chat_notes_set` heeft goedkeuringsbeleid `always`, dus ook een bot met auto-approve vraagt het. `chat_notes_append` heeft `never`.
- Bots zien de notities vanaf de nieuwste 2000 tekens.

### Zo gebouwd in stap 2–4
- **Stap 2:** `ChatDeliverable.chat_id` is niet meer uniek. De migratie bouwt de tabel in SQLite opnieuw op, met dezelfde rijen. Maximaal 20 resultaten per chat. `POST` met hetzelfde bestand of dezelfde link wijzigt het bestaande resultaat. Het oude `PUT/DELETE …/deliverable` werkt op het eerste resultaat. De chatlijst geeft `deliverables` (alle) en `deliverable` (het eerste, voor de pin met "+N").
- **Stap 3:** de resultatenpagina is de view `results` van de app (`/?project=…&chat=…&view=results`); `/p/{project}/c/{chat}/resultaten` stuurt daarheen door. Een repobestand wordt gelezen zoals het in de gedeelde clone staat; de open PR die het wijzigt staat er nog niet bij.
- **Stap 4:** de snelknop maakt een gewone geplande opdracht. Bij een merge die prwatch ziet, komt "PR … gemerged (datum)" in de notities, op naam van de bot. Lezen via `GET /api/v1/projects/{id}/chats/{cid}/info` en MCP-tool `chat_info`. Notities zijn maximaal 20.000 tekens; bij een append vallen de oudste regels weg.

## 7. Stappen (één PR per stap)
1. ✅ **Menu en Instellingen**: velden `intent`/`notes`, info, verplaatste werkitems/gepland/verwijderen, intentie en notities in de prompt, tool `chat_notes_append`/`_set`.
2. ✅ **Meerdere deliverables**: datamodel, API, sectie in Instellingen, uitbreiding van `deliverable_set`.
3. ✅ **Resultatenpagina**: nieuwe tab, renderers, sandbox voor HTML.
4. ✅ **Periodiek bijwerken**: snelknop in Gepland, automatische notitie bij een PR-merge, v1/MCP lezen.

Tests per stap: API (rechten, migratie van bestaande `ChatDeliverable`), promptblok, sandboxheaders op `/content`, UI-screenshot van menu, instellingen en pagina.

### Vervolg: bewerken en reviewen vanaf Resultaten
- Bestandsgerichte acties: markdown opent Documenten met opmerkingen in een nieuwe tab, draw.io opent de editor,
  HTML/CSV heeft **Bron bewerken** (ook in Bestanden), met versiecontrole en bescherming van niet-opgeslagen tekst.
- Elke markdown-kaart toont het aantal open discussies en de laatste reactie daarin, met een link naar de discussie
  in de editor. **Opmerkingen laten verwerken…** laat een bot en een aanpasbare opdracht kiezen. Het bericht komt
  in de resultaat-chat; alleen de gekozen bot start, ook als geciteerde opmerkingen andere bots noemen. De opdracht
  vraagt een korte notitie na afloop; opmerkingen blijven open voor menselijke controle.
- Repobestanden tonen **wijzigen via PR**, geen directe editoractie. Open PR's worden met het account van de kijker
  gecontroleerd bij Azure DevOps of GitHub, inclusief paginering, hernoemde bestanden en alle wijzigingen sinds de
  eerste PR-iteratie. Fouten of limieten staan op de kaart en worden niet als "geen PR" gepresenteerd.
- Bij terugkeer naar de resultatentab en bij document-, bestands- of reviewgebeurtenissen worden kaarten ververst.
  HTML blijft in het bestaande afgeschermde kader draaien.
