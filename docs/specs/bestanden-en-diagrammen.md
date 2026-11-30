# Bestanden en diagrammen

Alles wat bots en mensen in een project maken, staat in `/workspace` op de projectcomputer: uploads, clones, worktrees, documenten en diagrammen. Deze spec beschrijft hoe mensen daar vanuit de app bij komen: bestanden uploaden, de werkruimte bekijken, draw.io-diagrammen bewerken en markdown-documenten lezen, bewerken en laten verbeteren door een bot. Voor iedereen die in een project werkt en voor wie deze onderdelen onderhoudt.

## Waarom

- **Eén gedeelde werkruimte, zichtbaar voor het team.** Bots schrijven hun werk naar `/workspace`; mensen konden eerst alleen hun eigen uploads zien ("bestanden zijn nu alleen wat ik hier inzet", chat *bestanden*, [2501]). @koen wilde alle details kunnen zien, met later viewers, review en editors erop ([2500]). Afgesproken: Bestanden opent standaard in de worktree van de chat, en via het pad kom je bij de andere worktrees en mappen ([2857]).
- **REST nu, WebDAV later.** De vraag was of een standaard als WebDAV beter was ([2981]). Advies en keuze ([2983], [2990]): WebDAV niet als basis voor de webweergave, want een browser spreekt geen WebDAV, WebDAV kent geen worktrees, branches of chats, en Verkenner/Finder kunnen niet met de sessiecookie overweg. Wel zijn de routes naar het model van WebDAV opgezet (een map geeft leden met naam, type, grootte en tijd; een lid haal je op met GET), zodat er later een WebDAV-endpoint naast kan.
- **Diagrammen die iedereen kan bewerken, zonder data naar buiten.** Bots maakten PNG's met een script; aanpassen kon alleen door het script opnieuw te draaien. Gekozen is de officiele embed-modus van draw.io, en die **zelf gehost** in plaats van `embed.diagrams.net`, zodat diagrammen met klantdata de VM niet verlaten (chat *diagrammen*, [2757]).
- **Nooit stil overschrijven.** Bots en collega's kunnen hetzelfde bestand tegelijk wijzigen. Daarom slaat de editor op met een versie (ETag of sha256) en volgt bij een verschil een conflict of samenvoeging, nooit een stille overschrijving ([2757]; ontwerp md-editor, anti-goals).
- **Markdown is waar veel teamwerk eindigt** (specs, besluitenlogs, plannen). @koen wilde `.md` kunnen bewerken en een opmerking bij een regel aan een bot kunnen geven die het bestand meteen verbetert (chat *claude like md review tool*, [2630]). Zijn keuzes ([2660], [2670]):
  - "chatbericht naar `.md`" vervalt als functie: dat is een eenvoudig verzoek aan een bot;
  - repo-bestanden moeten bewerkbaar zijn, via een aparte documentchat met worktree;
  - opmerkingen voor collega's (zonder bot) komen erin;
  - de bot past het bestand direct aan, met snapshot en *Ongedaan maken*, zonder goedkeuringsstap vooraf;
  - één documentchat en worktree per repo per persoon, zodat meerdere bestanden in één branch en één PR komen.
  Het voorstel om er een "deliverable" van te maken (bestand plus chat, status, reviewers, bestemming; [3126], [3426]) is op verzoek van @koen niet gebouwd ([4226]).
- **De bot werkt in een eigen chat per document.** Zo kent hij eerdere opmerkingen, ziet het team zijn stappen en goedkeuringen, en raakt de chat waarin je toevallig zat niet vervuild ([2641], ontwerp "Waar draait de bot-beurt?").

## Wat het doet

### Uploaden

1. In het berichtvak: de paperclip, slepen naar het berichtvak, of een afbeelding plakken. Een geplakte afbeelding heet `plak-JJJJMMDD-UUMMSS[-n].<ext>`.
2. De browser stuurt elk bestand naar `POST /api/projects/{id}/files`. De app schrijft het naar `/workspace/uploads/<naam>` op de projectcomputer en stuurt het event `files`.
3. Een afbeelding (PNG, JPG, GIF, WebP) verschijnt als miniatuur in het berichtvak en gaat mee als `![naam](/workspace/uploads/naam)`. Een ander bestand komt als pad `/workspace/uploads/naam` in de tekst.
4. Op de Bestanden-pagina kun je ook uploaden (meerdere tegelijk) en uploads verwijderen.

