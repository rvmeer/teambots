# App en UI

Wat de webapp zelf doet, los van chats en bots. Stand `main` 29-11-2026.

## Installeren als app (PWA)
- Android (Chrome): menu → *App installeren*. iOS (Safari): deelknop → *Zet op beginscherm*.
- `manifest.webmanifest`: naam, start-URL `/`, `display: standalone`, donkere achtergrond, iconen 192/512 px, maskable icoon (Android), `apple-touch-icon.png` (iOS).
- `sw.js`: geen cache; offline alleen een pagina "Geen verbinding". Ruimte rond notch en home-indicator via CSS.
- Besluit: [017](../decisions/017-pwa-zonder-offline-cache.md).

## Bezig-bolletje
- In de zijbalk staat een groen, langzaam pulserend bolletje (2,4 s per puls) bij elke chat waarin een bot bezig is of in de wachtrij staat. Alle leden zien het, ook als de chat dicht is.
- De chat-API geeft per chat de lopende beurten; het bolletje gaat aan en uit via de bestaande live-meldingen (SSE).
- Met "minder beweging" aan pulseert het niet. PR 97452.

## Deploy-overlay
- Antwoordt de app niet, dan verschijnt "TeamBots wordt bijgewerkt" en herlaadt de pagina daarna in dezelfde chat. Details in [besluit 018](../decisions/018-deploy-overlay.md).

## Links naar de workspace
| In een bericht | Wordt |
|---|---|
| `![tekst](/workspace/pad.png)` | Afbeelding (PNG, JPG, GIF, WebP), alleen voor leden |
| `[naam](/workspace/pad.drawio)` | Opent de draw.io-editor |
| `[naam](/workspace/pad.md)`, of `docs/x.md:12` als tekst | Opent het document in **Documenten** (md-editor, zie [bestanden-en-diagrammen.md](bestanden-en-diagrammen.md)) |
| `[naam](/workspace/pad.ext)`, ander bestand | 📄-link, opent het bestand op de pagina **Bestanden** |
| `[naam](/workspace/map/)` | Opent de map op de pagina Bestanden |

Code: `inline()` in `app/static/app.js`. PR 97709.

## Scherm en projectcomputer
- Elke projectcomputer heeft een browser (Chromium, Playwright) en een **Scherm** (Xvfb + x11vnc), standaard uit. Een persoon of een bot (`screen`) zet het aan als iemand moet inloggen of wil meekijken; het gaat uit na 30 minuten zonder aanroepen en zonder kijkers. Code: `sandbox/tb-browser`, `app/browser.py`, `app/api/screen.py`.
- In de app toont noVNC (`/novnc/`) het scherm via de websocket `/api/projects/{id}/screen/ws`; de app controleert lidmaatschap en geeft de bytes door aan sandboxd, die de VNC-server in de container bereikt.
- Elke bot heeft per chat een eigen tabblad. Het Scherm volgt het tabblad dat het laatst iets deed, tenzij een lid een chat kiest (`POST …/screen/show`; `null` = weer volgen).
- Zonder viewer (`TB_SANDBOX=local`) geeft `GET …/screen` `viewer: false` en stopt de viewer met opnieuw proberen.
- Instellingen → **Projectcomputer** toont of er een nieuwere versie (image) is en heeft *Herstarten* (elk lid; lopende beurten stoppen, bestanden blijven). Zonder herstart stopt de app een computer op een oud image zodra geen bot bezig is.

## URL en terug-knop (chat #51)
- De URL zegt steeds wat je ziet, zodat *terug*/*vooruit*, vernieuwen en een link delen werken:

  | Je ziet | URL |
  |---|---|
  | Chat | `/?project=12&chat=34` (met `&message=56` scrolt naar dat bericht en licht het op) |
  | Bestanden | `/?project=12&view=files&path=<map>&open=<bestand>` |
  | Documenten | `/?project=12&view=docs&doc=<pad>` |
  | Overzicht (eigenaars, admins) | `/?project=12&view=overview` |
  | Instellingen / Beheer | `/?project=12&view=settings` / `/?view=admin` |
- Elke navigatie door de gebruiker (project, chat, pagina, map, bestand, documenttabblad) geeft één history-item; binnenkomende berichten, scrollen en uitklappen niet. Ook de paginatitel volgt (`# chat · project · TeamBots`).
- *Terug* sluit eerst een overlay: de zijbalk op de telefoon, het **Scherm** en de **draw.io-editor** (bij niet-opgeslagen wijzigingen eerst een vraag). Navigeren vanuit de open zijbalk laat geen loze terug-stap achter.
- Onbekend project of chat in de URL: melding en terugvallen op het laatste project; de URL wordt gecorrigeerd. Na inloggen kom je terug op de URL waar je heen wilde. Eenmalige parameters (`invite`, `github`, `github_error`, `message`) verdwijnen na gebruik.
- Code: `urlOf`, `syncUrl`, `applyUrl`, `overlayOpened`/`overlayClosed` in `app/static/app.js`. Query-parameters in plaats van paden, zodat bestaande links (`app/api/v1.py`, `app/mcp/tools.py`) blijven werken en de server niets hoeft te weten.

## Bestanden-pagina
- Bladert door de hele `/workspace` van het project, standaard in de worktree van de open chat (`work/chat-<id>/<repo>`). De boom zelf is alleen-lezen; uploads (toevoegen/verwijderen), diagrammen (*Nieuw diagram*, *Bewerken*) en `.md`-documenten (*Bewerken en opmerkingen*) bewerk je vanaf deze pagina.
- Routes volgen het WebDAV-model (map = lijst met naam, type, grootte, tijd; bestand = GET), zodat er later een WebDAV-endpoint op kan. Paden worden dubbel gecontroleerd: `clean_path` weigert absolute paden en `..`; in de projectcomputer worden symlinks opgelost en alles buiten de workspace geweigerd.
- Code: `app/api/tree.py`, `app/api/files.py`. Zie ook [bestanden-en-diagrammen.md](bestanden-en-diagrammen.md).

## Plakken, emoji en zijbalk (chat #34, PR 97677 en 97724)
- Geplakte of bijgevoegde afbeeldingen staan als **thumbnails** boven de tekst in de composer; bij versturen komen hun `![..](/workspace/..)`-verwijzingen na de tekst.
- Emoticons worden emoji, ook al **tijdens het typen** (`;-)` → 😉 na een spatie of leesteken); alleen als los woord, niet in URL's of code.
- De **zijbalk is te verbreden/versmallen** door de rand te slepen; de breedte wordt onthouden in de browser (`localStorage` `tb-sidew`).

## Mobiel (chat #43)
- De layout gebruikt `100dvh` en `visualViewport`, zodat het menu en de composer zichtbaar blijven als het toetsenbord opent of de adresbalk inklapt.
