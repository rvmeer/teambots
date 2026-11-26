# Markdown-bestanden bekijken, bewerken en laten verbeteren door een bot

Datum: 2026-11-26
Status: voorstel, bijgewerkt na feedback Koen (2026-11-26)

## Waarom

Veel teamwerk eindigt in markdown: specs, besluitenlogs, plannen, notities. Die staan op de projectcomputer
(`/workspace/docs`, `/workspace/uploads`, repos), maar in TeamBots kun je ze nu alleen downloaden.
We willen:

1. Een `.md`-bestand in de app openen, lezen en zelf bewerken.
2. Bij een regel of passage een opmerking plaatsen voor een bot ("maak dit korter", "klopt dit met §30?"),
   waarna de bot het bestand meteen aanpast en je de wijziging ziet.
3. Opmerkingen plaatsen voor collega's (zonder bot), zoals in een PR-review.
4. Ook `.md`-bestanden in repos bewerken.

Een chatbericht omzetten naar `.md` doen we niet als aparte functie: dat is een eenvoudig verzoek aan een bot.

Voorbeeld van de gewenste ervaring: tabbladen met open bestanden, broodkruimel (`docs / decisions.md`),
regelnummers, een `+` in de kantlijn om een opmerking bij een regel te zetten, wissel tussen lezen en bewerken.

## Niet in deze versie

- Gelijktijdig samen typen (CRDT/OT zoals Google Docs). Wel conflictdetectie.
- Andere bestandstypen dan markdown (later: `.txt`, `.yaml`, code).
- Rechtstreeks bewerken in `/workspace/repos/<repo>` (de hoofdcheckout); repo-bestanden gaan via een worktree.
- Commit/push vanuit de editor; dat blijft werk van een bot (op verzoek in de documentchat).
- Een knop "chatbericht opslaan als markdown"; vraag dat gewoon aan een bot.

## Gebruikerservaring

### 1. Bestanden openen

- Nieuw item **Documenten** in de zijbalk (naast Bestanden). Toont een boom met `.md`-bestanden uit
  `/workspace/docs`, `/workspace/uploads`, de repos (`/workspace/repos/<repo>`) en de chat-worktrees
  (`/workspace/work/chat-<id>/...`), zonder `.git`, `node_modules` en dergelijke.
- Een pad in een chatbericht dat eindigt op `.md` (bijv. `docs/decisions.md:5`) wordt klikbaar en opent het
  bestand op die regel.
- Open bestanden staan als tabbladen bovenaan; de app onthoudt ze per project (localStorage).

### 2. Lezen en bewerken

- Twee standen, wisselen met het oog-icoon:
  - **Lezen**: gerenderde markdown (we hebben al `md()` in `app.js`), met regelnummers in de kantlijn
    zodat opmerkingen een plek hebben.
  - **Bewerken**: bronbewerking met regelnummers. Opslaan met Ctrl+S of de knop; niet-opgeslagen
    wijzigingen tonen een stip op het tabblad.
- Conflicten: de server geeft bij elk bestand een `version` (sha256 van de inhoud). Opslaan stuurt de
  versie mee; is het bestand intussen veranderd (door een bot of een collega), dan krijg je een
  melding met de keuze *herladen* of *toch overschrijven*, plus een diff.
- Verandert het bestand terwijl je het alleen leest, dan herlaadt het vanzelf en lichten de gewijzigde
  regels kort op.

### 3. Opmerking voor een bot

- Klik op `+` naast een regel, of selecteer meerdere regels. Er opent een vak "Regel 5" / "Regels 5–8".
- Je typt een opmerking en kiest een bot (standaard de laatst gebruikte; `@naam` in de tekst werkt ook).
  Knoppen: **Opmerking** (alleen notitie voor het team) en **Vraag aan @bot**.
- Bij *Vraag aan @bot*:
  1. De app maakt een snapshot van het bestand (voor ongedaan maken).
  2. De bot krijgt een beurt met: pad, versie, de gekozen regels (met de geciteerde tekst), de opmerking en
     de instructie om alleen dat bestand aan te passen en kort te melden wat hij deed.
  3. In het opmerkingvak zie je "@bot is bezig…"; de bot bewerkt het bestand met zijn gewone tools.
  4. Na de beurt herlaadt de editor het bestand en toont de wijziging als inline diff
     (groen/rood) met **Behouden** en **Ongedaan maken** (terug naar de snapshot).
  5. Het antwoord van de bot komt als reactie onder de opmerking; je kunt verder reageren ("nog korter"),
     wat weer een beurt start. Daarna kun je de opmerking **Afronden**.