Bestandsnaam: alleen de basisnaam telt; tekens buiten `A-Z a-z 0-9 . _ - spatie` worden `_`, spaties en punten aan begin en eind vallen weg, een lege naam wordt `bestand`. Bestaat de naam al, dan wordt het `naam (2).ext`, `naam (3).ext`, enzovoort; er wordt nooit overschreven.

### Afbeeldingen in de chat

`![…](/workspace/pad.png)` in een bericht laadt de afbeelding via `GET /api/projects/{id}/workspace?path=…`, overal in `/workspace`. Alleen PNG, JPG, GIF en WebP; SVG is bewust uitgesloten omdat het script kan bevatten (anders 415). De browser mag het antwoord 60 seconden bewaren.

### Bestanden-pagina (de hele werkruimte, alleen lezen)

| Onderdeel | Gedrag |
|---|---|
| Startmap | De worktree van de huidige chat (`work/chat-<id>/<repo>`); zonder worktree `/workspace`. Een map die niet (meer) bestaat, valt terug op `/workspace`. |
| Worktrees | Alle worktrees onder `work/chat-<id>/<repo>`, die van deze chat bovenaan met *deze chat*. Per worktree: repo, chatnaam (of chat-id als de chat verwijderd is), branch, laatste commit (hash, onderwerp, datum) en *gewijzigd* bij niet-gecommitte wijzigingen. |
| Map | Kruimelpad omhoog; mappen eerst, dan bestanden, op naam. `.git`, `node_modules`, `__pycache__`, `.venv`, `.pytest_cache`, `.mypy_cache` alleen met *Verborgen mappen tonen*. Maximaal 2000 items per map (daarna `truncated`). |
| Bestand openen | Tekst (UTF-8, zonder nulbytes) tot 1 MB als platte tekst; afbeeldingen inline; al het andere, of met *download*, als bijlage tot 50 MB. Elk antwoord heeft `nosniff`, `no-store` en `Content-Security-Policy: default-src 'none'; sandbox`. |
| Acties | `.drawio`: *Bewerken* (draw.io-editor). `.md`: *Bewerken en opmerkingen* (Documenten). |
| Uploads | Eigen kopje: lijst van `/workspace/uploads`, *Uploaden*, *Nieuw diagram* (vraagt een naam en maakt `uploads/<naam>.drawio`), *Verwijderen*. |

Links in een chatbericht:

| In het bericht | Opent |
|---|---|
| `[naam](/workspace/…/x.drawio)` | knop met potlood, opent de draw.io-editor |
| `[naam](/workspace/…/x.md)`, `docs/plan.md`, `docs/plan.md:12` | Documenten, eventueel op die regel |
| `[naam](/workspace/…)` (ander bestand of map) | Bestanden, in de map van dat bestand met het bestand open |

### draw.io-editor

**Hosting.** In `docker-compose.yml` draait `jgraph/drawio:32.7.7` (taal Nederlands, 768 MB geheugen, eigen CSP: alleen bronnen van de eigen origin). Caddy stuurt `/drawio/*` erheen, haalt `X-Frame-Options` weg en zet `frame-ancestors 'self'`: alleen de app mag de editor in een frame tonen. De editor leest en schrijft zelf nooit in `/workspace`; dat doet de app.

**Openen.**
1. De app haalt het diagram op met `GET /api/projects/{id}/diagram?path=…` (alleen `.drawio`, overal in `/workspace`). Het antwoord heeft een ETag: de eerste 32 tekens van de sha256 van de inhoud.
2. Bestaat het bestand niet, dan vraagt de app of er een nieuw diagram moet komen.
3. De editor opent in een dialoog over de hele pagina, in embed-modus (`embed=1&proto=json`), met donker thema als de app donker is. App en editor praten alleen via `postMessage`, en alleen met berichten van de eigen origin.

**Terwijl het open is.** Elke 10 seconden, en zodra het venster weer focus krijgt, vraagt de app met `If-None-Match` of er een nieuwere versie is (304 als dat niet zo is):
- zonder eigen wijzigingen laadt de editor de nieuwe versie ("Iemand anders heeft het diagram gewijzigd. Bijgewerkt naar de nieuwste versie.");
- met eigen wijzigingen voegt draw.io de andere versie samen met de jouwe (`merge`); lukt dat niet, dan zegt de statusregel dat opslaan hun versie overschrijft;
- is het bestand verwijderd, dan zegt de statusregel dat opslaan het opnieuw aanmaakt.

