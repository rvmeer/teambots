# App en UI

Wat de webapp zelf doet, los van wat chats en bots doen: de indeling van het scherm, de zijbalk, installeren als app, het bezig-bolletje, de overlay tijdens een uitrol, links naar de projectcomputer, de URL en de terug-knop, de pagina Bestanden, het Scherm, en het gedrag op telefoons. De UI is vanilla JavaScript zonder buildstap (`app/static/app.js`, `docs.js`, `app.css`, `index.html`). Voor gebruikers en voor wie aan de frontend werkt. Stand `main` van 30-11-2026.

## Waarom

- **Werkt op laptop en telefoon, zonder app-store.** Een PWA is installeerbaar op Android en iOS zonder native app ([besluit 017](../decisions/017-pwa-zonder-offline-cache.md), chat #41 *PWA*). Een offline-cache is bewust weggelaten: chats zijn live data en een verouderde chat is erger dan "geen verbinding". Pushmeldingen zijn een latere stap.
- **Zien dat een bot bezig is zonder de chat te openen** ("een langzaam bubbling bolletje", chat #9 *notificaties*, bericht 1048).
- **Geen foutmeldingen tijdens een uitrol** ("Indien de application aan het deployen is krijg ik errors, dat wil ik niet", chat #9, bericht 1318; [besluit 018](../decisions/018-deploy-overlay.md)). Sinds elke merge naar `main` automatisch uitrolt, gebeurt dat vaak.
- **De URL zegt wat je ziet** (chat #51 *url updates*, bericht 5549). Eerst bleef de URL altijd `/`, waardoor "terug" TeamBots verliet in plaats van naar de vorige chat te gaan, en de app de `?project=&chat=` uit links van de server zelf wiste. Gekozen is de bestaande vorm met queryparameters (`/?project=12&chat=34`) in plaats van paden als `/p/12/c/34`, omdat bestaande links dan blijven werken en de server niets hoeft te weten (bericht 5624: "1 is prima"). "Terug sluit eerst een overlay" is meteen meegenomen ("neem fase 2 maar meteen mee").
- **Mobiel bruikbaar houden.** Het toetsenbord schoof de hele pagina omhoog, waardoor de menubalk verdween (chat #43 *Menu kwijt*, berichten 3292 en 3298). Gekozen is de hoogte mee te laten bewegen met het zichtbare deel, niet het automatisch focussen uit te zetten (bericht 3319).
- **Kleine gemakken uit gebruik** (chat #34): de volledige chatnaam bij hover en een verstelbare zijbalk (bericht 2559), geplakte afbeeldingen als thumbnail in plaats van markdown-tekst (2506).
- **De hele werkplek kunnen bekijken** (pagina Bestanden) en **zien wat de browser van de bots ziet** (Scherm), zodat je kunt meekijken of inloggen waar een bot dat niet kan.

## Wat het doet

### Indeling
- **Niet ingelogd**: een inlogscherm met logo, **Inloggen met Microsoft** en eventueel een foutmelding ([projecten-en-leden.md](projecten-en-leden.md)).
- **Ingelogd**: links de **zijbalk**, rechts de bovenbalk (☰, titel, werkitem-chips, projectnaam, ⋯) met daaronder de inhoud en onderaan het tekstvak.
- Zonder projecten: "Welkom bij TeamBots" met **Nieuw project**; met projecten maar zonder keuze: "Kies een project".

### Zijbalk
Van boven naar beneden:

| Blok | Inhoud |
|---|---|
| TeamBots | Logo en **+** (nieuw project) |
| Projectkiezer | Het huidige project met rol en repo-koppeling; klik voor de andere projecten met hun badges, en **Nieuw project** |
| Chats | Actieve chats met bezig-bolletje, badge en ⋯; **+** voor een nieuwe chat; daaronder **Gearchiveerd (n)** ([chats-en-mentions.md](chats-en-mentions.md)) |
| Bots | Elke bot met `@handle`; klik opent de instellingen van de bot; **+** voor een nieuwe bot ([bots.md](bots.md)) |
| Mensen | Elk lid met `@handle`; tooltip met de rol, klik opent de persoonsdialoog |
| Project | **Documenten**, **Bestanden**, **Scherm** (met een stip als het aan staat), **Instellingen**, en voor eigenaars **Overzicht** ([projectoverzicht.md](projectoverzicht.md)) |
| Context | Onder het kopje **Context**: **Instructies** (`AGENTS.md` van het project, bewerkbaar, en per bot een link naar zijn instructies), **Skills** ([skills.md](skills.md)), **Connectors** (Repo-koppeling en MCP-servers, [mcp-client.md](mcp-client.md)) en **Kennis** (`memory/` en `users/` van `/workspace/knowledge` inzien, bewerken, nieuw maken en verwijderen; elke wijziging is een git-commit, `app/api/knowledge.py`) |
| Gepland | Alle geplande opdrachten van het project met chat, bot, volgende run en laatste resultaat; aan/uit, nu draaien en verwijderen ([geplande-opdrachten.md](geplande-opdrachten.md)). Nieuwe plan je in een chat |
| Beheer | Alleen voor admins |
| Jouw naam | Menu met **Licht/Donker thema**, **Thema van systeem** en **Uitloggen** |

- **Breedte**: de rand van de zijbalk is te slepen tussen 200 en 560 px; de breedte wordt per browser onthouden (`localStorage` `tb-sidew`). Dubbelklik zet hem terug op 264 px. Op een smal scherm (tot 860 px) is er geen greep en is de zijbalk hoogstens 85 % van het scherm.
- **Lange namen** worden afgekapt; de volledige naam van chat of project staat in de tooltip.
- **Thema**: licht, donker of volgens het systeem; de keuze wordt per browser onthouden (`tb_theme`).

### Op de telefoon
- De zijbalk schuift over de pagina; ☰ opent en sluit hem. Een rode stip op ☰ betekent ongelezen meldingen. Kies je iets in de zijbalk, dan sluit hij.
- De app is precies zo hoog als het zichtbare deel van het scherm (`100dvh`, en op iOS `visualViewport`), en staat altijd bovenaan. Opent het toetsenbord, dan wordt de chat korter en blijft de menubalk staan. Tijdens inzoomen met twee vingers past de app niets aan, zodat je kunt rondschuiven. Op Android helpt `interactive-widget=resizes-content` in de viewport-tag.
- Ruimte rond notch en home-indicator via `viewport-fit=cover` en CSS.

### Installeren als app (PWA)
- **Android (Chrome)**: menu → *App installeren*. **iOS (Safari)**: deelknop → *Zet op beginscherm*.
- `manifest.webmanifest`: naam TeamBots, start-URL en scope `/`, `display: standalone`, donkere achtergrond (`#0c0c0d`), iconen 192 en 512 px, een maskable icoon voor Android en `apple-touch-icon.png` voor iOS.
- `sw.js` (service worker) slaat niets op. Alleen bij het laden van een pagina zonder netwerk toont hij "Geen verbinding met TeamBots." met **Opnieuw proberen**; API-aanroepen, de live-verbinding en bestanden gaan altijd rechtstreeks naar het netwerk.
- `/sw.js` en `/manifest.webmanifest` staan op de root, zodat de service worker de hele app dekt.

### Nieuwe versies en caching
- `index.html`, `sw.js`, het manifest en alles onder `/static` krijgen `Cache-Control: no-cache` met een ETag: de browser vraagt bij elke keer laden of er iets veranderd is en krijgt meestal een goedkope 304 (commit `9aa06f3`; aanleiding: na een release hield de browser de oude `app.js` vast).
- `app.js`, `docs.js` en `app.css` hebben daarnaast een versienummer in de URL (`?v=3`) dat wordt opgehoogd als telefoons de nieuwe bestanden moeten ophalen.

### Bezig-bolletje
- Bij elke chat waarin een bot bezig is of in de wachtrij staat, staat in de zijbalk een groen bolletje dat langzaam pulseert (2,4 s per puls), met tooltip "Een bot is bezig in deze chat". Alle leden zien het, ook als de chat dicht is.
- De chatlijst van de API geeft per chat de lopende beurten (`live_turns`); daarna zet de live-verbinding het bolletje aan en uit bij elke beurtwijziging.
- Met "minder beweging" in het besturingssysteem pulseert het niet.

### Overlay tijdens een uitrol
1. Antwoordt de app niet, of valt de live-verbinding weg en antwoordt `/healthz` niet, dan verschijnt een modaal venster "TeamBots wordt bijgewerkt" met een draaiend icoon. Het gaat niet weg met Esc; foutmeldingen worden weggehaald en er komen geen nieuwe bij.
2. Herkend wordt: een antwoord met de header `X-TeamBots-Down` (van Caddy), een 502 of 504 zonder JSON, of een mislukte verbinding terwijl de browser online is. Is de browser offline, dan komt er in plaats daarvan "Geen internetverbinding".
3. Elke 2 seconden vraagt de pagina `/healthz`. Antwoordt die weer, dan laadt de pagina opnieuw op dezelfde URL (zelfde chat), met de nieuwe versie. Niet verstuurde tekst staat nog in het tekstvak.
4. **Caddy** probeert bij een herstart 5 seconden opnieuw (elke 500 ms). Lukt het niet, dan krijgen `/api/*`, `/auth/*`, `/mcp` en `/healthz` een 503 met `X-TeamBots-Down`, en krijgt een volledige paginalaad een eigen pagina "TeamBots wordt bijgewerkt" die zichzelf elke 5 seconden ververst.
5. `scripts/deploy.sh` herlaadt Caddy met de nieuwe configuratie voordat de app herstart.

### Live-verbinding
Per open project houdt de pagina een Server-Sent Events-verbinding open (`/api/projects/{id}/events`) met een hartslag elke 20 seconden. Na herverbinden, of als het tabblad weer zichtbaar wordt na slapen, haalt de pagina project, chat en beurten opnieuw op ([chats-en-mentions.md](chats-en-mentions.md)). Wisselen van project sluit de oude verbinding.

### Links naar de projectcomputer
De opmaak van `/workspace`-links in berichten staat in [chats-en-mentions.md](chats-en-mentions.md#afbeeldingen-en-bestandslinks). Wat de app ermee doet:
- **Afbeeldingen** worden geladen via `GET /api/projects/{id}/workspace?path=...`: alleen voor leden, alleen PNG, JPG, GIF en WebP, met `nosniff`. Een afbeelding van buiten `/workspace` wordt niet getoond.
- **`.drawio`** opent de draw.io-editor in TeamBots; **`.md`** opent het document in **Documenten**; een **ander bestand of een map** opent de pagina **Bestanden** op die plek ([bestanden-en-diagrammen.md](bestanden-en-diagrammen.md)).

### URL en terug-knop
- De URL zegt steeds wat je ziet, zodat terug, vooruit, verversen en een link delen werken:

  | Je ziet | URL |
  |---|---|
  | Chat | `/?project=12&chat=34` (met `&message=56` scrolt de app naar dat bericht en licht het kort op) |
  | Bestanden | `/?project=12&view=files&path=<map>&open=<bestand>` |
  | Documenten | `/?project=12&view=docs&doc=<pad>` |
  | Overzicht (eigenaars, admins) | `/?project=12&view=overview` |
  | Instellingen | `/?project=12&view=settings` |
  | Context (`tab=instructies`, `skills`, `connectors`, `kennis`) | `/?project=12&view=context&tab=skills` |
  | Gepland | `/?project=12&view=planned` |
  | Beheer (admins) | `/?view=admin` |

- Elke navigatie door de gebruiker (project, chat, pagina, map, bestand, documenttabblad) geeft één stap in de geschiedenis; binnenkomende berichten, scrollen en uitklappen niet.
- De paginatitel volgt: `# chat · project · TeamBots`, of `Bestanden`, `Documenten`, `Instellingen`, `Context · Skills`, `Gepland`, `Beheer`, `Overzicht`.
- **Terug** sluit eerst een overlay: de zijbalk op de telefoon, het **Scherm** en de **draw.io-editor** (bij niet-opgeslagen wijzigingen eerst een vraag). Navigeren vanuit de open zijbalk laat geen loze terug-stap achter.
- Onbekend project of chat in de URL: de melding "Dit project bestaat niet (meer) of je bent er geen lid van", terugvallen op het laatst geopende project (`localStorage` `tb_project`) of de eerste actieve chat; de URL wordt gecorrigeerd.
- Na inloggen kom je terug op de URL waar je heen wilde. Eenmalige parameters (`invite`, `github`, `github_error`, `message`, `login_error`) verdwijnen na gebruik.

### Bestanden-pagina
- Bladert door de hele `/workspace` van het project, standaard in de worktree van de open chat (`work/chat-<id>/<repo>`). De boom zelf is alleen-lezen; uploads (toevoegen en verwijderen), diagrammen (**Nieuw diagram**, **Bewerken**) en `.md`-documenten (**Bewerken en opmerkingen**) bewerk je vanaf deze pagina.
- De routes volgen het WebDAV-model (map = lijst met naam, type, grootte, tijd; bestand = GET), zodat er later een WebDAV-endpoint bij kan. Paden worden dubbel gecontroleerd: `clean_path` weigert absolute paden en `..`; in de projectcomputer worden symlinks opgelost en wordt alles buiten de workspace geweigerd.
- Details: [bestanden-en-diagrammen.md](bestanden-en-diagrammen.md).

### Scherm en projectcomputer
- Elke projectcomputer heeft een browser (Chromium via Playwright) en een **Scherm** (Xvfb met x11vnc), standaard uit. Een persoon of een bot (tool `screen`) zet het aan als iemand moet inloggen of wil meekijken; het gaat uit na 30 minuten zonder aanroepen en zonder kijkers.
- In de app toont noVNC (`/novnc/`) het scherm via de websocket `/api/projects/{id}/screen/ws`; de app controleert het lidmaatschap en geeft de bytes door aan sandboxd, die de VNC-server in de container bereikt.
- Bovenin het Scherm staat een waarschuwing: wie daar inlogt, deelt die login met alle leden en bots van het project.
- Elke bot heeft per chat een eigen tabblad. Het Scherm volgt het tabblad dat het laatst iets deed, tenzij een lid in de keuzelijst een chat kiest (`POST …/screen/show`; leeg = weer volgen).
- Zonder viewer (`TB_SANDBOX=local`) geeft `GET …/screen` `viewer: false` en stopt de viewer met opnieuw proberen.
- Instellingen → **Projectcomputer** toont of er een nieuwere versie (image) is en heeft **Herstarten** (elk lid; lopende beurten stoppen, bestanden blijven). Zonder herstart stopt de app een computer op een oud image zodra er geen bot bezig is.
- Code: `sandbox/tb-browser`, `app/browser.py`, `app/api/screen.py`.

## Regels en randgevallen

- **Welke onderdelen je ziet**: Overzicht alleen als eigenaar van het open project; Beheer alleen als admin; Spraak (🎙) alleen als een admin het voor het project aanzette.
- **Lokaal opslaan** (`localStorage`): thema, zijbalkbreedte, laatst geopende project, niet verstuurde tekst per chat (`tb-draft-<chat>`). In een prive-venster kan dat ontbreken; de app werkt dan zonder.
- **HTTPS** is nodig om te installeren; lokaal werkt installeren alleen in Chrome op `localhost`.
- **De overlay verschijnt ook bij een storing** en zegt dan toch "wordt bijgewerkt".
- **Afbeeldingen van buiten de projectcomputer** (`![..](https://...)`) worden niet getoond; ze blijven tekst.

## Waar in de code

- `app/static/app.js`:
  - opbouw: `render`, `renderSide`, `renderTop`, `renderView`, `openSide`, `closeSide`, `setSideWidth` (`SIDE_W`), `setTheme`;
  - uitrol: `Unavailable`, `isDownResponse`, `appDown`, `waitUntilUp`, `checkUp`, `reloadHere`;
  - live: `connectEvents`, `resync`, `onEvent`, `busyDot`, `trackBusy`;
  - URL: `NAV`, `navStart`, `urlOf`, `pageTitle`, `syncUrl`, `applyUrl`, `overlayOpened`, `overlayClosed`, `showMessage`;
  - telefoon: het blok `visualViewport` bovenaan (`--app-h`);
  - links: `inline`, `wsImage`, `wsDiagram`, `wsFile`, `docLink`;
  - overige pagina's: `showFiles`, `openScreen`, `openDiagram`, `start`.
- `app/static/index.html` (viewport, manifest, iOS-tags, registratie van de service worker), `app/static/sw.js`, `app/static/manifest.webmanifest`, `app/static/app.css` (`.busy` met `@keyframes bubble`, `prefers-reduced-motion`).
- `app/main.py`: `/`, `/sw.js`, `/manifest.webmanifest` met `no-cache`, `RevalidatedStatic` voor `/static`, `/healthz`, `/api/config`.
- `deploy/Caddyfile`: `lb_try_duration 5s`, `handle_errors` met `X-TeamBots-Down` en de verversende pagina.
- `app/api/files.py`: `GET /api/projects/{id}/workspace` (afbeeldingen); `app/api/tree.py` (Bestanden).

## Geschiedenis en bronnen

| Commit | Datum | Onderwerp |
|---|---|---|
| `b72027b` | 20-11 | Web-UI |
| `9aa06f3` | 23-11 | Statische bestanden altijd hervalideren |
| `7f520ba`, `b52ebcd` | 23-11 | Projectkeuze als zwevende dropdown in de zijbalk |
| `8060bb7` | 23-11 | Hartslag in de live-verbinding, opnieuw ophalen na herverbinden, concepten per chat |
| `f273a9a` | 24-11 | Pulserend bolletje bij chats met een bezige bot (PR 97452) |
| `f166bd8` | 24-11 | Modale popup tijdens een uitrol (PR 97455) |
| `367ee01` | 25-11 | Volledige chatnaam bij hover, verstelbare zijbalk |
| `1e5ae2a` | 26-11 | Installeerbaar als app op Android en iOS (PR 97676) |
| `387d609` | 26-11 | Menubalk blijft in beeld als het toetsenbord opent |
| `5915301` | 26-11 | De hele `/workspace` bekijken, standaard in de worktree van de chat |
| `4540be5` | 26-11 | `[naam](/workspace/...)` opent het bestand (PR 97709) |
| `6120169` | 27-11 | Browser en scherm op de projectcomputer |
| `c9ee50b` | 27-11 | URL volgt de app; terug sluit eerst zijbalk, scherm of diagram (PR 97764) |
| `755e54a` | 27-11 | Projectcomputer naar een nieuw image, automatisch en met knop |
| `f01d6ee` | 27-11 | Kiezen welke chat het scherm laat zien |

Chats: #9 *notificaties* (1048 tot 1387, 1928), #34 *render van copy/paste en emoys* (2506, 2559, 2569, 2573), #41 *PWA* (2924, 2957, 4063), #43 *Menu kwijt* (3292, 3298, 3319, 3348), #51 *url updates* (5549, 5573, 5624, 5736, 5882).

## Open punten

- **De overlay zegt "Bots die bezig waren, worden gestopt."** Sinds [besluit 021](../decisions/021-beurten-overleven-een-herstart.md) gaat een bezige bot na de herstart verder; de tekst in `appDown` is verouderd.
- **Pushmeldingen** in de PWA en browsermeldingen voor mentions zijn niet gebouwd ([voorstellen.md](voorstellen.md)).
- **Niet getest op echte telefoons**: installeren als PWA, de toetsenbordfix en de terug-veeg op Android zijn alleen in een nagebootste browser gecontroleerd (chat #41 bericht 4063, chat #43 bericht 3348, chat #51 bericht 5882). Of het in de praktijk werkt, is niet geverifieerd.
- **Inklappen van Gearchiveerd** in de zijbalk werkt niet als de open chat gearchiveerd is; een herontwerp (SVG-pijl, kleinere letter, keuze per project onthouden) is voorgesteld op 30-11 maar niet gebouwd (zie [chats-en-mentions.md](chats-en-mentions.md#open-punten)).
- **Tabtitel**: het aantal meldingen `(n) TeamBots` wordt bij elke navigatie overschreven door de paginatitel (zie [chats-en-mentions.md](chats-en-mentions.md#open-punten)).
- **Nette paden** (`/p/12/c/34`) in plaats van queryparameters zijn bewust niet gekozen; kan later als de server de paden kent.
- **WebDAV** op de Bestanden-pagina staat als "later" in [voorstellen.md](voorstellen.md).
- **Web en worker scheiden**, zodat een UI-uitrol de bots niet raakt, is de volgende stap van besluit 021 en nog niet gebouwd.