- Opmerkingen blijven staan voor het team (zoals in een PR-review) tot ze afgerond zijn. Ze zijn verankerd
  op de geciteerde tekst, niet alleen op het regelnummer, zodat ze meeschuiven als het bestand verandert;
  vindt de app de tekst niet meer terug, dan komt de opmerking onder "Verouderd".

### 4. Opmerkingen voor collega's

- Hetzelfde opmerkingvak, maar met **Opmerking** in plaats van *Vraag aan @bot*. Een `@persoon` in de tekst
  telt als vermelding: die persoon krijgt een melding (badge) en een link naar de opmerking.
- Collega's reageren in dezelfde draad. Een draad kan op elk moment alsnog naar een bot ("@code verwerk
  deze opmerkingen"); dan krijgt de bot de hele draad mee.
- Tellertje per bestand in de boom/tabbladen: aantal open opmerkingen.

### 5. Repo-bestanden

- Een `.md` in `/workspace/repos/<repo>` open je gewoon in de boom. Bij de eerste bewerking (zelf of via een
  opmerking) maakt de app een **documentchat** met een eigen worktree (`tb-worktree <repo>`, branch
  `bot/<bot>/chat-<id>`) en opent hij het bestand uit die worktree. Het tabblad toont de branch.
- De hoofdcheckout wordt nooit aangeraakt; meerdere documenten in dezelfde repo kunnen dezelfde
  documentchat/worktree delen (één per repo per persoon die begon, zie open vragen).
- Committen, pushen en een PR maken vraag je in de documentchat aan de bot, zoals nu.

## Ontwerp

### Waar draait de bot-beurt?