**Opslaan.**
1. Draw.io meldt `save`; de app vraagt een export als `xmlpng` (een PNG waarin het diagram zelf zit).
2. `PUT /api/projects/{id}/diagram?path=…` met de XML en de PNG (base64), en `If-Match: <etag>` (bestaand bestand) of `If-None-Match: *` (nieuw). Zonder een van beide: 428.
3. De server controleert: XML met `mxfile` of `mxGraphModel` als wortel (anders 400), een geldige PNG (magic bytes), en beide binnen `TB_MAX_UPLOAD_MB` (anders 413).
4. Klopt de versie niet meer (iemand anders sloeg intussen op, of het bestand is verwijderd of juist aangemaakt): 409. De app haalt dan de huidige versie op, voegt die samen met de jouwe en vraagt je te controleren en opnieuw op te slaan.
5. Anders schrijft de server `x.drawio` en `x.png` ernaast, stuurt het event `files` en geeft de nieuwe ETag terug. Afbeeldingen van die PNG in de chat verversen.

Sluiten met niet-opgeslagen wijzigingen vraagt bevestiging; Esc sluit de editor niet (Esc hoort bij de editor zelf). Browser-terug sluit hem ook.

**Afspraak voor bots** (in hun systeemprompt): diagrammen als ongecomprimeerde `.drawio` met een PNG met dezelfde naam ernaast, allebei in de chat tonen (`![…](….png)` en `[naam.drawio](….drawio)`), het bestand vlak voor een wijziging opnieuw lezen, alleen het gevraagde wijzigen, en na elke wijziging de PNG opnieuw maken met de tool `drawio_render` en bekijken. De diagrammen in deze repo volgen dezelfde afspraak, zie [../diagrams/README.md](../diagrams/README.md).

### Documenten (markdown)

**Openen.** *Documenten* in de zijbalk toont alle `.md`-bestanden in `/workspace` met een zoekveld. De lijst slaat verborgen mappen, `node_modules`, `__pycache__`, `venv`, `.venv`, `dist`, `build` en `site-packages` over, gaat maximaal 8 mappen diep, volgt geen symlinks en stopt bij 2000 bestanden. Open bestanden staan als tabbladen; welke tabbladen open zijn, onthoudt de browser per project.

**Drie standen per bestand**: bron met regelnummers, opgemaakt voorbeeld, en bewerken (opslaan met de knop of Ctrl+S). Een bestand mag maximaal 1 MB zijn en moet UTF-8 zijn (anders 413 of 415).

**Opslaan met versiecontrole.**
1. De editor onthoudt de versie (sha256) waarmee je begon en stuurt die mee (`PUT /api/projects/{id}/doc?path=…`, `base_version`).
2. Is het bestand intussen gewijzigd, dan geeft de server 409 met de huidige tekst en versie. De editor toont het verschil (regel voor regel: `-` hun regel, `+` de jouwe) en je kiest herladen of toch overschrijven (`force`).
3. Een nieuw document (*Nieuw document*) wordt aangemaakt met `base_version: null`; bestaat het al, dan volgt hetzelfde conflict.
4. Na opslaan stuurt de server het event `doc` met pad en versie.

**Live wijzigingen.** Open documenten worden bijgewerkt bij het event `doc` en elke 10 seconden opgevraagd zolang de pagina zichtbaar is (bots schrijven met hun eigen tools en sturen geen event). Zonder eigen wijzigingen komt de nieuwe tekst erin en lichten de gewijzigde regels 3 seconden op; ben je aan het bewerken, dan blijft je tekst staan en verschijnt de balk "Het bestand is intussen gewijzigd (door een bot of collega)" met *Herladen*. Weggaan met niet-opgeslagen werk vraagt bevestiging.

**Opmerkingen.**
1. In *Voorbeeld* selecteer je tekst en kies je met de rechtermuisknop *Opmerking* (of de 💬-knop bij de selectie op een telefoon, of Ctrl+Alt+M); in *Bron* klik je op `+` naast een regel (Shift-klik voor een bereik). Een selectie wordt via de bronregels van elk blok een regelbereik plus het geselecteerde stuk (`excerpt`), dat in Voorbeeld gemarkeerd blijft ([plan](../plans/review-in-voorbeeld.md)).
   - Wie iets moet doen, noem je in de tekst met `@`: elke genoemde **@bot** werkt de opmerking direct uit, meerdere bots na elkaar; elke genoemde **@persoon** krijgt een melding en de opmerking komt als bericht in de documentchat. Zonder `@` blijft het een notitie in de editor. De server bewaart pad, regels en de geciteerde tekst (tot 4000 tekens).
2. Zonder bot is het een opmerking voor collega's. Reageren kan in dezelfde draad; afronden zet de status op `resolved` (afgeronde opmerkingen zijn met een knop te tonen of te verbergen), een nieuwe reactie heropent hem.
3. Een opmerking volgt de geciteerde tekst als regels verschuiven (de dichtstbijzijnde plek waar de tekst precies terugkomt). Is die tekst weg, dan staat de opmerking onder *Verouderd*.
4. **Vraag aan @bot**: de server
   - maakt een snapshot van het bestand (`DocSnapshot`);
   - zoekt of maakt de documentchat `📄 <pad>` (opnieuw als die gearchiveerd of verwijderd is; een bestand in een worktree hoort bij de chat van die worktree);
   - plaatst daar namens jou een bericht met `@bot`, de geciteerde regels, eerdere reacties in de draad en de vaste opdracht: lees het bestand vlak voor je wijziging opnieuw, pas alleen dit bestand aan, antwoord in 1 tot 2 zinnen wat je veranderde (in een worktree: commit en push pas als iemand erom vraagt);
   - start de bot zoals bij een gewoon bericht; jij bent de aanspreker.
5. Onder de opmerking staan de status van de beurt, goedkeuringsvragen (Toestaan, Altijd, Weigeren), het antwoord van de bot en *Ongedaan maken*. Ongedaan maken zet het bestand terug naar de snapshot en bewaart de versie van dat moment ook als snapshot, zodat ook het ongedaan maken terug te draaien is.

**Repo-bestanden.** Bestanden in `/workspace/repos/<repo>` (de hoofdcheckouts) zijn in Documenten alleen te lezen; opslaan, een bot vragen en ongedaan maken geven 403. De knop *Bewerken in worktree* (`POST /api/projects/{id}/doc/worktree`):
1. zoekt of maakt per repo per persoon één documentchat `📄 <repo> (<voornaam>)`;
2. maakt met `tb-worktree` de worktree `work/chat-<id>/<repo>` op branch `docs/<handle>/chat-<id>`, vanaf de standaardbranch van origin (staat de worktree al op een andere branch, dan wordt die gebruikt);
3. opent het bestand in die worktree in bewerkmodus, met de branch en een knop naar de chat. Staat het bestand niet op de standaardbranch, dan meldt de editor dat.
Een volgend bestand uit dezelfde repo komt in dezelfde worktree, branch en chat; een collega krijgt een eigen. Opmerkingen op een worktree-bestand gaan naar die chat. Committen, pushen en de PR vraag je daar aan een bot.

## Regels en randgevallen