Besloten: **elk document (of elke repo-worktree) krijgt een eigen chat**, lui aangemaakt bij de eerste vraag
aan een bot, met de naam `📄 docs/decisions.md` en een link naar het bestand. Chats krijgen daarvoor een veld
`doc_path` (en voor repo's de worktree), zodat de app de chat terugvindt en in de zijbalk apart kan groeperen.

- De bot heeft zo de context van eerdere opmerkingen op hetzelfde document, en het team kan meelezen en de
  werkpagina van de beurt gebruiken zoals nu.
- In de editor zie je alleen de draad bij de opmerking; de chat is de "achterkant".
- De bot in een documentchat heeft gewoon toegang tot het hele project (`/workspace`, repos, DevOps) én kan
  **op verzoek andere chats van het project lezen**, bijv. "verwerk wat we in chat 'Architectuur' besloten
  hebben". Daarvoor komen er twee nieuwe tools (zie hieronder).
- Toestemming: een opmerking "Vraag aan @bot" geldt als toestemming om dát bestand te schrijven; die
  `write_file`/bewerking hoeft niet nog eens goedgekeurd te worden. Andere schrijfacties volgen de gewone
  goedkeuringsregels.

### Nieuwe bot-tools: andere chats lezen

Voor de gewone bots (`app/tools.py`) en de coding bot (teambots-MCP):

| Tool | Doel |
|---|---|
| `list_chats` | chats van het project: id, naam, laatst actief (geen gearchiveerde, tenzij gevraagd) |
| `read_chat` | `{chat_id or name, limit?, before?, query?}` → berichten (tekst, auteur, tijd), max ~50 per keer |

- Alleen lezen, alleen chats van hetzelfde project; approval `never`.
- Systeemprompt: "gebruik deze alleen als iemand erom vraagt of naar een andere chat verwijst", zodat bots
  niet uit zichzelf in andere gesprekken gaan neuzen.
- Dit is los van de editor ook nuttig in gewone chats.

### Backend (FastAPI)

Nieuw `app/api/docs.py`, alles via de bestaande sandbox-API (`read_file`, `write_file`, `list_files`) en
`workspace_path()` voor padcontrole. Alleen projectleden (`access.member_project`).

| Endpoint | Doel |
|---|---|
| `GET /api/projects/{id}/docs` | boom van `.md`-bestanden (toegestane mappen, max diepte/aantal) |
| `GET /api/projects/{id}/doc?path=` | `{text, version}` |
| `PUT /api/projects/{id}/doc?path=` | `{text, base_version, force?}` → `409` met huidige versie bij conflict |
| `GET /api/projects/{id}/doc/snapshots?path=` | snapshots (voor ongedaan maken / diff) |
| `POST /api/projects/{id}/doc/restore` | `{path, snapshot_id}` |
| `GET/POST /api/projects/{id}/doc-comments?path=` | opmerkingen lezen/plaatsen |
| `POST /api/doc-comments/{cid}/ask` | `{bot_id, text}` → snapshot + bericht in documentchat + beurt |
| `PATCH /api/doc-comments/{cid}` | afronden / heropenen |
| `POST /api/projects/{id}/doc/worktree` | `{path}` → documentchat + worktree voor een repo-bestand |

Regels:
- Alleen `.md`, alleen UTF-8, max 1 MB; paden binnen `/workspace`, niet in `.git`. Schrijven onder
  `/workspace/repos/` wordt geweigerd; de client schakelt dan over naar de worktree van de documentchat
  (`POST /api/projects/{id}/doc/worktree {path}` → `{chat_id, worktree_path}`).
- Elke schrijfactie (door de app) publiceert `{"type": "doc", "path", "version"}` via `events.publish`.
- Wijzigingen door bots gaan buiten de app om (shell/tools). Daarom: na elke beurt die bij een
  documentopmerking hoort, leest de app het bestand opnieuw en publiceert een `doc`-event als de versie
  veranderd is. Voor open bestanden zonder bot-beurt pollt de client elke ~10 s goedkoop op de versie
  (alleen hash), tot we een file-watcher in de sandbox hebben.

Nieuwe tabellen (SQLModel, in `db.py`):
- `DocComment`: project_id, path, quote (geciteerde tekst), line_start, line_end, author_id, status
  (open/afgerond/verouderd), chat_id (leeg zolang er geen bot bij is), created_at.
- `DocCommentMention`: comment/reply → user, gelezen ja/nee (voor de badges, zoals bij chatvermeldingen).
- `DocCommentReply`: comment_id, author (persoon of bot), text, turn_id, created_at.
- `DocSnapshot`: project_id, path, version, text, created_by, created_at (laatste 20 per bestand bewaren).

### Prompt voor de bot

Het bericht in de documentchat is gewoon een chatbericht met `@bot`, zodat de bestaande routering werkt.
De app vult het aan met een vaste blok:

```
@code Opmerking bij /workspace/docs/decisions.md, regels 5–6 (versie 3f2a…):
> - **D-xx — conventional choices** for low-level details the spec leaves open
> and that do not affect invariants or contracts (§30.9).

Opmerking van Koen: maak hier één zin van en verwijs naar §30.9.

Pas alleen dit bestand aan, laat de rest ongewijzigd, en antwoord in 1–2 zinnen wat je hebt veranderd.
```

### Frontend (vanilla JS, geen build-stap)

- Nieuwe view `docs` in `app.js` (of, gezien de omvang, een apart `docs.js`): tabbladen, boom, lees-/
  bewerkstand, kantlijn met `+`, opmerkingvakken, diffweergave.
- Editor: fase 1 een `<textarea>` met regelnummerkolom (geen afhankelijkheden). Fase 2 eventueel
  CodeMirror 6 als gevendorde ESM-bundle in `app/static/vendor/` voor syntax-highlighting en betere
  selectie/annotaties.
- Diff: simpele regel-diff (LCS) in JS; bestanden zijn klein.

## Fasering

1. **Lezen + bewerken**: boom, tabbladen, lees/bewerk, opslaan met conflictdetectie, klikbare `.md`-paden in
   chat. Repo-bestanden alleen lezen in deze stap. (Klein, direct bruikbaar.)
2. **Opmerkingen voor collega's**: draden, @vermeldingen, badges, verankering op geciteerde tekst.
3. **Bot + documentchat**: "Vraag aan @bot", documentchat, snapshots, diff met behouden/ongedaan maken,
   tools `list_chats`/`read_chat`.
4. **Repo-bestanden bewerken**: worktree per documentchat, branch op het tabblad.
5. **Verfijning**: CodeMirror, file-watcher in plaats van pollen, meer bestandstypen.

## Anti-goals

- Iemand buiten het project kan via de editor een bestand lezen of schrijven.
- De editor schrijft buiten `/workspace` of in `.git`.
- Een bot-wijziging overschrijft stil onopgeslagen werk van een persoon (altijd conflictmelding).
- Een bot past bij een opmerking andere bestanden aan dan het genoemde, zonder dat dat zichtbaar is.

## Besluiten (feedback Koen, 2026-11-26)

- Chatbericht → `.md` vervalt als functie; dat vraag je aan een bot.
- Repo-bestanden moeten bewerkbaar zijn, via een aparte (document)chat met worktree.
- De bot in een documentchat heeft toegang tot het project en leest op verzoek andere chats.
- Opmerkingen voor collega's (zonder bot) komen erin.

## Open vragen

1. **Bot past direct aan of stelt voor**: voorstel blijft direct aanpassen met snapshot + ongedaan maken
   ("on the spot"). Alternatief: de bot levert een diff die je eerst accepteert.
2. **Eén worktree per document of per repo**: voorstel is één documentchat + worktree per repo per persoon,
   zodat je meerdere bestanden in één branch/PR kunt wijzigen.