- **Toegang.** Alle endpoints vragen de login en lidmaatschap van het project (anders 401 of 404). Binnen een project mag elk lid alles: uploaden, verwijderen, lezen, diagrammen en documenten opslaan, opmerkingen plaatsen en een bot vragen. Er zijn geen rechten per rol.
- **Zonder login bereikbaar:** alleen de draw.io-editor zelf op `/drawio/` (de statische app van draw.io, zonder gegevens uit `/workspace`).
- **Paden.** `/workspace/…` en relatieve paden worden allebei geaccepteerd. Absolute paden en `..` worden geweigerd; het script op de projectcomputer volgt symlinks en weigert alles buiten `/workspace` (dubbele controle). Documenten weigeren paden in `.git`; diagrammen alleen `.drawio`.
- **Limieten.** Upload en diagram: `TB_MAX_UPLOAD_MB` (25 MB). Bekijken: 1 MB; downloaden: 50 MB. Documenten: 1 MB. Mappen: 2000 items. Documentenlijst: 2000 bestanden, 8 niveaus.
- **Inhoud nooit als pagina van de app.** Een upload die geen afbeelding is, komt als `application/octet-stream`-bijlage; `nosniff` en (bij Bestanden) een CSP-sandbox voorkomen dat een bestand als HTML of script draait.
- **Caddy en ETags.** `encode gzip` in Caddy verandert een ETag van `"abc"` in `"abc-gzip"`. De server negeert daarom `W/` en een achtervoegsel als `-gzip`, `-zstd`, `-br` of `-deflate` bij het vergelijken; zonder dat gaf elke opslag een conflict (chat *diagrammen*, [3667]).
- **PNG na een botwijziging.** Draw.io maakt de PNG bij opslaan in de editor. Een bot die de `.drawio` wijzigt, moet zelf `drawio_render` gebruiken; doet hij dat niet, dan is de PNG verouderd tot iemand opslaat.
- **Gegenereerde diagrammen.** Wie een diagram uit `docs/diagrams` in de editor opslaat, maakt het generatorscript in `src/` ongeldig; opnieuw draaien overschrijft de wijziging.
- **Documentchat** wordt pas gemaakt bij de eerste vraag aan een bot. Opmerkingen en snapshots blijven bewaard als het bestand verdwijnt.
- **Goedkeuringen** bij een vraag aan een bot volgen de gewone regels: met `TB_APPROVALS=1` vraagt `write_file` goedkeuring van de commentator, tenzij de bot automatisch goedkeurt. Het ontwerp wilde geen goedkeuringsstap vooraf; dat geldt alleen als goedkeuringen uit staan of de bot automatisch goedkeurt.

## Configuratie

| Wat | Waar | Betekenis |
|---|---|---|
| `TB_MAX_UPLOAD_MB` | omgeving | maximale grootte van een upload en van een diagram (25) |
| `TB_DOMAIN` | omgeving van compose | het domein voor Caddy en `DRAWIO_SERVER_URL` (`https://<domein>/drawio/`) |
| `drawio`-service | `docker-compose.yml` | image `jgraph/drawio:32.7.7`, `DRAWIO_LANG=nl`, `DRAWIO_CSP_HEADER`, 768 MB |
| `/drawio/*` | `deploy/Caddyfile` | reverse proxy naar `drawio:8080`, `frame-ancestors 'self'` |
| `TB_APPROVALS` | omgeving | of een vraag aan een bot goedkeuringskaarten oplevert |

Lokaal zonder Caddy (alleen `uvicorn`) is er geen draw.io-editor.

## Waar in de code

| Bestand | Wat |
|---|---|
| `app/api/files.py` | uploads (`GET`/`POST /api/projects/{id}/files`, `GET`/`DELETE …/files/{naam}`), `GET …/workspace?path=` (afbeeldingen), `GET`/`PUT …/diagram?path=` met ETag |
| `app/api/tree.py` | `GET …/tree?path=&hidden=`, `GET …/tree/file?path=&download=`, `GET …/worktrees?chat_id=` |
| `app/api/docs.py` | `GET …/docs`, `GET`/`PUT …/doc?path=`, `GET`/`POST …/doc-comments`, `POST /api/doc-comments/{id}/replies`, `PATCH /api/doc-comments/{id}`, `POST /api/doc-snapshots/{id}/restore`, `POST …/doc/worktree` |
| `app/static/app.js` | composer (`upload`, plakken, slepen), `showFiles`, `openDiagram`, de links in berichten (`inline`, `data-drawio`, `data-wsfile`, `doclink`) |
| `app/static/docs.js` | Documenten: tabbladen, bron, voorbeeld, editor, conflict met diff, live wijzigingen, opmerkingen (`docAnchor`, `docAskEl`), *Bewerken in worktree* |
| `app/tools.py` | `IMAGE_TYPES`, `workspace_path` |
| `app/sandbox/base.py` | `clean_path`, `_FILE_OP` (lezen, schrijven, lijst, verwijderen binnen `/workspace`) |
| `app/browser.py` | `drawio_render` |
| `app/agent.py` | de afspraak over diagrammen in de systeemprompt |
| `sandbox/tb-worktree` | worktree per chat |
| `app/db.py` | `DocComment`, `DocSnapshot`, `DocChat` |
| Ontwerp | [../superpowers/specs/2026-11-26-md-editor-design.md](../superpowers/specs/2026-11-26-md-editor-design.md) |
| Tests | `tests/test_files.py`, `tests/test_tree.py`, `tests/test_docs.py` |

## Geschiedenis en bronnen

| Commit | Datum | Onderwerp |
|---|---|---|
| `6e2bbcc` | 20-11 | bestanden uploaden naar het project |
| `bc3cd48` | 23-11 | afbeeldingen in de chat |
| `7a5d934` | 25-11 | geplakte afbeeldingen als miniatuur in het berichtvak |
| `e2922fc`, `9213894`, `f2d25a3` | 26-11 | ontwerp md-editor, bijgewerkt na feedback, open vragen beslist |
| `32c4863` | 26-11 | markdown-documenten openen, lezen en bewerken (fase 1) |
| `476db2a` | 26-11 | draw.io-diagrammen bewerken vanuit de chat, zelf gehost |
| `34f32dd` | 26-11 | wijzigingen van een bot of collega tijdens het bewerken (samenvoegen) |
| `5915301` | 26-11 | de hele `/workspace` bekijken, standaard in de worktree van de chat (PR 97701) |
| `6734a9e` | 26-11 | opslaan gaf altijd een conflict door de gzip-ETag van Caddy (PR 97705) |
| `4540be5` | 26-11 | `[naam](/workspace/…)` in de chat opent het bestand |
| `2de49a0` | 27-11 | opmerkingen per regel die een bot direct verwerkt (PR 97747) |
| `934f2ff` | 27-11 | `.md` in repos bewerken via een eigen worktree en documentchat (PR 97759) |

Chats:
- *bestanden*: wat de werkruimte is [2486]; alles willen zien [2500], [2501]; afspraak over de weergave [2857]; plan [2860]; WebDAV [2981], [2983], [2990]; gebouwd [3124], live [3731].
- *diagrammen*: embed-modus en zelf hosten [2757]; gebouwd [2827], [2846]; testplan met samenvoegen [3605]; ETag-fout door Caddy [3610], [3667]; PNG na botwijziging [3734].
- *claude like md review tool*: wens [2630]; voorstel [2641]; keuzes [2660], [2669], [2670]; fase 1 [2727]; deliverable [2988], [3126], [3426], [4226]; opmerkingen live [4825], [5238]; repo-bestanden [5537].

## Open punten

- **WebDAV** (`/dav/{project_id}/`, eerst alleen lezen met persoonlijke tokens, later schrijven met vergrendeling per worktree): afgesproken als latere stap, niet gebouwd en zonder besluit.
- **Fase 5 van de md-editor**: CodeMirror in plaats van een tekstvak, een file-watcher in plaats van pollen, andere bestandstypen (`.txt`, `.yaml`, code). Niet gebouwd.
- **@vermeldingen en meldingen bij opmerkingen voor collega's** stonden in het aangepaste voorstel ([2669], fase 2 in het ontwerp) maar zitten niet in de code: een opmerking stuurt niemand een melding.
- **Rechten per rol** (lezen, reviewen, bewerken) en een diff ten opzichte van de basisbranch waren voorzien ([2860], punt 10); niet gebouwd.
- **Deliverables** (bestand gekoppeld aan een chat met status en bestemming): voorgesteld, niet gebouwd.
- **Snapshots** (`DocSnapshot`, volledige tekst) worden nooit opgeruimd.
- **Geheimen leesbaar via Bestanden** (risico, niet in productie geverifieerd): `.secrets/<naam>.env` staat in `/workspace` en valt niet onder de verborgen mappen. De bestandsviewer leest met dezelfde gebruiker als de bots, dus elk lid kan de waarden waarschijnlijk via *Bestanden* of `GET …/tree/file?path=.secrets/<naam>.env` lezen. Dat botst met "Nobody gets a value back through the app" in `app/project_secrets.py` en [besluit 024](../decisions/024-projectgeheimen.md).
- **"Alleen lezen"** op de Bestanden-pagina geldt voor de werkruimte; uploads kan elk lid daar wel verwijderen.
- **Eerdere spectekst** zei dat de editor bij een wijziging door een bot vraagt of je wilt overschrijven. De code voegt samen (sinds `34f32dd`); deze spec volgt de code.
